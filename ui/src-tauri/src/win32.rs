//! Utilitários nativos do Windows 11 (CP15: isolados aqui; no-op em Linux/macOS):
//! - `exclude_from_capture`: `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` para esconder overlays no Teams/Meet/Zoom.
//! - `make_non_activating_overlay`: `WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW` + `HWND_TOPMOST` sem roubar foco do app de reunião.
//! - `apply_mica`: efeito Mica nativo do Windows 11 na janela principal (F6.3: 1D.5).
//! - `set_window_theme`: tema claro/escuro da barra de título via `DWMWA_USE_IMMERSIVE_DARK_MODE` (F6.3: 1D.5, Contrato 10).
//! - `terminate_pid`, `set_app_user_model_id` e `SingleInstanceGuard`: controle de sidecar e instância única (F5.13).

#[cfg(target_os = "windows")]
mod imp {
    use std::ffi::c_void;
    use windows_sys::Win32::Foundation::{
        CloseHandle, GetLastError, ERROR_ACCESS_DENIED, ERROR_ALREADY_EXISTS, HANDLE, HWND,
    };
    use windows_sys::Win32::Graphics::Dwm::{
        DwmSetWindowAttribute, DWMWA_SYSTEMBACKDROP_TYPE, DWMWA_USE_IMMERSIVE_DARK_MODE,
    };
    use windows_sys::Win32::System::Threading::{
        CreateMutexW, OpenProcess, TerminateProcess, PROCESS_TERMINATE,
    };
    use windows_sys::Win32::UI::Shell::SetCurrentProcessExplicitAppUserModelID;
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        AllowSetForegroundWindow, FindWindowW, GetWindowLongPtrW, SetForegroundWindow,
        SetWindowDisplayAffinity, SetWindowLongPtrW, SetWindowPos, ShowWindow, GWL_EXSTYLE,
        HWND_TOPMOST, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE, SW_RESTORE, WDA_EXCLUDEFROMCAPTURE,
        WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW,
    };

    const DWMSBT_MAINWINDOW: i32 = 2; // Mica
    const ASFW_ANY: u32 = u32::MAX;

    fn wide(s: &str) -> Vec<u16> {
        s.encode_utf16().chain(std::iter::once(0)).collect()
    }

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

    pub fn set_window_theme(hwnd_raw: isize, dark: bool) {
        unsafe {
            let enabled: i32 = i32::from(dark);
            let _ = DwmSetWindowAttribute(
                hwnd_raw as HWND,
                DWMWA_USE_IMMERSIVE_DARK_MODE as u32,
                (&enabled as *const i32).cast::<c_void>(),
                std::mem::size_of::<i32>() as u32,
            );
        }
    }

    pub fn terminate_pid(pid: u32) {
        if pid == 0 {
            return;
        }
        unsafe {
            let h = OpenProcess(PROCESS_TERMINATE, 0, pid);
            if !h.is_null() {
                let _ = TerminateProcess(h, 0);
                let _ = CloseHandle(h);
            }
        }
    }

    pub fn set_app_user_model_id(id: &str) {
        let w = wide(id);
        unsafe {
            let _ = SetCurrentProcessExplicitAppUserModelID(w.as_ptr());
        }
    }

    pub struct SingleInstanceGuard {
        handle: isize,
    }

    impl SingleInstanceGuard {
        pub fn claim(mutex_name: &str, window_title: &str) -> Option<Self> {
            let w_name = wide(mutex_name);
            let w_title = wide(window_title);
            unsafe {
                let h = CreateMutexW(std::ptr::null(), 0, w_name.as_ptr());
                let err = GetLastError();
                if h.is_null() {
                    if err == ERROR_ACCESS_DENIED {
                        let _ = AllowSetForegroundWindow(ASFW_ANY);
                        let hwnd = FindWindowW(std::ptr::null(), w_title.as_ptr());
                        if !hwnd.is_null() {
                            let _ = ShowWindow(hwnd, SW_RESTORE);
                            let _ = SetForegroundWindow(hwnd);
                        }
                        return None;
                    }
                    // Outra falha de SO: segue sem trava (comportamento igual ao Python).
                    return Some(Self { handle: 0 });
                }
                if err == ERROR_ALREADY_EXISTS {
                    let _ = CloseHandle(h);
                    let _ = AllowSetForegroundWindow(ASFW_ANY);
                    let hwnd = FindWindowW(std::ptr::null(), w_title.as_ptr());
                    if !hwnd.is_null() {
                        let _ = ShowWindow(hwnd, SW_RESTORE);
                        let _ = SetForegroundWindow(hwnd);
                    }
                    return None;
                }
                Some(Self { handle: h as isize })
            }
        }
    }

    impl Drop for SingleInstanceGuard {
        fn drop(&mut self) {
            if self.handle != 0 {
                unsafe {
                    let _ = CloseHandle(self.handle as HANDLE);
                }
            }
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
    pub fn set_window_theme(_hwnd_raw: isize, _dark: bool) {}
    pub fn terminate_pid(_pid: u32) {}
    pub fn set_app_user_model_id(_id: &str) {}

    pub struct SingleInstanceGuard;

    impl SingleInstanceGuard {
        pub fn claim(_mutex_name: &str, _window_title: &str) -> Option<Self> {
            Some(Self)
        }
    }
}

pub use imp::{
    apply_mica, exclude_from_capture, make_non_activating_overlay, set_app_user_model_id,
    set_window_theme, terminate_pid, SingleInstanceGuard,
};

#[cfg(all(test, target_os = "windows"))]
mod tests {
    use super::SingleInstanceGuard;

    #[test]
    fn single_instance_guard_blocks_second_claim_and_releases_on_drop() {
        let name = format!("Local\\listener-meet-test-{}", std::process::id());
        {
            let first = SingleInstanceGuard::claim(&name, "__listener_nonexistent_window__");
            assert!(first.is_some());
            let second = SingleInstanceGuard::claim(&name, "__listener_nonexistent_window__");
            assert!(second.is_none());
        }
        let third = SingleInstanceGuard::claim(&name, "__listener_nonexistent_window__");
        assert!(third.is_some());
    }
}
