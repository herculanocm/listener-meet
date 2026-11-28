//! Gerencia o processo filho `python -m listener --service` (ou `listener-meet.exe --service`), lê o handshake JSON
//! em thread própria em paralelo à abertura da janela WebView2, e encerra o filho de forma limpa na saída.

use serde::{Deserialize, Serialize};
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Condvar, Mutex};

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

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
}

impl Drop for SidecarInner {
    fn drop(&mut self) {
        self.terminate();
    }
}

struct SidecarShared {
    state: Mutex<Option<Result<SidecarInner, String>>>,
    ready: Condvar,
}

#[derive(Clone)]
pub struct SidecarState {
    shared: Arc<SidecarShared>,
}

fn venv_python_in(root: &Path) -> PathBuf {
    #[cfg(target_os = "windows")]
    {
        root.join(".venv").join("Scripts").join("python.exe")
    }
    #[cfg(not(target_os = "windows"))]
    {
        root.join(".venv").join("bin").join("python")
    }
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
        vec![
            "-m".to_string(),
            "listener".to_string(),
            "--service".to_string(),
            "--port".to_string(),
            "0".to_string(),
        ]
    };

    if let Some(py) = env_python.filter(|s| !s.trim().is_empty()) {
        return (
            PathBuf::from(py.trim()),
            module_args(),
            find_repo_root(cwd, exe_path),
        );
    }

    if let Some(exe_dir) = exe_path.and_then(|p| p.parent()) {
        let own_name = exe_path
            .and_then(|p| p.file_name())
            .and_then(|s| s.to_str());
        for candidate_name in FROZEN_NAMES {
            if own_name
                .map(|own| own.eq_ignore_ascii_case(candidate_name))
                .unwrap_or(false)
            {
                continue;
            }
            let frozen = exe_dir.join(candidate_name);
            if frozen.is_file() {
                return (
                    frozen,
                    vec!["--service".to_string(), "--port".to_string(), "0".to_string()],
                    None,
                );
            }
        }
    }

    if let Some((venv_py, repo)) = find_venv_repo(cwd, exe_path) {
        return (venv_py, module_args(), Some(repo));
    }

    (PathBuf::from("python"), module_args(), None)
}

fn spawn_inner() -> Result<SidecarInner, String> {
    let env_python = std::env::var("LISTENER_PYTHON").ok();
    let exe_path = std::env::current_exe().ok();
    let cwd = std::env::current_dir().ok();
    let (program, mut args, workdir) =
        resolve_command_from(env_python, exe_path.as_deref(), cwd.as_deref());

    if let Ok(db_dir) = std::env::var("LISTENER_DB_DIR") {
        let trimmed = db_dir.trim();
        if !trimmed.is_empty() {
            args.push("--db".to_string());
            args.push(trimmed.to_string());
        }
    }

    let mut cmd = Command::new(&program);
    cmd.args(&args)
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit());
    if let Some(dir) = workdir {
        cmd.current_dir(dir);
    }

    #[cfg(target_os = "windows")]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let mut child = cmd
        .spawn()
        .map_err(|e| format!("falha ao iniciar o core Python (--service): {e}"))?;

    let stdout = child
        .stdout
        .take()
        .ok_or_else(|| "stdout do core Python indisponível".to_string())?;
    let mut reader = BufReader::new(stdout);
    let mut line = String::new();
    reader
        .read_line(&mut line)
        .map_err(|e| format!("falha ao ler handshake do core Python: {e}"))?;

    let info: ServiceInfo = serde_json::from_str(line.trim())
        .map_err(|e| format!("handshake inválido do core Python: {e}"))?;

    Ok(SidecarInner {
        info,
        child: Some(child),
    })
}

impl SidecarState {
    pub fn spawn_background() -> Self {
        let shared = Arc::new(SidecarShared {
            state: Mutex::new(None),
            ready: Condvar::new(),
        });
        let bg = Arc::clone(&shared);
        std::thread::spawn(move || {
            let res = spawn_inner();
            let mut guard = match bg.state.lock() {
                Ok(g) => g,
                Err(poisoned) => poisoned.into_inner(),
            };
            *guard = Some(res);
            bg.ready.notify_all();
        });
        Self { shared }
    }

    pub fn wait_info(&self) -> Result<ServiceInfo, String> {
        let mut guard = self
            .shared
            .state
            .lock()
            .map_err(|_| "estado do sidecar corrompido".to_string())?;
        while guard.is_none() {
            guard = self
                .shared
                .ready
                .wait(guard)
                .map_err(|_| "estado do sidecar corrompido".to_string())?;
        }
        match guard.as_ref() {
            Some(Ok(inner)) => Ok(inner.info.clone()),
            Some(Err(err)) => Err(err.clone()),
            None => Err("sidecar indisponível".to_string()),
        }
    }

    pub fn shutdown(&self) {
        let mut guard = match self.shared.state.lock() {
            Ok(g) => g,
            Err(poisoned) => poisoned.into_inner(),
        };
        while guard.is_none() {
            guard = match self.shared.ready.wait(guard) {
                Ok(g) => g,
                Err(poisoned) => poisoned.into_inner(),
            };
        }
        if let Some(Ok(inner)) = guard.as_mut() {
            inner.terminate();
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
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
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
