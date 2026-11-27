mod sidecar;
mod win32;

use sidecar::{ServiceInfo, SidecarState};
use std::io::Write;
use tauri::image::Image;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, RunEvent, State, WebviewUrl, WebviewWindowBuilder};

#[tauri::command]
async fn get_service_info(state: State<'_, SidecarState>) -> Result<ServiceInfo, String> {
    let cloned = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || cloned.wait_info())
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
fn toggle_overlay(app: AppHandle, label: String) -> Result<(), String> {
    if let Some(win) = app.get_webview_window(&label) {
        if win.is_visible().unwrap_or(false) {
            win.hide().map_err(|e| e.to_string())?;
        } else {
            win.show().map_err(|e| e.to_string())?;
        }
        return Ok(());
    }
    spawn_overlay(&app, &label)
}

#[tauri::command]
fn hide_overlay(app: AppHandle, label: String) -> Result<(), String> {
    if let Some(win) = app.get_webview_window(&label) {
        win.hide().map_err(|e| e.to_string())?;
    }
    Ok(())
}

#[tauri::command]
fn focus_main(app: AppHandle, _section: Option<String>) -> Result<(), String> {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.show();
        let _ = win.unminimize();
        let _ = win.set_focus();
    }
    Ok(())
}

#[tauri::command]
fn open_meeting_window(app: AppHandle, meeting_id: u64) -> Result<(), String> {
    let label = format!("meeting-{meeting_id}");
    if let Some(win) = app.get_webview_window(&label) {
        let _ = win.set_focus();
        return Ok(());
    }
    let url = WebviewUrl::App(format!("index.html#/meeting/{meeting_id}").into());
    WebviewWindowBuilder::new(&app, label, url)
        .title(format!("Reunião #{meeting_id} — listener-meet"))
        .inner_size(1120.0, 740.0)
        .min_inner_size(640.0, 460.0)
        .build()
        .map_err(|e| e.to_string())?;
    Ok(())
}

#[tauri::command]
fn set_tray_state(app: AppHandle, state: String) -> Result<(), String> {
    let tip = match state.as_str() {
        "recording" => "listener-meet: gravando",
        "paused" => "listener-meet: pausado",
        "saving" => "listener-meet: salvando…",
        _ => "listener-meet: pronto",
    };
    if let Some(tray) = app.tray_by_id("main-tray") {
        let icon = tray_icon_for(&state).map_err(|e| e.to_string())?;
        tray.set_icon(Some(icon)).map_err(|e| e.to_string())?;
        tray.set_tooltip(Some(tip)).map_err(|e| e.to_string())?;
    }
    Ok(())
}

fn tray_icon_for(state: &str) -> tauri::Result<Image<'static>> {
    let bytes: &[u8] = match state {
        "recording" => include_bytes!("../icons/tray-recording.png"),
        "paused" => include_bytes!("../icons/tray-paused.png"),
        "saving" => include_bytes!("../icons/tray-saving.png"),
        _ => include_bytes!("../icons/tray-idle.png"),
    };
    Image::from_bytes(bytes)
}

fn spawn_overlay(app: &AppHandle, label: &str) -> Result<(), String> {
    let (route, width, height) = match label {
        "island" => ("index.html#/overlay/island", 376.0, 152.0),
        "drawer" => ("index.html#/overlay/drawer", 392.0, 440.0),
        "toast" => ("index.html#/overlay/toast", 376.0, 260.0),
        "call-prompt" => ("index.html#/overlay/call-prompt", 376.0, 148.0),
        _ => return Err(format!("overlay desconhecido: {label}")),
    };
    let win = WebviewWindowBuilder::new(app, label, WebviewUrl::App(route.into()))
        .decorations(false)
        .transparent(true)
        .always_on_top(true)
        .skip_taskbar(true)
        .focused(false)
        .resizable(label == "drawer")
        .inner_size(width, height)
        .build()
        .map_err(|e| e.to_string())?;

    #[cfg(target_os = "windows")]
    if let Ok(hwnd) = win.hwnd() {
        let raw = hwnd.0 as isize;
        win32::exclude_from_capture(raw);
        win32::make_non_activating_overlay(raw);
    }

    Ok(())
}

fn build_tray(app: &AppHandle) -> tauri::Result<()> {
    let open = MenuItem::with_id(app, "open", "Abrir Workspace", true, None::<&str>)?;
    let island = MenuItem::with_id(app, "island", "Mostrar / Ocultar Ilha", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "Sair", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&open, &island, &quit])?;

    TrayIconBuilder::with_id("main-tray")
        .icon(tray_icon_for("idle")?)
        .menu(&menu)
        .tooltip("listener-meet: pronto")
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                let _ = focus_main(tray.app_handle().clone(), None);
            }
        })
        .on_menu_event(|app, ev| match ev.id.as_ref() {
            "open" => {
                let _ = focus_main(app.clone(), None);
            }
            "island" => {
                let _ = toggle_overlay(app.clone(), "island".to_string());
            }
            "quit" => {
                if let Some(st) = app.try_state::<SidecarState>() {
                    st.shutdown();
                }
                app.exit(0);
            }
            _ => {}
        })
        .build(app)?;
    Ok(())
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
        .invoke_handler(tauri::generate_handler![
            get_service_info,
            toggle_overlay,
            hide_overlay,
            focus_main,
            open_meeting_window,
            set_tray_state
        ])
        .setup(|app| {
            #[cfg(target_os = "windows")]
            if let Some(main_win) = app.get_webview_window("main") {
                if let Ok(hwnd) = main_win.hwnd() {
                    win32::apply_mica(hwnd.0 as isize);
                }
            }
            let _ = build_tray(app.handle());

            if std::env::var("LISTENER_PROBE_OVERLAYS").ok().as_deref() == Some("1") {
                let _ = spawn_overlay(app.handle(), "island");
                let _ = spawn_overlay(app.handle(), "drawer");
            }
            if std::env::var("LISTENER_PROBE_PRINT_HANDSHAKE").ok().as_deref() == Some("1") {
                let info = app
                    .state::<SidecarState>()
                    .wait_info()
                    .expect("não foi possível iniciar o serviço Python do listener-meet");
                let payload = serde_json::json!({
                    "probe_ready": true,
                    "url": info.url,
                    "token": info.token,
                    "service_pid": info.pid,
                    "tauri_pid": std::process::id(),
                    "hwnds": {
                        "main": window_hwnd(app.handle(), "main"),
                        "island": window_hwnd(app.handle(), "island"),
                        "drawer": window_hwnd(app.handle(), "drawer"),
                    }
                });
                println!("{payload}");
                let _ = std::io::stdout().flush();
            }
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
