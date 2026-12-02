use super::*;
use crate::sidecar::test_python_exe;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::AtomicUsize;

fn py_cmd(code: &str) -> Command { let mut c = Command::new(test_python_exe()); c.args(["-c", code]); c }
fn hs(tok: &str, tail: &str) -> Command {
    py_cmd(&format!("import json,os,pathlib,sys,time; print(json.dumps({{'url':'http://127.0.0.1:1','token':'{tok}','pid':os.getpid()}}),flush=True); {tail}"))
}
fn wait_flag_py(tok: &str, flag: &Path, code: i32) -> Command {
    let p = flag.to_string_lossy().replace('\\', "\\\\");
    hs(tok, &format!("f=pathlib.Path('{p}'); end=time.monotonic()+20\nwhile not f.exists() and time.monotonic()<end: time.sleep(0.01)\nsys.exit({code})"))
}
fn temp_flag(tag: &str) -> PathBuf {
    let p = std::env::temp_dir().join(format!("lm-{tag}-{}.flag", std::process::id()));
    let _ = fs::remove_file(&p);
    p
}
fn base_cfg(make_command: CommandFactory, send_shutdown: ShutdownSender) -> WatchConfig {
    WatchConfig {
        poll_interval: Duration::from_millis(25), first_restart_budget: FIRST_RESTART_MAX_DELAY,
        restart_min_interval: Duration::from_millis(25), max_restarts: MAX_RESTARTS,
        handshake_timeout: Duration::from_secs(5), shutdown_wait_timeout: Duration::from_secs(5),
        make_command, send_shutdown, on_restart: Arc::new(|_| {}),
    }
}
fn wait_until<T>(timeout: Duration, mut f: impl FnMut() -> Option<T>) -> Option<T> {
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        if let Some(v) = f() { return Some(v); }
        std::thread::sleep(Duration::from_millis(20));
    }
    None
}

#[test]
fn production_constants_match_contract() {
    let cfg = WatchConfig::production();
    assert!(cfg.poll_interval <= Duration::from_millis(500));
    assert_eq!((cfg.first_restart_budget, cfg.restart_min_interval, cfg.max_restarts), (Duration::from_secs(2), Duration::from_secs(5), 3));
    assert_eq!((cfg.handshake_timeout, cfg.shutdown_wait_timeout, EXIT_ALREADY_RUNNING), (Duration::from_secs(15), Duration::from_secs(30), 75));
    for msg in [ERR_ALREADY_RUNNING, ERR_MAX_RESTARTS] {
        assert!(!msg.contains("http://") && !msg.contains("token") && !msg.contains(":\\"));
    }
}

#[test]
fn exited_child_restarts_within_two_seconds() {
    let (count, flag) = (Arc::new(AtomicUsize::new(0)), temp_flag("die"));
    let (c, fc) = (Arc::clone(&count), flag.clone());
    let cfg = WatchConfig {
        poll_interval: WATCH_POLL_INTERVAL,
        ..base_cfg(Arc::new(move || if c.fetch_add(1, Ordering::SeqCst) == 0 { wait_flag_py("t1", &fc, 1) } else { hs("t2", "time.sleep(30)") }), Arc::new(|_, _| false))
    };
    let sup = SidecarSupervisor::start(cfg);
    assert_eq!(sup.wait_info().unwrap().token, "t1");
    let t_exit = Instant::now();
    fs::write(&flag, b"die").unwrap();
    let rec = wait_until(Duration::from_secs(2), || sup.wait_info().ok().filter(|i| i.token == "t2"));
    let dt = t_exit.elapsed();
    println!("criterio3_first_restart_ms={}", dt.as_millis());
    assert!(rec.is_some() && dt <= Duration::from_secs(2) && count.load(Ordering::SeqCst) == 2, "dt={dt:?}");
    sup.shutdown();
    let _ = fs::remove_file(&flag);
}

#[test]
fn fourth_exit_stops_restarting_and_sets_error_then_retry_recovers() {
    let count = Arc::new(AtomicUsize::new(0));
    let c = Arc::clone(&count);
    let sup = SidecarSupervisor::start(base_cfg(Arc::new(move || {
        let n = c.fetch_add(1, Ordering::SeqCst) + 1;
        if n <= 4 { hs(&format!("t{n}"), "sys.exit(1)") } else { hs("t5", "time.sleep(30)") }
    }), Arc::new(|_, _| false)));
    assert_eq!(wait_until(Duration::from_secs(5), || sup.wait_info().err()).as_deref(), Some(ERR_MAX_RESTARTS));
    assert_eq!(count.load(Ordering::SeqCst), 4);
    println!("criterio3_spawns_before_stop={}", count.load(Ordering::SeqCst));
    assert_eq!((sup.retry_service().unwrap().token.as_str(), sup.retry_service().unwrap().token.as_str()), ("t5", "t5"));
    assert_eq!(count.load(Ordering::SeqCst), 5);
    sup.shutdown();
}

