"""Alarm tab: rule editing, upload validation, and persistence helpers."""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton

from app.alarms import AlarmRule, AlarmSettings, AlarmStore
from app.profiles import ProfileStore
from app.setup import SetupWindow


def test_upload_validation_rejects_unsafe_extension_and_large_file(tmp_path):
    window = SetupWindow.__new__(SetupWindow)

    unsafe = tmp_path / "evil.exe"
    unsafe.write_bytes(b"x")
    assert window._validate_audio_upload(unsafe) is None

    big = tmp_path / "big.mp3"
    big.write_bytes(b"x" * (2 * 1024 * 1024 + 1))
    assert window._validate_audio_upload(big) is None

    good = tmp_path / "clip.mp3"
    good.write_bytes(b"mp3")
    assert window._validate_audio_upload(good) == good


def test_saving_alarm_settings_does_not_open_dashboard(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    saved = []
    applied = []
    monkeypatch.setattr(AlarmStore, "load", lambda _self: AlarmStore.default())
    monkeypatch.setattr(AlarmStore, "save", lambda _self, settings: saved.append(settings))
    window = SetupWindow(ProfileStore(str(tmp_path / "routers.json")))
    window.settings_applied.connect(applied.append)
    window.ping_enabled_check.setChecked(False)

    window.btn_apply_alarms.click()

    assert len(saved) == 1
    assert saved[0].ping_warning_enabled is False
    assert applied == []
    assert "berhasil disimpan" in window.status_label.text()


def test_upload_copies_audio_into_user_data(monkeypatch, tmp_path):
    from app import setup as setup_module

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    source = tmp_path / "clip.wav"
    source.write_bytes(b"wave")
    monkeypatch.setattr(
        setup_module.QFileDialog,
        "getOpenFileName",
        lambda *args, **kwargs: (str(source), ""),
    )
    window = SetupWindow.__new__(SetupWindow)
    window._build_alarm_tab_widgets()

    assert window._browse_audio() == source
    assert window.audio_source_edit.text() == str(source)
    assert window.btn_upload_audio.isEnabled()
    choice = window._upload_audio()

    assert choice and choice.startswith("custom:alarms/") and choice.endswith(".wav")
    assert not os.path.isabs(choice)
    relative = choice.split(":", 1)[1]
    assert (tmp_path / "MikroTik-Realtime-Monitor" / relative).read_bytes() == b"wave"
    assert window.audio_list.currentItem().data(Qt.UserRole) == choice
    assert not window.btn_upload_audio.isEnabled()
    assert window.alarm_rules_table.cellWidget(0, 2).currentText() != choice
    settings = window._collect_alarm_settings()
    assert settings.log_rules[0].sound == "bundled:assets/Sounds/audio-alarm.mp3"
    assert settings.ping_warning_sound == "bundled:assets/Sounds/warning.mp3"


def test_sound_choices_include_audio_files_from_sounds_folder(monkeypatch, tmp_path):
    from app import setup as setup_module

    sounds = tmp_path / "Sounds"
    sounds.mkdir()
    (sounds / "new-alarm.ogg").write_bytes(b"ogg")
    (sounds / "ignore.txt").write_text("not audio", encoding="utf-8")
    monkeypatch.setattr(setup_module, "resource_path", lambda _: sounds)
    window = SetupWindow.__new__(SetupWindow)

    choices = window._sound_choices()

    assert "bundled:assets/Sounds/new-alarm.ogg" in choices
    assert not any(choice.endswith("ignore.txt") for choice in choices)


def test_alarm_test_button_uses_the_uploaded_custom_sound(monkeypatch):
    from app import ui as ui_module

    app = QApplication.instance() or QApplication([])
    window = SetupWindow.__new__(SetupWindow)
    window._build_alarm_tab_widgets()
    choice = "custom:alarms/uploaded.mp3"
    combo = window.alarm_rules_table.cellWidget(0, 2)
    window._set_combo_value(combo, choice)
    played = []
    monkeypatch.setattr(ui_module, "_play_sound", lambda sound: played.append(sound))

    window._test_alarm_rule(0)

    assert played == [choice]


def test_uploaded_audio_can_be_deleted_if_not_assigned(monkeypatch, tmp_path):
    from app import setup as setup_module

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    audio_dir = tmp_path / "MikroTik-Realtime-Monitor" / "alarms"
    audio_dir.mkdir(parents=True)
    audio = audio_dir / "unused.mp3"
    audio.write_bytes(b"mp3")
    window = SetupWindow.__new__(SetupWindow)
    window._build_alarm_tab_widgets()
    choice = "custom:alarms/unused.mp3"
    window._refresh_audio_list(choice)
    monkeypatch.setattr(
        setup_module.QMessageBox,
        "question",
        lambda *args, **kwargs: setup_module.QMessageBox.Yes,
    )

    assert window.btn_delete_audio.isEnabled()
    assert window._delete_selected_audio()
    assert not audio.exists()
    assert window.audio_list.findItems("unused.mp3  ·  Unggahan", Qt.MatchExactly) == []


def test_assigned_uploaded_audio_cannot_be_deleted(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    audio_dir = tmp_path / "MikroTik-Realtime-Monitor" / "alarms"
    audio_dir.mkdir(parents=True)
    audio = audio_dir / "assigned.mp3"
    audio.write_bytes(b"mp3")
    window = SetupWindow.__new__(SetupWindow)
    window._build_alarm_tab_widgets()
    choice = "custom:alarms/assigned.mp3"
    status_messages = []
    window._set_status = lambda text, *_args: status_messages.append(text)
    window._set_combo_value(window.alarm_rules_table.cellWidget(0, 2), choice)
    window._refresh_audio_list(choice)

    assert not window._delete_selected_audio()
    assert audio.exists()
    assert any("sedang dipakai" in message for message in status_messages)


def test_alarm_rule_test_button_is_compact_and_matches_ping_sound_style():
    from app.ui import scaled_qss

    app = QApplication.instance() or QApplication([])
    window = SetupWindow.__new__(SetupWindow)
    window._build_alarm_tab_widgets()
    window._alarm_tab_owner.setStyleSheet(scaled_qss())
    window._alarm_tab_owner.resize(1000, 600)
    window._alarm_tab_owner.show()
    app.processEvents()
    test_cell = window.alarm_rules_table.cellWidget(0, 4)
    button = test_cell.findChild(QPushButton)

    assert button is not None
    assert button.text() == "Uji"
    assert button.width() < window.btn_test_ping_sound.width()
    assert button.height() < window.btn_test_ping_sound.height()
    assert not button.icon().isNull()
    assert window.alarm_rules_table.rowHeight(0) >= button.height()
    assert test_cell.height() >= button.height() + 2
    assert button.width() <= window.alarm_rules_table.columnWidth(4)
    assert window.audio_list.minimumHeight() == 116
    assert window.audio_list.maximumHeight() > 116


def test_audio_ping_and_log_rules_use_two_columns():
    app = QApplication.instance() or QApplication([])
    window = SetupWindow.__new__(SetupWindow)
    window._build_alarm_tab_widgets()
    root_layout = window._alarm_tab_owner.layout()
    columns = root_layout.itemAt(0).layout()
    audio_column = columns.itemAt(0).layout()
    rules_column = columns.itemAt(1).layout()
    rule_actions = rules_column.itemAt(2).layout()

    assert audio_column.itemAt(0).widget() is window.audio_group
    assert audio_column.itemAt(1).widget() is window.ping_group
    assert rules_column.itemAt(0).widget().text().startswith("Aturan log")
    assert rules_column.itemAt(1).widget() is window.alarm_rules_table
    assert rule_actions.itemAt(0).widget() is window.btn_add_rule
    assert rule_actions.itemAt(1).widget() is window.btn_remove_rule
    assert rule_actions.itemAt(2).widget() is window.btn_apply_alarms
    assert rule_actions.itemAt(3).spacerItem() is not None
    assert columns.stretch(0) == 2
    assert columns.stretch(1) == 3
    assert root_layout.count() == 1


def test_ping_warning_panel_can_test_its_selected_sound(monkeypatch):
    from app import ui as ui_module
    from app import setup as setup_module

    app = QApplication.instance() or QApplication([])
    window = SetupWindow.__new__(SetupWindow)
    window._build_alarm_tab_widgets()
    monkeypatch.setattr(setup_module.QTimer, "singleShot", lambda *_args: None)
    choice = "custom:alarms/ping-warning.mp3"
    window._set_combo_value(window.ping_sound_combo, choice)
    played = []
    monkeypatch.setattr(
        ui_module,
        "_play_sound",
        lambda sound, holder="_alarm_player": played.append((sound, holder)) or True,
    )

    window.btn_test_ping_sound.click()

    assert played == [(choice, "_warning_player")]


def test_alarm_table_round_trip_preserves_rules_and_ping_sound():
    app = QApplication.instance() or QApplication([])
    window = SetupWindow.__new__(SetupWindow)
    window._build_alarm_tab_widgets()

    settings = AlarmSettings(
        log_rules=[
            AlarmRule(id="radius", phrase="radius down", sound="bundled:assets/warning.mp3", cooldown_s=15),
            AlarmRule(id="custom", phrase="link flap", sound="custom:alarms/flap.mp3", enabled=False),
        ],
        ping_warning_enabled=False,
        ping_warning_sound="custom:alarms/dns.mp3",
    )
    window._load_alarm_settings(settings)
    collected = window._collect_alarm_settings()

    assert [(r.phrase, r.sound, r.cooldown_s, r.enabled) for r in collected.log_rules] == [
        ("radius down", "bundled:assets/warning.mp3", 15.0, True),
        ("link flap", "custom:alarms/flap.mp3", 3.0, False),
    ]
    assert collected.ping_warning_enabled is False
    assert collected.ping_warning_sound == "custom:alarms/dns.mp3"
