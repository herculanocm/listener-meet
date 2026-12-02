//! Gerencia o processo filho `python -m listener --service` (ou `listener-meet-core.exe --service`),
//! lê o handshake JSON preservando o status de saída (código 75 = pasta em uso), delega a vigia
//! para `sidecar_watch` e encerra o filho de forma limpa na saída.

use crate::sidecar_watch::{SidecarSupervisor, WatchConfig};
use serde::{Deserialize, Serialize};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, ExitStatus, Stdio};
use std::sync::{Mutex, MutexGuard};
use std::time::{Duration, Instant};

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;
pub(crate) const HANDSHAKE_TIMEOUT: Duration = Duration::from_secs(15);
pub(crate) const SHUTDOWN_WAIT_TIMEOUT: Duration = Duration::from_secs(30);
pub(crate) const EXIT_ALREADY_RUNNING: i32 = 75;
const HANDSHAKE_EXIT_GRACE: Duration = Duration::from_millis(500);

#[cfg(target_os = "windows")]
const FROZEN_NAMES: &[&str] = &["listener-meet-core.exe", "listener-meet.exe"];
#[cfg(not(target_os = "windows"))]
const FROZEN_NAMES: &[&str] = &["listener-meet-core", "listener-meet"];

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ServiceInfo {
    pub url: String,
    pub token: String,
    pub pid: u32,
}

pub(crate) enum SpawnError {
    AlreadyRunning,
    Failed,
}

pub(crate) struct SidecarInner {
    pub(crate) info: ServiceInfo,
    child: Option<Child>,
}

/// Envia `POST /api/app/shutdown` com token na loopback para parada graciosa do serviço (F6.3: 1D.1).
pub(crate) fn post_shutdown(url: &str, token: &str) -> bool {
    let Some(rest) = url.strip_prefix("http://") else { return false };
    let Ok(addr) = rest.split('/').next().unwrap_or("").parse::<SocketAddr>() else { return false };
    let timeout = Duration::from_secs(2);
    let Ok(mut stream) = TcpStream::connect_timeout(&addr, timeout) else { return false };
    let _ = stream.set_write_timeout(Some(timeout));
    let _ = stream.set_read_timeout(Some(timeout));
    let req = format!(
        "POST /api/app/shutdown HTTP/1.1\r\nHost: {addr}\r\nAuthorization: Bearer {token}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
    );
    if stream.write_all(req.as_bytes()).is_err() || stream.flush().is_err() {
        return false;
    }
    let mut buf = [0u8; 64];
    let _ = stream.read(&mut buf);
    true
}

pub(crate) fn wait_child_exit_status(child: &mut Child, timeout: Duration) -> Option<ExitStatus> {
    let deadline = Instant::now() + timeout;
    loop {
        match child.try_wait() {
            Ok(Some(status)) => return Some(status),
            Ok(None) => {
                let now = Instant::now();
                if now >= deadline { return None; }
                std::thread::sleep((deadline - now).min(Duration::from_millis(25)));
            }
            Err(_) => return None,
        }
    }
}

impl SidecarInner {
    pub(crate) fn try_wait_child(&mut self) -> std::io::Result<Option<ExitStatus>> {
        let Some(child) = self.child.as_mut() else { return Ok(None) };
        let res = child.try_wait();
        if matches!(res, Ok(Some(_)) | Err(_)) { self.child = None; }
        res
    }

    fn terminate(&mut self) {
        if let Some(mut child) = self.child.take() {
            if self.info.pid != 0 && self.info.pid != child.id() {
                crate::win32::terminate_pid(self.info.pid);
            }
            let _ = child.kill();
            let _ = child.wait();
        }
    }

    pub(crate) fn graceful_shutdown_with(
        &mut self,
        send_shutdown: &(impl Fn(&str, &str) -> bool + ?Sized),
        timeout: Duration,
    ) -> Option<ExitStatus> {
        if self.child.is_none() { return None; }
        if !send_shutdown(&self.info.url, &self.info.token) {
            self.terminate();
            return None;
        }
        let status = self.child.as_mut().and_then(|c| wait_child_exit_status(c, timeout));
        if status.is_some() {
            self.child = None;
            return status;
        }
        self.terminate();
        None
    }
}

