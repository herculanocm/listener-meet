mod overlays;
mod sidecar;
mod sidecar_watch;
mod tray;
mod win32;

use sidecar::{ServiceInfo, SidecarState};
use std::io::Write;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::time::Duration;
use tauri::{AppHandle, Manager, RunEvent, State, WindowEvent};
use tray::{build_tray, hide_tray_icon, set_tray_state_sync, TrayState};

#[derive(Default)]
pub(crate) struct ThemeState { dark: Mutex<Option<bool>> }
#[derive(Default)]
struct MainReadyState { shown: AtomicBool }
#[derive(Default)]
struct QuitState { started: AtomicBool }

async fn run_blocking<F, T>(f: F) -> Result<T, String>
where
    F: FnOnce() -> Result<T, String> + Send + 'static,
    T: Send + 'static,
{
    tauri::async_runtime::spawn_blocking(f)
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn get_service_info(state: State<'_, SidecarState>) -> Result<ServiceInfo, String> {
    let cloned = state.inner().clone();
    run_blocking(move || cloned.wait_info()).await
}

#[tauri::command]
async fn retry_service(state: State<'_, SidecarState>) -> Result<ServiceInfo, String> {
    let cloned = state.inner().clone();
    run_blocking(move || cloned.retry_service()).await
}

#[tauri::command]
async fn show_overlay(app: AppHandle, label: String) -> Result<(), String> {
    run_blocking(move || overlays::show_overlay_sync(&app, &label)).await
}

#[tauri::command]
async fn toggle_overlay(app: AppHandle, label: String) -> Result<(), String> {
    run_blocking(move || overlays::toggle_overlay_sync(&app, &label)).await
}

#[tauri::command]
async fn hide_overlay(app: AppHandle, label: String) -> Result<(), String> {
    // F6.3 (1D.3): comando assíncrono para não bloquear a thread de IPC.
    run_blocking(move || overlays::hide_overlay_sync(&app, &label)).await
}

#[tauri::command]
async fn resize_overlay(app: AppHandle, label: String, width: f64, height: f64) -> Result<(), String> {
    // F6.3 (1D.3): comando assíncrono em spawn_blocking.
    run_blocking(move || overlays::resize_overlay_sync(&app, &label, width, height)).await
}

#[tauri::command]
async fn sync_recording_overlays(
    app: AppHandle,
    active: bool,
    state: Option<String>,
) -> Result<(), String> {
    run_blocking(move || {
        if active {
            overlays::show_overlay_sync(&app, "island")?;
            let _ = set_tray_state_sync(&app, state.as_deref().unwrap_or("recording"));
        } else {
            let _ = overlays::hide_overlay_sync(&app, "island");
            let _ = set_tray_state_sync(&app, "idle");
        }
        Ok(())
    })
    .await
}

fn show_main_once(app: &AppHandle, focus: bool) {
    let should_show = app
        .try_state::<MainReadyState>()
        .map(|st| !st.shown.swap(true, Ordering::AcqRel))
        .unwrap_or(true);
    if !should_show {
        return;
    }
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.show();
        if focus {
            let _ = win.unminimize();
            let _ = win.set_focus();
        }
    }
}

pub(crate) fn focus_main_sync(app: &AppHandle, section: Option<String>, meeting_id: Option<u64>) {
    if let Some(st) = app.try_state::<MainReadyState>() {
        st.shown.store(true, Ordering::Release);
    }
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.show();
        let _ = win.unminimize();
        let _ = win.set_focus();
        if section.is_some() || meeting_id.is_some() {
            let payload = serde_json::json!({ "section": section, "meetingId": meeting_id });
            let js = format!(
                "window.dispatchEvent(new CustomEvent('listener:navigate', {{ detail: {payload} }}));"
            );
            let _ = win.eval(&js);
        }
    }
}

