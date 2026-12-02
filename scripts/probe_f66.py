"""Sonda da etapa 0 da F6.6 (aparelhos no serviço local no Windows, saída em JSON).

Mede os 5 itens do Escopo 0 com o serviço real (`--service --db <temp>`) sem expor nomes de
aparelhos, apps ou janelas (apenas ids de endpoint resumidos via `log_id`, contagens e tempos):
  1. Saídas e microfones listados por `/api/devices`;
  2. Tempo até um fone plugado com o serviço aberto aparecer em `/api/devices`;
  3. Gravando, comportamento ao desplugar e replugar microfone e saída (saúde e eventos no banco);
  4. Troca de microfone e saída pela rota da ilha (`POST /api/recording/devices`);
  5. Guardas de thread principal recusadas no log e em teste direto fora da thread principal.

Uso:
  .venv\\Scripts\\python.exe scripts\\probe_f66.py
  .venv\\Scripts\\python.exe scripts\\probe_f66.py --non-interactive
  .venv\\Scripts\\python.exe scripts\\probe_f66.py --inventory-only
"""
from __future__ import annotations

import argparse
import contextlib
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from listener.platform.base import log_id  # noqa: E402
from listener.store import Store  # noqa: E402

GUARD_ENDPOINTS_MSG = "leitura dos endpoints pedida fora da thread da interface: ignorada"
GUARD_PORTAUDIO_MSG = "reinício do PortAudio pedido fora da thread da interface: ignorado"


def build_static_inventory() -> dict[str, Any]:
    """Fatos do Escopo e mapa das guardas de thread principal em `listener/platform/` e chamadores de `listener/service/`."""
    return {
        "escopo_facts": [
            {"fact": "Recorder.check_devices só é chamado em controller.py e __main__.py (--selftest), nunca em listener/service/",
             "refs": ["listener/ui/controller.py:1119", "listener/__main__.py:80", "listener/capture/reopen.py:145",
                      "listener/service/runtime.py:342-355"]},
            {"fact": "refresh_audio_devices e audio_endpoints recusam fora da thread principal",
             "refs": ["listener/platform/win32/platform.py:348-349", "listener/platform/win32/platform.py:378-380"]},
            {"fact": "No serviço, a thread principal fica presa em server.serve_forever(); rotas rodam em threads do ThreadingHTTPServer",
             "refs": ["listener/service/server.py:91", "listener/service/server.py:379"]},
        ],
        "main_thread_guards": [
            {"file_line": "listener/platform/common/portaudio.py:43", "symbol": "portaudio.restart", "returns_off_main": False},
            {"file_line": "listener/platform/win32/output.py:115", "symbol": "Win32Output.remember_wasapi_ids", "returns_off_main": None},
            {"file_line": "listener/platform/win32/platform.py:348", "symbol": "Win32Platform.refresh_audio_devices", "returns_off_main": False},
            {"file_line": "listener/platform/win32/platform.py:378", "symbol": "Win32Platform.audio_endpoints", "returns_off_main": None},
        ],
        "service_callers": [
            {"caller": "listener/service/devices_api.py:18", "calls": "platform.list_input_devices -> refresh_audio_devices"},
            {"caller": "listener/service/devices_api.py:19", "calls": "platform.default_input_device -> list_input_devices -> refresh_audio_devices"},
            {"caller": "listener/service/devices_api.py:20", "calls": "platform.audio_endpoints"},
            {"caller": "listener/service/devices_api.py:39-43", "calls": "platform.default_input_device / list_input_devices -> refresh_audio_devices"},
            {"caller": "listener/service/devices_api.py:82", "calls": "platform.open_system_loopback -> audio_endpoints"},
            {"caller": "listener/service/devices_api.py:134", "calls": "rec.switch_mic -> _reread -> refresh_audio_devices"},
            {"caller": "listener/service/devices_api.py:144", "calls": "platform.audio_endpoints"},
            {"caller": "listener/service/devices_api.py:154", "calls": "rec.switch_source -> open_system_loopback -> audio_endpoints"},
            {"caller": "listener/service/runtime.py:204", "calls": "rec.start -> open_mic / open_system_loopback -> audio_endpoints"},
        ],
    }


def _api_json(url: str, token: str, *, method: str = "GET", body: dict[str, Any] | None = None, timeout: float = 10.0) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}", **({"Content-Type": "application/json"} if body is not None else {})}
    data = json.dumps(body).encode("utf-8") if body is not None else None
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers, method=method), timeout=timeout) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


