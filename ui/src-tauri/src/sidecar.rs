//! Gerencia o processo filho `python -m listener --service` (ou `listener-meet.exe --service`), lê o handshake JSON
//! em thread própria em paralelo à abertura da janela WebView2, e encerra o filho de forma limpa na saída (F6.3: 1D.1, 1D.2).

use serde::{Deserialize, Serialize};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const HANDSHAKE_TIMEOUT: Duration = Duration::from_secs(15);
const SHUTDOWN_WAIT_TIMEOUT: Duration = Duration::from_secs(12);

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

struct SidecarInner {
    info: ServiceInfo,
    child: Option<Child>,
}

/// Envia `POST /api/app/shutdown` com token na loopback para parada graciosa do serviço (F6.3: 1D.1).
fn post_shutdown(url: &str, token: &str) -> bool {
    let Some(rest) = url.strip_prefix("http://") else { return false };
    let host_port = rest.split('/').next().unwrap_or("");
    let Ok(addr) = host_port.parse::<SocketAddr>() else { return false };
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

fn wait_child_exit(child: &mut Child, timeout: Duration) -> bool {
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        match child.try_wait() {
            Ok(Some(_)) => return true,
            Ok(None) => std::thread::sleep(Duration::from_millis(50)),
            Err(_) => return false,
        }
    }
    false
}

impl SidecarInner {
    fn terminate(&mut self) {
        if let Some(mut child) = self.child.take() {
            if self.info.pid != 0 && self.info.pid != child.id() {
                crate::win32::terminate_pid(self.info.pid);
            }
            let _ = child.kill();
            let _ = child.wait();
        }
    }

    fn graceful_shutdown(&mut self) {
        if self.child.is_none() {
            return;
        }
        if !post_shutdown(&self.info.url, &self.info.token) {
            self.terminate();
            return;
        }
        let exited = match self.child.as_mut() {
            Some(child) => wait_child_exit(child, SHUTDOWN_WAIT_TIMEOUT),
            None => return,
        };
        if exited {
            self.child = None;
            return;
        }
        self.terminate();
    }
}

impl Drop for SidecarInner {
    fn drop(&mut self) {
        self.graceful_shutdown();
    }
}

struct SidecarShared {
    state: Mutex<Option<Result<SidecarInner, String>>>,
    early_pid: Mutex<Option<u32>>,
    handshake_timed_out: AtomicBool,
    ready: Condvar,
}

#[derive(Clone)]
pub struct SidecarState {
    shared: Arc<SidecarShared>,
}

fn lock_unpoisoned<T>(mutex: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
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
            if anc.join("pyproject.toml").is_file() {
                return Some(anc.to_path_buf());
            }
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
    let module_args = || {
        ["-m", "listener", "--service", "--port", "0"]
            .into_iter()
            .map(str::to_string)
            .collect::<Vec<_>>()
    };

    if let Some(py) = env_python.filter(|s| !s.trim().is_empty()) {
        return (PathBuf::from(py.trim()), module_args(), find_repo_root(cwd, exe_path));
    }

    if let Some(exe_dir) = exe_path.and_then(|p| p.parent()) {
        let own_name = exe_path.and_then(|p| p.file_name()).and_then(|s| s.to_str());
        for candidate_name in FROZEN_NAMES {
            if own_name.map(|own| own.eq_ignore_ascii_case(candidate_name)).unwrap_or(false) {
                continue;
            }
            let frozen = exe_dir.join(candidate_name);
            if frozen.is_file() {
                let args = ["--service", "--port", "0"].into_iter().map(str::to_string).collect();
                return (frozen, args, None);
            }
        }
    }

    if let Some((venv_py, repo)) = find_venv_repo(cwd, exe_path) {
        return (venv_py, module_args(), Some(repo));
    }

    (PathBuf::from("python"), module_args(), None)
}

fn read_handshake(child: &mut Child) -> Result<ServiceInfo, String> {
    let stdout = child
        .stdout
        .take()
        .ok_or_else(|| "stdout do core Python indisponível".to_string())?;
    let mut reader = BufReader::new(stdout);
    let mut line = String::new();
    reader
        .read_line(&mut line)
        .map_err(|e| format!("falha ao ler handshake do core Python: {e}"))?;
    serde_json::from_str(line.trim()).map_err(|e| format!("handshake inválido do core Python: {e}"))
}

