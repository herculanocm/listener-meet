//! Gerencia o processo filho `python -m listener --service` (ou `listener-meet.exe --service`), lê o handshake JSON
//! com URL e token efêmero de sessão, e encerra o filho de forma limpa na saída da casca Tauri.

use serde::{Deserialize, Serialize};
use std::io::{BufRead, BufReader};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ServiceInfo {
    pub url: String,
    pub token: String,
    pub pid: u32,
}

pub struct SidecarState {
    pub info: ServiceInfo,
    child: Mutex<Option<Child>>,
}

impl SidecarState {
    pub fn spawn() -> Result<Self, String> {
        let python = std::env::var("LISTENER_PYTHON").unwrap_or_else(|_| "python".to_string());
        let mut cmd = Command::new(python);
        cmd.args(["-m", "listener", "--service", "--port", "0"])
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit());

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

        Ok(Self {
            info,
            child: Mutex::new(Some(child)),
        })
    }

    pub fn shutdown(&self) {
        if let Ok(mut guard) = self.child.lock() {
            if let Some(mut child) = guard.take() {
                let _ = child.kill();
                let _ = child.wait();
            }
        }
    }
}

impl Drop for SidecarState {
    fn drop(&mut self) {
        self.shutdown();
    }
}
