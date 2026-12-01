#[cfg(target_os = "windows")]
use crate::win32;
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};
use tauri::{
    AppHandle, LogicalSize, Manager, PhysicalPosition, WebviewUrl, WebviewWindow, WebviewWindowBuilder,
};

const DEFAULT_PRIMARY_RECT: (i32, i32, i32, i32) = (0, 0, 1920, 1080);
const MONITOR_CACHE_TTL: Duration = Duration::from_secs(10);

#[derive(Clone)]
struct MonitorSnapshot {
    rects: Vec<(i32, i32, i32, i32)>,
    primary: (i32, i32, i32, i32),
    scale: f64,
    fetched_at: Instant,
}

static MONITOR_CACHE: OnceLock<Mutex<Option<MonitorSnapshot>>> = OnceLock::new();

/// Garante que o retângulo `(x, y, w, h)` fique dentro dos limites dos monitores disponíveis.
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

/// Calcula a posição física inicial de cada overlay no monitor primário.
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
    // F6.3 (Contrato 11): overlays usam o bundle dedicado `overlay.html`.
    match label {
        "island" => Ok(("overlay.html#/overlay/island", 364.0, 128.0)),
        "drawer" => Ok(("overlay.html#/overlay/drawer", 384.0, 340.0)),
        "toast" => Ok(("overlay.html#/overlay/toast", 364.0, 176.0)),
        "call-prompt" => Ok(("overlay.html#/overlay/call-prompt", 364.0, 146.0)),
        _ => Err(format!("overlay desconhecido: {label}")),
    }
}

