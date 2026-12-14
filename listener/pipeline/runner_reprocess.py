"""Etapas de áudio, alinhamento de segmentos e transporte de decisões humanas do `JobRunner` (extraído de `runner.py`
na F6.19 para manter ambos `<= 400` L, corrigindo a limpeza de `segments.person_id` em clusters ignorados/mesclados)."""
from __future__ import annotations

import json
import time
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

import numpy as np
from scipy.optimize import linear_sum_assignment

from ..log import get_logger
from ..model import Attribution, ClusterStatus, JobStep, SegmentSource
from ..store.core import json_default
from ..store.profiles import normalize
from ..store.segments import ClusterInsert, ClusterRow, SegmentInsert, resolve_person
from .align import Segmenter, merge_words
from .profiles import ProfileMatcher, ProfileRef, clean_turns, cluster_data, expected_names, expected_person_ids, load_profile_refs
from .stitch import stitch
from .types import (AudioWindow, DiarizationWindow, TranscriptWindow, Turn, Word, decode_diarization, decode_transcript,
                    encode_diarization, encode_transcript, pack_artifact, unpack_artifact)
from .windows import frame_rms, iter_windows

if TYPE_CHECKING:
    from ..store import Store
    from .base import PipelineDeps
    from .echo_gate import EchoGate
    from .jobbase import StepTiming, WindowHook
    from .types import JobConfig

log = get_logger("pipeline.runner")

STITCH_ARTIFACT = "stitch"        # artefatos auxiliares (não são JobStep)
EMBED_L_ARTIFACT = "embed_l"
TRANSPORT_MIN_COS = 0.8
USER_CLUSTER = "L"
HOOK_EVERY_TURNS = 10             # F5.18 (PF-01): nos laços do embedder (um forward do wespeaker por turno), o checkpoint a cada 10


