//! Vigia do processo filho do serviço Python (F6.5: B, critérios 3 e 13):
//! consulta `try_wait` sem prender o mutex de estado, relança com teto por sessão e
//! intervalo mínimo entre tentativas, respeita `shutdown()` e para no código 75.

use crate::sidecar::{
    build_default_command, lock_unpoisoned, post_shutdown, spawn_from_command, ServiceInfo,
    SidecarInner, SpawnError, EXIT_ALREADY_RUNNING, HANDSHAKE_TIMEOUT, SHUTDOWN_WAIT_TIMEOUT,
};
use std::io::Write;
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

pub(crate) const WATCH_POLL_INTERVAL: Duration = Duration::from_millis(200);
pub(crate) const FIRST_RESTART_MAX_DELAY: Duration = Duration::from_secs(2);
pub(crate) const RESTART_MIN_INTERVAL: Duration = Duration::from_secs(5);
pub(crate) const MAX_RESTARTS: u32 = 3;
pub(crate) const ERR_ALREADY_RUNNING: &str = "A pasta do banco já está em uso por outro serviço do listener-meet.";
pub(crate) const ERR_MAX_RESTARTS: &str = "O serviço caiu 3 vezes nesta sessão.";
const ERR_STOPPED: &str = "O serviço foi encerrado.";
const ERR_POISONED: &str = "estado do sidecar corrompido";
pub(crate) type CommandFactory = Arc<dyn Fn() -> Command + Send + Sync>;
pub(crate) type ShutdownSender = Arc<dyn Fn(&str, &str) -> bool + Send + Sync>;
pub(crate) type RestartNotifier = Arc<dyn Fn(&ServiceInfo) + Send + Sync>;

fn print_probe_restart(info: &ServiceInfo) {
    if std::env::var("LISTENER_PROBE_PRINT_HANDSHAKE").ok().as_deref() != Some("1") {
        return;
    }
    let payload = serde_json::json!({
        "probe_service": true,
        "url": info.url,
        "token": info.token,
        "service_pid": info.pid,
    });
    println!("{payload}");
    let _ = std::io::stdout().flush();
}

#[derive(Clone)]
pub(crate) struct WatchConfig {
    pub(crate) poll_interval: Duration,
    pub(crate) first_restart_budget: Duration,
    pub(crate) restart_min_interval: Duration,
    pub(crate) max_restarts: u32,
    pub(crate) handshake_timeout: Duration,
    pub(crate) shutdown_wait_timeout: Duration,
    pub(crate) make_command: CommandFactory,
    pub(crate) send_shutdown: ShutdownSender,
    pub(crate) on_restart: RestartNotifier,
}

impl WatchConfig {
    pub(crate) fn production() -> Self {
        Self {
            poll_interval: WATCH_POLL_INTERVAL, first_restart_budget: FIRST_RESTART_MAX_DELAY,
            restart_min_interval: RESTART_MIN_INTERVAL, max_restarts: MAX_RESTARTS,
            handshake_timeout: HANDSHAKE_TIMEOUT, shutdown_wait_timeout: SHUTDOWN_WAIT_TIMEOUT,
            make_command: Arc::new(build_default_command), send_shutdown: Arc::new(post_shutdown),
            on_restart: Arc::new(print_probe_restart),
        }
    }

    fn effective_poll(&self) -> Duration {
        self.poll_interval.min(self.first_restart_budget).max(Duration::from_millis(1))
    }
}

enum Phase { Starting, Running(ServiceInfo), Failed(String) }
enum ExitOutcome { Shutdown, AlreadyRunning, Exited }
struct WatcherMetrics { restarts: u32, last_restart_at: Option<Instant>, is_restart: bool }

struct SidecarShared {
    config: WatchConfig,
    phase: Mutex<Phase>,
    live_child: Mutex<Option<SidecarInner>>,
    early_pid: Mutex<Option<u32>>,
    shutdown_lock: Mutex<()>,
    wake_state: Mutex<bool>,
    shutdown_requested: AtomicBool,
    handshake_timed_out: AtomicBool,
    ready: Condvar,
    wake: Condvar,
}

struct SidecarOwner { shared: Arc<SidecarShared>, watcher: Mutex<Option<JoinHandle<()>>> }
impl Drop for SidecarOwner {
    fn drop(&mut self) {
        shutdown_shared(&self.shared);
        if let Some(h) = lock_unpoisoned(&self.watcher).take() { let _ = h.join(); }
    }
}

