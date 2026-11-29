"""Advanced setup fields must feed the saved router profile."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QListWidgetItem, QTableWidgetItem

from app.profiles import ProfileStore
from app.setup import SetupWindow


def test_setup_collects_advanced_fields_and_interface_capacity(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = SetupWindow(ProfileStore(str(tmp_path / "routers.json")))

    window.host_edit.setText("192.0.2.9")
    window.snmp_port_spin.setValue(1161)
    window.snmp_timeout_spin.setValue(2.5)
    window.snmp_retries_spin.setValue(3)
    window.api_interval_spin.setValue(5.0)
    window.polling_interval_spin.setValue(0.5)
    window.history_spin.setValue(300)
    window.ping_interval_spin.setValue(2.0)
    window.ping_timeout_spin.setValue(500)
    window.ping_window_spin.setValue(120)
    window.oid_temperature_edit.setText("1.2.3")
    window.oid_active_users_edit.setText("1.2.6")

    item = QListWidgetItem("ether1")
    item.setData(Qt.UserRole, {"name": "ether1", "label": "ether1", "max_mbps": 1000})
    window.selected_list.addItem(item)

    profile = window._collect_profile()

    assert profile.snmp_port == 1161
    assert profile.snmp_timeout == 2.5
    assert profile.api_interval == 5.0
    assert profile.polling_interval == 0.5
    assert profile.ping_timeout_ms == 500
    assert profile.oid_temperature == "1.2.3"
    assert profile.oid_active_users == "1.2.6"
    assert profile.interfaces[0].max_mbps == 1000

    window.selected_list.setCurrentRow(0)
    window.iface_max_spin.setValue(500)
    assert window._collect_profile().interfaces[0].max_mbps == 500


def test_scanned_interface_speed_is_added_as_dashboard_capacity(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = SetupWindow(ProfileStore(str(tmp_path / "routers.json")))
    window.discovered_table.setRowCount(2)
    window.discovered_table.setItem(0, 0, QTableWidgetItem("ether1-WAN1"))
    window.discovered_table.setItem(0, 1, QTableWidgetItem("1G"))
    window.discovered_table.setItem(1, 0, QTableWidgetItem("ether2"))
    window.discovered_table.setItem(1, 1, QTableWidgetItem("100M"))

    window.discovered_table.setCurrentCell(0, 0)
    window._use_selected()
    assert window.selected_list.currentRow() == 0
    assert window.iface_max_spin.value() == 1000

    window.iface_max_spin.setValue(500)
    window._use_selected()
    window.discovered_table.setCurrentCell(1, 0)
    window._use_selected()

    config = ProfileStore.to_appconfig(window._collect_profile())
    assert [(iface.name, iface.max_mbps) for iface in config.interfaces] == [
        ("ether1-WAN1", 500),
        ("ether2", 100),
    ]
    assert window.iface_max_spin.value() == 100


def test_ping_targets_support_add_edit_save_and_remove(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = SetupWindow(ProfileStore(str(tmp_path / "routers.json")))

    window._add_ping_target()
    row = window.ping_targets_table.rowCount() - 1
    window.ping_targets_table.item(row, 0).setText("DNS Test")
    window.ping_targets_table.item(row, 1).setText("9.9.9.9")
    window._save_ping_targets()

    targets = window._collect_ping_targets()
    assert targets[-1].name == "DNS Test"
    assert targets[-1].host == "9.9.9.9"

    window.ping_targets_table.setCurrentCell(row, 0)
    window._edit_ping_target()
    window.ping_targets_table.item(row, 0).setText("DNS Baru")
    window._save_ping_targets()
    assert window._collect_ping_targets()[-1].name == "DNS Baru"

    window.ping_targets_table.setCurrentCell(row, 0)
    window._remove_ping_target()
    assert all(target.host != "9.9.9.9" for target in window._collect_ping_targets())


def test_oid_scan_discovers_health_oids_and_cpu_table_fallback():
    from app.collector import HR_PROCESSOR_LOAD, MT_CPU_LOAD_LEGACY, MT_HOTSPOT_USERS
    from app.config import DEFAULT_TEMPERATURE_OID, DEFAULT_VOLTAGE_OID

    class FakeSnmpClient:
        def get(self, oids):
            oid = oids[0]
            values = {
                DEFAULT_TEMPERATURE_OID: 420,
                DEFAULT_VOLTAGE_OID: 240,
                MT_CPU_LOAD_LEGACY: None,
                MT_HOTSPOT_USERS: 12,
            }
            return {oid: values.get(oid)}

        def walk(self, root):
            assert root == HR_PROCESSOR_LOAD
            return {f"{root}.0": 17, f"{root}.1": 23}

    found = SetupWindow._discover_health_oids(FakeSnmpClient())

    assert found == {
        "temperature": DEFAULT_TEMPERATURE_OID,
        "voltage": DEFAULT_VOLTAGE_OID,
        "active_users": MT_HOTSPOT_USERS,
        "cpu": f"{HR_PROCESSOR_LOAD}.0",
    }


def test_oid_scan_result_updates_only_detected_fields(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = SetupWindow(ProfileStore(str(tmp_path / "routers.json")))
    window.oid_voltage_edit.setText("existing-voltage")
    window.oid_cpu_edit.setText("existing-cpu")

    window._on_oid_scan_result({"temperature": "1.2.3"})

    assert window.oid_temperature_edit.text() == "1.2.3"
    assert window.oid_voltage_edit.text() == "existing-voltage"
    assert window.oid_cpu_edit.text() == "existing-cpu"
