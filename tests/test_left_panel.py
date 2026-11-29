"""Left-panel widgets: log rows and latency rows with missing samples."""

import os
import threading
import time
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication

import app.ui as ui_module
from app.alarms import AlarmRule, AlarmSettings, DEFAULT_ALARM_SOUND, rule_matches
from app.collector import MonitorState
from app.config import ApiConfig, AppConfig
from app.ping import PingStats
from app.routeros_api import ActiveUser, ApiReading, RouterOsApi
from app.ui import (
    LogDetailWindow,
    MonitorWindow,
    PingRow,
    UserDetailPanel,
    _filter_logs,
    _format_log_entry,
    _full_log_line,
    _short_log_time,
)


def test_log_entry_uses_short_time_and_elides_long_messages():
    line = _format_log_entry({
        "time": "09:12:04",
        "topics": "system,info",
        "message": "link up",
    })
    assert line.startswith("09:12")
    assert "system,info" in line
    assert line.endswith("link up")

    long_line = _format_log_entry({
        "time": "09:12:04",
        "topics": "pppoe,info",
        "message": "x" * 120,
    }, max_message=20)
    assert "…" in long_line
    assert len(long_line) < 80


def test_short_log_time_drops_seconds_and_shortens_date():
    assert _short_log_time("09:12:04") == "09:12"
    assert _short_log_time("2026-11-26 09:12:04") == "11-26 09:12"
    assert _short_log_time("") == "--:--"


def test_detail_window_keeps_full_time_and_message():
    app = QApplication.instance() or QApplication([])
    window = LogDetailWindow()
    window.set_logs([{
        "time": "2026-11-26 09:12:04",
        "topics": "system,info",
        "message": "a very long log message that must stay intact",
    }])
    assert window.table.rowCount() == 1
    assert window.table.item(0, 0).text() == "2026-11-26 09:12:04"
    assert window.table.item(0, 2).text().endswith("must stay intact")
    assert window.log_count_label.text() == "1 entries"


def test_ping_row_handles_no_samples_yet():
    app = QApplication.instance() or QApplication([])
    row = PingRow(SimpleNamespace(name="Google DNS", host="8.8.8.8"))

    row.update_stats(PingStats("Google DNS", "8.8.8.8", None, None, 0, None))

    assert row.avg_label.text() == "--"
    assert row.loss_label.text() == "loss --"


def test_full_log_line_is_copy_ready():
    line = _full_log_line({
        "time": "2026-11-26 09:12:04",
        "topics": "system,info",
        "message": "user admin logged in",
    })
    assert line == "2026-11-26 09:12:04\tsystem,info\tuser admin logged in"


def test_radius_rule_matches_only_that_message():
    rule = AlarmRule(id="radius", phrase="radius server is not responding")

    assert rule_matches({"message": "RADIUS server is not responding"}, rule)
    assert rule_matches({"message": "radius server is not responding now"}, rule)
    assert not rule_matches({"message": "RADIUS server replied"}, rule)
    assert not rule_matches({}, rule)


def test_detail_filter_searches_message_case_insensitively():
    logs = [
        {"message": "user admin logged in"},
        {"message": "RADIUS server is not responding"},
        {"message": "RADIUS authentication ok"},
    ]
    assert _filter_logs(logs, "radius") == [logs[1], logs[2]]
    assert _filter_logs(logs, "") == logs


def test_newest_log_appears_first_in_compact_list():
    app = QApplication.instance() or QApplication([])
    config = AppConfig()
    state = MonitorState(config)
    window = MonitorWindow(config, state)
    state.set_logs([
        {"time": "09:12:04", "topics": "system", "message": "oldest"},
        {"time": "09:13:04", "topics": "system", "message": "newest"},
    ])

    window._update_logs(state.snapshot())

    assert window.logs_list.item(0).text().endswith("newest")
    assert window.logs_list.item(1).text().endswith("oldest")


def test_detail_filter_and_copy_use_full_log_text():
    app = QApplication.instance() or QApplication([])
    window = LogDetailWindow()
    window.set_logs([
        {"time": "09:12:04", "topics": "system", "message": "RADIUS server is not responding"},
        {"time": "09:13:04", "topics": "system", "message": "link up"},
    ])

    window.search_edit.setText("radius")
    assert window.table.rowCount() == 1
    assert window.table.item(0, 2).text() == "RADIUS server is not responding"

    window.table.selectRow(0)
    window.copy_selected()
    assert app.clipboard().text() == "09:12:04\tsystem\tRADIUS server is not responding"


