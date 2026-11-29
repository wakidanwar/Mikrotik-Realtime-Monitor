"""PPPoE/HotSpot split and DHCP pool utilisation from the RouterOS API."""

import threading

from app.collector import MonitorState, SnmpCollector, SYS_UPTIME, _Plan
from app.config import ApiConfig, AppConfig
from app.metrics import count_ip_ranges
from app.routeros_api import ActiveUser, ApiReading, RouterOsApi


class FakeApi:
    def __init__(self, rows):
        self._rows = rows

    def path(self, *parts):
        return FakePath(self._rows.get(parts, []), parts)


class FakePath:
    def __init__(self, rows, parts):
        self._rows = rows
        self._parts = parts

    def __iter__(self):
        return iter(self._rows)

    def __call__(self, command, **kwargs):
        assert self._parts == ("interface",)
        assert command == "print"
        assert kwargs.get("stats") is True
        return iter(self._rows)


def test_count_ip_ranges_handles_ranges_and_single_addresses():
    assert count_ip_ranges("192.168.1.10-192.168.1.19") == 10
    assert count_ip_ranges("10.0.0.1-10.0.0.5,10.0.0.20") == 6
    assert count_ip_ranges("") == 0


def test_poll_splits_sessions_and_reads_dhcp_pool():
    api = RouterOsApi("192.0.2.1", ApiConfig())
    api._api = FakeApi({
        ("system", "resource"): [{"cpu-load": "12", "uptime": "1d00:00:00"}],
        ("ppp", "active"): [{"name": "u1"}, {"name": "u2"}],
        ("ip", "hotspot", "active"): [{"name": "h1"}],
        ("ip", "dhcp-server", "lease"): [
            {"status": "bound"},
            {"status": "bound"},
            {"status": "offered"},
        ],
        ("ip", "pool"): [{"ranges": "192.168.1.10-192.168.1.14"}],
        ("ip", "pool", "used"): [
            {"address": "192.168.1.10"},
            {"address": "192.168.1.11"},
        ],
        ("log",): [],
    })

    reading = api.poll()

    assert reading.pppoe_users == 2
    assert reading.hotspot_users == 1
    assert reading.active_users == 3
    assert reading.dhcp_leases == 2
    assert reading.dhcp_pool_size == 5
    assert reading.dhcp_pool_used == 2


def test_list_active_users_normalizes_session_counters():
    api = RouterOsApi("192.0.2.1", ApiConfig())
    api._api = FakeApi({
        ("ppp", "active"): [{
            ".id": "*1",
            "name": "ppp-user",
            "service": "pppoe",
            "address": "10.0.0.2",
            "bytes": "1024/2048",
        }, {
            ".id": "*3",
            "name": "ppp-stat-user",
            "service": "pppoe",
            "address": "10.0.0.4",
        }, {
            ".id": "*9",
            "name": "vpn-user",
            "service": "l2tp",
            "address": "10.0.0.9",
        }],
        ("interface",): [{
            "name": "<pppoe-ppp-stat-user>",
            "tx-byte": "6000",
            "rx-byte": "7000",
        }],
        ("ip", "hotspot", "active"): [{
            ".id": "*2",
            "user": "hotspot-user",
            "address": "10.0.0.3",
            "bytes-in": "3000",
            "bytes-out": "4000",
        }],
    })

    pppoe = api.list_active_users("pppoe")
    hotspot = api.list_active_users("hotspot")

    assert pppoe == [
        ActiveUser("pppoe", "*1", "ppp-user", "10.0.0.2", 2048, 1024),
        ActiveUser("pppoe", "*3", "ppp-stat-user", "10.0.0.4", 6000, 7000),
    ]
    assert hotspot == [ActiveUser("hotspot", "*2", "hotspot-user", "10.0.0.3", 4000, 3000)]


