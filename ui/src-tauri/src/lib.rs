mod sidecar;
mod win32;

use sidecar::{ServiceInfo, SidecarState};
use std::io::Write;
use tauri::image::Image;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{
    AppHandle, Manager, PhysicalPosition, RunEvent, State, WebviewUrl, WebviewWindow,
    WebviewWindowBuilder,
};

const DEFAULT_PRIMARY_RECT: (i32, i32, i32, i32) = (0, 0, 1920, 1080);

pub(crate) fn clamp_rect_to_monitors(
    x: i32,
    y: i32,
    w: i32,
    h: i32,
    monitors: &[(i32, i32, i32, i32)],
) -> (i32, i32) {
    if monitors.is_empty() {
        return (x, y);
    }
    let cx = x.saturating_add(w / 2);
    let cy = y.saturating_add(h / 2);
    let &(mx, my, mw, mh) = monitors
        .iter()
        .find(|&&(rx, ry, rw, rh)| cx >= rx && cx < rx + rw && cy >= ry && cy < ry + rh)
        .unwrap_or(&monitors[0]);
    let max_x = mx.saturating_add((mw - w).max(0));
    let max_y = my.saturating_add((mh - h).max(0));
    (x.clamp(mx, max_x), y.clamp(my, max_y))
}

pub(crate) fn default_overlay_pos(
    label: &str,
    w: i32,
    h: i32,
    primary: (i32, i32, i32, i32),
    scale: f64,
) -> (i32, i32) {
    let s = if scale.is_finite() && scale > 0.25 {
        scale
    } else {
        1.0
    };
    let margin = (20.0 * s).round() as i32;
    let taskbar = (56.0 * s).round() as i32;
    let drawer_offset = (164.0 * s).round() as i32;
    let (px, py, pw, ph) = primary;
    let (raw_x, raw_y) = match label {
        "island" => (px + pw - w - margin, py + margin),
        "drawer" => (px + pw - w - margin, py + margin + drawer_offset),
        "toast" | "call-prompt" => (px + pw - w - margin, py + ph - h - taskbar),
        _ => (px + pw - w - margin, py + margin),
    };
    clamp_rect_to_monitors(raw_x, raw_y, w, h, &[primary])
}

fn overlay_spec(label: &str) -> Result<(&'static str, f64, f64), String> {
    match label {
        "island" => Ok(("index.html#/overlay/island", 376.0, 152.0)),
        "drawer" => Ok(("index.html#/overlay/drawer", 392.0, 440.0)),
        "toast" => Ok(("index.html#/overlay/toast", 376.0, 260.0)),
        "call-prompt" => Ok(("index.html#/overlay/call-prompt", 376.0, 148.0)),
        _ => Err(format!("overlay desconhecido: {label}")),
    }
}

fn monitor_rects(app: &AppHandle) -> (Vec<(i32, i32, i32, i32)>, (i32, i32, i32, i32), f64) {
    let primary_mon = app.primary_monitor().ok().flatten();
    let scale = primary_mon
        .as_ref()
        .map(|m| m.scale_factor())
        .unwrap_or(1.0);
    let primary = primary_mon
        .as_ref()
        .map(|m| {
            let p = m.position();
            let s = m.size();
            (p.x, p.y, s.width as i32, s.height as i32)
        })
        .unwrap_or(DEFAULT_PRIMARY_RECT);
    let mut rects = vec![primary];
    if let Ok(list) = app.available_monitors() {
        for m in list {
            let p = m.position();
            let s = m.size();
            let r = (p.x, p.y, s.width as i32, s.height as i32);
            if !rects.contains(&r) {
                rects.push(r);
            }
        }
    }
    (rects, primary, scale)
}

fn ensure_overlay_on_screen(app: &AppHandle, win: &WebviewWindow) {
    let (Ok(pos), Ok(size)) = (win.outer_position(), win.outer_size()) else {
        return;
    };
    let (rects, _primary, _scale) = monitor_rects(app);
    let (nx, ny) = clamp_rect_to_monitors(pos.x, pos.y, size.width as i32, size.height as i32, &rects);
    if (nx, ny) != (pos.x, pos.y) {
        let _ = win.set_position(PhysicalPosition::new(nx, ny));
    }
}