def test_alarm_sounds_once_per_new_radius_log(monkeypatch):
    app = QApplication.instance() or QApplication([])
    calls = []
    monkeypatch.setattr(ui_module, "_play_sound", lambda sound, holder=None: calls.append(sound))
    config = AppConfig()
    state = MonitorState(config)
    window = MonitorWindow(config, state)
    window.alarm_settings = AlarmSettings(log_rules=[
        AlarmRule(
            id="radius",
            phrase="radius server is not responding",
            sound=DEFAULT_ALARM_SOUND,
        )
    ])

    state.set_logs([{"time": "09:12:04", "message": "RADIUS server is not responding"}])
    window._update_logs(state.snapshot())
    window._update_logs(state.snapshot())
    assert calls == [DEFAULT_ALARM_SOUND]

    window.alarm_btn.setChecked(False)
    assert window.alarm_btn.text() == "Alarm off"
    state.set_logs([
        {"time": "09:12:04", "message": "RADIUS server is not responding"},
        {"time": "09:14:04", "message": "RADIUS server is not responding"},
    ])
    window._update_logs(state.snapshot())
    assert len(calls) == 1


def test_swos_log_does_not_fire_log_alarm(monkeypatch):
    app = QApplication.instance() or QApplication([])
    config = AppConfig()
    config.router.device_type = "swos"
    config.router.api.enabled = True
    state = MonitorState(config)
    window = MonitorWindow(config, state)
    window.alarm_settings = AlarmSettings(log_rules=[
        AlarmRule(id="radius", phrase="radius server is not responding"),
    ])
    calls = []
    monkeypatch.setattr(ui_module, "_play_sound", lambda sound, holder=None: calls.append(sound))

    state.set_logs([{"time": "09:12:04", "message": "RADIUS server is not responding"}])
    window._update_logs(state.snapshot())

    assert calls == []


def test_only_first_matching_rule_plays(monkeypatch):
    app = QApplication.instance() or QApplication([])
    config = AppConfig()
    state = MonitorState(config)
    window = MonitorWindow(config, state)
    window.alarm_settings = AlarmSettings(log_rules=[
        AlarmRule(id="first", phrase="link down", sound="bundled:first.mp3"),
        AlarmRule(id="second", phrase="link down", sound="bundled:second.mp3"),
    ])
    calls = []
    monkeypatch.setattr(ui_module, "_play_sound", lambda sound, holder=None: calls.append(sound))

    state.set_logs([{"time": "09:12:04", "message": "link down"}])
    window._update_logs(state.snapshot())

    assert calls == ["bundled:first.mp3"]


def test_users_card_breaks_down_sessions_and_dhcp_usage():
    app = QApplication.instance() or QApplication([])
    config = AppConfig()
    state = MonitorState(config)
    window = MonitorWindow(config, state)
    state.apply_api(ApiReading(
        active_users=60,
        pppoe_users=42,
        hotspot_users=18,
        dhcp_leases=170,
        dhcp_pool_used=170,
        dhcp_pool_size=200,
    ), 1000.0)

    window._refresh()

    assert window.pppoe_value.text() == "42"
    assert window.hotspot_value.text() == "18"
    assert window.dhcp_value.text() == "170 active"
    assert window.dhcp_pct.text() == "85%"
    assert "NEARLY FULL" in window.dhcp_warning.text()
    assert "170/200 IPs" in window.dhcp_warning.text()


def test_users_card_exposes_view_buttons_when_api_is_enabled():
    app = QApplication.instance() or QApplication([])
    config = AppConfig()
    config.router.api.enabled = True
    state = MonitorState(config)
    window = MonitorWindow(config, state)

    assert window.pppoe_view_btn.isEnabled()
    assert window.hotspot_view_btn.isEnabled()
    assert window.pppoe_view_btn.toolTip() == "View PPPoE users"
    assert window.hotspot_view_btn.toolTip() == "View HotSpot users"


