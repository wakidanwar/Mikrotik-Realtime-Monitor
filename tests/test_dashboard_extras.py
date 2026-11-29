"""Extra dashboard controls: single-shot alarm, DNS warning, scale, fullscreen."""

import os
import sys
import types
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget

import app.ui as ui_module
from app.alarms import AlarmSettings, DEFAULT_WARNING_SOUND
from app.collector import MonitorState
from app.config import AppConfig, PingTargetConfig
from app.ping import PingStats
from app.ui import (
    CollapsibleCard,
    MonitorWindow,
    _dns_loss_exceeded,
    clamp_ui_scale,
    scaled_qss,
)


class FakePlayer:
    def __init__(self):
        self.calls = []

    def play(self, path, times=1):
        self.calls.append((path, times))


def test_radius_alarm_plays_once(monkeypatch, tmp_path):
    audio = tmp_path / "audio-alarm.mp3"
    audio.write_bytes(b"mp3")
    requested = []

    def fake_resource_path(rel):
        requested.append(rel)
        return audio

    monkeypatch.setattr(ui_module, "resource_path", fake_resource_path)
    player = FakePlayer()
    monkeypatch.setattr(ui_module, "_alarm_player", player)

    ui_module._play_alarm()

    assert requested == ["assets/Sounds/audio-alarm.mp3"]
    assert player.calls == [(audio, 1)]


def test_warning_alarm_uses_warning_mp3_once(monkeypatch, tmp_path):
    audio = tmp_path / "warning.mp3"
    audio.write_bytes(b"mp3")
    requested = []

    def fake_resource_path(rel):
        requested.append(rel)
        return audio

    monkeypatch.setattr(ui_module, "resource_path", fake_resource_path)
    player = FakePlayer()
    monkeypatch.setattr(ui_module, "_warning_player", player)

    ui_module._play_warning()

    assert requested == ["assets/Sounds/warning.mp3"]
    assert player.calls == [(audio, 1)]


def test_legacy_bundled_audio_path_resolves_from_sounds_folder(monkeypatch, tmp_path):
    audio = tmp_path / "audio-alarm.mp3"
    audio.write_bytes(b"mp3")
    requested = []

    def fake_resource_path(relative):
        requested.append(relative)
        return tmp_path / "missing.mp3" if relative == "assets/audio-alarm.mp3" else audio

    monkeypatch.setattr(ui_module, "resource_path", fake_resource_path)
    player = FakePlayer()
    monkeypatch.setattr(ui_module, "_alarm_player", player)

    ui_module._play_sound("bundled:assets/audio-alarm.mp3")

    assert requested == [
        "assets/audio-alarm.mp3",
        "assets/Sounds/audio-alarm.mp3",
    ]
    assert player.calls == [(audio, 1)]


def test_custom_sound_missing_falls_back_without_error(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(ui_module, "user_path", lambda _: tmp_path / "missing.mp3")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "winsound", types.SimpleNamespace(
        Beep=lambda freq, duration: calls.append((freq, duration)),
    ))
    monkeypatch.setattr(ui_module.QTimer, "singleShot", lambda *args, **kwargs: args[-1]())

    ui_module._play_sound("custom:alarms/missing.mp3")

    assert len(calls) == 1


def test_custom_sound_plays_from_user_data_without_beep(monkeypatch, tmp_path):
    audio = tmp_path / "custom.mp3"
    audio.write_bytes(b"mp3")
    player = FakePlayer()
    monkeypatch.setattr(ui_module, "user_path", lambda relative: audio)
    monkeypatch.setattr(ui_module, "_alarm_player", player)

    ui_module._play_sound("custom:alarms/custom.mp3")

    assert player.calls == [(audio, 1)]


def test_existing_custom_sound_does_not_fall_back_to_beep_without_multimedia(
    monkeypatch, tmp_path
):
    audio = tmp_path / "custom.mp3"
    audio.write_bytes(b"mp3")
    beeps = []
    monkeypatch.setattr(ui_module, "user_path", lambda relative: audio)
    monkeypatch.setattr(ui_module, "QMediaPlayer", None)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(
        sys.modules,
        "winsound",
        types.SimpleNamespace(Beep=lambda *args: beeps.append(args)),
    )
    monkeypatch.setattr(ui_module.QTimer, "singleShot", lambda *args: beeps.append(args))

    assert not ui_module._play_sound("custom:alarms/custom.mp3")
    assert beeps == []


