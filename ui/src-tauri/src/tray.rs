use std::sync::Mutex;
use tauri::image::Image;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager};

#[derive(Default)]
pub(crate) struct TrayState {
    last: Mutex<Option<&'static str>>,
}

fn normalize_tray_state(state: &str) -> &'static str {
    match state {
        "recording" => "recording",
        "paused" => "paused",
        "saving" => "saving",
        _ => "idle",
    }
}

fn tray_tooltip_for(state: &str) -> &'static str {
    match state {
        "recording" => "listener-meet: gravando",
        "paused" => "listener-meet: pausado",
        "saving" => "listener-meet: salvando…",
        _ => "listener-meet: pronto",
    }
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

fn apply_tray_visual(app: &AppHandle, normalized: &str) -> Result<(), String> {
    if let Some(tray) = app.tray_by_id("main-tray") {
        let icon = tray_icon_for(normalized).map_err(|e| e.to_string())?;
        let _ = tray.set_icon(Some(icon));
        let _ = tray.set_tooltip(Some(tray_tooltip_for(normalized)));
    }
    Ok(())
}

pub(crate) fn set_tray_state_sync(app: &AppHandle, state: &str) -> Result<(), String> {
    // F6.3 (1D.3): ignora estado repetido para não decodificar o PNG nem chamar `set_icon`.
    let normalized = normalize_tray_state(state);
    if let Some(tray_state) = app.try_state::<TrayState>() {
        let mut guard = tray_state.last.lock().unwrap_or_else(|p| p.into_inner());
        if *guard == Some(normalized) {
            return Ok(());
        }
        apply_tray_visual(app, normalized)?;
        *guard = Some(normalized);
        return Ok(());
    }
    apply_tray_visual(app, normalized)
}

pub(crate) fn hide_tray_icon(app: &AppHandle) {
    if let Some(tray) = app.tray_by_id("main-tray") {
        let _ = tray.set_visible(false);
    }
}

pub(crate) fn build_tray(app: &AppHandle) -> tauri::Result<()> {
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
                let handle = tray.app_handle().clone();
                crate::spawn_bg(move || crate::focus_main_sync(&handle, None, None));
            }
        })
        .on_menu_event(|app, ev| match ev.id.as_ref() {
            "open" => {
                let handle = app.clone();
                crate::spawn_bg(move || crate::focus_main_sync(&handle, None, None));
            }
            "island" => {
                let handle = app.clone();
                crate::spawn_bg(move || {
                    let _ = crate::overlays::toggle_overlay_sync(&handle, "island");
                });
            }
            "quit" => {
                crate::begin_quit(app);
            }
            _ => {}
        })
        .build(app)?;
    if let Some(tray_state) = app.try_state::<TrayState>() {
        *tray_state.last.lock().unwrap_or_else(|p| p.into_inner()) = Some("idle");
    }
    Ok(())
}