def test_view_user_details_stays_in_dashboard_window_and_back_returns(monkeypatch):
    app = QApplication.instance() or QApplication([])
    poll_started = threading.Event()
    release_poll = threading.Event()

    def slow_list_active_users(self, service, **kwargs):
        poll_started.set()
        release_poll.wait(2)
        return []

    monkeypatch.setattr(RouterOsApi, "list_active_users", slow_list_active_users)
    config = AppConfig()
    config.router.api.enabled = True
    window = MonitorWindow(config, MonitorState(config))
    window.show()
    app.processEvents()

    window.pppoe_view_btn.click()
    app.processEvents()
    panel = window._user_detail_panels["pppoe"]

    assert window.page_stack.currentWidget() is panel
    assert panel.window() is window
    assert not panel.isWindow()
    assert panel._poll_worker is not None
    assert panel._poll_worker.isRunning()
    assert poll_started.wait(1)
    poll_worker = panel._poll_worker

    started = time.monotonic()
    panel.back_btn.click()
    app.processEvents()

    assert window.page_stack.currentWidget() is window.dashboard_page
    assert time.monotonic() - started < 0.5
    assert poll_worker.is_stopping
    release_poll.set()
    assert poll_worker.wait(1000)
    app.processEvents()
    assert panel._poll_worker is None
    window.close()


def test_pppoe_poll_displays_sessions_before_loading_interface_stats(monkeypatch):
    session_rows_ready = threading.Event()
    interface_stats_started = threading.Event()
    finish_interface_stats = threading.Event()
    users = [ActiveUser("pppoe", "*1", "client", "10.0.0.1")]

    def list_active_users(self, service, *, include_interface_stats):
        assert include_interface_stats is False
        return users

    def add_interface_counters(self, rows):
        interface_stats_started.set()
        finish_interface_stats.wait(2)
        return [ActiveUser("pppoe", "*1", "client", "10.0.0.1", 200, 300)]

    monkeypatch.setattr(RouterOsApi, "list_active_users", list_active_users)
    monkeypatch.setattr(RouterOsApi, "add_pppoe_interface_counters", add_interface_counters)
    worker = ui_module.ActiveUserPollWorker(
        "192.0.2.1", ApiConfig(enabled=True), "pppoe",
    )
    worker.result.connect(
        lambda rows: session_rows_ready.set() if rows and rows[0].tx_bytes is None else None,
        Qt.DirectConnection,
    )
    worker.start()

    try:
        assert session_rows_ready.wait(1)
        assert interface_stats_started.wait(1)
    finally:
        finish_interface_stats.set()
        worker.stop()
        assert worker.wait(1000)


def test_user_detail_sorts_counters_numerically(monkeypatch):
    app = QApplication.instance() or QApplication([])
    second_poll = threading.Event()
    poll_count = [0]

    def fake_list_active_users(self, service, **kwargs):
        poll_count[0] += 1
        if poll_count[0] >= 2:
            second_poll.set()
        return []

    monkeypatch.setattr(RouterOsApi, "list_active_users", fake_list_active_users)
    window = UserDetailPanel("192.0.2.1", ApiConfig(enabled=True), "pppoe")
    window.set_users([
        ActiveUser("pppoe", "*1", "slow", "10.0.0.1", tx_bytes=200, rx_bytes=300),
        ActiveUser("pppoe", "*2", "fast", "10.0.0.2", tx_bytes=2000, rx_bytes=1000),
    ], now=10.0)
    existing_name_item = window.table.item(0, 0)
    window.set_users([
        ActiveUser("pppoe", "*1", "slow", "10.0.0.1", tx_bytes=300, rx_bytes=500),
        ActiveUser("pppoe", "*2", "fast", "10.0.0.2", tx_bytes=3000, rx_bytes=2000),
    ], now=12.0)
    assert window.table.item(0, 0) is existing_name_item

    window.table.sortItems(5, Qt.AscendingOrder)
    assert window.table.item(0, 0).text() == "slow"
    assert window.table.item(0, 5).text() == "400 bps"
    window.table.sortItems(5, Qt.DescendingOrder)
    assert window.table.item(0, 0).text() == "fast"
    assert window.table.item(0, 5).text() == "4.0 Kbps"
    assert window.table.item(0, 2).text() == "2.9 KiB"
    assert window.table.horizontalHeaderItem(2).text() == "Stats Tx"
    assert window.table.horizontalHeaderItem(3).text() == "Stats Rx"
    assert window.table.horizontalHeaderItem(4).text() == "Rx Rate"
    assert window.table.horizontalHeaderItem(5).text() == "Tx Rate"
    window.show()
    app.processEvents()
    assert second_poll.wait(2.5)
    assert window._poll_worker is not None
    assert window._poll_worker.interval_seconds == 1.0
    assert window._poll_worker.isRunning()
    window.table.selectRow(0)
    assert window.reconnect_btn.isEnabled()
    poll_worker = window._poll_worker
    window.close()
    assert poll_worker.wait(1000)
    app.processEvents()
    assert window._poll_worker is None


