mod overlays;
mod sidecar;
mod win32;

use sidecar::{ServiceInfo, SidecarState};
use std::io::Write;
use tauri::image::Image;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, RunEvent, State};

#[tauri::command]
async fn get_service_info(state: State<'_, SidecarState>) -> Result<ServiceInfo, String> {
    let cloned = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || cloned.wait_info())
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn show_overlay(app: AppHandle, label: String) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || overlays::show_overlay_sync(&app, &label))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn toggle_overlay(app: AppHandle, label: String) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || overlays::toggle_overlay_sync(&app, &label))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
fn hide_overlay(app: AppHandle, label: String) -> Result<(), String> {
    overlays::hide_overlay_sync(&app, &label)
}

#[tauri::command]
fn resize_overlay(app: AppHandle, label: String, width: f64, height: f64) -> Result<(), String> {
    overlays::resize_overlay_sync(&app, &label, width, height)
}

#[tauri::command]
async fn sync_recording_overlays(
    app: AppHandle,
    active: bool,
    show_drawer: bool,
    state: Option<String>,
) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || {
        if active {
            overlays::show_overlay_sync(&app, "island")?;
            if show_drawer {
                let _ = overlays::show_overlay_sync(&app, "drawer");
            }
            let _ = set_tray_state_sync(&app, state.as_deref().unwrap_or("recording"));
        } else {
            let _ = overlays::hide_overlay_sync(&app, "island");
            let _ = overlays::hide_overlay_sync(&app, "drawer");
            let _ = set_tray_state_sync(&app, "idle");
        }
        Ok(())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
fn focus_main(app: AppHandle, section: Option<String>, meeting_id: Option<u64>) -> Result<(), String> {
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
    Ok(())
}

#[tauri::command]
async fn open_meeting_window(app: AppHandle, meeting_id: u64) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || overlays::open_meeting_window_sync(&app, meeting_id))
        .await
        .map_err(|e| e.to_string())?
}

fn set_tray_state_sync(app: &AppHandle, state: &str) -> Result<(), String> {
    let tip = match state {
        "recording" => "listener-meet: gravando",
        "paused" => "listener-meet: pausado",
        "saving" => "listener-meet: salvando…",
        _ => "listener-meet: pronto",
    };
    if let Some(tray) = app.tray_by_id("main-tray") {
        let icon = tray_icon_for(state).map_err(|e| e.to_string())?;
        let _ = tray.set_icon(Some(icon));
        let _ = tray.set_tooltip(Some(tip));
    }
    Ok(())
}

#[tauri::command]
fn set_tray_state(app: AppHandle, state: String) -> Result<(), String> {
    set_tray_state_sync(&app, &state)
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
                let _ = focus_main(tray.app_handle().clone(), None, None);
            }
        })
        .on_menu_event(|app, ev| match ev.id.as_ref() {
            "open" => {
                let _ = focus_main(app.clone(), None, None);
            }
            "island" => {
                let handle = app.clone();
                tauri::async_runtime::spawn_blocking(move || {
                    let _ = overlays::toggle_overlay_sync(&handle, "island");
                });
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
        .invoke_handler(tauri::generate_handler![
            get_service_info,
            show_overlay,
            toggle_overlay,
            hide_overlay,
            resize_overlay,
            sync_recording_overlays,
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
                let _ = overlays::spawn_overlay(app.handle(), "island");
                let _ = overlays::spawn_overlay(app.handle(), "drawer");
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