fn apply_overlay_win32(win: &WebviewWindow) {
    #[cfg(target_os = "windows")]
    if let Ok(hwnd) = win.hwnd() {
        let raw = hwnd.0 as isize;
        win32::exclude_from_capture(raw);
        win32::make_non_activating_overlay(raw);
    }
    #[cfg(not(target_os = "windows"))]
    let _ = win;
}

#[tauri::command]
async fn get_service_info(state: State<'_, SidecarState>) -> Result<ServiceInfo, String> {
    let cloned = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || cloned.wait_info())
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
fn show_overlay(app: AppHandle, label: String) -> Result<(), String> {
    if let Some(win) = app.get_webview_window(&label) {
        ensure_overlay_on_screen(&app, &win);
        apply_overlay_win32(&win);
        win.show().map_err(|e| e.to_string())?;
        return Ok(());
    }
    spawn_overlay(&app, &label)
}

#[tauri::command]
fn toggle_overlay(app: AppHandle, label: String) -> Result<(), String> {
    if let Some(win) = app.get_webview_window(&label) {
        if win.is_visible().unwrap_or(false) {
            win.hide().map_err(|e| e.to_string())?;
        } else {
            ensure_overlay_on_screen(&app, &win);
            apply_overlay_win32(&win);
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
fn sync_recording_overlays(
    app: AppHandle,
    active: bool,
    show_drawer: bool,
    state: Option<String>,
) -> Result<(), String> {
    if active {
        show_overlay(app.clone(), "island".to_string())?;
        if show_drawer {
            let _ = show_overlay(app.clone(), "drawer".to_string());
        }
        let _ = set_tray_state(app, state.unwrap_or_else(|| "recording".to_string()));
    } else {
        let _ = hide_overlay(app.clone(), "island".to_string());
        let _ = hide_overlay(app.clone(), "drawer".to_string());
        let _ = set_tray_state(app, "idle".to_string());
    }
    Ok(())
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
    let (route, width, height) = overlay_spec(label)?;
    let (_rects, primary, scale) = monitor_rects(app);
    let w_phys = (width * scale).round() as i32;
    let h_phys = (height * scale).round() as i32;
    let (px, py) = default_overlay_pos(label, w_phys, h_phys, primary, scale);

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

    let _ = win.set_position(PhysicalPosition::new(px, py));
    apply_overlay_win32(&win);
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
                let _ = focus_main(tray.app_handle().clone(), None, None);
            }
        })
        .on_menu_event(|app, ev| match ev.id.as_ref() {
            "open" => {
                let _ = focus_main(app.clone(), None, None);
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
            show_overlay,
            toggle_overlay,
            hide_overlay,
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

#[cfg(test)]
mod tests {
    use super::{clamp_rect_to_monitors, default_overlay_pos};

    #[test]
    fn clamp_keeps_window_inside_primary_monitor() {
        let monitors = [(0, 0, 1920, 1080)];
        assert_eq!(clamp_rect_to_monitors(1800, 1000, 376, 152, &monitors), (1544, 928));
        assert_eq!(clamp_rect_to_monitors(-40, -10, 376, 152, &monitors), (0, 0));
    }

    #[test]
    fn clamp_brings_disconnected_monitor_window_back_to_primary() {
        let monitors = [(0, 0, 1920, 1080)];
        let (x, y) = clamp_rect_to_monitors(2400, 300, 376, 152, &monitors);
        assert_eq!((x, y), (1544, 300));
    }

    #[test]
    fn clamp_preserves_window_on_secondary_monitor() {
        let monitors = [(0, 0, 1920, 1080), (1920, 0, 2560, 1440)];
        assert_eq!(clamp_rect_to_monitors(2200, 200, 376, 152, &monitors), (2200, 200));
    }

    #[test]
    fn default_overlay_positions_stay_within_monitor() {
        let primary = (0, 0, 2560, 1440);
        for (label, w, h) in [
            ("island", 564, 228),
            ("drawer", 588, 660),
            ("toast", 564, 390),
            ("call-prompt", 564, 222),
        ] {
            let (x, y) = default_overlay_pos(label, w, h, primary, 1.5);
            assert!(x >= primary.0 && x + w <= primary.0 + primary.2);
            assert!(y >= primary.1 && y + h <= primary.1 + primary.3);
        }
    }
}