def _sanitize_devices(raw: dict[str, Any]) -> dict[str, Any]:
    mics = [{"id": log_id(str(m.get("id") or "")), "raw_id": str(m.get("id") or ""), "is_default": bool(m.get("is_default"))}
            for m in (raw.get("mics") or [])]
    outs = [{"id": log_id(str(o.get("id") or "")), "raw_id": str(o.get("id") or ""), "is_default": bool(o.get("is_default"))}
            for o in (raw.get("outputs") or [])]
    return {
        "mic_count": len(mics),
        "output_count": len(outs),
        "app_count": len(raw.get("apps") or []),
        "monitor_count": len(raw.get("monitors") or []),
        "mic_ids": [m["id"] for m in mics],
        "output_ids": [o["id"] for o in outs],
        "default_mic_id": next((m["id"] for m in mics if m["is_default"]), None),
        "default_output_id": next((o["id"] for o in outs if o["is_default"]), None),
        "_raw_mics": mics,
        "_raw_outputs": outs,
    }


def _public_snapshot(snap: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in snap.items() if not k.startswith("_")}


def _count_guard_logs(log_path: Path) -> dict[str, int]:
    if not log_path.is_file():
        return {"audio_endpoints_refused": 0, "portaudio_restart_refused": 0}
    text = log_path.read_text(encoding="utf-8", errors="replace")
    return {
        "audio_endpoints_refused": text.count(GUARD_ENDPOINTS_MSG),
        "portaudio_restart_refused": text.count(GUARD_PORTAUDIO_MSG),
    }


def _guard_delta(before: dict[str, int], after: dict[str, int]) -> dict[str, int]:
    return {k: after.get(k, 0) - before.get(k, 0) for k in after}


def _probe_worker_thread_guards() -> dict[str, Any]:
    """Confirma em processo real quais guardas de `Win32Platform` recusam quando chamadas fora da thread principal."""
    if sys.platform != "win32":
        return {"supported": False}
    from listener.platform.common import portaudio
    from listener.platform.win32.platform import Win32Platform

    plat = Win32Platform()
    res: dict[str, Any] = {"supported": True}

    def _run() -> None:
        res["refresh_audio_devices_off_main"] = plat.refresh_audio_devices()
        res["audio_endpoints_off_main_is_none"] = plat.audio_endpoints() is None
        res["portaudio_restart_off_main"] = portaudio.restart()
        res["audio_devices_changed_off_main"] = plat.audio_devices_changed()

    t = threading.Thread(target=_run, name="f66-guard-probe")
    t.start()
    t.join(timeout=10.0)
    return res


def _read_meeting_device_events(db_dir: Path, meeting_id: int) -> list[dict[str, Any]]:
    wanted = {"device_lost", "device_back", "device_change", "source_change", "warning"}
    out: list[dict[str, Any]] = []
    with Store(db_dir) as st:
        for ev in st.list_events(meeting_id):
            et = str(ev.get("type") or "")
            if et not in wanted:
                continue
            raw_data = ev.get("data")
            data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
            out.append({
                "type": et,
                "t_ms": ev.get("t_ms"),
                "channel": data.get("channel"),
                "reason": data.get("reason"),
                "endpoint_id": log_id(str(data["endpoint_id"])) if data.get("endpoint_id") else None,
            })
    return out


def _start_probe_service(db_dir: Path) -> tuple[subprocess.Popen[str], str, str, int | None]:
    with Store(db_dir) as st:
        st.set_setting("detect.enabled", "False")
        st.set_setting("pipeline.paused_manual", "1")
        st.set_setting("log.level", "DEBUG")
    proc = subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "listener", "--service", "--db", str(db_dir), "--port", "0"],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
    )
    if proc.stdout is None:
        raise RuntimeError("stdout indisponível")
    line = proc.stdout.readline().strip()
    hs = json.loads(line)
    pid = int(hs["pid"]) if isinstance(hs.get("pid"), int) else None
    return proc, str(hs["url"]), str(hs["token"]), pid


def _stop_probe_service(proc: subprocess.Popen[str], url: str, token: str, service_pid: int | None) -> None:
    with contextlib.suppress(Exception):
        _api_json(f"{url}/api/app/shutdown", token, method="POST", body={}, timeout=5.0)
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=8.0)
    if proc.poll() is None:
        proc.terminate()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=3.0)
    if sys.platform == "win32" and service_pid:
        with contextlib.suppress(Exception):
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(service_pid)],  # noqa: S603, S607
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=5)


