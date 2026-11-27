"""Reexportação compatível das regras puras de detecção (`listener/detect/call_rules.py`) para a UI legada."""
from __future__ import annotations

from ..detect.call_rules import (END_READS, END_S, EPISODE, FRIENDLY_NAMES, GRACE_S, HOUR_S, KIND_OTHER, LISTEN_S,
                                 MODE_ARMING, MODE_IDLE, MODE_SLOW, MODE_STOPPED, OTHER_S, PER_HOUR, REMIND_S,
                                 SECONDS_RANGE, SOUND_MIN, SOUND_WINDOW_S, CallRules, ClosePrompt, EpisodeEnded,
                                 Event, Params, Pending, Prompt, State, app_name, default_apps, rule_for)

__all__ = [
    "END_READS", "END_S", "EPISODE", "FRIENDLY_NAMES", "GRACE_S", "HOUR_S", "KIND_OTHER", "LISTEN_S", "MODE_ARMING",
    "MODE_IDLE", "MODE_SLOW", "MODE_STOPPED", "OTHER_S", "PER_HOUR", "REMIND_S", "SECONDS_RANGE", "SOUND_MIN",
    "SOUND_WINDOW_S", "CallRules", "ClosePrompt", "EpisodeEnded", "Event", "Params", "Pending", "Prompt", "State",
    "app_name", "default_apps", "rule_for",
]