class _RunnerStepsMixin:
    """Mixin interno de `JobRunner`: etapas de janelas, costura/casamento, segmentos e transporte de decisões."""

    if TYPE_CHECKING:
        store: Store
        deps: PipelineDeps
        config: JobConfig
        job_id: int
        meeting_id: int
        meeting: dict[str, Any]
        me: dict[str, Any] | None
        language: str | None

        def _begin_step(self, step: JobStep, share: float = 1.0) -> None: ...
        def _progress(self, step: JobStep, fraction: float) -> None: ...
        def _end_step(self, step: JobStep, share: float = 1.0) -> None: ...
        def _timing(self, step: JobStep | str, model: str = "", prompt: str = "") -> StepTiming: ...
        def _between_windows(self) -> None: ...
        def window_hook(self) -> WindowHook: ...
        def _echo_gate(self, channel: str, step: JobStep) -> EchoGate | None: ...
        def _build_window_prompt(self, previous: Sequence[Word]) -> str: ...

    def _diarize(self, channel: str, share: float = 1.0) -> list[DiarizationWindow]:
        """Diarização por janela de até `diar_window_s` com embeddings dos turnos limpos na mesma passagem."""
        step = JobStep.DIARIZE
        self._begin_step(step, share)
        saved: dict[int, DiarizationWindow] = {}
        for idx in sorted(self.store.jobs.artifact_indexes(self.job_id, step)):
            local = idx - 100_000 if channel != "R" else idx
            if (idx >= 100_000) == (channel != "R"):
                saved[local] = decode_diarization(self.store.jobs.get_artifact(self.job_id, step, idx) or b"")
        known = {i: (w.t0_ms, w.t1_ms, self.config.diar_overlap_s * 1000 if i else 0) for i, w in saved.items()}
        out: list[DiarizationWindow] = []
        total_ms = max(1, int(self.meeting.get("duration_ms") or 1))
        expected = expected_names(self.meeting.get("expected_participants"))
        min_spk, max_spk = (1, len(expected) + 1) if expected else (None, None)
        for w in iter_windows(self.store, self.meeting_id, channel, self.config.diar_window_s, self.config.diar_overlap_s,
                              silence_rms=self.config.silence_rms, cut_on_silence=False, known=known):
            idx = self._artifact_idx(channel, w.idx)
            if w.idx in saved:
                out.append(saved[w.idx])
                continue
            self._between_windows()
            hook = self.window_hook()
            t0 = time.perf_counter()
            dw = (self.deps.diarizer().diarize(w, min_speakers=min_spk, max_speakers=max_spk, on_progress=hook)
                  if w.has_speech else DiarizationWindow(w.idx, w.t0_ms, w.t1_ms, ()))
            timing = self._timing(step, self.deps.diarizer().name)
            timing.wall_s += time.perf_counter() - t0 - hook.paused_s
            timing.audio_s += w.duration_ms / 1000
            dw = self._embed_window(w, dw)
            self.store.jobs.put_artifact(self.job_id, step, idx, encode_diarization(dw))
            out.append(dw)
            self._progress(step, w.t1_ms / total_ms)
        self._end_step(step, share)
        return out

    def _embed_window(self, w: AudioWindow, dw: DiarizationWindow) -> DiarizationWindow:
        """Centroide por rótulo da janela: embeddings do pipeline (Q8) só se o modelo for o mesmo; senão wespeaker."""
        if not dw.turns:
            return DiarizationWindow(dw.idx, dw.t0_ms, dw.t1_ms, dw.turns, dw.overlap, None, dw.model)
        embedder = self.deps.embedder()
        timing = self._timing(JobStep.EMBED, embedder.model)
        if dw.embeddings and dw.model == embedder.model:
            log.info("job %s: embeddings do próprio pipeline (%s) para %d rótulos (Q8)", self.job_id, dw.model, len(dw.embeddings))
            return dw
        hook = self.window_hook()
        t0 = time.perf_counter()
        vectors: dict[str, np.ndarray] = {}
        n = 0
        for label, turns in clean_turns(dw.turns, dw.overlap).items():
            acc: np.ndarray | None = None
            for t in turns:
                n += 1
                if n % HOOK_EVERY_TURNS == 0:
                    hook()
                a, b = round((t.start_ms - w.t0_ms) * w.sample_rate / 1000), round((t.end_ms - w.t0_ms) * w.sample_rate / 1000)
                v = normalize(embedder.embed(w.samples[a:b], w.sample_rate)) * t.duration_ms
                acc = v if acc is None else acc + v
                timing.speech_s += t.duration_ms / 1000
            if acc is not None and np.any(acc):
                vectors[label] = normalize(acc)
        timing.wall_s += time.perf_counter() - t0 - hook.paused_s
        timing.audio_s += w.duration_ms / 1000
        return DiarizationWindow(dw.idx, dw.t0_ms, dw.t1_ms, dw.turns, dw.overlap, vectors or None, embedder.model)

    def _embed_user_channel(self) -> None:
        """P3: um vetor `automatico` por reunião no perfil do usuário, dos trechos com fala do canal L."""
        if self.me is None:
            return
        step = JobStep.EMBED
        done = self.store.jobs.artifact_indexes(self.job_id, EMBED_L_ARTIFACT)
        embedder = self.deps.embedder()
        timing = self._timing(step, embedder.model)
        acc: np.ndarray | None = None
        total = 0
        saved = {idx: unpack_artifact(self.store.jobs.get_artifact(self.job_id, EMBED_L_ARTIFACT, idx) or b"") for idx in sorted(done)}
        known = {i: (int(h["t0"]), int(h["t1"]), 0) for i, (h, _) in saved.items() if "t0" in h}
        gate = self._echo_gate("L", step)
        for w in iter_windows(self.store, self.meeting_id, "L", self.config.diar_window_s, 0, silence_rms=self.config.silence_rms,
                              cut_on_silence=False, known=known):
            if w.idx in saved:
                header, blob = saved[w.idx]
                if header.get("ms"):
                    v = np.frombuffer(blob, dtype="<f4").astype(np.float32) * header["ms"]
                    acc = v if acc is None else acc + v
                    total += int(header["ms"])
                continue
            self._between_windows()
            hook = self.window_hook()
            src = gate.clean(w) if gate is not None else w
            t0 = time.perf_counter()
            vec, ms = self._embed_runs(src, embedder, hook=hook)
            timing.wall_s += time.perf_counter() - t0 - hook.paused_s
            timing.speech_s += ms / 1000
            self.store.jobs.put_artifact(self.job_id, EMBED_L_ARTIFACT, w.idx,
                                         pack_artifact({"ms": ms, "t0": w.t0_ms, "t1": w.t1_ms}, vec.tobytes() if ms else b""))
            if gate is not None:
                gate.commit()
            if ms:
                acc = vec * ms if acc is None else acc + vec * ms
                total += ms
        if total and acc is not None and np.any(acc):
            self.store.profiles.upsert_auto_embedding(int(self.me["id"]), embedder.model, normalize(acc), self.meeting_id,
                                                      self.meeting.get("platform"))

    def _embed_runs(self, w: AudioWindow, embedder: Any, min_run_ms: int = 1500, limit: int = 20,
                    hook: Callable[[], None] | None = None) -> tuple[np.ndarray, int]:
        """Trechos contíguos com fala (RMS por quadro) do canal L, os mais longos primeiro; `hook` a cada 10 trechos."""
        if not w.has_speech:
            return np.zeros(0, np.float32), 0
        frame = max(1, int(w.sample_rate * 20 / 1000))
        loud = frame_rms(w.samples, w.sample_rate) > self.config.silence_rms
        runs: list[tuple[int, int]] = []
        start = -1
        for i, v in enumerate([*loud.tolist(), False]):
            if v and start < 0:
                start = i
            elif not v and start >= 0:
                runs.append((start, i))
                start = -1
        runs = [(a, b) for a, b in runs if (b - a) * 20 >= min_run_ms]
        runs.sort(key=lambda r: r[0] - r[1])
        acc: np.ndarray | None = None
        total = 0
        for i, (a, b) in enumerate(runs[:limit]):
            if hook is not None and i and i % HOOK_EVERY_TURNS == 0:
                hook()
            ms = (b - a) * 20
            v = normalize(embedder.embed(w.samples[a * frame:b * frame], w.sample_rate)) * ms
            acc = v if acc is None else acc + v
            total += ms
        return (normalize(acc) if acc is not None and total else np.zeros(0, np.float32)), total

    def _stitch_or_load(self, channel: str, windows: list[DiarizationWindow]) -> tuple[tuple[Turn, ...], dict[str, np.ndarray], str | None]:
        prefix = "" if channel == "R" else f"{channel}/"
        art_idx = 0 if channel == "R" else 1
        raw = self.store.jobs.get_artifact(self.job_id, STITCH_ARTIFACT, art_idx)
        if raw is not None:
            header, _ = unpack_artifact(raw)
            turns = tuple(Turn(int(a), int(b), str(c)) for a, b, c in header["turns"])
            centroids = {k: np.asarray(v, np.float32) for k, v in header.get("centroids", {}).items()}
            return turns, centroids, header.get("model")
        local_turns, overlaps, mapping = stitch(windows)
        acc: dict[str, np.ndarray] = {}
        model = next((w.model for w in windows if w.model), None)
        for w in windows:
            if not w.embeddings:
                continue
            for label, vec in w.embeddings.items():
                g = prefix + mapping[w.idx, label]
                ms = sum(t.duration_ms for t in w.turns if t.speaker == label)
                acc[g] = acc.get(g, np.zeros_like(vec)) + normalize(vec) * ms
        centroids = {g: normalize(v) for g, v in acc.items() if np.any(v)}
        turns = tuple(Turn(t.start_ms, t.end_ms, prefix + t.speaker) for t in local_turns)
        self.store.jobs.put_artifact(self.job_id, STITCH_ARTIFACT, art_idx, pack_artifact(
            {"turns": [(t.start_ms, t.end_ms, t.speaker) for t in turns], "overlap": list(overlaps),
             "centroids": {k: v.tolist() for k, v in centroids.items()}, "model": model}))
        return turns, centroids, model

    def _match(self, channel: str, windows: list[DiarizationWindow]) -> tuple[tuple[Turn, ...], dict[str, int], list[ClusterRow]]:
        """Costura, centroides globais, casamento com os perfis e gravação dos clusters (a revisão abre aqui)."""
        self._begin_step(JobStep.MATCH, 1.0)
        turns, centroids, model = self._stitch_or_load(channel, windows)
        existing = [c for c in self.store.segments.list_clusters(self.meeting_id, self.job_id) if c["channel"] == channel]
        if existing:
            return turns, {str(c["cluster"]): int(c["id"]) for c in existing}, existing
        data = cluster_data(turns, {k: [v] for k, v in centroids.items()})
        model = model or self.deps.embedder().model
        profiles = self._profile_refs(model)
        expected = expected_names(self.meeting.get("expected_participants"))
        matcher = ProfileMatcher(self.config.threshold, self.config.margin, expected=expected,
                                 expected_ids=expected_person_ids(self.meeting.get("expected_people_json")))
        results = {r.label: r for r in matcher.match(data, profiles)}
        rows = [ClusterInsert(self.meeting_id, self.job_id, channel, c.label, c.speech_ms, c.centroid, model, results[c.label].status,
                              results[c.label].person_id, results[c.label].similarity, results[c.label].margin) for c in data]
        ids = self.store.segments.insert_clusters(rows)
        log.info("job %s canal %s: %d clusters (%s)", self.job_id, channel,
                 len(rows), ", ".join(f"{r.cluster}={r.status}" for r in rows))
        return turns, ids, [c for c in self.store.segments.list_clusters(self.meeting_id, self.job_id) if c["channel"] == channel]

    def _profile_refs(self, model: str) -> list[ProfileRef]:
        return load_profile_refs(self.store, model, ref_cos=self.config.ref_cos, max_refs=self.config.max_refs)

    def _transcribe(self, channel: str, step: JobStep) -> list[TranscriptWindow]:
        self._begin_step(step)
        saved = {idx: decode_transcript(self.store.jobs.get_artifact(self.job_id, step, idx) or b"")
                 for idx in sorted(self.store.jobs.artifact_indexes(self.job_id, step))}
        known = {i: (tw.t0_ms, tw.t1_ms, tw.overlap_ms) for i, tw in saved.items()}
        out: list[TranscriptWindow] = []
        total_ms = max(1, int(self.meeting.get("duration_ms") or 1))
        previous: tuple[Word, ...] = ()
        gate = self._echo_gate(channel, step)
        for w in iter_windows(self.store, self.meeting_id, channel, self.config.whisper_window_s, self.config.whisper_overlap_s,
                              silence_rms=self.config.silence_rms, cut_on_silence=True, known=known):
            if w.idx in saved:
                tw = saved[w.idx]
                out.append(tw)
                previous = tw.words
                continue
            self._between_windows()
            src = gate.clean(w) if gate is not None else w
            if not src.has_speech:
                tw = TranscriptWindow(w.idx, w.t0_ms, w.t1_ms, (), overlap_ms=w.overlap_ms)
            else:
                transcriber = self.deps.transcriber()
                prompt = self._build_window_prompt(previous)
                hook = self.window_hook()
                t0 = time.perf_counter()
                tw = transcriber.transcribe(src, language=self.language, initial_prompt=prompt, on_segment=hook)
                timing = self._timing(step, transcriber.name, getattr(transcriber, "prompt_version", ""))
                timing.wall_s += time.perf_counter() - t0 - hook.paused_s
                timing.audio_s += w.duration_ms / 1000
                timing.speech_s += tw.speech_ms / 1000
                previous = tw.words
            self.store.jobs.put_artifact(self.job_id, step, w.idx, encode_transcript(tw))
            if gate is not None:
                gate.commit()
            out.append(tw)
            self._progress(step, w.t1_ms / total_ms)
        self._end_step(step)
        return out

    def _segments(self, transcripts: dict[str, list[TranscriptWindow]],
                  clusters: dict[str, tuple[tuple[Turn, ...], dict[str, int], list[ClusterRow]]],
                  unknown: frozenset[str] = frozenset()) -> None:
        step = JobStep.SEGMENTS
        self._begin_step(step)
        t0 = time.perf_counter()
        segmenter = Segmenter()
        rows: list[SegmentInsert] = []
        people = {int(p["id"]): p for p in self.store.people.list_people()}
        for channel, windows in transcripts.items():
            words = merge_words(windows)
            if channel in clusters:
                turns, ids, _crows = clusters[channel]
                attribution = Attribution.PYANNOTE
            elif channel in unknown:
                turns, ids, attribution = (), {}, Attribution.CHANNEL
            else:
                ids = self._user_cluster(words)
                duration = int(self.meeting.get("duration_ms") or 0)
                end = max(duration, words[-1].end_ms) if words else duration
                turns, attribution = (Turn(0, end, USER_CLUSTER),), Attribution.CHANNEL
            by_id = {int(c["id"]): c for c in self.store.segments.list_clusters(self.meeting_id, self.job_id) if c["channel"] == channel}
            if not words:
                continue
            for d in segmenter.run(words, turns):
                cid = ids.get(d.label) if d.label else None
                crow = by_id.get(cid) if cid is not None else None
                person = (resolve_person(crow, by_id)
                          if crow is not None and str(crow["status"]) in (ClusterStatus.AUTO, ClusterStatus.CONFIRMED) else None)
                role = str(people[person].get("role") or "") or None if person in people else None
                sim = crow.get("similarity") if crow is not None else None
                conf = float(sim) if sim is not None else d.confidence
                words_json = json.dumps([(w.start_ms, w.end_ms, w.text, round(w.prob, 3)) for w in d.words], ensure_ascii=False,
                                        default=json_default)
                rows.append(SegmentInsert(self.meeting_id, self.job_id, channel, d.start_ms, d.end_ms, d.text, str(attribution),
                                          str(SegmentSource.FINAL), d.label, cid, person, role, conf, words_json))
        rows.sort(key=lambda r: (r.t_start_ms, r.channel))
        with self.store.transaction():
            self.store.segments.delete_segments(self.meeting_id, self.job_id)
            n = self.store.segments.insert_segments(rows)
        self._timing(step).wall_s += time.perf_counter() - t0
        log.info("job %s: %d segmentos", self.job_id, n)
        self._end_step(step)

    def _user_cluster(self, words: Sequence[Word]) -> dict[str, int]:
        existing = [c for c in self.store.segments.list_clusters(self.meeting_id, self.job_id) if c["channel"] == "L"]
        if existing:
            return {str(c["cluster"]): int(c["id"]) for c in existing}
        speech = sum(w.end_ms - w.start_ms for w in words)
        me_id = int(self.me["id"]) if self.me else None
        return self.store.segments.insert_clusters([ClusterInsert(self.meeting_id, self.job_id, "L", USER_CLUSTER, speech, None, None,
                                                                  ClusterStatus.CONFIRMED if me_id else ClusterStatus.UNNAMED, me_id)])

    @staticmethod
    def _match_cluster_pairs(old: list[ClusterRow], new: list[ClusterRow]) -> dict[int, int]:
        pairs: dict[int, int] = {}
        for channel in {str(c["channel"]) for c in old}:
            o = [c for c in old if c["channel"] == channel and c["centroid"].size]
            n = [c for c in new if c["channel"] == channel and c["centroid"].size and c.get("model") in {x.get("model") for x in o}]
            if o and n:
                s = np.stack([normalize(c["centroid"]) for c in o]) @ np.stack([normalize(c["centroid"]) for c in n]).T
                for i, j in zip(*linear_sum_assignment(s, maximize=True), strict=True):
                    if s[i, j] >= TRANSPORT_MIN_COS:
                        pairs[int(o[i]["id"])] = int(n[j]["id"])
            for oc in (c for c in old if c["channel"] == channel and not c["centroid"].size):
                match = next((c for c in new if c["channel"] == channel and c["cluster"] == oc["cluster"]), None)
                if match is not None:
                    pairs[int(oc["id"])] = int(match["id"])
        return pairs

    def _transport_decisions(self, old: list[ClusterRow]) -> None:
        """Decisões humanas dos clusters antigos (pessoa, status, mesclas) para os novos por cosseno entre centroides do
        mesmo modelo e canal; F6.19: recalcula e aplica `set_segments_person` (incluindo limpeza em `ignorado`/mescla sem nome)."""
        new = self.store.segments.list_clusters(self.meeting_id, self.job_id)
        decided = [c for c in old
                   if str(c["status"]) in (ClusterStatus.CONFIRMED, ClusterStatus.IGNORED) or c.get("merged_into") is not None]
        pairs = self._match_cluster_pairs(old, new)
        people = {int(p["id"]): p for p in self.store.people.list_people()}
        new_by_id = {int(c["id"]): c for c in new}
        old_by_id = {int(c["id"]): c for c in old}
        touched: list[int] = []
        for oc in decided:
            nid = pairs.get(int(oc["id"]))
            if nid is None:
                self.store.add_revision("meeting", self.meeting_id, "transporte", f"{oc['cluster']}:{oc['status']}:{oc.get('person_id')}",
                                        None, "sistema")
                continue
            nc = new_by_id[nid]
            if str(nc["status"]) in (ClusterStatus.CONFIRMED, ClusterStatus.IGNORED) or nc.get("merged_into") is not None:
                if (str(nc["status"]), nc.get("person_id")) != (str(oc["status"]), oc.get("person_id")):
                    self.store.add_revision("cluster", nid, "transporte_conflito", f"{oc['status']}:{oc.get('person_id')}",
                                            f"{nc['status']}:{nc.get('person_id')}", "sistema")
                continue
            mi = oc.get("merged_into")
            merged = pairs.get(int(mi)) if mi is not None else None
            if mi is not None and merged is None:
                target = old_by_id.get(int(mi), {}).get("cluster", mi)
                self.store.add_revision("cluster", nid, "transporte_mescla", f"{oc['cluster']}->{target}", None, "sistema")
            new_pid = None if str(oc["status"]) == ClusterStatus.IGNORED else oc.get("person_id")
            self.store.segments.update_cluster(nid, person_id=new_pid, status=str(oc["status"]), merged_into=merged)
            touched.append(nid)
        if touched:
            updated = {int(c["id"]): c for c in self.store.segments.list_clusters(self.meeting_id, self.job_id)}
            for nid in touched:
                pid = resolve_person(updated[nid], updated)
                role = (str(people.get(pid, {}).get("role") or "") or None) if pid is not None else None
                self.store.segments.set_segments_person(self.meeting_id, nid, pid, role)
        moved = sum(1 for c in decided if int(c["id"]) in pairs)
        log.info("job %s: %d decisão(ões) transportada(s) de %d", self.job_id, moved, len(decided))

    @staticmethod
    def _artifact_idx(channel: str, idx: int) -> int:
        return idx if channel == "R" else 100_000 + idx