#[test]
fn interval_between_first_and_second_restart_respects_minimum() {
    let (times, min_gap) = (Arc::new(Mutex::new(Vec::<Instant>::new())), Duration::from_millis(500));
    let t_ref = Arc::clone(&times);
    let cfg = WatchConfig {
        restart_min_interval: min_gap,
        ..base_cfg(Arc::new(move || {
            let mut list = lock_unpoisoned(&t_ref);
            list.push(Instant::now());
            let n = list.len();
            if n <= 2 { hs(&format!("t{n}"), "sys.exit(1)") } else { hs("t3", "time.sleep(30)") }
        }), Arc::new(|_, _| false))
    };
    let sup = SidecarSupervisor::start(cfg);
    assert!(wait_until(Duration::from_secs(5), || sup.wait_info().ok().filter(|i| i.token == "t3")).is_some());
    let stamps = lock_unpoisoned(&times).clone();
    let gap = stamps[2].duration_since(stamps[1]);
    println!("criterio3_restart_gap_ms={}", gap.as_millis());
    assert!(stamps.len() == 3 && gap >= min_gap, "intervalo {gap:?} menor que {min_gap:?}");
    sup.shutdown();
}

#[test]
fn exit_during_requested_shutdown_does_not_restart() {
    let (count, flag) = (Arc::new(AtomicUsize::new(0)), temp_flag("sd"));
    let (c, fc, fs_flag) = (Arc::clone(&count), flag.clone(), flag.clone());
    let sup = SidecarSupervisor::start(base_cfg(
        Arc::new(move || { c.fetch_add(1, Ordering::SeqCst); wait_flag_py("t1", &fc, 0) }),
        Arc::new(move |_, _| fs::write(&fs_flag, b"stop").is_ok()),
    ));
    assert_eq!(sup.wait_info().unwrap().token, "t1");
    sup.shutdown();
    std::thread::sleep(Duration::from_millis(120));
    println!("criterio3_shutdown_spawns={}", count.load(Ordering::SeqCst));
    assert_eq!(count.load(Ordering::SeqCst), 1);
    let _ = fs::remove_file(&flag);
}

#[test]
fn exit_75_before_handshake_does_not_restart_and_reports_reason() {
    let count = Arc::new(AtomicUsize::new(0));
    let c = Arc::clone(&count);
    let sup = SidecarSupervisor::start(base_cfg(
        Arc::new(move || { c.fetch_add(1, Ordering::SeqCst); py_cmd("import sys; sys.exit(75)") }),
        Arc::new(|_, _| false),
    ));
    assert_eq!(sup.wait_info().expect_err("código 75 deve devolver erro"), ERR_ALREADY_RUNNING);
    std::thread::sleep(Duration::from_millis(120));
    println!("criterio13_spawns={}", count.load(Ordering::SeqCst));
    assert_eq!(count.load(Ordering::SeqCst), 1);
    sup.shutdown();
}

#[test]
fn restart_notifier_called_once_per_restart_and_never_on_initial_start() {
    let (count, notified) = (Arc::new(AtomicUsize::new(0)), Arc::new(Mutex::new(Vec::<(String, u32)>::new())));
    let (f1, f2) = (temp_flag("rn1"), temp_flag("rn2"));
    let (c, f1c, f2c, n_ref) = (Arc::clone(&count), f1.clone(), f2.clone(), Arc::clone(&notified));
    let cfg = WatchConfig {
        on_restart: Arc::new(move |info| lock_unpoisoned(&n_ref).push((info.token.clone(), info.pid))),
        ..base_cfg(Arc::new(move || match c.fetch_add(1, Ordering::SeqCst) {
            0 => wait_flag_py("t1", &f1c, 1),
            1 => wait_flag_py("t2", &f2c, EXIT_ALREADY_RUNNING),
            _ => hs("t3", "time.sleep(30)"),
        }), Arc::new(|_, _| false))
    };
    let sup = SidecarSupervisor::start(cfg);
    assert_eq!(sup.wait_info().unwrap().token, "t1");
    assert!(lock_unpoisoned(&notified).is_empty(), "primeira subida não deve chamar on_restart");
    fs::write(&f1, b"die").unwrap();
    let info2 = wait_until(Duration::from_secs(3), || sup.wait_info().ok().filter(|i| i.token == "t2")).unwrap();
    assert_eq!(lock_unpoisoned(&notified).as_slice(), &[("t2".to_string(), info2.pid)]);
    fs::write(&f2, b"busy").unwrap();
    assert_eq!(wait_until(Duration::from_secs(3), || sup.wait_info().err()).as_deref(), Some(ERR_ALREADY_RUNNING));
    let info3 = sup.retry_service().unwrap();
    assert_eq!(info3.token, "t3");
    assert_eq!(lock_unpoisoned(&notified).as_slice(), &[("t2".to_string(), info2.pid), ("t3".to_string(), info3.pid)]);
    sup.shutdown();
    let _ = fs::remove_file(&f1);
    let _ = fs::remove_file(&f2);
}
