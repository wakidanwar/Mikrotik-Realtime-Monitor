"""Pre-connection setup screen: router profiles, identity fetch, interface scan."""
from __future__ import annotations

import os
import shutil
import uuid
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.alarms import (
    DEFAULT_ALARM_SOUND, DEFAULT_WARNING_SOUND, AlarmRule, AlarmSettings,
    AlarmStore,
)
from app.paths import resource_path, user_dir
from app.profiles import InterfaceChoice, ProfileStore, RouterProfile
from app.routeros_api import RouterOsApi
from app.config import ApiConfig
from app.ui import TitleBar, scaled_qss
import qtawesome as qta


class TaskWorker(QThread):
    result = Signal(object)
    error = Signal(str)

    def __init__(self, fn):
        super().__init__()
        self._fn = fn

    def run(self):
        try:
            self.result.emit(self._fn())
        except Exception as exc:  # noqa: BLE001
            self.error.emit(str(exc))


class SetupWindow(QMainWindow):
    connect_requested = Signal(object)  # RouterProfile
    settings_applied = Signal(object)   # AppConfig

    def __init__(self, store: ProfileStore, on_quit: Callable[[], None] | None = None):
        super().__init__()
        self.store = store
        self.on_quit = on_quit
        self._workers: list[TaskWorker] = []
        self._settings_mode = False
        self._base_config = None
        self._readonly = False
        self.alarm_settings = AlarmStore().load()
        self.setWindowTitle("Login SNMP Mikrotik")
        self.resize(1080, 700)
        from PySide6.QtGui import QIcon
        _ip = str(resource_path("assets/icon.png"))
        if os.path.exists(_ip):
            self.setWindowIcon(QIcon(_ip))
        self.setStyleSheet(scaled_qss())
        self._build_ui()
        self._on_device_mode_changed(self.ros_combo.currentText())
        self._refresh_routers_table()
        profile = self.store.active_profile()
        if profile is not None:
            self._load_profile(profile)

    # -- UI construction ---------------------------------------------------
    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.title_bar = TitleBar("MikroTik Device Manager", "Pengaturan profil & SNMP")
        root.addWidget(self.title_bar)

        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(16, 16, 16, 16)
        body_layout.setSpacing(12)
        root.addWidget(body, 1)

        # toolbar
        toolbar = QWidget()
        toolbar.setObjectName("toolbar")
        tb = QHBoxLayout(toolbar)
        tb.setContentsMargins(14, 8, 14, 8)
        tb.setSpacing(10)

        tb_icon = QLabel()
        tb_icon.setPixmap(qta.icon("fa5s.network-wired", color="#38bdf8").pixmap(18, 18))
        tb.addWidget(tb_icon)

        title = QLabel("Profil perangkat MikroTik")
        title.setStyleSheet("font-size: 15px; font-weight: 700; color: #f8fafc;")
        tb.addWidget(title)
        tb.addStretch(1)

        self.btn_connect = QPushButton("Hubungkan")
        self.btn_connect.setObjectName("primaryBtn")
        self.btn_save = QPushButton("Simpan profil")
        self.btn_new = QPushButton("Profil baru")
        self.btn_delete = QPushButton("Hapus")
        self.btn_apply = QPushButton("Terapkan pengaturan")
        self.btn_apply.hide()
        for b in (self.btn_connect, self.btn_save, self.btn_new, self.btn_delete, self.btn_apply):
            tb.addWidget(b)
        body_layout.addWidget(toolbar)

        hint = QWidget()
        hint.setObjectName("setupHint")
        hint_layout = QVBoxLayout(hint)
        hint_layout.setContentsMargins(14, 10, 14, 10)
        hint_layout.setSpacing(2)
        hint_title = QLabel("Mulai dalam tiga langkah")
        hint_title.setObjectName("setupHintTitle")
        hint_text = QLabel("1. Isi koneksi router  →  2. Pindai dan pilih interface  →  3. Simpan profil lalu hubungkan")
        hint_text.setObjectName("setupHintText")
        hint_text.setWordWrap(True)
        hint_layout.addWidget(hint_title)
        hint_layout.addWidget(hint_text)
        body_layout.addWidget(hint)

        self.tabs = QTabWidget()
        body_layout.addWidget(self.tabs, 1)

        # --- Koneksi -------------------------------------------------------
        tab_conn = QWidget()
        conn_layout = QVBoxLayout(tab_conn)
        self.tabs.addTab(tab_conn, "Koneksi")

        split = QHBoxLayout()
        split.setSpacing(10)
        conn_layout.addLayout(split, 1)

        left = QVBoxLayout()
        left.setSpacing(10)
        split.addLayout(left, 1)

        grp_conn = QGroupBox("1. Koneksi router")
        self.form = QFormLayout(grp_conn)
        self.form.setLabelAlignment(Qt.AlignRight)
        self.form.setSpacing(7)

        self.ros_combo = QComboBox()
        self.ros_combo.addItems(["RouterOS V7", "RouterOS V6", "SwOS"])
        self.ros_combo.setCurrentText("RouterOS V7")
        self.form.addRow("Mode perangkat:", self.ros_combo)

        self.host_edit = QLineEdit()
        self.host_edit.setPlaceholderText("192.168.88.1")
        self.form.addRow("Alamat IP:", self.host_edit)

        self.login_edit = QLineEdit()
        self.login_edit.setText("admin")
        self.form.addRow("Nama pengguna:", self.login_edit)

        self.pw_widget = QWidget()
        pw_row = QHBoxLayout(self.pw_widget)
        pw_row.setContentsMargins(0, 0, 0, 0)
        pw_row.setSpacing(6)
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.Password)
        pw_row.addWidget(self.password_edit, 1)
        self.btn_toggle_pw = QPushButton("Tampil")
        self.btn_toggle_pw.setFixedWidth(60)
        pw_row.addWidget(self.btn_toggle_pw)
        self.form.addRow("Kata sandi:", self.pw_widget)

        self.community_edit = QLineEdit()
        self.community_edit.setText("public")
        self.form.addRow("Komunitas SNMP:", self.community_edit)

        self.api_port_spin = QSpinBox()
        self.api_port_spin.setRange(1, 65535)
        self.api_port_spin.setValue(8728)
        self.form.addRow("Port API:", self.api_port_spin)

        ident_row = QHBoxLayout()
        ident_row.setSpacing(6)
        self.identity_edit = QLineEdit()
        ident_row.addWidget(self.identity_edit, 1)
        self.btn_fetch_id = QPushButton("Ambil")
        ident_row.addWidget(self.btn_fetch_id)
        self.form.addRow("Nama router (identitas):", ident_row)
        left.addWidget(grp_conn, 1)

        # right: saved routers
        right = QVBoxLayout()
        right.setSpacing(10)
        split.addLayout(right, 1)

        grp_routers = QGroupBox("Profil tersimpan")
        rl = QVBoxLayout(grp_routers)
        self.routers_table = QTableWidget(0, 5)
        self.routers_table.setHorizontalHeaderLabels(["Identity", "IP Address", "Mode", "SNMP", "Monitored Interfaces"])
        self.routers_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.routers_table.setSelectionMode(QTableWidget.SingleSelection)
        self.routers_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.routers_table.verticalHeader().setVisible(False)
        self.routers_table.horizontalHeader().setStretchLastSection(True)
        self.routers_table.setAlternatingRowColors(True)
        self.routers_table.setColumnWidth(0, 150)
        self.routers_table.setColumnWidth(1, 130)
        self.routers_table.setColumnWidth(2, 70)
        self.routers_table.setColumnWidth(3, 90)
        rl.addWidget(self.routers_table)
        saved_empty = QLabel("Belum ada profil tersimpan. Isi koneksi di sebelah kiri, lalu pilih Simpan profil.")
        saved_empty.setObjectName("emptyState")
        saved_empty.setWordWrap(True)
        rl.addWidget(saved_empty)
        right.addWidget(grp_routers, 1)

        grp_info = QGroupBox("Ringkasan profil")
        info_layout = QVBoxLayout(grp_info)
        self.quick_info = QLabel("Belum ada profil dipilih. Buat profil baru untuk mulai memantau router.")
        self.quick_info.setWordWrap(True)
        self.quick_info.setStyleSheet("font-size: 11px;")
        self.quick_info.setMinimumHeight(90)
        info_layout.addWidget(self.quick_info)
        right.addWidget(grp_info)

        # --- Interface -----------------------------------------------------
        tab_iface = QWidget()
        iface_layout = QVBoxLayout(tab_iface)
        self.tabs.addTab(tab_iface, "Interface")
        grp_if = QGroupBox("2. Pilih interface untuk dashboard")
        il = QVBoxLayout(grp_if)
        il.setSpacing(8)

        scan_row = QHBoxLayout()
        scan_lbl = QLabel("Pindai port dari router, lalu pindahkan hanya port yang ingin dipantau.")
        scan_lbl.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: 600;")
        scan_row.addWidget(scan_lbl)
        scan_row.addStretch(1)
        self.btn_scan = QPushButton("Pindai interface")
        self.btn_scan.setObjectName("primaryBtn")
        scan_row.addWidget(self.btn_scan)
        il.addLayout(scan_row)

        lists_row = QHBoxLayout()
        lists_row.setSpacing(8)
        left_col = QVBoxLayout()
        discovered_title = QLabel("Hasil scan dari router")
        discovered_title.setStyleSheet("font-weight: 700;")
        left_col.addWidget(discovered_title)
        discovered_hint = QLabel("Pilih sebuah port, kemudian klik Tambahkan ke dashboard.")
        discovered_hint.setObjectName("emptyState")
        left_col.addWidget(discovered_hint)
        self.discovered_table = QTableWidget(0, 2)
        self.discovered_table.setHorizontalHeaderLabels(["Name", "Speed / Type"])
        self.discovered_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.discovered_table.setSelectionMode(QTableWidget.SingleSelection)
        self.discovered_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.discovered_table.verticalHeader().setVisible(False)
        self.discovered_table.horizontalHeader().setStretchLastSection(True)
        self.discovered_table.setAlternatingRowColors(True)
        self.discovered_table.setColumnWidth(0, 200)
        left_col.addWidget(self.discovered_table, 1)
        self.btn_use = QPushButton("Tambahkan ke dashboard  →")
        left_col.addWidget(self.btn_use)
        lists_row.addLayout(left_col, 1)

        right_col = QVBoxLayout()
        monitored_title = QLabel("Port yang tampil di dashboard")
        monitored_title.setStyleSheet("font-weight: 700;")
        right_col.addWidget(monitored_title)
        monitored_hint = QLabel("Belum ada port dipilih. Grafik traffic akan dibuat untuk setiap port di daftar ini.")
        monitored_hint.setObjectName("emptyState")
        monitored_hint.setWordWrap(True)
        right_col.addWidget(monitored_hint)
        self.selected_list = QListWidget()
        right_col.addWidget(self.selected_list, 1)
        capacity_row = QHBoxLayout()
        capacity_row.addWidget(QLabel("Kapasitas (Mbps):"))
        self.iface_max_spin = QDoubleSpinBox()
        self.iface_max_spin.setRange(0.0, 1_000_000.0)
        self.iface_max_spin.setDecimals(1)
        capacity_row.addWidget(self.iface_max_spin, 1)
        right_col.addLayout(capacity_row)
        self.btn_remove = QPushButton("Hapus dari dashboard")
        right_col.addWidget(self.btn_remove)
        lists_row.addLayout(right_col, 1)
        il.addLayout(lists_row)
        iface_layout.addWidget(grp_if, 1)

        # --- Alarm ---------------------------------------------------------
        tab_alarm = QWidget()
        alarm_layout = QVBoxLayout(tab_alarm)
        self.tabs.addTab(tab_alarm, "Alarm")
        self._build_alarm_tab_widgets(alarm_layout)

        # --- Lanjutan ------------------------------------------------------
        tab_advanced = QWidget()
        advanced_layout = QVBoxLayout(tab_advanced)
        self.tabs.addTab(tab_advanced, "Lanjutan")
        self.advanced_layout = advanced_layout
        self._build_advanced_tab(advanced_layout)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet("color: #ef4444;")
        self.status_label.setMinimumHeight(28)
        body_layout.addWidget(self.status_label)

        # icons (qtawesome)
        self.btn_connect.setIcon(qta.icon("fa5s.play", color="#ffffff"))
        self.btn_save.setIcon(qta.icon("fa5s.save", color="#38bdf8"))
        self.btn_new.setIcon(qta.icon("fa5s.plus", color="#38bdf8"))
        self.btn_delete.setIcon(qta.icon("fa5s.trash-alt", color="#f87171"))
        self.btn_scan.setIcon(qta.icon("fa5s.search", color="#ffffff"))
        self.btn_fetch_id.setIcon(qta.icon("fa5s.cloud-download-alt", color="#38bdf8"))
        self.btn_use.setIcon(qta.icon("fa5s.arrow-right", color="#38bdf8"))
        self.btn_remove.setIcon(qta.icon("fa5s.times", color="#f87171"))

        # wiring
        self.routers_table.itemSelectionChanged.connect(self._on_router_selected)
        self.btn_new.clicked.connect(self._new_profile)
        self.btn_delete.clicked.connect(self._delete_profile)
        self.btn_fetch_id.clicked.connect(self._fetch_identity)
        self.btn_scan.clicked.connect(self._scan)
        self.btn_use.clicked.connect(self._use_selected)
        self.btn_remove.clicked.connect(self._remove_selected)
        self.btn_save.clicked.connect(self._save)
        self.btn_connect.clicked.connect(self._connect)
        self.btn_apply.clicked.connect(self._apply_settings)
        self.closeEvent = self._on_close_event
        self.btn_toggle_pw.clicked.connect(self._toggle_password)
        self.ros_combo.currentTextChanged.connect(self._on_device_mode_changed)
        self.selected_list.itemSelectionChanged.connect(self._on_monitored_selected)
        self.iface_max_spin.valueChanged.connect(self._on_iface_max_changed)
        self.host_edit.textChanged.connect(self._update_workflow_state)
        self.selected_list.model().rowsInserted.connect(self._update_workflow_state)
        self.selected_list.model().rowsRemoved.connect(self._update_workflow_state)
        self._update_workflow_state()

    # -- settings mode -----------------------------------------------------
    def set_settings_mode(self, config, readonly: bool = False, tab: str = "Alarm") -> None:
        self._settings_mode = True
        self._base_config = config
        self._readonly = readonly
        for button in (self.btn_connect, self.btn_save, self.btn_new, self.btn_delete):
            button.hide()
        self.btn_apply.show()
        self.btn_fetch_id.setEnabled(not readonly)
        self.btn_scan.setEnabled(not readonly)
        self.btn_use.setEnabled(not readonly)
        self.btn_remove.setEnabled(not readonly)
        if readonly:
            for index in (0, 1):
                self.tabs.setTabEnabled(index, False)
            self.tabs.setTabEnabled(2, True)
            self.tabs.setTabEnabled(3, True)
        if config is not None:
            self._load_config_into_fields(config)
            self.alarm_settings = AlarmStore().load()
            self._load_alarm_settings(self.alarm_settings)
        self.show_tab(tab)

    def set_normal_mode(self) -> None:
        self._settings_mode = False
        self._base_config = None
        self._readonly = False
        for button in (self.btn_connect, self.btn_save, self.btn_new, self.btn_delete):
            button.show()
        self.btn_apply.hide()
        self.btn_fetch_id.setEnabled(True)
        self.btn_scan.setEnabled(True)
        self.btn_use.setEnabled(True)
        self.btn_remove.setEnabled(True)
        for index in range(self.tabs.count()):
            self.tabs.setTabEnabled(index, True)
        self.tabs.setCurrentIndex(0)

    def show_tab(self, name: str) -> None:
        for index in range(self.tabs.count()):
            if self.tabs.tabText(index) == name:
                self.tabs.setCurrentIndex(index)
                return

    def _load_config_into_fields(self, config) -> None:
        from app.config import OidsConfig

        self.host_edit.setText(config.router.host)
        self.login_edit.setText(config.router.api.username)
        self.password_edit.setText(config.router.api.password)
        self.community_edit.setText(config.router.snmp.community)
        self.api_port_spin.setValue(config.router.api.port)
        self.identity_edit.setText(config.router.name)
        self.snmp_port_spin.setValue(config.router.snmp.port)
        self.snmp_timeout_spin.setValue(config.router.snmp.timeout)
        self.snmp_retries_spin.setValue(config.router.snmp.retries)
        self.api_interval_spin.setValue(config.router.api.interval)
        self.polling_interval_spin.setValue(config.polling.interval)
        self.history_spin.setValue(config.polling.history_seconds)
        self.ping_interval_spin.setValue(config.ping.interval)
        self.ping_timeout_spin.setValue(config.ping.timeout_ms)
        self.ping_window_spin.setValue(config.ping.window)
        self._load_ping_targets(config.ping.targets)
        oids = config.oids or OidsConfig()
        self.oid_temperature_edit.setText(oids.temperature)
        self.oid_voltage_edit.setText(oids.voltage)
        self.oid_cpu_edit.setText(oids.cpu)
        self.oid_active_users_edit.setText(oids.active_users)
        self.selected_list.clear()
        for interface in config.interfaces:
            item = QListWidgetItem(interface.name)
            item.setData(Qt.UserRole, {
                "name": interface.name,
                "label": interface.label or interface.name,
                "max_mbps": interface.max_mbps,
            })
            self.selected_list.addItem(item)

    def _on_close_event(self, event) -> None:
        if self._settings_mode:
            self.hide()
            event.ignore()
            return
        if self.on_quit is not None:
            self.on_quit()
        event.accept()

    # -- advanced settings -------------------------------------------------
    def _build_advanced_tab(self, parent_layout) -> None:
        from app.profiles import _default_ping_targets

        grp_snmp = QGroupBox("SNMP & RouterOS API")
        form = QFormLayout(grp_snmp)
        self.snmp_port_spin = QSpinBox()
        self.snmp_port_spin.setRange(1, 65535)
        self.snmp_port_spin.setValue(161)
        self.snmp_timeout_spin = QDoubleSpinBox()
        self.snmp_timeout_spin.setRange(0.1, 30.0)
        self.snmp_timeout_spin.setDecimals(1)
        self.snmp_timeout_spin.setValue(1.0)
        self.snmp_retries_spin = QSpinBox()
        self.snmp_retries_spin.setRange(0, 5)
        self.snmp_retries_spin.setValue(1)
        self.api_interval_spin = QDoubleSpinBox()
        self.api_interval_spin.setRange(0.5, 60.0)
        self.api_interval_spin.setDecimals(1)
        self.api_interval_spin.setValue(2.0)
        form.addRow("SNMP port:", self.snmp_port_spin)
        form.addRow("SNMP timeout (s):", self.snmp_timeout_spin)
        form.addRow("SNMP retries:", self.snmp_retries_spin)
        form.addRow("API interval (s):", self.api_interval_spin)
        parent_layout.addWidget(grp_snmp)

        grp_poll = QGroupBox("Polling")
        poll_form = QFormLayout(grp_poll)
        self.polling_interval_spin = QDoubleSpinBox()
        self.polling_interval_spin.setRange(0.2, 60.0)
        self.polling_interval_spin.setDecimals(1)
        self.polling_interval_spin.setValue(1.0)
        self.history_spin = QSpinBox()
        self.history_spin.setRange(10, 3600)
        self.history_spin.setValue(120)
        poll_form.addRow("Interval (s):", self.polling_interval_spin)
        poll_form.addRow("History (s):", self.history_spin)
        parent_layout.addWidget(grp_poll)

        grp_ping = QGroupBox("Ping")
        ping_form = QFormLayout(grp_ping)
        self.ping_interval_spin = QDoubleSpinBox()
        self.ping_interval_spin.setRange(0.2, 60.0)
        self.ping_interval_spin.setDecimals(1)
        self.ping_interval_spin.setValue(1.0)
        self.ping_timeout_spin = QSpinBox()
        self.ping_timeout_spin.setRange(100, 10_000)
        self.ping_timeout_spin.setValue(1000)
        self.ping_window_spin = QSpinBox()
        self.ping_window_spin.setRange(5, 600)
        self.ping_window_spin.setValue(60)
        ping_form.addRow("Interval (s):", self.ping_interval_spin)
        ping_form.addRow("Timeout (ms):", self.ping_timeout_spin)
        ping_form.addRow("Window (s):", self.ping_window_spin)
        parent_layout.addWidget(grp_ping)

        self.ping_targets_table = QTableWidget(0, 2)
        self.ping_targets_table.setHorizontalHeaderLabels(["Name", "Host"])
        self.ping_targets_table.verticalHeader().setVisible(False)
        self.ping_targets_table.horizontalHeader().setStretchLastSection(True)
        self.ping_targets_table.setColumnWidth(0, 180)
        self._load_ping_targets(_default_ping_targets())
        parent_layout.addWidget(QLabel("Ping targets:"))
        parent_layout.addWidget(self.ping_targets_table)

        grp_oids = QGroupBox("OIDs")
        oid_form = QFormLayout(grp_oids)
        self.oid_temperature_edit = QLineEdit()
        self.oid_voltage_edit = QLineEdit()
        self.oid_cpu_edit = QLineEdit()
        self.oid_active_users_edit = QLineEdit()
        oid_form.addRow("Temperature:", self.oid_temperature_edit)
        oid_form.addRow("Voltage:", self.oid_voltage_edit)
        oid_form.addRow("CPU:", self.oid_cpu_edit)
        oid_form.addRow("Active users:", self.oid_active_users_edit)
        parent_layout.addWidget(grp_oids)

    def _load_ping_targets(self, targets) -> None:
        self.ping_targets_table.setRowCount(len(targets))
        for row, target in enumerate(targets):
            self.ping_targets_table.setItem(row, 0, QTableWidgetItem(target.name))
            self.ping_targets_table.setItem(row, 1, QTableWidgetItem(target.host))

    def _collect_ping_targets(self):
        from app.profiles import PingTargetChoice

        targets = []
        for row in range(self.ping_targets_table.rowCount()):
            name_item = self.ping_targets_table.item(row, 0)
            host_item = self.ping_targets_table.item(row, 1)
            host = host_item.text().strip() if host_item is not None else ""
            if not host:
                continue
            name = name_item.text().strip() if name_item is not None else host
            targets.append(PingTargetChoice(name=name, host=host))
        return targets

    def _on_monitored_selected(self) -> None:
        row = self.selected_list.currentRow()
        if row < 0:
            return
        data = self.selected_list.item(row).data(Qt.UserRole)
        if isinstance(data, dict):
            self.iface_max_spin.setValue(float(data.get("max_mbps", 0) or 0))

    def _on_iface_max_changed(self, value: float) -> None:
        row = self.selected_list.currentRow()
        if row < 0:
            return
        item = self.selected_list.item(row)
        data = item.data(Qt.UserRole)
        if not isinstance(data, dict):
            data = {"name": item.text(), "label": item.text(), "max_mbps": 0.0}
        data["max_mbps"] = float(value)
        item.setData(Qt.UserRole, data)

    def _update_workflow_state(self, *_args) -> None:
        """Keep the primary action honest while preserving interface-optional profiles."""
        host_ready = bool(self.host_edit.text().strip())
        self.btn_connect.setEnabled(host_ready)
        self.btn_save.setEnabled(host_ready)
        if not host_ready:
            message = "Langkah 1 dari 3 · Masukkan alamat IP router untuk melanjutkan."
        elif self.selected_list.count() == 0:
            message = "Langkah 2 dari 3 · Pindai interface, lalu pilih port yang ingin ditampilkan di dashboard."
        else:
            message = f"Siap dihubungkan · {self.selected_list.count()} interface akan ditampilkan di dashboard."
        self.btn_connect.setToolTip(message)
        self.btn_save.setToolTip(message)
        self._set_status(message, "#38BDF8")

    # -- alarm rules -------------------------------------------------------
    def _set_status(self, text: str, color: str = "#EF4444") -> None:
        label = getattr(self, "status_label", None)
        if label is not None:
            label.setText(text)
            label.setStyleSheet(f"color: {color};")

    def _sound_choices(self, extra: str = "") -> list[str]:
        settings = getattr(self, "alarm_settings", AlarmSettings())
        choices = [DEFAULT_ALARM_SOUND, DEFAULT_WARNING_SOUND]
        candidates = ([extra] if extra else []) + [r.sound for r in settings.log_rules]
        candidates.append(settings.ping_warning_sound)
        for sound in candidates:
            if sound and sound not in choices:
                choices.append(sound)
        return choices

    def _make_sound_combo(self, current: str = "") -> QComboBox:
        combo = QComboBox()
        for sound in self._sound_choices(current):
            combo.addItem(sound)
        index = combo.findText(current)
        if index >= 0:
            combo.setCurrentIndex(index)
        return combo

    def _set_combo_value(self, combo: QComboBox, value: str) -> None:
        index = combo.findText(value)
        if index < 0:
            combo.addItem(value)
            index = combo.findText(value)
        combo.setCurrentIndex(index)

    def _build_alarm_tab_widgets(self, parent_layout=None) -> None:
        parent = None
        if parent_layout is None:
            parent = QWidget()
            parent_layout = QVBoxLayout(parent)
            self._alarm_tab_owner = parent  # keep the widgets alive in isolated tests

        note = QLabel("Aturan log hanya dipakai RouterOS V6/V7. SwOS dan SNMP lain memakai warning ping.")
        note.setWordWrap(True)
        note.setStyleSheet("color: #94a3b8;")
        parent_layout.addWidget(note)

        self.alarm_rules_table = QTableWidget(0, 5)
        self.alarm_rules_table.setHorizontalHeaderLabels(
            ["Aktif", "Kata/kondisi", "Suara", "Jeda", "Uji"]
        )
        self.alarm_rules_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.alarm_rules_table.verticalHeader().setVisible(False)
        self.alarm_rules_table.horizontalHeader().setStretchLastSection(True)
        self.alarm_rules_table.setColumnWidth(0, 60)
        self.alarm_rules_table.setColumnWidth(1, 260)
        self.alarm_rules_table.setColumnWidth(2, 240)
        self.alarm_rules_table.setColumnWidth(3, 90)
        parent_layout.addWidget(self.alarm_rules_table, 1)

        actions = QHBoxLayout()
        self.btn_add_rule = QPushButton("Tambah aturan")
        self.btn_upload_audio = QPushButton("Unggah audio")
        self.btn_remove_rule = QPushButton("Hapus aturan")
        self.btn_apply_alarms = QPushButton("Simpan pengaturan alarm")
        self.btn_apply_alarms.setObjectName("primaryBtn")
        for button in (self.btn_add_rule, self.btn_upload_audio, self.btn_remove_rule, self.btn_apply_alarms):
            actions.addWidget(button)
        actions.addStretch(1)
        parent_layout.addLayout(actions)

        ping_group = QGroupBox("Peringatan ping / DNS")
        ping_layout = QVBoxLayout(ping_group)
        self.ping_enabled_check = QCheckBox("Aktifkan warning saat packet loss > 1%")
        self.ping_sound_combo = self._make_sound_combo(DEFAULT_WARNING_SOUND)
        ping_layout.addWidget(self.ping_enabled_check)
        ping_layout.addWidget(QLabel("Suara peringatan:"))
        ping_layout.addWidget(self.ping_sound_combo)
        parent_layout.addWidget(ping_group)

        self.btn_add_rule.clicked.connect(lambda: self._add_alarm_rule())
        self.btn_upload_audio.clicked.connect(lambda: self._upload_audio())
        self.btn_remove_rule.clicked.connect(self._remove_alarm_rule)
        self.btn_apply_alarms.clicked.connect(self._apply_settings)
        self._load_alarm_settings(getattr(self, "alarm_settings", AlarmStore().default()))

    def _add_alarm_rule(self, rule: AlarmRule | None = None) -> None:
        if rule is None:
            rule = AlarmRule(id=uuid.uuid4().hex[:8], phrase="", sound=DEFAULT_ALARM_SOUND)
        table = self.alarm_rules_table
        row = table.rowCount()
        table.insertRow(row)

        enabled = QTableWidgetItem()
        enabled.setFlags(enabled.flags() | Qt.ItemIsUserCheckable)
        enabled.setCheckState(Qt.Checked if rule.enabled else Qt.Unchecked)
        table.setItem(row, 0, enabled)

        phrase = QTableWidgetItem(rule.phrase)
        phrase.setData(Qt.UserRole, rule.id)
        table.setItem(row, 1, phrase)
        table.setCellWidget(row, 2, self._make_sound_combo(rule.sound))

        cooldown = QDoubleSpinBox()
        cooldown.setRange(0.0, 3600.0)
        cooldown.setDecimals(1)
        cooldown.setSuffix(" s")
        cooldown.setValue(rule.cooldown_s)
        table.setCellWidget(row, 3, cooldown)

        test_btn = QPushButton("Test")
        test_btn.clicked.connect(lambda _checked=False, r=row: self._test_alarm_rule(r))
        table.setCellWidget(row, 4, test_btn)

    def _load_alarm_settings(self, settings: AlarmSettings) -> None:
        self.alarm_settings = settings
        self.alarm_rules_table.setRowCount(0)
        for rule in settings.log_rules:
            self._add_alarm_rule(rule)
        self.ping_enabled_check.setChecked(settings.ping_warning_enabled)
        self._set_combo_value(self.ping_sound_combo, settings.ping_warning_sound)

    def _collect_alarm_settings(self) -> AlarmSettings:
        rules = []
        for row in range(self.alarm_rules_table.rowCount()):
            phrase_item = self.alarm_rules_table.item(row, 1)
            phrase = phrase_item.text().strip() if phrase_item is not None else ""
            if not phrase:
                continue
            enabled_item = self.alarm_rules_table.item(row, 0)
            enabled = (
                enabled_item.checkState() == Qt.Checked
                if enabled_item is not None else True
            )
            sound_combo = self.alarm_rules_table.cellWidget(row, 2)
            sound = sound_combo.currentText() if sound_combo is not None else DEFAULT_ALARM_SOUND
            cooldown_widget = self.alarm_rules_table.cellWidget(row, 3)
            cooldown = float(cooldown_widget.value()) if cooldown_widget is not None else 30.0
            rule_id = str(phrase_item.data(Qt.UserRole) or uuid.uuid4().hex[:8])
            rules.append(AlarmRule(
                id=rule_id,
                phrase=phrase,
                name=phrase,
                enabled=enabled,
                sound=sound,
                cooldown_s=cooldown,
            ))
        return AlarmSettings(
            log_rules=rules,
            ping_warning_enabled=self.ping_enabled_check.isChecked(),
            ping_warning_sound=self.ping_sound_combo.currentText(),
        )

    def _remove_alarm_rule(self) -> None:
        rows = sorted({index.row() for index in self.alarm_rules_table.selectedIndexes()})
        if not rows:
            rows = [self.alarm_rules_table.currentRow()]
        for row in reversed(rows):
            if row >= 0:
                self.alarm_rules_table.removeRow(row)

    def _test_alarm_rule(self, row: int) -> None:
        combo = self.alarm_rules_table.cellWidget(row, 2)
        sound = combo.currentText() if combo is not None else DEFAULT_ALARM_SOUND
        from app.ui import _play_sound

        _play_sound(sound)

    def _validate_audio_upload(self, path: Path):
        try:
            candidate = Path(path)
            if candidate.suffix.lower() not in {".mp3", ".wav", ".ogg"}:
                return None
            if not candidate.is_file() or candidate.stat().st_size > 2 * 1024 * 1024:
                return None
        except OSError:
            return None
        return candidate

    def _upload_audio(self) -> str | None:
        selected, _ = QFileDialog.getOpenFileName(
            self, "Pilih audio alarm", "", "Audio (*.mp3 *.wav *.ogg)"
        )
        if not selected:
            return None
        source = self._validate_audio_upload(Path(selected))
        if source is None:
            self._set_status("Audio harus .mp3/.wav/.ogg dan maksimal 2 MB.")
            return None
        relative = f"alarms/{uuid.uuid4().hex}{source.suffix.lower()}"
        target = user_dir() / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        table = getattr(self, "alarm_rules_table", None)
        if table is not None:
            for row in range(table.rowCount()):
                combo = table.cellWidget(row, 2)
                if isinstance(combo, QComboBox):
                    self._set_combo_value(combo, relative)
        ping_combo = getattr(self, "ping_sound_combo", None)
        if ping_combo is not None:
            self._set_combo_value(ping_combo, relative)
        self._set_status(f"Audio tersimpan: {source.name}", "#22C55E")
        return relative

    def _persist_alarm_settings(self) -> None:
        self.alarm_settings = self._collect_alarm_settings()
        AlarmStore().save(self.alarm_settings)

    def _current_config(self):
        from app.config import AppConfig

        if self._readonly and self._base_config is not None:
            return self._base_config
        profile = self._collect_profile()
        if not profile.host:
            return AppConfig()
        return ProfileStore.to_appconfig(profile)

    def _apply_settings(self) -> None:
        self._persist_alarm_settings()
        self._set_status("Pengaturan diterapkan.", "#22C55E")
        self.settings_applied.emit(self._current_config())

    def _on_device_mode_changed(self, mode: str):
        is_swos = (mode or "").strip().lower() == "swos"
        self.form.setRowVisible(self.login_edit, not is_swos)
        self.form.setRowVisible(self.pw_widget, not is_swos)
        self.form.setRowVisible(self.api_port_spin, not is_swos)

    # -- profile handling --------------------------------------------------
    def _refresh_routers_table(self):
        self.routers_table.setRowCount(0)
        for p in self.store.profiles:
            row = self.routers_table.rowCount()
            self.routers_table.insertRow(row)
            it0 = QTableWidgetItem(p.display_name())
            it1 = QTableWidgetItem(p.host)
            it2 = QTableWidgetItem(p.ros_version)
            it3 = QTableWidgetItem(p.community)
            it4 = QTableWidgetItem(", ".join(i.name for i in p.interfaces))
            for it in (it0, it1, it2, it3, it4):
                it.setToolTip(p.display_name())
            self.routers_table.setItem(row, 0, it0)
            self.routers_table.setItem(row, 1, it1)
            self.routers_table.setItem(row, 2, it2)
            self.routers_table.setItem(row, 3, it3)
            self.routers_table.setItem(row, 4, it4)
            # tooltip with full interface list on last col
            it4.setToolTip(", ".join(i.name for i in p.interfaces))
        if self.store.active:
            for r in range(self.routers_table.rowCount()):
                if self.routers_table.item(r, 0).text() == self.store.active:
                    self.routers_table.selectRow(r)
                    break
            prof = self.store.active_profile()
            if prof is not None:
                self._update_quick_info(prof)

    def _on_router_selected(self):
        row = self.routers_table.currentRow()
        if row < 0:
            return
        name = self.routers_table.item(row, 0).text()
        profile = self.store.get(name)
        if profile is not None:
            self._load_profile(profile)
            self._update_quick_info(profile)

    def _load_profile(self, p: RouterProfile):
        self.host_edit.setText(p.host)
        self.login_edit.setText(p.login)
        self.password_edit.setText(p.password)
        self.community_edit.setText(p.community)
        self.api_port_spin.setValue(p.api_port)
        mapping = {"V6": "RouterOS V6", "V7": "RouterOS V7", "SwOS": "SwOS"}
        self.ros_combo.setCurrentText(mapping.get(p.ros_version, "RouterOS V7"))
        self._on_device_mode_changed(self.ros_combo.currentText())
        self.identity_edit.setText(p.name)
        self.snmp_port_spin.setValue(p.snmp_port)
        self.snmp_timeout_spin.setValue(p.snmp_timeout)
        self.snmp_retries_spin.setValue(p.snmp_retries)
        self.api_interval_spin.setValue(p.api_interval)
        self.polling_interval_spin.setValue(p.polling_interval)
        self.history_spin.setValue(p.history_seconds)
        self.ping_interval_spin.setValue(p.ping_interval)
        self.ping_timeout_spin.setValue(p.ping_timeout_ms)
        self.ping_window_spin.setValue(p.ping_window)
        self._load_ping_targets(p.ping_targets)
        self.oid_temperature_edit.setText(p.oid_temperature)
        self.oid_voltage_edit.setText(p.oid_voltage)
        self.oid_cpu_edit.setText(p.oid_cpu)
        self.oid_active_users_edit.setText(p.oid_active_users)
        self.selected_list.clear()
        for iface in p.interfaces:
            item = QListWidgetItem(iface.name)
            item.setData(Qt.UserRole, {
                "name": iface.name,
                "label": iface.label or iface.name,
                "max_mbps": iface.max_mbps,
            })
            self.selected_list.addItem(item)
        self._update_quick_info(p)

    def _update_quick_info(self, p: RouterProfile):
        lines = [
            f"Identitas: {p.display_name()}",
            f"IP: {p.host}",
            f"Mode: {p.ros_version}",
            f"SNMP: {p.community}",
            f"Port API: {p.api_port}",
            f"Dipantau: {len(p.interfaces)} interface",
        ]
        if p.interfaces:
            lines.append("  " + ", ".join(i.name for i in p.interfaces))
        self.quick_info.setText("\n".join(lines))

    def _collect_profile(self) -> RouterProfile:
        name = self.identity_edit.text().strip() or self.host_edit.text().strip()
        interfaces = []
        for i in range(self.selected_list.count()):
            item = self.selected_list.item(i)
            iname = item.text().strip()
            if not iname:
                continue
            data = item.data(Qt.UserRole)
            if isinstance(data, dict):
                interfaces.append(InterfaceChoice(
                    name=str(data.get("name") or iname).strip(),
                    label=str(data.get("label") or iname).strip(),
                    max_mbps=float(data.get("max_mbps", 0) or 0),
                ))
            else:
                interfaces.append(InterfaceChoice(name=iname, label=iname))
        return RouterProfile(
            name=name,
            host=self.host_edit.text().strip(),
            login=self.login_edit.text().strip(),
            password=self.password_edit.text(),
            community=self.community_edit.text().strip() or "public",
            api_port=int(self.api_port_spin.value()),
            api_use_ssl=self.api_port_spin.value() == 8729,
            ros_version={"RouterOS V6": "V6", "RouterOS V7": "V7", "SwOS": "SwOS"}[self.ros_combo.currentText()],
            snmp_version=2,
            snmp_port=int(self.snmp_port_spin.value()),
            snmp_timeout=float(self.snmp_timeout_spin.value()),
            snmp_retries=int(self.snmp_retries_spin.value()),
            api_interval=float(self.api_interval_spin.value()),
            polling_interval=float(self.polling_interval_spin.value()),
            history_seconds=int(self.history_spin.value()),
            ping_interval=float(self.ping_interval_spin.value()),
            ping_timeout_ms=int(self.ping_timeout_spin.value()),
            ping_window=int(self.ping_window_spin.value()),
            ping_targets=self._collect_ping_targets(),
            oid_temperature=self.oid_temperature_edit.text().strip(),
            oid_voltage=self.oid_voltage_edit.text().strip(),
            oid_cpu=self.oid_cpu_edit.text().strip(),
            oid_active_users=self.oid_active_users_edit.text().strip(),
            interfaces=interfaces,
        )

    def _new_profile(self):
        self.routers_table.clearSelection()
        self.host_edit.clear()
        self.login_edit.setText("admin")
        self.password_edit.clear()
        self.community_edit.setText("public")
        self.api_port_spin.setValue(8728)
        self.ros_combo.setCurrentText("RouterOS V7")
        self._on_device_mode_changed("RouterOS V7")
        self.identity_edit.clear()
        self.discovered_table.setRowCount(0)
        self.selected_list.clear()
        self.iface_max_spin.setValue(0.0)
        from app.config import DEFAULT_TEMPERATURE_OID, DEFAULT_VOLTAGE_OID
        from app.profiles import _default_ping_targets

        self.snmp_port_spin.setValue(161)
        self.snmp_timeout_spin.setValue(1.0)
        self.snmp_retries_spin.setValue(1)
        self.api_interval_spin.setValue(2.0)
        self.polling_interval_spin.setValue(1.0)
        self.history_spin.setValue(120)
        self.ping_interval_spin.setValue(1.0)
        self.ping_timeout_spin.setValue(1000)
        self.ping_window_spin.setValue(60)
        self._load_ping_targets(_default_ping_targets())
        self.oid_temperature_edit.setText(DEFAULT_TEMPERATURE_OID)
        self.oid_voltage_edit.setText(DEFAULT_VOLTAGE_OID)
        self.oid_cpu_edit.clear()
        self.oid_active_users_edit.clear()
        self.status_label.setText("")
        self.status_label.setStyleSheet("color: #ef4444;")

    def _delete_profile(self):
        row = self.routers_table.currentRow()
        if row < 0:
            return
        name = self.routers_table.item(row, 0).text()
        if QMessageBox.question(self, "Delete profile", f"Delete '{name}'?") != QMessageBox.Yes:
            return
        self.store.delete(name)
        self._refresh_routers_table()
        profile = self.store.active_profile()
        if profile is not None:
            self._load_profile(profile)

    def _toggle_password(self):
        if self.password_edit.echoMode() == QLineEdit.Password:
            self.password_edit.setEchoMode(QLineEdit.Normal)
            self.btn_toggle_pw.setText("Sembunyi")
        else:
            self.password_edit.setEchoMode(QLineEdit.Password)
            self.btn_toggle_pw.setText("Tampil")

    # -- network actions ---------------------------------------------------
    def _profile_from_form(self) -> RouterProfile:
        return self._collect_profile()

    def _fetch_identity(self):
        profile = self._profile_from_form()
        if not profile.host:
            self.status_label.setText("Masukkan alamat IP terlebih dahulu.")
            self.status_label.setStyleSheet("color: #ef4444;")
            return
        self.status_label.setText("Fetching identity...")
        self.status_label.setStyleSheet("color: #22c55e;")
        self.btn_fetch_id.setEnabled(False)

        def fn():
            try:
                from app.snmp_client import SnmpClient
                c = SnmpClient(profile.host, community=profile.community, timeout=2.0, retries=1, version=profile.snmp_version)
                try:
                    val = c.get(["1.3.6.1.2.1.1.5.0"]).get("1.3.6.1.2.1.1.5.0")
                    if isinstance(val, str) and val.strip():
                        return val.strip()
                finally:
                    c.close()
            except Exception:
                pass
            if profile.login and str(profile.ros_version).upper() in ("V6", "V7"):
                api = RouterOsApi(profile.host, ApiConfig(
                    enabled=True, port=profile.api_port, username=profile.login,
                    password=profile.password, use_ssl=profile.api_use_ssl))
                try:
                    name = api.identity()
                    if name:
                        return name
                finally:
                    api.close()
            raise RuntimeError("Identitas router tidak dapat diambil (SNMP dan API gagal).")

        worker = TaskWorker(fn)
        worker.result.connect(self._on_identity_result)
        worker.error.connect(self._on_identity_error)
        worker.finished.connect(lambda: self.btn_fetch_id.setEnabled(True))
        self._workers.append(worker)
        worker.start()

    def _on_identity_result(self, value):
        self.identity_edit.setText(str(value))
        self.status_label.setText(f"Identity: {value}")
        self.status_label.setStyleSheet("color: #22c55e;")

    def _on_identity_error(self, msg):
        self.status_label.setText(msg)
        self.status_label.setStyleSheet("color: #ef4444;")

    def _scan(self):
        profile = self._profile_from_form()
        if not profile.host:
            self.status_label.setText("Masukkan alamat IP terlebih dahulu.")
            self.status_label.setStyleSheet("color: #ef4444;")
            return
        self.status_label.setText("Scanning interfaces...")
        self.status_label.setStyleSheet("color: #22c55e;")
        self.btn_scan.setEnabled(False)
        self.discovered_table.setRowCount(0)

        def fn():
            result = []  # list of (name, speed_str)
            # SNMP: walk ifName/ifDescr + ifHighSpeed
            speed_map = {}
            try:
                from app.snmp_client import SnmpClient
                c = SnmpClient(profile.host, community=profile.community, timeout=2.0, retries=1, version=profile.snmp_version)
                try:
                    names_table = c.walk("1.3.6.1.2.1.31.1.1.1.1")
                    if not names_table:
                        names_table = c.walk("1.3.6.1.2.1.2.2.1.2")
                    # ifHighSpeed (Mbps)
                    try:
                        hs = c.walk("1.3.6.1.2.1.31.1.1.1.15")
                        for oid, val in hs.items():
                            idx = oid.rsplit(".", 1)[-1]
                            if isinstance(val, int) and val > 0:
                                speed_map[idx] = val
                    except Exception:
                        pass
                    # ifSpeed (bps) fallback
                    try:
                        sp = c.walk("1.3.6.1.2.1.2.2.1.5")
                        for oid, val in sp.items():
                            idx = oid.rsplit(".", 1)[-1]
                            if idx not in speed_map and isinstance(val, int) and val > 0:
                                speed_map[idx] = val // 1_000_000
                    except Exception:
                        pass
                    # map ifName oid -> index
                    for oid, val in names_table.items():
                        if isinstance(val, str) and val.strip():
                            idx = oid.rsplit(".", 1)[-1]
                            mbps = speed_map.get(idx, 0)
                            if mbps >= 1000:
                                speed_str = f"{mbps//1000}G"
                            elif mbps > 0:
                                speed_str = f"{mbps}M"
                            else:
                                speed_str = "-"
                            result.append((val.strip(), speed_str))
                finally:
                    c.close()
            except Exception:
                pass
            # API fallback
            if not result and profile.login and profile.ros_version in ("V6", "V7"):
                try:
                    api = RouterOsApi(profile.host, ApiConfig(
                        enabled=True, port=profile.api_port, username=profile.login,
                        password=profile.password, use_ssl=profile.api_use_ssl))
                    try:
                        names = api.list_interfaces()
                        for n in names:
                            result.append((n, "-"))
                    finally:
                        api.close()
                except Exception:
                    pass
            # dedupe
            seen = set()
            out = []
            for name, speed in result:
                if name and name not in seen:
                    seen.add(name)
                    out.append((name, speed))
            if not out:
                raise RuntimeError("Tidak ada interface ditemukan (SNMP dan API gagal).")
            return out

        worker = TaskWorker(fn)
        worker.result.connect(self._on_scan_result)
        worker.error.connect(self._on_scan_error)
        worker.finished.connect(lambda: self.btn_scan.setEnabled(True))
        self._workers.append(worker)
        worker.start()

    def _on_scan_result(self, items):
        self.discovered_table.setRowCount(0)
        for name, speed in items:
            row = self.discovered_table.rowCount()
            self.discovered_table.insertRow(row)
            self.discovered_table.setItem(row, 0, QTableWidgetItem(name))
            self.discovered_table.setItem(row, 1, QTableWidgetItem(speed))
        self.status_label.setText(f"Ditemukan {len(items)} interface.")
        self.status_label.setStyleSheet("color: #22c55e;")

    def _on_scan_error(self, msg):
        self.status_label.setText(msg)
        self.status_label.setStyleSheet("color: #ef4444;")

    def _use_selected(self):
        r = self.discovered_table.currentRow()
        if r < 0 and self.discovered_table.rowCount() > 0:
            r = 0
        if r >= 0:
            self._add_monitored(self.discovered_table.item(r, 0).text())
            return
        for it in self.discovered_table.selectedItems():
            if it.column() == 0:
                self._add_monitored(it.text())

    def _add_monitored(self, name):
        name = name.strip()
        if not name:
            return
        existing = {self.selected_list.item(i).text() for i in range(self.selected_list.count())}
        if name not in existing:
            item = QListWidgetItem(name)
            item.setData(Qt.UserRole, {"name": name, "label": name, "max_mbps": 0.0})
            self.selected_list.addItem(item)

    def _remove_selected(self):
        for it in self.selected_list.selectedItems():
            self.selected_list.takeItem(self.selected_list.row(it))

    # -- save / connect ----------------------------------------------------
    def _save(self):
        self._persist_alarm_settings()
        profile = self._collect_profile()
        if not profile.host:
            self.status_label.setText("Alamat IP wajib diisi.")
            self.status_label.setStyleSheet("color: #ef4444;")
            return
        if not profile.name:
            profile.name = profile.host
        self.store.add_or_update(profile)
        self._refresh_routers_table()
        self.status_label.setText(f"Profil '{profile.display_name()}' tersimpan.")
        self.status_label.setStyleSheet("color: #22c55e;")

    def _connect(self):
        self._persist_alarm_settings()
        profile = self._collect_profile()
        if not profile.host:
            self.status_label.setText("Alamat IP wajib diisi.")
            self.status_label.setStyleSheet("color: #ef4444;")
            return
        if not profile.name:
            profile.name = profile.host
        self.store.add_or_update(profile)
        self._refresh_routers_table()
        self.status_label.setText("Menghubungkan...")
        self.status_label.setStyleSheet("color: #22c55e;")
        self.connect_requested.emit(profile)

    def closeEvent(self, event):
        if self.on_quit is not None:
            self.on_quit()
        super().closeEvent(event)