#[derive(Clone)]
pub(crate) struct SidecarSupervisor { owner: Arc<SidecarOwner> }
impl SidecarSupervisor {
    pub(crate) fn start(config: WatchConfig) -> Self {
        let shared = Arc::new(SidecarShared {
            config, phase: Mutex::new(Phase::Starting), live_child: Mutex::new(None),
            early_pid: Mutex::new(None), shutdown_lock: Mutex::new(()), wake_state: Mutex::new(false),
            shutdown_requested: AtomicBool::new(false), handshake_timed_out: AtomicBool::new(false),
            ready: Condvar::new(), wake: Condvar::new(),
        });
        let bg = Arc::clone(&shared);
        let h = std::thread::Builder::new().name("sidecar-watcher".to_string())
            .spawn(move || watcher_loop(bg)).expect("falha ao iniciar thread vigia do sidecar");
        Self { owner: Arc::new(SidecarOwner { shared, watcher: Mutex::new(Some(h)) }) }
    }

    pub(crate) fn wait_info(&self) -> Result<ServiceInfo, String> {
        let shared = &self.owner.shared;
        let guard = shared.phase.lock().map_err(|_| ERR_POISONED.to_string())?;
        let (guard, _) = shared.ready
            .wait_timeout_while(guard, shared.config.handshake_timeout, |p| matches!(p, Phase::Starting))
            .map_err(|_| ERR_POISONED.to_string())?;
        match &*guard {
            Phase::Running(info) => Ok(info.clone()),
            Phase::Failed(err) => Err(err.clone()),
            Phase::Starting => {
                shared.handshake_timed_out.store(true, Ordering::Release);
                Err(format!("tempo esgotado aguardando handshake do core Python ({} s)", shared.config.handshake_timeout.as_secs()))
            }
        }
    }

    pub(crate) fn retry_service(&self) -> Result<ServiceInfo, String> {
        let shared = &self.owner.shared;
        if shared.shutdown_requested.load(Ordering::Acquire) { return Err(ERR_STOPPED.to_string()); }
        let trigger = {
            let mut guard = shared.phase.lock().map_err(|_| ERR_POISONED.to_string())?;
            if matches!(&*guard, Phase::Failed(_)) { *guard = Phase::Starting; true } else { false }
        };
        if trigger {
            let mut wake = lock_unpoisoned(&shared.wake_state);
            *wake = true;
            shared.wake.notify_all();
        }
        self.wait_info()
    }

    pub(crate) fn shutdown(&self) { shutdown_shared(&self.owner.shared); }
}

fn set_phase(shared: &SidecarShared, next: Phase) {
    *lock_unpoisoned(&shared.phase) = next;
    shared.ready.notify_all();
}
fn take_and_shutdown_live(shared: &SidecarShared) -> bool {
    let Some(mut inner) = lock_unpoisoned(&shared.live_child).take() else { return false };
    set_phase(shared, Phase::Failed(ERR_STOPPED.to_string()));
    inner.graceful_shutdown_with(&*shared.config.send_shutdown, shared.config.shutdown_wait_timeout);
    true
}
fn shutdown_shared(shared: &SidecarShared) {
    // A2: liga o sinal de parada pedida ANTES de pegar qualquer mutex.
    shared.shutdown_requested.store(true, Ordering::SeqCst);
    {
        // D-143: segura `wake_state` ao notificar para o sinal não se perder antes da espera.
        let _wake = lock_unpoisoned(&shared.wake_state);
        shared.wake.notify_all();
    }
    let _serial = lock_unpoisoned(&shared.shutdown_lock);
    if take_and_shutdown_live(shared) { return; }
    if !shared.handshake_timed_out.load(Ordering::Acquire) {
        let guard = lock_unpoisoned(&shared.phase);
        let _ = shared.ready.wait_timeout_while(guard, shared.config.handshake_timeout, |p| matches!(p, Phase::Starting));
    }
    if take_and_shutdown_live(shared) { return; }
    if let Some(pid) = lock_unpoisoned(&shared.early_pid).take() { crate::win32::terminate_pid(pid); }
}

fn watcher_loop(shared: Arc<SidecarShared>) {
    let mut metrics = WatcherMetrics { restarts: 0, last_restart_at: None, is_restart: false };
    let mut should_spawn = true;
    while !shared.shutdown_requested.load(Ordering::Acquire) {
        if should_spawn {
            should_spawn = run_spawn_cycle(&shared, &mut metrics);
        } else if wait_for_retry(&shared) {
            metrics = WatcherMetrics { restarts: 0, last_restart_at: None, is_restart: true };
            should_spawn = true;
        }
    }
    let mut guard = lock_unpoisoned(&shared.phase);
    if matches!(&*guard, Phase::Starting) { *guard = Phase::Failed(ERR_STOPPED.to_string()); shared.ready.notify_all(); }
    drop(guard);
    let _serial = lock_unpoisoned(&shared.shutdown_lock);
    let _ = take_and_shutdown_live(&shared);
}

