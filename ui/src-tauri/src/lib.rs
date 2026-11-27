mod sidecar;
mod win32;

use sidecar::{ServiceInfo, SidecarState};
use tauri::menu::{Menu, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{AppHandle, Manager, State, WebviewUrl, WebviewWindowBuilder};

#[tauri::command]
fn get_service_info(state: State<'_, SidecarState>) -> ServiceInfo {
    state.info.clone()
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

    TrayIconBuilder::new()
        .menu(&menu)
        .tooltip("listener-meet")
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

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let sidecar = SidecarState::spawn().expect("não foi possível iniciar o serviço Python do listener-meet");

    tauri::Builder::default()
        .manage(sidecar)
        .invoke_handler(tauri::generate_handler![
            get_service_info,
            toggle_overlay,
            hide_overlay,
            focus_main,
            open_meeting_window
        ])
        .setup(|app| {
            #[cfg(target_os = "windows")]
            if let Some(main_win) = app.get_webview_window("main") {
                if let Ok(hwnd) = main_win.hwnd() {
                    win32::apply_mica(hwnd.0 as isize);
                }
            }
            let _ = build_tray(app.handle());
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("erro ao executar a casca Tauri do listener-meet");
}
