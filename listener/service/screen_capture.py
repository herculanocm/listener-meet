"""Captura e preparo da tela para sugestões ao vivo no serviço local (F5.21 / F6, sem Qt)."""
from __future__ import annotations

import io
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..config.defaults import SPECS
from ..log import get_logger
from ..model import ScreenSource, ScreenStatus
from ..platform.base import KIND_MEETING
from ..platform.screen_types import Frame, ScreenRect

if TYPE_CHECKING:
    import numpy as np

    from ..llm.suggest_ctx import ScreenShot
    from ..platform.base import Platform, WatchedApp
    from ..store import Store

log = get_logger("service.screen")

SENT_SIDE, COPY_SIDE = 1_600, 960
THUMB_W, THUMB_H = 320, 180
SENT_QUALITY, COPY_QUALITY, THUMB_QUALITY = 80, 70, 75
AUTO, CURSOR, MONITOR = "auto", "cursor", "monitor:"
NO_MONITOR = "o monitor fixo não está ligado: foi a tela automática"
COVERED_NOTE = "a reunião estava coberta por outras janelas: só as legendas"
ONLY_WINDOWS = "A tela nas sugestões, por enquanto, só no Windows."
NO_IMAGE_MODEL = "O modelo rápido não recebe imagem: troque-o nas Configurações (LLM)."
EMPTY_NOTE = "a tela veio preta (conteúdo protegido?): só as legendas"
FAILED_NOTE = "a tela não foi capturada: só as legendas"
GRID_W, GRID_H = 160, 90
DARK, NEAR_BLACK = 8, 16
CORE_SHARE = 0.5
LIGHT_INSIDE = 0.003
COVERED_SHARE = 0.8
PROVIDER_LABELS = {"gemini": "Gemini", "openai": "OpenAI", "anthropic": "Claude", "local": "IA local"}


@dataclass(frozen=True, slots=True)
class Target:
    rect: ScreenRect
    source: ScreenSource
    app: str
    covered: tuple[ScreenRect, ...] = ()
    note: str = ""


def _label_for(watched: Sequence[WatchedApp], exe: str) -> str:
    low = exe.lower()
    return next((w.label for w in watched if w.exe.lower() == low), Path(exe).stem or exe)


def parse_source(value: object) -> tuple[str, str]:
    """`suggest.screen_source`: ('auto' | 'cursor' | 'monitor', chave do monitor)."""
    text = str(value or "").strip()
    if text == CURSOR:
        return CURSOR, ""
    if text.startswith(MONITOR) and len(text) > len(MONITOR):
        return "monitor", text[len(MONITOR):]
    return AUTO, ""


def app_label(app: str, watched: Sequence[WatchedApp]) -> str:
    return f"janela do {_label_for(watched, app) if app.lower().endswith('.exe') else app}"


def meeting_apps(watched: Sequence[WatchedApp], fallback: str = "") -> tuple[str, ...]:
    return tuple(dict.fromkeys(e for e in (fallback.lower(), *(a.exe for a in watched if a.kind == KIND_MEETING)) if e))


def pick_target(platform: Platform, source: object, pid: int | None, exe: str, watched: Sequence[WatchedApp],
                fallback: str = "") -> Target | None:
    kind, key = parse_source(source)
    note = ""
    if kind == "monitor":
        fixed = next((m for m in platform.monitors() if m.key == key), None)
        if fixed is not None:
            return Target(fixed.rect, ScreenSource.MONITOR, fixed.label.split(" · ")[0])
        note = NO_MONITOR
    if kind != CURSOR:
        win = platform.meeting_window(pid, exe, meeting_apps(watched, fallback))
        if win is not None:
            return Target(win.rect, ScreenSource.WINDOW, app_label(win.app, watched), win.covered, note)
    mon = platform.active_monitor()
    if mon is None:
        return None
    return Target(mon.rect, ScreenSource.CURSOR if kind == CURSOR else ScreenSource.FOREGROUND, mon.label.split(" · ")[0], (), note)