#[tauri::command]
async fn focus_main(app: AppHandle, section: Option<String>, meeting_id: Option<u64>) -> Result<(), String> {
    // F6.3 (1D.3): comando assíncrono em spawn_blocking.
    run_blocking(move || {
        focus_main_sync(&app, section, meeting_id);
        Ok(())
    })
    .await
}

#[tauri::command]
async fn main_ready(app: AppHandle) -> Result<(), String> {
    // F6.3 (1D.6, Contrato 10): exibe e foca a janela principal após a primeira pintura.
    run_blocking(move || {
        show_main_once(&app, true);
        Ok(())
    })
    .await
}

#[tauri::command]
async fn open_meeting_window(app: AppHandle, meeting_id: u64) -> Result<(), String> {
    run_blocking(move || overlays::open_meeting_window_sync(&app, meeting_id)).await
}

fn resolve_dark_theme(app: &AppHandle, theme: &str) -> bool {
    match theme.trim().to_ascii_lowercase().as_str() {
        "dark" => true,
        "light" => false,
        _ => app
            .get_webview_window("main")
            .and_then(|w| w.theme().ok())
            .map(|t| matches!(t, tauri::Theme::Dark))
            .unwrap_or(false),
    }
}

fn apply_theme_to_window(win: &tauri::WebviewWindow, dark: bool) {
    #[cfg(target_os = "windows")]
    if let Ok(hwnd) = win.hwnd() {
        win32::set_window_theme(hwnd.0 as isize, dark);
    }
    #[cfg(not(target_os = "windows"))]
    let _ = (win, dark);
}

pub(crate) fn apply_saved_theme_to_window(app: &AppHandle, win: &tauri::WebviewWindow) {
    if let Some(st) = app.try_state::<ThemeState>() {
        let dark = *st.dark.lock().unwrap_or_else(|p| p.into_inner());
        if let Some(is_dark) = dark {
            apply_theme_to_window(win, is_dark);
        }
    }
}

#[tauri::command]
async fn set_window_theme(app: AppHandle, theme: String) -> Result<(), String> {
    // F6.3 (1D.5, Contrato 10): aplica tema claro/escuro nas janelas abertas e guarda para as próximas.
    run_blocking(move || {
        let dark = resolve_dark_theme(&app, &theme);
        if let Some(st) = app.try_state::<ThemeState>() {
            *st.dark.lock().unwrap_or_else(|p| p.into_inner()) = Some(dark);
        }
        for win in app.webview_windows().values() {
            apply_theme_to_window(win, dark);
        }
        Ok(())
    })
    .await
}

fn should_quit_on_close(label: &str) -> bool {
    label == "main"
}

fn try_begin_quit(started: &AtomicBool) -> bool {
    !started.swap(true, Ordering::AcqRel)
}

pub(crate) fn begin_quit(app: &AppHandle) {
    let should_run = app
        .try_state::<QuitState>()
        .map(|st| try_begin_quit(&st.started))
        .unwrap_or(true);
    if !should_run {
        return;
    }
    for win in app.webview_windows().values() {
        let _ = win.hide();
    }
    // F6.5 (D-143): shutdown gracioso pode esperar até 30 s; não travar a fila da UI/bandeja.
    let handle = app.clone();
    std::thread::spawn(move || {
        if let Some(st) = handle.try_state::<SidecarState>() {
            st.shutdown();
        }
        hide_tray_icon(&handle);
        handle.exit(0);
    });
}

#[tauri::command]
async fn set_tray_state(app: AppHandle, state: String) -> Result<(), String> {
    run_blocking(move || set_tray_state_sync(&app, &state)).await
}

pub(crate) fn spawn_bg(f: impl FnOnce() + Send + 'static) {
    tauri::async_runtime::spawn_blocking(f);
}

