"""F5.11 L5 (A-32): o gravador guarda no evento `stop` quanto tempo cada canal teve som (`signal_ms`)."""
from __future__ import annotations

from listener.model import EventType


def test_the_stop_event_keeps_how_long_each_channel_had_sound(platform, store, recorder_factory):
    rec = recorder_factory()
    rec.start()
    platform.streams[-1].amplitude = 0.0                               # a saída sem som: o driver entrega zeros
    platform.pump(1.3)
    stats = rec.stop()
    assert stats["signal_ms"]["R"] == 0 and 1100 <= stats["signal_ms"]["L"] <= 1300
    stop = next(e for e in reversed(store.list_events(rec.meeting_id)) if e["type"] == EventType.STOP)
    assert stop["data"]["signal_ms"] == stats["signal_ms"]
    muted = recorder_factory()
    muted.start()
    muted.set_muted(True)                                              # mudo não conta como som
    platform.pump(0.5)
    assert muted.stop()["signal_ms"]["L"] == 0