def test_pppoe_users_remain_visible_when_interface_stats_are_unsupported(caplog):
    class UnsupportedStatsPath:
        def __call__(self, command, **kwargs):
            raise RuntimeError("unknown parameter stats")

    class ApiWithoutInterfaceStats:
        def path(self, *parts):
            if parts == ("ppp", "active"):
                return FakePath([{
                    ".id": "*1",
                    "name": "ppp-user",
                    "service": "pppoe",
                    "address": "10.0.0.2",
                }], parts)
            return UnsupportedStatsPath()

    api = RouterOsApi("192.0.2.1", ApiConfig())
    api._api = ApiWithoutInterfaceStats()

    users = api.list_active_users("pppoe")

    assert users == [ActiveUser("pppoe", "*1", "ppp-user", "10.0.0.2")]
    assert "Unable to read PPPoE interface counters" in caplog.text


def test_reconnect_removes_only_the_selected_active_session():
    class RemovablePath:
        def __init__(self):
            self.removed = []

        def remove(self, session_id):
            self.removed.append(session_id)

    class RemovableApi:
        def __init__(self):
            self.paths = {}

        def path(self, *parts):
            return self.paths.setdefault(parts, RemovablePath())

    fake = RemovableApi()
    api = RouterOsApi("192.0.2.1", ApiConfig())
    api._api = fake

    api.reconnect_user("hotspot", "*7")

    assert fake.paths[("ip", "hotspot", "active")].removed == ["*7"]


def test_monitor_state_exposes_session_details_in_snapshot():
    state = MonitorState(AppConfig())
    state.apply_api(ApiReading(
        active_users=3,
        pppoe_users=2,
        hotspot_users=1,
        dhcp_leases=7,
        dhcp_pool_used=8,
        dhcp_pool_size=10,
    ), 1000.0)

    snapshot = state.snapshot(now=1000.0)

    assert snapshot.active_users == 3
    assert snapshot.pppoe_users == 2
    assert snapshot.hotspot_users == 1
    assert snapshot.dhcp_leases == 7
    assert snapshot.dhcp_pool_used == 8
    assert snapshot.dhcp_pool_size == 10


def test_session_details_setter_is_available_to_demo_feed():
    state = MonitorState(AppConfig())
    state.set_session_details(42, 18, 170, 170, 200)

    snapshot = state.snapshot(now=1000.0)

    assert snapshot.pppoe_users == 42
    assert snapshot.hotspot_users == 18
    assert snapshot.dhcp_leases == 170
    assert snapshot.dhcp_pool_used == 170
    assert snapshot.dhcp_pool_size == 200


class FakeSnmpClient:
    def get(self, oids):
        return {SYS_UPTIME: 100}


def _snmp_poll_with_api(monkeypatch, api_enabled):
    config = AppConfig()
    config.router.api.enabled = api_enabled
    collector = SnmpCollector(config, MonitorState(config), threading.Event())
    monkeypatch.setattr(collector, "_pppoe_count", lambda client: 12)
    return collector._poll(FakeSnmpClient(), _Plan(pppoe_users=True))


def test_snmp_does_not_report_users_when_api_is_enabled(monkeypatch):
    values = _snmp_poll_with_api(monkeypatch, api_enabled=True)

    assert values["active_users"] is None


def test_snmp_still_counts_pppoe_when_api_is_disabled(monkeypatch):
    values = _snmp_poll_with_api(monkeypatch, api_enabled=False)

    assert values["active_users"] == 12
    assert values["users_source"] == "SNMP"


def test_active_users_source_does_not_flip_when_both_collectors_run(monkeypatch):
    config = AppConfig()
    config.router.api.enabled = True
    state = MonitorState(config)
    collector = SnmpCollector(config, state, threading.Event())
    monkeypatch.setattr(collector, "_pppoe_count", lambda client: 12)

    state.apply_api(ApiReading(active_users=12), 1001.0)
    state.apply_snmp(ts=1002.0, **collector._poll(FakeSnmpClient(), _Plan(pppoe_users=True)))

    assert state.snapshot(now=1002.0).active_users_source == "RouterOS API"
