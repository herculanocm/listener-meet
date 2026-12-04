"""Testes F6.9 (Critério 2): seleção visual na ata, `image_capable(STRONG)`, estimativa de tokens, `payload_req` sem bytes."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from listener.config.defaults import SPECS
from listener.llm import prompts
from listener.llm.costs import IMAGE_TOKENS_EST, Price
from listener.llm.fake import FakeProvider
from listener.llm.jobconfig import image_capable
from listener.llm.models_table import TEXT_JSON
from listener.llm.types import LlmTask, ModelClass
from listener.model import JobStatus, JobStep
from listener.pipeline import llm_requests, llm_steps, minutes_visual
from listener.store import Store
from listener.store.screen_chapters import ScreenChapterInsert
from tests.test_llm_steps import _pipeline, _record, _run_llm
from tests.test_screen_chapters import _seed_screen_meeting


def _set_provider(store: Store, *, kind: str = "gemini", fast: str = "gemini-2.5-flash", strong: str = "gemini-2.5-pro") -> None:
    store.providers.update_provider(kind, api_key="chave-teste-f69-1234567890", fast_model=fast, strong_model=strong)
    store.providers.set_active(kind, llm=True)


def _attach_screen_chunks(store: Store, target_mid: int) -> None:
    src = _seed_screen_meeting(store)
    store.screen.ensure_file(target_mid)
    for c in store.screen.list_chunks(src):
        mp4 = store.screen.get_chunk(src, int(c["idx"]))
        assert mp4 is not None
        store.screen.insert_chunk(
            target_mid, idx=int(c["idx"]), t_start_ms=int(c["t_start_ms"]), t_end_ms=int(c["t_end_ms"]),
            frames=int(c["frames"]), width=int(c["width"]), height=int(c["height"]), codec=str(c["codec"]), data=mp4,
        )


def test_image_capable_checks_strong_model_and_keeps_fast_default(tmp_path: Path) -> None:
    """`image_capable(store, model_class=STRONG)` olha o modelo forte; sem argumento preserva `FAST`."""
    with Store(tmp_path / "db") as s:
        _set_provider(s, kind="openai", fast="gpt-4o-audio-preview", strong="gpt-5")
        assert image_capable(s) is False
        assert image_capable(s, model_class=ModelClass.STRONG) is True
        _set_provider(s, kind="openai", fast="gpt-4.1-mini", strong="gpt-3.5-turbo")
        assert image_capable(s) is True
        assert image_capable(s, model_class=ModelClass.STRONG) is False


def test_select_visual_frames_prioritizes_markers_and_caps_max_images(tmp_path: Path) -> None:
    """Capítulos perto de marcadores (`±15 s`) entram primeiro; o restante respeita teto e ordem cronológica."""
    with Store(tmp_path / "db") as s:
        mid = _seed_screen_meeting(s)
        s.add_marker(mid, 81_000, "Tabela importante")
        jpeg = b"\xff\xd8\xff\xd9"
        s.screen_chapters.replace_for_meeting(mid, [
            ScreenChapterInsert(0, 0, 0, 320, 180, 0.90, jpeg),
            ScreenChapterInsert(1, 10_000, 0, 320, 180, 0.40, jpeg),
            ScreenChapterInsert(2, 40_000, 0, 320, 180, 0.95, jpeg),
            ScreenChapterInsert(3, 80_000, 1, 320, 180, 0.20, jpeg),
        ])
        picked = minutes_visual.select_visual_frames(s, mid, max_images=2)
        assert len(picked) == 2
        times = [f.t_ms for f in picked]
        assert 80_000 in times and times == sorted(times)
        assert all(f.image.label.startswith("tela_") for f in picked)


def test_minutes_attaches_images_redacts_payload_and_respects_toggle(platform: Any, store: Store) -> None:
    """Ata com tela anexa `ImagePart`, grava apenas `describe()` em `payload_req`, e `include_screen=False` desliga."""
    _set_provider(store, kind="gemini", fast="gemini-2.5-flash", strong="gemini-2.5-pro")
    mid = _record(platform, store)
    _pipeline(store, mid)
    _attach_screen_chunks(store, mid)
    store.set_setting("llm.minutes_max_images", 2)
    # Consome o job núcleo automático antes de testar a ata
    _r0, st0, _ = _run_llm(store, FakeProvider())
    assert st0 == JobStatus.DONE

    # 1) Estimativa de custo soma `IMAGE_TOKENS_EST` por imagem
    price = Price("gemini", "gemini-2.5-pro", 1.0, 2.0)
    base = llm_steps.estimate_steps(1000, [JobStep.MINUTES], lambda _s: price, minutes_images=0)[JobStep.MINUTES]
    vis = llm_steps.estimate_steps(1000, [JobStep.MINUTES], lambda _s: price, minutes_images=2)[JobStep.MINUTES]
    assert base is not None and vis is not None
    assert round(vis - base, 6) == round((2 * IMAGE_TOKENS_EST) / 1_000_000, 6)

    # 2) Geração com tela ligada anexa até 2 imagens e nunca grava bytes JPEG em `request_blob`
    req1 = llm_requests.request(store, mid, [JobStep.MINUTES], llm_requests.Mode.NOW, "teste", include_screen=True)
    assert req1.job_id is not None
    fake1 = FakeProvider()
    _runner, status, _ = _run_llm(store, fake1)
    assert status == JobStatus.DONE
    m_reqs = fake1.calls(LlmTask.MINUTES)
    assert len(m_reqs) == 1 and m_reqs[0].image_count == 2
    assert all(img.mime == "image/jpeg" and img.label.startswith("tela_") for m in m_reqs[0].messages for img in m.images)
    call_row = store.llm_calls.list_for_meeting(mid)[-1]
    parsed, _resp = store.llm_calls.payloads(int(call_row["id"]))
    assert isinstance(parsed, list)
    assert any("images" in m and len(m["images"]) == 2 and all("tela_" in s for s in m["images"]) for m in parsed)
    assert "bytes" not in str(parsed).lower() and "ffd8" not in str(parsed).lower()

    # 3) Geração com `include_screen=False` envia 0 imagens
    req2 = llm_requests.request(store, mid, [JobStep.MINUTES], llm_requests.Mode.NOW, "teste", include_screen=False)
    assert req2.job_id is not None
    fake2 = FakeProvider()
    _runner2, status2, _ = _run_llm(store, fake2)
    assert status2 == JobStatus.DONE and fake2.calls(LlmTask.MINUTES)[0].image_count == 0

    # 4) Provedor sem `Capability.IMAGE_IN` cai silenciosamente para texto puro
    req3 = llm_requests.request(store, mid, [JobStep.MINUTES], llm_requests.Mode.NOW, "teste", include_screen=True)
    assert req3.job_id is not None
    fake_no_img = FakeProvider(capabilities=TEXT_JSON)
    _runner3, status3, _ = _run_llm(store, fake_no_img)
    assert status3 == JobStatus.DONE and fake_no_img.calls(LlmTask.MINUTES)[0].image_count == 0


def test_minutes_prompt_without_images_stays_byte_identical_and_settings_default(store: Store) -> None:
    """Sem imagens o prompt é idêntico ao padrão congelado, e as novas chaves `llm.minutes_*` existem com os padrões."""
    assert store.get(SPECS["llm.minutes_visual"]) is True
    assert store.get(SPECS["llm.minutes_max_images"]) == 8
    mctx = prompts.common.MeetingCtx("Teste", "2026-12-03", None, (), (), "pt-BR")
    lines = (prompts.common.Line(1, 0, "Ana", "Oi"),)
    a = prompts.minutes.build(prompts.minutes.MinutesCtx(mctx, lines, ()))
    b = prompts.minutes.build(prompts.minutes.MinutesCtx(mctx, lines, (), images=()))
    assert a == b and all(not m.images for m in a)
    red_a = prompts.minutes.build_reduce(prompts.minutes.ReduceCtx(mctx, ['{"context":"ok"}'], ()))
    red_b = prompts.minutes.build_reduce(prompts.minutes.ReduceCtx(mctx, ['{"context":"ok"}'], (), visual_labels=("tela_00:10",)))
    assert "tela_00:10" not in red_a[1].text and "tela_00:10" in red_b[1].text


def test_hierarchical_minutes_distributes_visual_frames_and_passes_labels_to_reduce(
    platform: Any, store: Store, monkeypatch: Any,
) -> None:
    """Modo hierárquico envia `ImagePart` nos blocos `map` e mantém o índice textual dos quadros no `reduce`."""
    _set_provider(store, kind="gemini", fast="gemini-2.5-flash", strong="gemini-2.5-pro")
    mid = _record(platform, store)
    _pipeline(store, mid)
    _attach_screen_chunks(store, mid)
    _r0, st0, _ = _run_llm(store, FakeProvider())
    assert st0 == JobStatus.DONE
    monkeypatch.setattr(llm_steps.LlmJobRunner, "_window", lambda *_a, **_kw: 9000)
    req = llm_requests.request(store, mid, [JobStep.MINUTES], llm_requests.Mode.NOW, "teste", include_screen=True)
    assert req.job_id is not None
    fake = FakeProvider()
    _runner, status, _ = _run_llm(store, fake)
    assert status == JobStatus.DONE
    m_calls = fake.calls(LlmTask.MINUTES)
    assert len(m_calls) >= 2
    assert any(c.image_count >= 1 for c in m_calls[:-1])
    assert m_calls[-1].image_count == 0
    assert "Quadros-chave da tela considerados nos blocos anteriores:" in m_calls[-1].messages[1].text


def test_include_screen_preserved_across_defer_trim_release_and_join_separation(platform: Any, store: Store) -> None:
    """B4: `_trim` preserva `include_screen` no adiamento e `_enqueue_or_join` compara valor efetivo contra o padrão."""
    from listener.pipeline import summary_gate

    _set_provider(store, kind="gemini", fast="gemini-2.5-flash", strong="gemini-2.5-pro")
    mid = _record(platform, store)
    _pipeline(store, mid)
    _r0, st0, _ = _run_llm(store, FakeProvider())
    assert st0 == JobStatus.DONE

    # 1) Pedido adiado com `include_screen=False` sobrevive ao `_trim` de outra tarefa e chega ao job liberado
    res_def = llm_requests.request(
        store, mid, [JobStep.MINUTES, JobStep.EXECUTIVE], llm_requests.Mode.NAMES, "teste", include_screen=False,
    )
    assert res_def.waiting is True
    # Pede só EXECUTIVE NOW (o resolve leva MINUTES também? Não se já houver ata — criamos um cenário com 1 tarefa removida)
    d_before = summary_gate.deferred(store, mid)
    assert d_before is not None and d_before.include_screen is False
    llm_requests._trim(store, mid, d_before.parent_job_id, {str(JobStep.EXECUTIVE)}, 999)
    d_after = summary_gate.deferred(store, mid)
    assert d_after is not None and d_after.include_screen is False
    rel_job = llm_requests.release(store, mid, "teste", force=True)
    assert rel_job is not None
    assert llm_steps.job_params(store.jobs.get(rel_job) or {}).get("include_screen") is False

    # 2) Pedido com `include_screen=None` (padrão True) NÃO entra no job ativo criado com `include_screen=False`
    r_none = llm_requests.request(store, mid, [JobStep.MINUTES], llm_requests.Mode.NOW, "teste", include_screen=None)
    assert r_none.job_id is not None and r_none.job_id != rel_job
    # Pedido com `include_screen=True` compartilha o job recém-criado cujo efetivo já é True
    r_true = llm_requests.request(store, mid, [JobStep.MINUTES], llm_requests.Mode.NOW, "teste", include_screen=True)
    assert r_true.job_id == r_none.job_id


def test_minutes_visual_extraction_runs_off_event_loop_without_firing_watchdog(
    platform: Any, store: Store, monkeypatch: Any,
) -> None:
    """D-058: extração visual roda em `asyncio.to_thread` com `close_thread()`, sem disparar o `loop-watchdog`."""
    import time
    from listener.llm import aio

    _set_provider(store, kind="gemini", fast="gemini-2.5-flash", strong="gemini-2.5-pro")
    mid = _record(platform, store)
    _pipeline(store, mid)
    _attach_screen_chunks(store, mid)
    _r0, st0, _ = _run_llm(store, FakeProvider())
    assert st0 == JobStatus.DONE

    stalls: list[str] = []
    real_select = minutes_visual.select_visual_frames

    def slow_select(st: Store, m_id: int, max_img: int) -> tuple[minutes_visual.VisualFrame, ...]:
        time.sleep(0.25)
        return real_select(st, m_id, max_img)

    monkeypatch.setattr(minutes_visual, "select_visual_frames", slow_select)
    monkeypatch.setattr(aio, "TICK_S", 0.02)
    aio.configure_stall(stalls.append, limit_s=0.08)
    try:
        req = llm_requests.request(store, mid, [JobStep.MINUTES], llm_requests.Mode.NOW, "teste", include_screen=True)
        assert req.job_id is not None
        fake = FakeProvider()
        _runner, status, _ = _run_llm(store, fake)
        assert status == JobStatus.DONE and stalls == [] and fake.calls(LlmTask.MINUTES)[0].image_count >= 1
    finally:
        aio.configure_stall(None)