def test_user_details_paginate_and_sort_user_names_naturally_for_both_services():
    app = QApplication.instance() or QApplication([])
    for service in ("pppoe", "hotspot"):
        window = UserDetailPanel("192.0.2.1", ApiConfig(enabled=True), service)
        initial = [
            ActiveUser(service, f"*{index}", f"user-{index}", f"10.0.0.{index + 1}", 0, 0)
            for index in range(25)
        ]
        updated = [
            ActiveUser(
                service, f"*{index}", f"user-{index}",
                f"10.0.0.{index + 1}", (index + 1) * 1000, (index + 1) * 500,
            )
            for index in range(25)
        ]
        window.set_users(initial, now=1.0)
        window.set_users(updated, now=2.0)

        assert window.table.rowCount() == 10
        assert window.table.item(0, 0).text() == "user-0"
        assert window.table.item(2, 0).text() == "user-2"
        assert window.table.horizontalHeader().sortIndicatorSection() == 0
        assert window.table.horizontalHeader().sortIndicatorOrder() == Qt.AscendingOrder
        assert [window.page_size_combo.itemText(index) for index in range(3)] == [
            "10", "15", "20",
        ]
        assert not window.previous_page_btn.isEnabled()
        assert window.next_page_btn.isEnabled()

        window.next_page_btn.click()
        assert window.table.rowCount() == 10
        assert window.table.item(0, 0).text() == "user-10"
        assert window.previous_page_btn.isEnabled()
        assert window.page_label.text() == "Showing 11–20 of 25 · Page 2 of 3"

        window.next_page_btn.click()
        assert window.table.rowCount() == 5
        assert window.table.item(0, 0).text() == "user-20"
        assert not window.next_page_btn.isEnabled()
        window.previous_page_btn.click()
        assert window.table.item(0, 0).text() == "user-10"

        window.page_size_combo.setCurrentText("15")
        assert window.table.rowCount() == 15
        assert window.page_label.text() == "Showing 1–15 of 25 · Page 1 of 2"
        window.next_page_btn.click()
        assert window.table.rowCount() == 10

        window.page_size_combo.setCurrentText("20")
        assert window.table.rowCount() == 20
        assert window.page_label.text() == "Showing 1–20 of 25 · Page 1 of 2"
        window.next_page_btn.click()
        assert window.table.rowCount() == 5
        window.close()
        window.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        app.processEvents()


def test_users_card_has_no_warning_when_pool_is_healthy():
    app = QApplication.instance() or QApplication([])
    config = AppConfig()
    state = MonitorState(config)
    window = MonitorWindow(config, state)
    state.apply_api(ApiReading(dhcp_leases=50, dhcp_pool_used=50, dhcp_pool_size=200), 1000.0)

    window._refresh()

    assert window.dhcp_pct.text() == "25%"
    assert window.dhcp_warning.text() == "50/200 IPs"


def test_router_status_and_uptime_are_combined_in_system_widget():
    app = QApplication.instance() or QApplication([])
    config = AppConfig()
    state = MonitorState(config)
    window = MonitorWindow(config, state)

    assert window.header.pill.isHidden()
    assert window.header.uptime_widget.isHidden()
    now = time.monotonic()
    state._mark_ok("snmp", now)
    state._uptime_s = 86_400
    state._uptime_ts = now

    window._refresh()

    assert "ONLINE" in window.system_status.text()
    assert "UPTIME 1d 00:00:00" in window.system_status.text()


def test_logs_card_shows_empty_state_when_api_is_off():
    app = QApplication.instance() or QApplication([])
    config = AppConfig()
    state = MonitorState(config)
    window = MonitorWindow(config, state)

    window._update_logs(state.snapshot())

    assert window.logs_list.count() == 1
    assert window.logs_list.item(0).text() == "API disabled"
    assert window.logs_source_lbl.text() == "off"