fn spawn_inner(early_pid: &Mutex<Option<u32>>) -> Result<SidecarInner, String> {
    let env_python = std::env::var("LISTENER_PYTHON").ok();
    let exe_path = std::env::current_exe().ok();
    let cwd = std::env::current_dir().ok();
    let (program, mut args, workdir) = resolve_command_from(env_python, exe_path.as_deref(), cwd.as_deref());

    if let Ok(db_dir) = std::env::var("LISTENER_DB_DIR") {
        let trimmed = db_dir.trim();
        if !trimmed.is_empty() {
            args.push("--db".to_string());
            args.push(trimmed.to_string());
        }
    }

    let mut cmd = Command::new(&program);
    cmd.args(&args).stdout(Stdio::piped()).stderr(Stdio::inherit());
    if let Some(dir) = workdir {
        cmd.current_dir(dir);
    }
    #[cfg(target_os = "windows")]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let mut child = cmd
        .spawn()
        .map_err(|e| format!("falha ao iniciar o core Python (--service): {e}"))?;
    *lock_unpoisoned(early_pid) = Some(child.id());

    match read_handshake(&mut child) {
        Ok(info) => Ok(SidecarInner { info, child: Some(child) }),
        Err(err) => {
            let _ = child.kill();
            let _ = child.wait();
            Err(err)
        }
    }
}

impl SidecarState {
    pub fn spawn_background() -> Self {
        let shared = Arc::new(SidecarShared {
            state: Mutex::new(None),
            early_pid: Mutex::new(None),
            handshake_timed_out: AtomicBool::new(false),
            ready: Condvar::new(),
        });
        let bg = Arc::clone(&shared);
        std::thread::spawn(move || {
            let res = spawn_inner(&bg.early_pid);
            let mut guard = lock_unpoisoned(&bg.state);
            *guard = Some(res);
            *lock_unpoisoned(&bg.early_pid) = None;
            drop(guard);
            bg.ready.notify_all();
        });
        Self { shared }
    }

    /// Aguarda o handshake do serviço por até 15 s (F6.3: 1D.2 / Contrato 8).
    pub fn wait_info(&self) -> Result<ServiceInfo, String> {
        let guard = self.shared.state.lock().map_err(|_| "estado do sidecar corrompido".to_string())?;
        let (guard, _) = self
            .shared
            .ready
            .wait_timeout_while(guard, HANDSHAKE_TIMEOUT, |s| s.is_none())
            .map_err(|_| "estado do sidecar corrompido".to_string())?;
        match guard.as_ref() {
            Some(Ok(inner)) => Ok(inner.info.clone()),
            Some(Err(err)) => Err(err.clone()),
            None => {
                self.shared.handshake_timed_out.store(true, Ordering::Release);
                Err("tempo esgotado aguardando handshake do core Python (15 s)".to_string())
            }
        }
    }

    /// Encerra o serviço de forma graciosa (HTTP + espera até 12 s) ou mata pelo PID se o handshake travar (F6.3: 1D.1, 1D.2).
    pub fn shutdown(&self) {
        let mut guard = lock_unpoisoned(&self.shared.state);
        if guard.is_none() && !self.shared.handshake_timed_out.load(Ordering::Acquire) {
            let (waited, _) = self
                .shared
                .ready
                .wait_timeout_while(guard, HANDSHAKE_TIMEOUT, |s| s.is_none())
                .unwrap_or_else(|p| p.into_inner());
            guard = waited;
        }
        if let Some(res) = guard.as_mut() {
            if let Ok(inner) = res {
                inner.graceful_shutdown();
            }
            return;
        }
        let early = lock_unpoisoned(&self.shared.early_pid).take();
        if let Some(pid) = early {
            crate::win32::terminate_pid(pid);
        }
    }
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
        let (prog, args, workdir) =
            resolve_command_from(Some("C:\\custom\\python.exe".to_string()), None, Some(&root));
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
        let main_exe = bin_dir.join(FROZEN_NAMES[1]);
        let core_exe = bin_dir.join(FROZEN_NAMES[0]);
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
        let (prog, _args, _workdir) = resolve_command_from(None, Some(&main_exe), Some(&bin_dir));
        assert_ne!(prog, main_exe);
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn frozen_exe_next_to_binary_is_preferred_over_venv() {
        let root = temp_dir("frozen");
        let bin_dir = root.join("dist");
        fs::create_dir_all(&bin_dir).unwrap();
        let ui_exe = bin_dir.join("listener-meet-ui.exe");
        let frozen = bin_dir.join(FROZEN_NAMES[1]);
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
}
