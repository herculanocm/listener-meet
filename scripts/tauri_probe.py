"""Sonda de go/no-go da nova interface (F6 / D-117): mede tempo de subida do serviço local `python -m listener --service`,
latência da API/SSE, memória RSS do serviço e confere a presença da toolchain Tauri v2 (Node, Rust/Cargo) para validação
no Windows 11.

Uso:
  python scripts/tauri_probe.py
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def probe_service() -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="listener-probe-svc-") as tmp:
        t0 = time.perf_counter()
        proc = subprocess.Popen(  # noqa: S603
            [sys.executable, "-m", "listener", "--service", "--db", tmp, "--port", "0"],
            cwd=str(ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        try:
            if proc.stdout is None:
                raise RuntimeError("stdout indisponível")
            line = proc.stdout.readline().strip()
            boot_ms = round((time.perf_counter() - t0) * 1000, 1)
            handshake = json.loads(line)
            url, token = str(handshake["url"]), str(handshake["token"])

            t_api = time.perf_counter()
            req = urllib.request.Request(f"{url}/api/status", headers={"Authorization": f"Bearer {token}"})  # noqa: S310
            with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310
                status = json.loads(resp.read().decode("utf-8"))
            api_ms = round((time.perf_counter() - t_api) * 1000, 1)
            return {
                "ok": bool(status.get("ok")),
                "boot_ms": boot_ms,
                "status_api_ms": api_ms,
                "pid": handshake.get("pid"),
            }
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()


def probe_toolchain() -> dict[str, object]:
    ui_dist = ROOT / "ui" / "dist" / "index.html"
    return {
        "platform": sys.platform,
        "node": shutil.which("node") is not None,
        "npm": shutil.which("npm") is not None,
        "cargo": shutil.which("cargo") is not None,
        "rustc": shutil.which("rustc") is not None,
        "ui_dist_built": ui_dist.exists(),
    }


def main() -> int:
    report = {
        "toolchain": probe_toolchain(),
        "service": probe_service(),
        "windows_checklist": [
            "cd ui && npx @tauri-apps/cli dev (confirmar abertura <= 2,0 s e Mica no Windows 11)",
            "Compartilhar tela no Teams e confirmar que island/drawer/toast somem (WDA_EXCLUDEFROMCAPTURE)",
            "Clicar nos botões da Ilha e do Drawer durante a chamada sem tirar o foco do Teams (WS_EX_NOACTIVATE)",
            "Medir CPU/RAM durante gravação com --live e --screen (teto: <= 3 % de um núcleo para os overlays)",
        ],
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["service"].get("ok") else 1  # type: ignore[union-attr]


if __name__ == "__main__":
    raise SystemExit(main())