def _measure_plug_detect(url: str, token: str, base_snap: dict[str, Any], log_path: Path, timeout_s: float) -> dict[str, Any]:
    g0 = _count_guard_logs(log_path)
    base_mics, base_outs = set(base_snap["mic_ids"]), set(base_snap["output_ids"])
    sys.stderr.write("[F6.6 Item 2] Pressione ENTER e plugue o fone agora (aguardando mudança em /api/devices)...\n")
    sys.stderr.flush()
    input()
    t0 = time.perf_counter()
    deadline = t0 + timeout_s
    last = base_snap
    while time.perf_counter() < deadline:
        last = _sanitize_devices(_api_json(f"{url}/api/devices", token))
        new_mics = sorted(set(last["mic_ids"]) - base_mics)
        new_outs = sorted(set(last["output_ids"]) - base_outs)
        if new_mics or new_outs:
            return {
                "appeared": True, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                "new_mic_ids": new_mics, "new_output_ids": new_outs,
                "guard_hits_delta": _guard_delta(g0, _count_guard_logs(log_path)),
            }
        time.sleep(0.5)
    return {
        "appeared": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        "new_mic_ids": [], "new_output_ids": [],
        "final_counts": {"mics": last["mic_count"], "outputs": last["output_count"]},
        "guard_hits_delta": _guard_delta(g0, _count_guard_logs(log_path)),
    }


def _poll_health(url: str, token: str, seconds: float) -> list[dict[str, Any]]:
    samples: list[dict[str, Any]] = []
    t0 = time.perf_counter()
    last_health: dict[str, Any] | None = None
    while time.perf_counter() - t0 < seconds:
        st = _api_json(f"{url}/api/recording/state", token)
        raw_h = st.get("health")
        health: dict[str, Any] = dict(raw_h) if isinstance(raw_h, dict) else {}
        if health != last_health:
            last_health = dict(health)
            samples.append({"t_s": round(time.perf_counter() - t0, 2), "health": last_health})
        time.sleep(0.5)
    return samples


def _switch_devices_in_recording(url: str, token: str, log_path: Path) -> dict[str, Any]:
    g_sw = _count_guard_logs(log_path)
    devs = _sanitize_devices(_api_json(f"{url}/api/devices", token))
    raw_mics, raw_outs = devs["_raw_mics"], devs["_raw_outputs"]
    alt_mic = next((m["raw_id"] for m in raw_mics if not m["is_default"]), raw_mics[0]["raw_id"] if raw_mics else "follow")
    alt_out = next((o["raw_id"] for o in raw_outs if not o["is_default"]), raw_outs[0]["raw_id"] if raw_outs else "")
    sw_mic = _api_json(f"{url}/api/recording/devices", token, method="POST", body={"mic_device_id": alt_mic})
    sw_out = _api_json(f"{url}/api/recording/devices", token, method="POST",
                       body={"source_kind": "system", "output_id": alt_out})
    raw_mic_info = sw_mic.get("mic")
    mic_info: dict[str, Any] = raw_mic_info if isinstance(raw_mic_info, dict) else {}
    return {
        "requested_mic_id": log_id(alt_mic) if alt_mic != "follow" else "follow",
        "mic_switch_ok": bool(mic_info.get("ok")),
        "opened_mic_id": log_id(str(mic_info.get("endpoint_id") or "")),
        "requested_output_id": log_id(alt_out) if alt_out else "(vazio)",
        "source_switched": bool(sw_out.get("source_switched")),
        "available_mics_while_recording": devs["mic_count"],
        "available_outputs_while_recording": devs["output_count"],
        "guard_hits_delta": _guard_delta(g_sw, _count_guard_logs(log_path)),
    }


def _measure_recording_unplug_and_switch(
    url: str, token: str, db_dir: Path, log_path: Path, *, interactive: bool, phase_s: float,
) -> tuple[dict[str, Any], dict[str, Any]]:
    g0 = _count_guard_logs(log_path)
    started = _api_json(f"{url}/api/recording/start", token, method="POST",
                        body={"source_kind": "system", "live_enabled": False, "title": "sonda-f66"})
    mid = int(started["meeting_id"])
    try:
        if interactive:
            sys.stderr.write(f"[F6.6 Item 3a] Gravando (id={mid}). Desplugue o fone e pressione ENTER ({phase_s:.0f} s)...\n")
            sys.stderr.flush()
            input()
            unplug_health = _poll_health(url, token, phase_s)
            sys.stderr.write(f"[F6.6 Item 3b] Replugue o fone e pressione ENTER ({phase_s:.0f} s)...\n")
            sys.stderr.flush()
            input()
            replug_health = _poll_health(url, token, phase_s)
            unplug_res: dict[str, Any] = {"interactive": True, "unplug_health": unplug_health, "replug_health": replug_health,
                                          "guard_hits_delta": _guard_delta(g0, _count_guard_logs(log_path))}
        else:
            unplug_res = {"interactive": False, "skipped": "requer dono plugando/desplugando o fone",
                          "initial_health": _poll_health(url, token, 2.0),
                          "guard_hits_delta": _guard_delta(g0, _count_guard_logs(log_path))}
        switch_res = _switch_devices_in_recording(url, token, log_path)
    finally:
        with contextlib.suppress(Exception):
            _api_json(f"{url}/api/recording/stop", token, method="POST", body={}, timeout=15.0)
    events = _read_meeting_device_events(db_dir, mid)
    unplug_res["db_events"] = events
    switch_res["device_change_events"] = [e for e in events if e["type"] == "device_change"]
    return unplug_res, switch_res