impl Drop for SidecarInner {
    fn drop(&mut self) {
        let _ = self.graceful_shutdown_with(&post_shutdown, SHUTDOWN_WAIT_TIMEOUT);
    }
}

#[derive(Clone)]
pub struct SidecarState {
    supervisor: SidecarSupervisor,
}

impl SidecarState {
    pub fn spawn_background() -> Self {
        Self { supervisor: SidecarSupervisor::start(WatchConfig::production()) }
    }

    pub fn wait_info(&self) -> Result<ServiceInfo, String> {
        self.supervisor.wait_info()
    }

    pub fn retry_service(&self) -> Result<ServiceInfo, String> {
        self.supervisor.retry_service()
    }

    pub fn shutdown(&self) {
        self.supervisor.shutdown();
    }
}

pub(crate) fn lock_unpoisoned<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(|p| p.into_inner())
}

fn venv_python_in(root: &Path) -> PathBuf {
    #[cfg(target_os = "windows")]
    { root.join(".venv").join("Scripts").join("python.exe") }
    #[cfg(not(target_os = "windows"))]
    { root.join(".venv").join("bin").join("python") }
}

fn find_repo_root(cwd: Option<&Path>, exe_path: Option<&Path>) -> Option<PathBuf> {
    let exe_dir = exe_path.and_then(|p| p.parent());
    for start in [cwd, exe_dir].into_iter().flatten() {
        for anc in start.ancestors() {
            if anc.join("pyproject.toml").is_file() { return Some(anc.to_path_buf()); }
        }
    }
    None
}

fn find_venv_repo(cwd: Option<&Path>, exe_path: Option<&Path>) -> Option<(PathBuf, PathBuf)> {
    let exe_dir = exe_path.and_then(|p| p.parent());
    for start in [cwd, exe_dir].into_iter().flatten() {
        for anc in start.ancestors() {
            let py = venv_python_in(anc);
            if anc.join("pyproject.toml").is_file() && py.is_file() {
                return Some((py, anc.to_path_buf()));
            }
        }
    }
    None
}

pub fn resolve_command_from(
    env_python: Option<String>,
    exe_path: Option<&Path>,
    cwd: Option<&Path>,
) -> (PathBuf, Vec<String>, Option<PathBuf>) {
    let module_args = || ["-m", "listener", "--service", "--port", "0"].into_iter().map(str::to_string).collect::<Vec<_>>();
    if let Some(py) = env_python.filter(|s| !s.trim().is_empty()) {
        return (PathBuf::from(py.trim()), module_args(), find_repo_root(cwd, exe_path));
    }
    if let Some(exe_dir) = exe_path.and_then(|p| p.parent()) {
        let own_name = exe_path.and_then(|p| p.file_name()).and_then(|s| s.to_str());
        for candidate_name in FROZEN_NAMES {
            if own_name.map(|own| own.eq_ignore_ascii_case(candidate_name)).unwrap_or(false) { continue; }
            let frozen = exe_dir.join(candidate_name);
            if frozen.is_file() {
                return (frozen, ["--service", "--port", "0"].into_iter().map(str::to_string).collect(), None);
            }
        }
    }
    if let Some((venv_py, repo)) = find_venv_repo(cwd, exe_path) {
        return (venv_py, module_args(), Some(repo));
    }
    (PathBuf::from("python"), module_args(), None)
}

pub(crate) fn build_default_command() -> Command {
    let (program, mut args, workdir) = resolve_command_from(
        std::env::var("LISTENER_PYTHON").ok(),
        std::env::current_exe().ok().as_deref(),
        std::env::current_dir().ok().as_deref(),
    );
    if let Ok(db_dir) = std::env::var("LISTENER_DB_DIR") {
        let trimmed = db_dir.trim();
        if !trimmed.is_empty() {
            args.push("--db".to_string());
            args.push(trimmed.to_string());
        }
    }
    let mut cmd = Command::new(&program);
    cmd.args(&args);
    cmd.env("LISTENER_PARENT_PID", std::process::id().to_string());
    if let Some(dir) = workdir { cmd.current_dir(dir); }
    cmd
}