fn window_hwnd(app: &AppHandle, label: &str) -> Option<isize> {
    #[cfg(target_os = "windows")]
    {
        app.get_webview_window(label)
            .and_then(|w| w.hwnd().ok())
            .map(|h| h.0 as isize)
    }
    #[cfg(not(target_os = "windows"))]
    {
        let _ = (app, label);
        None
    }
}

fn maybe_run_probe(app: &AppHandle) {
    if std::env::var("LISTENER_PROBE_OVERLAYS").ok().as_deref() == Some("1") {
        let _ = overlays::spawn_overlay(app, "island");
    }
    if std::env::var("LISTENER_PROBE_PRINT_HANDSHAKE").ok().as_deref() == Some("1") {
        let info = app
            .state::<SidecarState>()
            .wait_info()
            .expect("não foi possível iniciar o serviço Python do listener-meet");
        let payload = serde_json::json!({
            "probe_ready": true, "url": info.url, "token": info.token,
            "service_pid": info.pid, "tauri_pid": std::process::id(),
            "hwnds": {
                "main": window_hwnd(app, "main"),
                "island": window_hwnd(app, "island"),
            }
        });
        println!("{payload}");
        let _ = std::io::stdout().flush();
    }
}

fn setup_shell(app: &tauri::App) {
    #[cfg(target_os = "windows")]
    if let Some(main_win) = app.get_webview_window("main") {
        if let Ok(hwnd) = main_win.hwnd() {
            win32::apply_mica(hwnd.0 as isize);
        }
    }
    let _ = build_tray(app.handle());
    maybe_run_probe(app.handle());
    // F6.3 (1D.6): fallback de 3 s mostra a janela principal caso `main_ready` não chegue.
    let fallback_handle = app.handle().clone();
    std::thread::spawn(move || {
        std::thread::sleep(Duration::from_secs(3));
        show_main_once(&fallback_handle, false);
    });
}

/// Ponto de entrada da casca nativa Tauri v2 e gerência do sidecar Python.
#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    win32::set_app_user_model_id("listener-meet");
    let allow_multi = std::env::var("LISTENER_ALLOW_MULTI").ok().as_deref() == Some("1");
    let _instance_guard = if allow_multi {
        None
    } else {
        match win32::SingleInstanceGuard::claim("Local\\listener-meet-workspace", "listener-meet") {
            Some(g) => Some(g),
            None => return,
        }
    };

    let sidecar = SidecarState::spawn_background();

    let app = tauri::Builder::default()
        .manage(sidecar)
        .manage(TrayState::default())
        .manage(ThemeState::default())
        .manage(MainReadyState::default())
        .manage(QuitState::default())
        .invoke_handler(tauri::generate_handler![
            get_service_info, retry_service, show_overlay, toggle_overlay, hide_overlay,
            resize_overlay, sync_recording_overlays, focus_main, open_meeting_window,
            set_tray_state, set_window_theme, main_ready
        ])
        .on_window_event(|window, event| {
            if should_quit_on_close(window.label()) {
                if let WindowEvent::CloseRequested { api, .. } = event {
                    api.prevent_close();
                    begin_quit(window.app_handle());
                }
            }
        })
        .setup(|app| {
            setup_shell(app);
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("erro ao construir a casca Tauri do listener-meet");

    app.run(|app, event| {
        if let RunEvent::Exit = event {
            if let Some(st) = app.try_state::<SidecarState>() {
                st.shutdown();
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::{should_quit_on_close, try_begin_quit};
    use std::sync::atomic::AtomicBool;

    #[test]
    fn closing_main_window_triggers_quit_but_other_windows_do_not() {
        assert!(should_quit_on_close("main"));
        for other in ["island", "toast", "call-prompt", "meeting-42"] {
            assert!(!should_quit_on_close(other), "unexpected quit for {other}");
        }
    }

    #[test]
    fn begin_quit_guard_triggers_only_once() {
        let started = AtomicBool::new(false);
        assert!(try_begin_quit(&started));
        assert!(!try_begin_quit(&started));
    }
}