fn run_spawn_cycle(shared: &SidecarShared, metrics: &mut WatcherMetrics) -> bool {
    shared.handshake_timed_out.store(false, Ordering::Release);
    let spawned = spawn_from_command(&*shared.config.make_command, &shared.early_pid);
    *lock_unpoisoned(&shared.early_pid) = None;
    if metrics.restarts > 0 { metrics.last_restart_at = Some(Instant::now()); }
    match spawned {
        Ok(inner) => handle_spawned_child(shared, inner, metrics),
        Err(SpawnError::AlreadyRunning) => {
            if !shared.shutdown_requested.load(Ordering::Acquire) {
                set_phase(shared, Phase::Failed(ERR_ALREADY_RUNNING.to_string()));
            }
            false
        }
        Err(SpawnError::Failed) => prepare_restart(shared, metrics),
    }
}

fn handle_spawned_child(shared: &SidecarShared, inner: SidecarInner, metrics: &mut WatcherMetrics) -> bool {
    let info = inner.info.clone();
    *lock_unpoisoned(&shared.live_child) = Some(inner);
    if shared.shutdown_requested.load(Ordering::SeqCst) {
        set_phase(shared, Phase::Failed(ERR_STOPPED.to_string()));
        return false;
    }
    set_phase(shared, Phase::Running(info.clone()));
    if metrics.is_restart {
        (shared.config.on_restart)(&info);
    }
    match monitor_live_child(shared) {
        ExitOutcome::Shutdown => false,
        ExitOutcome::AlreadyRunning => { set_phase(shared, Phase::Failed(ERR_ALREADY_RUNNING.to_string())); false }
        ExitOutcome::Exited => prepare_restart(shared, metrics),
    }
}

fn monitor_live_child(shared: &SidecarShared) -> ExitOutcome {
    let poll = shared.config.effective_poll();
    loop {
        if shared.shutdown_requested.load(Ordering::Acquire) { return ExitOutcome::Shutdown; }
        let exited = {
            let mut guard = lock_unpoisoned(&shared.live_child);
            match guard.as_mut() {
                None => return ExitOutcome::Shutdown,
                Some(inner) => match inner.try_wait_child() {
                    Ok(Some(status)) => { *guard = None; Some(status.code()) }
                    Ok(None) => None,
                    Err(_) => { *guard = None; Some(None) }
                },
            }
        };
        if let Some(code) = exited {
            if shared.shutdown_requested.load(Ordering::Acquire) { return ExitOutcome::Shutdown; }
            return if code == Some(EXIT_ALREADY_RUNNING) { ExitOutcome::AlreadyRunning } else { ExitOutcome::Exited };
        }
        sleep_interruptible(shared, poll);
    }
}

fn prepare_restart(shared: &SidecarShared, metrics: &mut WatcherMetrics) -> bool {
    if shared.shutdown_requested.load(Ordering::Acquire) { return false; }
    if metrics.restarts >= shared.config.max_restarts {
        set_phase(shared, Phase::Failed(ERR_MAX_RESTARTS.to_string()));
        return false;
    }
    set_phase(shared, Phase::Starting);
    if let Some(prev) = metrics.last_restart_at {
        while !shared.shutdown_requested.load(Ordering::Acquire) {
            let elapsed = prev.elapsed();
            if elapsed >= shared.config.restart_min_interval { break; }
            sleep_interruptible(shared, (shared.config.restart_min_interval - elapsed).min(shared.config.effective_poll()));
        }
    }
    if shared.shutdown_requested.load(Ordering::Acquire) { return false; }
    metrics.restarts += 1;
    metrics.is_restart = true;
    true
}

fn sleep_interruptible(shared: &SidecarShared, dur: Duration) {
    let guard = lock_unpoisoned(&shared.wake_state);
    let _ = shared.wake.wait_timeout_while(guard, dur, |_| !shared.shutdown_requested.load(Ordering::Acquire));
}
fn wait_for_retry(shared: &SidecarShared) -> bool {
    let mut guard = lock_unpoisoned(&shared.wake_state);
    guard = shared.wake
        .wait_while(guard, |retry| !*retry && !shared.shutdown_requested.load(Ordering::Acquire))
        .unwrap_or_else(|p| p.into_inner());
    if shared.shutdown_requested.load(Ordering::Acquire) { return false; }
    *guard = false;
    true
}

#[cfg(test)]
#[path = "sidecar_watch_tests.rs"]
mod tests;