def _recommend_design(item1: dict[str, Any], worker_guards: dict[str, Any], totals: dict[str, int]) -> dict[str, Any]:
    needs_main_thread = bool(
        item1.get("output_count", 0) == 0
        or worker_guards.get("audio_endpoints_off_main_is_none")
        or worker_guards.get("refresh_audio_devices_off_main") is False
        or totals.get("audio_endpoints_refused", 0) > 0
    )
    return {
        "etapa_2_needed": needs_main_thread,
        "recommendation": (
            "Manter Etapa 2 (thread principal dona dos aparelhos + ThreadingHTTPServer em thread própria com fila com prazo): "
            "as guardas de main_thread em Win32Platform recusam fora da thread principal no serviço atual."
            if needs_main_thread
            else "Etapa 2 dispensável: reabertura e leitura funcionam fora da thread principal."
        ),
    }


def run_probe(*, interactive: bool, plug_timeout_s: float, phase_s: float) -> dict[str, Any]:
    db_dir = Path(tempfile.mkdtemp(prefix="lm-probe-f66-"))
    log_path = db_dir / "logs" / "listener.log"
    proc: subprocess.Popen[str] | None = None
    url, token, service_pid = "", "", None
    try:
        proc, url, token, service_pid = _start_probe_service(db_dir)
        g0 = _count_guard_logs(log_path)
        snap1 = _sanitize_devices(_api_json(f"{url}/api/devices", token))
        item1 = {**_public_snapshot(snap1), "guard_hits_delta": _guard_delta(g0, _count_guard_logs(log_path))}
        item2 = (_measure_plug_detect(url, token, snap1, log_path, plug_timeout_s)
                 if interactive else {"interactive": False, "skipped": "requer dono plugando o fone"})
        item3, item4 = _measure_recording_unplug_and_switch(
            url, token, db_dir, log_path, interactive=interactive, phase_s=phase_s,
        )
        totals = _count_guard_logs(log_path)
        worker_guards = _probe_worker_thread_guards()
        return {
            "ok": True,
            "platform": sys.platform,
            "interactive": interactive,
            "inventory": build_static_inventory(),
            "item1_devices_initial": item1,
            "item2_plug_detect": item2,
            "item3_unplug_replug_recording": item3,
            "item4_island_switch": item4,
            "item5_main_thread_guards": {"service_log_totals": totals, "direct_worker_thread_check": worker_guards},
            "design_b": _recommend_design(item1, worker_guards, totals),
        }
    finally:
        if proc is not None:
            _stop_probe_service(proc, url, token, service_pid)
        shutil.rmtree(db_dir, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Sonda da etapa 0 da F6.6 (aparelhos no serviço local)")
    ap.add_argument("--inventory-only", action="store_true", help="Imprime apenas o inventário estático e teste direto das guardas")
    ap.add_argument("--non-interactive", action="store_true", help="Roda itens automáticos no serviço real sem esperar o fone")
    ap.add_argument("--plug-timeout", type=float, default=20.0, help="Tempo máximo em segundos esperando o fone aparecer (padrão: 20)")
    ap.add_argument("--phase-seconds", type=float, default=12.0, help="Tempo em segundos em cada fase de desplugar/replugar (padrão: 12)")
    ap.add_argument("--out", help="Arquivo opcional para gravar o JSON de saída")
    args = ap.parse_args(argv)
    if args.inventory_only:
        report: dict[str, Any] = {
            "ok": True,
            "platform": sys.platform,
            "inventory": build_static_inventory(),
            "direct_worker_thread_check": _probe_worker_thread_guards(),
        }
    else:
        report = run_probe(interactive=not args.non_interactive, plug_timeout_s=args.plug_timeout, phase_s=args.phase_seconds)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