fn read_handshake(child: &mut Child) -> Result<ServiceInfo, ()> {
    let stdout = child.stdout.take().ok_or(())?;
    let mut reader = BufReader::new(stdout);
    let mut line = String::new();
    reader.read_line(&mut line).map_err(|_| ())?;
    serde_json::from_str(line.trim()).map_err(|_| ())
}

pub(crate) fn spawn_from_command(
    make_command: &(impl Fn() -> Command + ?Sized),
    early_pid: &Mutex<Option<u32>>,
) -> Result<SidecarInner, SpawnError> {
    let mut cmd = make_command();
    cmd.stdout(Stdio::piped()).stderr(Stdio::inherit());
    #[cfg(target_os = "windows")]
    cmd.creation_flags(CREATE_NO_WINDOW);
    let mut child = cmd.spawn().map_err(|_| SpawnError::Failed)?;
    *lock_unpoisoned(early_pid) = Some(child.id());

    match read_handshake(&mut child) {
        Ok(info) => Ok(SidecarInner { info, child: Some(child) }),
        Err(()) => {
            let status = wait_child_exit_status(&mut child, HANDSHAKE_EXIT_GRACE).or_else(|| {
                let _ = child.kill();
                child.wait().ok()
            });
            if status.and_then(|s| s.code()) == Some(EXIT_ALREADY_RUNNING) {
                return Err(SpawnError::AlreadyRunning);
            }
            Err(SpawnError::Failed)
        }
    }
}

#[cfg(test)]
pub(crate) fn test_python_exe() -> PathBuf {
    if let Some(root) = Path::new(env!("CARGO_MANIFEST_DIR")).parent().and_then(|p| p.parent()) {
        let py = venv_python_in(root);
        if py.is_file() { return py; }
    }
    PathBuf::from("python")
}

