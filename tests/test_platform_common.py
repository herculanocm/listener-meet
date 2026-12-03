import sys
from pathlib import Path

import pytest

from listener.config import bootstrap
from listener.platform.base import text_scale_from_percent
from listener.platform.common.hotkeys import parse_combo, to_pynput, validate_combo
from listener.platform.common.paths import synced_folder_name


def test_hotkey_conversion():
    assert to_pynput("ctrl+shift+r") == "<ctrl>+<shift>+r"
    assert to_pynput("Ctrl + Alt + F9") == "<ctrl>+<alt>+<f9>"
    assert to_pynput("win+m") == "<cmd>+m"
    assert to_pynput("ctrl+alt+space") == "<ctrl>+<alt>+<space>"


def test_common_grammar_is_the_same_everywhere():
    assert parse_combo("ctrl+alt+shift+r") == ({"ctrl", "alt", "shift"}, "r")
    assert parse_combo("f12") == (frozenset(), "f12")
    assert validate_combo("ctrl+alt+shift+m") is None
    for bad in ("", "ctrl+", "r", "ctrl+r+s", "ctrl+hiper", "ctrl+ç", "shift+f25"):
        assert validate_combo(bad)                       # mesma recusa no Windows e no pynput
    with pytest.raises(ValueError):
        to_pynput("ctrl+ç")


def test_synced_folder_detection():
    assert synced_folder_name(Path("C:/Users/x/OneDrive - Empresa/docs")) == "OneDrive"
    assert synced_folder_name(Path("/home/x/Dropbox/app")) == "Dropbox"
    assert synced_folder_name(Path("/home/x/.local/share/listener-meet")) is None


def test_bootstrap_pointer_roundtrip(tmp_path):
    cfg = tmp_path / "cfg"
    assert bootstrap.read_db_dir(cfg) is None
    p = bootstrap.write_db_dir(cfg, tmp_path / "db")
    assert p.exists() and bootstrap.read_db_dir(cfg) == tmp_path / "db"


def test_pick_device_prefers_stable_id_then_exact_name_and_ignores_old_indexes():
    from listener.platform.base import AudioDevice, pick_device

    intel = "Grupo de microfones (Tecnologia Intel Smart Sound)"
    devs = [AudioDevice("{0.0.1.00000000}.{aaa}", "Headset USB", "WASAPI", 1, 48000, index=3),
            AudioDevice(f"name:{intel}", intel, "WASAPI", 2, 48000, index=9)]
    assert pick_device(devs, "{0.0.1.00000000}.{aaa}", "outro nome") is devs[0]
    assert pick_device(devs, "9", "Headset USB") is devs[0]                 # índice antigo é ignorado; o nome resolve
    assert pick_device(devs, None, intel) is devs[1]
    assert pick_device(devs, None, "Grupo de microfones (Tecnologia Int") is None   # F5.9 (item 5): o nome cortado da era F1 não casa
    assert pick_device(devs, "{0.0.1.00000000}.{zzz}", "Webcam") is None


@pytest.mark.parametrize(("value", "scale"), [(100, 1.0), (150, 1.5), (225, 2.25), (90, 1.0), (300, 2.25), ("150", 1.0),
                                              (None, 1.0), (True, 1.0)])
def test_text_scale_from_the_system_percent(value, scale):
    assert text_scale_from_percent(value) == pytest.approx(scale)


@pytest.mark.skipif(sys.platform != "win32", reason="o registro só existe no Windows")
def test_win32_text_scale_comes_from_the_system():
    from listener.platform.win32.platform import Win32Platform

    assert 1.0 <= Win32Platform().text_scale() <= 2.25


@pytest.mark.skipif(sys.platform != "win32", reason="SetWindowDisplayAffinity só existe no Windows")
def test_win32_capture_exclusion_refuses_an_invalid_window_without_raising():
    from listener.platform.win32.platform import Win32Platform

    assert Win32Platform().exclude_from_capture(0) is False