fn is_transient_overlay(label: &str) -> bool {
    matches!(label, "toast" | "call-prompt")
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

fn cached_monitors(app: &AppHandle, force_refresh: bool) -> MonitorSnapshot {
    // F6.3 (1D.3): cacheia retângulos/escala dos monitores por 10 s para evitar enumeração a cada tick de resize.
    let lock = MONITOR_CACHE.get_or_init(|| Mutex::new(None));
    if !force_refresh {
        let guard = lock.lock().unwrap_or_else(|p| p.into_inner());
        if let Some(snap) = guard.as_ref() {
            if snap.fetched_at.elapsed() < MONITOR_CACHE_TTL {
                return snap.clone();
            }
        }
    }
    let (rects, primary, scale) = monitor_rects(app);
    let snap = MonitorSnapshot {
        rects,
        primary,
        scale,
        fetched_at: Instant::now(),
    };
    let mut guard = lock.lock().unwrap_or_else(|p| p.into_inner());
    *guard = Some(snap.clone());
    snap
}

fn ensure_overlay_on_screen(app: &AppHandle, win: &WebviewWindow, allow_cache: bool) {
    let (Ok(pos), Ok(size)) = (win.outer_position(), win.outer_size()) else {
        return;
    };
    let (w, h) = (size.width as i32, size.height as i32);
    let snap = cached_monitors(app, !allow_cache);
    let (mut nx, mut ny) = clamp_rect_to_monitors(pos.x, pos.y, w, h, &snap.rects);
    if allow_cache && (nx, ny) != (pos.x, pos.y) {
        // F6.3 (1D.3): invalida o cache imediatamente se a janela parecer fora dos monitores conhecidos.
        let fresh = cached_monitors(app, true);
        (nx, ny) = clamp_rect_to_monitors(pos.x, pos.y, w, h, &fresh.rects);
    }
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

/// Cria um overlay sem roubar foco e aplica exclusão de captura e estilo não-ativável no Win32.
pub(crate) fn spawn_overlay(app: &AppHandle, label: &str) -> Result<(), String> {
    let (route, width, height) = overlay_spec(label)?;
    let snap = cached_monitors(app, true);
    let w_phys = (width * snap.scale).round() as i32;
    let h_phys = (height * snap.scale).round() as i32;
    let (px, py) = default_overlay_pos(label, w_phys, h_phys, snap.primary, snap.scale);

    let win = WebviewWindowBuilder::new(app, label, WebviewUrl::App(route.into()))
        .decorations(false)
        .transparent(true)
        .shadow(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .focused(false)
        .resizable(label == "drawer")
        .inner_size(width, height)
        .build()
        .map_err(|e| e.to_string())?;

    let _ = win.set_position(PhysicalPosition::new(px, py));
    apply_overlay_win32(&win);
    crate::apply_saved_theme_to_window(app, &win);
    Ok(())
}

/// Mostra um overlay existente (reposicionado nos monitores) ou cria um novo.
pub(crate) fn show_overlay_sync(app: &AppHandle, label: &str) -> Result<(), String> {
    if let Some(win) = app.get_webview_window(label) {
        ensure_overlay_on_screen(app, &win, false);
        apply_overlay_win32(&win);
        win.show().map_err(|e| e.to_string())?;
        return Ok(());
    }
    spawn_overlay(app, label)
}

/// Alterna a visibilidade de um overlay existente ou cria quando ainda não aberto.
pub(crate) fn toggle_overlay_sync(app: &AppHandle, label: &str) -> Result<(), String> {
    if let Some(win) = app.get_webview_window(label) {
        if win.is_visible().unwrap_or(false) {
            return hide_overlay_sync(app, label);
        }
        ensure_overlay_on_screen(app, &win, false);
        apply_overlay_win32(&win);
        win.show().map_err(|e| e.to_string())?;
        return Ok(());
    }
    spawn_overlay(app, label)
}

/// Oculta `island`/`drawer` mantendo-os vivos e fecha `toast`/`call-prompt` ao esconder (F6.3: 1D.4).
pub(crate) fn hide_overlay_sync(app: &AppHandle, label: &str) -> Result<(), String> {
    if let Some(win) = app.get_webview_window(label) {
        if is_transient_overlay(label) {
            let _ = win.hide();
            win.destroy().map_err(|e| e.to_string())?;
        } else {
            win.hide().map_err(|e| e.to_string())?;
        }
    }
    Ok(())
}

/// Ajusta dinamicamente o tamanho lógico de um overlay mantendo-o dentro dos monitores em cache.
pub(crate) fn resize_overlay_sync(app: &AppHandle, label: &str, width: f64, height: f64) -> Result<(), String> {
    if !width.is_finite() || !height.is_finite() {
        return Ok(());
    }
    if let Some(win) = app.get_webview_window(label) {
        let size = LogicalSize::new(width.clamp(260.0, 720.0), height.clamp(64.0, 720.0));
        let _ = win.set_size(size);
        ensure_overlay_on_screen(app, &win, true);
    }
    Ok(())
}

/// Abre ou foca a janela avulsa de detalhes de uma reunião (F6.3: Contrato 13).
pub(crate) fn open_meeting_window_sync(app: &AppHandle, meeting_id: u64) -> Result<(), String> {
    let label = format!("meeting-{meeting_id}");
    if let Some(win) = app.get_webview_window(&label) {
        let _ = win.unminimize();
        let _ = win.set_focus();
        return Ok(());
    }
    let url = WebviewUrl::App(format!("index.html#/meeting/{meeting_id}").into());
    let win = WebviewWindowBuilder::new(app, label, url)
        .title(format!("Reunião #{meeting_id} — listener-meet"))
        .inner_size(1040.0, 660.0)
        .min_inner_size(640.0, 460.0)
        .center()
        .build()
        .map_err(|e| e.to_string())?;
    crate::apply_saved_theme_to_window(app, &win);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::{clamp_rect_to_monitors, default_overlay_pos, is_transient_overlay, overlay_spec};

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

    #[test]
    fn overlay_routes_use_dedicated_bundle_and_transient_flags() {
        assert!(overlay_spec("island").unwrap().0.starts_with("overlay.html#/overlay/island"));
        assert!(overlay_spec("drawer").unwrap().0.starts_with("overlay.html#/overlay/drawer"));
        assert!(overlay_spec("toast").unwrap().0.starts_with("overlay.html#/overlay/toast"));
        assert!(overlay_spec("call-prompt").unwrap().0.starts_with("overlay.html#/overlay/call-prompt"));
        assert!(is_transient_overlay("toast"));
        assert!(is_transient_overlay("call-prompt"));
        assert!(!is_transient_overlay("island"));
        assert!(!is_transient_overlay("drawer"));
    }
}