def covered_share(target: Target) -> float:
    import numpy as np

    r = target.rect
    if not target.covered or r.area == 0:
        return 0.0
    xs = r.x + (np.arange(GRID_W) + 0.5) * r.width / GRID_W
    ys = r.y + (np.arange(GRID_H) + 0.5) * r.height / GRID_H
    mask = np.zeros((GRID_H, GRID_W), dtype=bool)
    for c in target.covered:
        mask |= ((ys >= c.y) & (ys < c.y + c.height))[:, None] & ((xs >= c.x) & (xs < c.x + c.width))[None, :]
    return float(mask.mean())


def is_empty_rgb(rgb: np.ndarray) -> bool:
    """Detecta tela uniforme, quase preta ou conteúdo protegido escuro no centro."""
    import numpy as np

    if int((rgb.max(axis=(0, 1)).astype(int) - rgb.min(axis=(0, 1))).max()) <= 2:
        return True
    top = rgb.max(axis=2)
    if int(top.max()) < NEAR_BLACK:
        return True
    dark = top < DARK
    if float(dark.mean()) < CORE_SHARE:
        return False
    rows, cols = np.flatnonzero(dark.mean(axis=1) >= 0.5), np.flatnonzero(dark.mean(axis=0) >= 0.5)
    if rows.size == 0 or cols.size == 0:
        return False
    core = dark[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]
    return core.size >= CORE_SHARE * dark.size and float((~core).mean()) <= LIGHT_INSIDE


def _encode_jpeg(img: Any, side: int, quality: int, *, exact: tuple[int, int] | None = None) -> tuple[bytes, int, int]:
    from PIL import Image

    if exact is not None:
        resized = img.resize(exact, Image.Resampling.LANCZOS)
    elif max(img.size) > side:
        resized = img.copy()
        resized.thumbnail((side, side), Image.Resampling.LANCZOS)
    else:
        resized = img
    buf = io.BytesIO()
    resized.save(buf, format="JPEG", quality=quality)
    return buf.getvalue(), int(resized.width), int(resized.height)


def _bgra_to_rgb(frame: Frame) -> tuple[Any, int, int]:
    import numpy as np

    w, h = frame.width, frame.height
    raw = np.frombuffer(frame.data, dtype=np.uint8).reshape(h, frame.stride)[:, :w * 4].reshape(h, w, 4)
    return np.ascontiguousarray(raw[..., 2::-1]), w, h


