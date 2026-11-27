//! Utilitários nativos do Windows 11 (CP15: isolados aqui; no-op em Linux/macOS):
//! - `exclude_from_capture`: `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` para esconder overlays no Teams/Meet/Zoom.
//! - `make_non_activating_overlay`: `WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW` + `HWND_TOPMOST` sem roubar foco do app de reunião.
//! - `apply_mica`: efeito Mica nativo do Windows 11 na janela principal.

#[cfg(target_os = "windows")]
mod imp {
    use std::ffi::c_void;
    use windows_sys::Win32::Foundation::HWND;
    use windows_sys::Win32::Graphics::Dwm::{DwmSetWindowAttribute, DWMWA_SYSTEMBACKDROP_TYPE};
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GetWindowLongPtrW, SetWindowDisplayAffinity, SetWindowLongPtrW, SetWindowPos,
        GWL_EXSTYLE, HWND_TOPMOST, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE, WDA_EXCLUDEFROMCAPTURE,
        WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW,
    };

    const DWMSBT_MAINWINDOW: i32 = 2; // Mica

    pub fn exclude_from_capture(hwnd_raw: isize) -> bool {
        unsafe { SetWindowDisplayAffinity(hwnd_raw as HWND, WDA_EXCLUDEFROMCAPTURE) != 0 }
    }

    pub fn make_non_activating_overlay(hwnd_raw: isize) {
        unsafe {
            let hwnd = hwnd_raw as HWND;
            let ex = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
            SetWindowLongPtrW(
                hwnd,
                GWL_EXSTYLE,
                ex | (WS_EX_NOACTIVATE as isize) | (WS_EX_TOOLWINDOW as isize),
            );
            SetWindowPos(
                hwnd,
                HWND_TOPMOST,
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            );
        }
    }

    pub fn apply_mica(hwnd_raw: isize) {
        unsafe {
            let backdrop: i32 = DWMSBT_MAINWINDOW;
            let _ = DwmSetWindowAttribute(
                hwnd_raw as HWND,
                DWMWA_SYSTEMBACKDROP_TYPE as u32,
                (&backdrop as *const i32).cast::<c_void>(),
                std::mem::size_of::<i32>() as u32,
            );
        }
    }
}

#[cfg(not(target_os = "windows"))]
mod imp {
    pub fn exclude_from_capture(_hwnd_raw: isize) -> bool {
        false
    }
    pub fn make_non_activating_overlay(_hwnd_raw: isize) {}
    pub fn apply_mica(_hwnd_raw: isize) {}
}

pub use imp::{apply_mica, exclude_from_capture, make_non_activating_overlay};