def test_legacy_uploaded_sound_path_plays_from_user_data(monkeypatch, tmp_path):
    audio = tmp_path / "custom.mp3"
    audio.write_bytes(b"mp3")
    player = FakePlayer()
    monkeypatch.setattr(ui_module, "user_path", lambda relative: audio)
    monkeypatch.setattr(ui_module, "_alarm_player", player)

    ui_module._play_sound("alarms/custom.mp3")

    assert player.calls == [(audio, 1)]


def test_ping_warning_settings_control_sound(monkeypatch):
    app = QApplication.instance() or QApplication([])
    config = AppConfig()
    config.ping.targets = [PingTargetConfig(name="DNS", host="8.8.8.8")]
    window = MonitorWindow(config, MonitorState(config))
    played = []
    monkeypatch.setattr(ui_module, "_play_sound", lambda sound, holder=None: played.append(sound))
    window.alarm_settings = AlarmSettings(
        ping_warning_enabled=False,
        ping_warning_sound="custom:alarms/dns.mp3",
    )
    bad = SimpleNamespace(pings=[PingStats("DNS", "8.8.8.8", 10.0, 2.0, 10, 10.0)])

    window._check_dns_warning(bad)
    assert played == []

    window.alarm_settings.ping_warning_enabled = True
    window._check_dns_warning(SimpleNamespace(pings=[]))
    window._check_dns_warning(bad)
    assert played == ["custom:alarms/dns.mp3"]


def test_dns_loss_helper_uses_one_percent_threshold():
    low = PingStats("DNS", "8.8.8.8", 10.0, 0.9, 10, 10.0)
    high = PingStats("DNS2", "1.1.1.1", 10.0, 1.1, 10, 10.0)
    assert _dns_loss_exceeded([low]) is False
    assert _dns_loss_exceeded([low, high]) is True
    assert _dns_loss_exceeded([]) is False


def test_dns_warning_fires_once_until_loss_recovers(monkeypatch):
    app = QApplication.instance() or QApplication([])
    config = AppConfig()
    config.ping.targets = [PingTargetConfig(name="DNS", host="8.8.8.8")]
    window = MonitorWindow(config, MonitorState(config))
    window.alarm_settings = AlarmSettings(ping_warning_sound=DEFAULT_WARNING_SOUND)
    played = []
    monkeypatch.setattr(ui_module, "_play_sound", lambda sound, holder=None: played.append(sound))

    bad = SimpleNamespace(pings=[PingStats("DNS", "8.8.8.8", 10.0, 2.0, 10, 10.0)])
    good = SimpleNamespace(pings=[PingStats("DNS", "8.8.8.8", 10.0, 0.0, 10, 10.0)])

    window._check_dns_warning(bad)
    window._check_dns_warning(bad)
    assert played == [DEFAULT_WARNING_SOUND]

    window._check_dns_warning(good)
    window._check_dns_warning(bad)
    assert len(played) == 2


def test_reenabling_dns_warning_fires_for_ongoing_packet_loss(monkeypatch):
    app = QApplication.instance() or QApplication([])
    config = AppConfig()
    config.ping.targets = [PingTargetConfig(name="DNS", host="8.8.8.8")]
    window = MonitorWindow(config, MonitorState(config))
    window.alarm_settings = AlarmSettings(ping_warning_enabled=False)
    played = []
    monkeypatch.setattr(ui_module, "_play_sound", lambda sound, holder=None: played.append(sound))
    bad = SimpleNamespace(pings=[PingStats("DNS", "8.8.8.8", 10.0, 2.0, 10, 10.0)])

    window._check_dns_warning(bad)
    assert played == []

    window.alarm_settings.ping_warning_enabled = True
    window._check_dns_warning(bad)
    window._check_dns_warning(bad)
    assert played == [DEFAULT_WARNING_SOUND]


def test_ui_scale_is_clamped_between_75_and_125():
    assert clamp_ui_scale(50) == 75
    assert clamp_ui_scale(200) == 125
    assert clamp_ui_scale(100) == 100


def test_scaled_qss_changes_pixel_values():
    assert "11px" in ui_module.QSS
    assert "11px" not in scaled_qss(1.25)
    assert round(11 * 1.25) == 14


def test_header_exposes_fullscreen_and_scale_controls():
    app = QApplication.instance() or QApplication([])
    window = MonitorWindow(AppConfig(), MonitorState(AppConfig()))
    assert window.header.fullscreen_btn is not None
    assert window.header.scale_btn.text() == "100%"


def test_collapse_button_has_arrow_icon():
    app = QApplication.instance() or QApplication([])
    card = CollapsibleCard("system", "System", "detail", "fa5s.microchip", QWidget())
    assert not card.toggle_btn.icon().isNull()