#[cfg(test)]
mod tests {
    use super::{resolve_command_from, venv_python_in, FROZEN_NAMES};
    use std::fs;
    use std::path::PathBuf;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn temp_dir(label: &str) -> PathBuf {
        let nanos = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos();
        let dir = std::env::temp_dir().join(format!("listener-sidecar-{label}-{nanos}"));
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn env_python_takes_priority() {
        let root = temp_dir("env");
        fs::write(root.join("pyproject.toml"), "[project]\nname='x'\n").unwrap();
        let (prog, args, workdir) = resolve_command_from(Some("C:\\custom\\python.exe".to_string()), None, Some(&root));
        assert_eq!(prog, PathBuf::from("C:\\custom\\python.exe"));
        assert_eq!(args, vec!["-m", "listener", "--service", "--port", "0"]);
        assert_eq!(workdir, Some(root.clone()));
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn frozen_core_next_to_main_exe_is_preferred() {
        let root = temp_dir("core");
        let bin_dir = root.join("dist");
        fs::create_dir_all(&bin_dir).unwrap();
        let (main_exe, core_exe) = (bin_dir.join(FROZEN_NAMES[1]), bin_dir.join(FROZEN_NAMES[0]));
        fs::write(&main_exe, b"").unwrap();
        fs::write(&core_exe, b"").unwrap();
        let (prog, args, workdir) = resolve_command_from(None, Some(&main_exe), Some(&root));
        assert_eq!(prog, core_exe);
        assert_eq!(args, vec!["--service", "--port", "0"]);
        assert!(workdir.is_none());
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn main_exe_never_spawns_itself() {
        let root = temp_dir("no-self");
        let bin_dir = root.join("dist");
        fs::create_dir_all(&bin_dir).unwrap();
        let main_exe = bin_dir.join(FROZEN_NAMES[1]);
        fs::write(&main_exe, b"").unwrap();
        let (prog, _, _) = resolve_command_from(None, Some(&main_exe), Some(&bin_dir));
        assert_ne!(prog, main_exe);
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn frozen_exe_next_to_binary_is_preferred_over_venv() {
        let root = temp_dir("frozen");
        let bin_dir = root.join("dist");
        fs::create_dir_all(&bin_dir).unwrap();
        let (ui_exe, frozen) = (bin_dir.join("listener-meet-ui.exe"), bin_dir.join(FROZEN_NAMES[1]));
        fs::write(&ui_exe, b"").unwrap();
        fs::write(&frozen, b"").unwrap();
        let (prog, args, workdir) = resolve_command_from(None, Some(&ui_exe), Some(&root));
        assert_eq!(prog, frozen);
        assert_eq!(args, vec!["--service", "--port", "0"]);
        assert!(workdir.is_none());
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn finds_venv_walking_up_from_exe_or_cwd() {
        let root = temp_dir("venv");
        fs::write(root.join("pyproject.toml"), "[project]\nname='x'\n").unwrap();
        let py = venv_python_in(&root);
        fs::create_dir_all(py.parent().unwrap()).unwrap();
        fs::write(&py, b"").unwrap();
        let nested = root.join("ui").join("src-tauri").join("target").join("release");
        fs::create_dir_all(&nested).unwrap();
        let exe = nested.join("listener-meet-ui.exe");
        let (prog, args, workdir) = resolve_command_from(None, Some(&exe), None);
        assert_eq!(prog, py);
        assert_eq!(args, vec!["-m", "listener", "--service", "--port", "0"]);
        assert_eq!(workdir, Some(root.clone()));
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn falls_back_to_python_on_path() {
        let empty = temp_dir("fallback");
        let (prog, args, workdir) = resolve_command_from(None, None, Some(&empty));
        assert_eq!(prog, PathBuf::from("python"));
        assert_eq!(args, vec!["-m", "listener", "--service", "--port", "0"]);
        assert!(workdir.is_none());
        let _ = fs::remove_dir_all(empty);
    }

    #[test]
    fn slow_child_taking_15s_exits_with_own_code_without_being_killed() {
        use super::{spawn_from_command, test_python_exe, SHUTDOWN_WAIT_TIMEOUT};
        use std::process::Command;
        use std::sync::Mutex;
        use std::time::{Duration, Instant};

        assert_eq!(SHUTDOWN_WAIT_TIMEOUT, Duration::from_secs(30));
        let flag = std::env::temp_dir().join(format!("lm-slow15-{}.flag", std::process::id()));
        let _ = fs::remove_file(&flag);
        let p = flag.to_string_lossy().replace('\\', "\\\\");
        let code = format!(
            "import json,os,pathlib,sys,time; print(json.dumps({{'url':'http://127.0.0.1:1','token':'t','pid':os.getpid()}}),flush=True); f=pathlib.Path('{p}'); end=time.monotonic()+25\nwhile not f.exists() and time.monotonic()<end: time.sleep(0.02)\ntime.sleep(15.0); sys.exit(42)"
        );
        let early_pid = Mutex::new(None);
        let mut inner = spawn_from_command(&|| { let mut c = Command::new(test_python_exe()); c.args(["-c", &code]); c }, &early_pid)
            .ok().expect("handshake do filho lento");
        let t0 = Instant::now();
        let status = inner.graceful_shutdown_with(&|_, _| fs::write(&flag, b"go").is_ok(), SHUTDOWN_WAIT_TIMEOUT);
        let dt = t0.elapsed();
        let _ = fs::remove_file(&flag);
        println!("criterio6_exit_code={:?} elapsed_ms={}", status.and_then(|s| s.code()), dt.as_millis());
        assert_eq!(status.and_then(|s| s.code()), Some(42));
        assert!(dt >= Duration::from_secs(14) && dt < SHUTDOWN_WAIT_TIMEOUT, "dt={dt:?}");
    }

    #[test]
    fn build_default_command_sets_listener_parent_pid() {
        let cmd = super::build_default_command();
        let expected = std::process::id().to_string();
        let found = cmd.get_envs().find(|(k, _)| *k == "LISTENER_PARENT_PID").and_then(|(_, v)| v).and_then(|v| v.to_str());
        assert_eq!(found, Some(expected.as_str()));
    }
}