def frame_to_jpeg(frame: Frame, width: int = THUMB_W, height: int = THUMB_H, quality: int = 72) -> bytes:
    """Converte um `Frame` BGRA em miniatura JPEG sem depender de Qt."""
    from PIL import Image

    rgb, _w, _h = _bgra_to_rgb(frame)
    img = Image.fromarray(rgb, "RGB")
    img.thumbnail((max(1, width), max(1, height)), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def prepare(frame: Frame | None, target: Target, keep: bool) -> ScreenShot:
    """Prepara miniatura, imagem enviada (1.600 px) e cópia opcional (960 px) em PIL/numpy."""
    import numpy as np
    from PIL import Image

    from ..llm.suggest_ctx import ScreenShot
    from ..llm.types import ImagePart

    t0 = time.perf_counter()
    if frame is None:
        return ScreenShot(ScreenStatus.FAILED, target.source, target.app, note=target.note)
    rgb, w, h = _bgra_to_rgb(frame)
    small_rgb = np.asarray(Image.fromarray(rgb, "RGB").resize((GRID_W, GRID_H), Image.Resampling.BOX), dtype=np.uint8)
    empty = is_empty_rgb(small_rgb)
    share = covered_share(target)
    for r in target.covered:
        x0, y0 = max(0, r.x - target.rect.x), max(0, r.y - target.rect.y)
        x1, y1 = min(w, x0 + r.width), min(h, y0 + r.height)
        if x1 > x0 and y1 > y0:
            rgb[y0:y1, x0:x1] = 0
    masked_img = Image.fromarray(rgb, "RGB")
    thumb, _tw, _th = _encode_jpeg(masked_img, THUMB_W, THUMB_QUALITY, exact=(THUMB_W, THUMB_H))
    if empty or share >= COVERED_SHARE:
        log.info("tela não enviada (%dx%d, %s): a sugestão segue sem ela", w, h, "vazia" if empty else "coberta")
        return ScreenShot(ScreenStatus.EMPTY, target.source, target.app, None, thumb, None, len(target.covered),
                          "" if empty else COVERED_NOTE)
    data, sw, sh = _encode_jpeg(masked_img, SENT_SIDE, SENT_QUALITY)
    copy = _encode_jpeg(masked_img, COPY_SIDE, COPY_QUALITY)[0] if keep else None
    log.info("tela pronta: %dx%d para %dx%d, %d kB, %d por cima, em %.0f ms", w, h, sw, sh,
             len(data) // 1024, len(target.covered), (time.perf_counter() - t0) * 1000)
    return ScreenShot(ScreenStatus.SENT, target.source, target.app, ImagePart(data, "image/jpeg", sw, sh, f"tela: {target.app}"),
                      thumb, copy, len(target.covered), target.note)


def capture(platform: Platform, source: object, pid: int | None, exe: str, watched: Sequence[WatchedApp], keep: bool,
            fallback: str = "") -> ScreenShot:
    from ..llm.suggest_ctx import ScreenShot

    target: Target | None = None
    try:
        target = pick_target(platform, source, pid, exe, watched, fallback)
        if target is None:
            return ScreenShot(ScreenStatus.FAILED, _intended(source), "tela")
        return prepare(platform.grab_screen(target.rect), target, keep)
    except Exception as e:
        log.warning("tela não capturada: %s", type(e).__name__)
        if target is not None:
            return ScreenShot(ScreenStatus.FAILED, target.source, target.app, note=target.note)
        return ScreenShot(ScreenStatus.FAILED, _intended(source), "tela")


def _intended(source: object) -> ScreenSource:
    kind = parse_source(source)[0]
    return ScreenSource.CURSOR if kind == CURSOR else ScreenSource.MONITOR if kind == "monitor" else ScreenSource.FOREGROUND


def screen_availability(store: Store, platform: Platform) -> tuple[bool, bool, str]:
    """Retorna `(visível, habilitada, dica)` sem importar adaptadores nem SDKs de LLM no carregamento do serviço."""
    from ..llm.jobconfig import image_capable

    visible = bool(store.get(SPECS["suggest.screen"]))
    if not visible:
        return False, False, ""
    if not platform.monitors():
        return True, False, ONLY_WINDOWS
    if not image_capable(store):
        return True, False, NO_IMAGE_MODEL
    return True, True, ""


def needs_screen_consent(store: Store) -> tuple[bool, str]:
    row = store.providers.active_with_key("llm")
    provider = str(row["id"]) if row is not None else ""
    given = {p.split(":", 1)[0] for p in str(store.get(SPECS["suggest.screen_consent"])).split(";") if p}
    if not provider or provider in given:
        return False, ""
    return True, PROVIDER_LABELS.get(provider, provider)


def grant_screen_consent(store: Store) -> str:
    row = store.providers.active_with_key("llm")
    provider = str(row["id"]) if row is not None else ""
    if not provider:
        return ""
    given = [p for p in str(store.get(SPECS["suggest.screen_consent"])).split(";") if p and p.split(":", 1)[0] != provider]
    stamp_day = datetime.now().astimezone().date().isoformat()
    store.set_setting("suggest.screen_consent", ";".join([*given, f"{provider}:{stamp_day}"]))
    log.info("tela confirmada para o provedor %s", provider)
    return provider
