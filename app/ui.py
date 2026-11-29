
from __future__ import annotations
import os
import re
from pathlib import Path

"""PySide6 dashboard with pyqtgraph traffic charts (Winbox v4 dark theme)."""

import sys
import threading
import time
from collections import deque

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import (
    QEasingCurve, QPoint, QPropertyAnimation, QSize, Qt, QThread, QTimer,
    QUrl, QVariantAnimation, Signal,
)
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QProgressBar, QPushButton,
    QScrollArea, QStackedWidget, QStyle, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from app.alarms import (
    DEFAULT_ALARM_SOUND, DEFAULT_WARNING_SOUND, AlarmSettings, AlarmStore,
    evaluate_entries,
)
from app.collector import InterfaceReading, MonitorState, Snapshot, build_collectors
from app.config import ApiConfig, AppConfig, InterfaceConfig, PingTargetConfig
from app.paths import resource_path, user_path
from app.metrics import (
    compute_bps, format_axis_ago, format_axis_clock, format_bps, format_bps_axis,
    format_uptime, median_filter, nice_ceiling, robust_peak, smooth_series,
)
from app.ping import PingStats
from app.routeros_api import ActiveUser, RouterOsApi
import qtawesome as qta

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
except Exception:  # pragma: no cover - optional multimedia backend
    QAudioOutput = None
    QMediaPlayer = None

# -- palette (Modern Dark Slate / Obsidian) --------------------------------
BG = "#0f172a"          # Slate 900
PANEL = "#1b2336"       # Card surface
TOOLBAR = "#0f172a"    # Header
INPUT_BG = "#1b2336"    # Input background
BORDER = "#475569"      # Slate 600
GRID = "#1e293b"        # Chart grid line
TEXT = "#f8fafc"        # Slate 50
MUTED = "#94a3b8"      # Slate 400
ACCENT = "#22c55e"      # Emerald 500
RX = "#ef4444"          # Red 500
TX = "#38bdf8"          # Sky Blue 400
PURPLE = "#a855f7"      # Purple 500
GREEN = "#22c55e"       # Emerald 500
AMBER = "#f59e0b"       # Amber 500
RED = "#ef4444"         # Red 500
CARD = PANEL
CARD_INNER = "#0b0f19"

pg.setConfigOptions(antialias=True, background=CARD_INNER, foreground=MUTED)

FONT_MONO = '"JetBrains Mono", "Cascadia Mono", "Cascadia Code", "Consolas", "Courier New", monospace'
FONT_UI = FONT_MONO

QSS = f"""
QMainWindow, QDialog, QWidget#root {{ background-color: {BG}; }}
QWidget {{ color: {TEXT}; font-family: {FONT_UI}; font-size: 11px; }}
QLabel {{ background: transparent; }}
QFrame#card {{ background-color: {PANEL}; border: 1px solid {BORDER}; border-radius: 10px; }}
QFrame#toolbar {{ background-color: {TOOLBAR}; border-bottom: 1px solid {BORDER}; border-radius: 0px; }}
QLabel#title {{ color: {TEXT}; font-size: 14px; font-weight: 700; letter-spacing: 0.3px; }}
QLabel#subtitle {{ color: {MUTED}; font-size: 11px; }}
QLabel#section {{ color: {MUTED}; font-size: 10px; font-weight: 700; letter-spacing: 0.8px; }}
QLabel#metricSmall {{ color: {TEXT}; font-family: {FONT_MONO}; font-size: 12px; font-weight: 700; }}
QLabel#unit {{ color: {MUTED}; font-size: 10px; }}
QLabel#muted {{ color: {MUTED}; font-size: 10px; }}
QLabel#rate {{ color: {TEXT}; font-family: {FONT_MONO}; font-size: 13px; font-weight: 700; }}
QLabel#big {{ color: {TEXT}; font-family: {FONT_MONO}; font-size: 20px; font-weight: 700; }}
QLabel#bigAccent {{ color: {TX}; font-family: {FONT_MONO}; font-size: 20px; font-weight: 700; }}
QFrame#accentCard {{ background-color: {PANEL}; border: 1px solid {TX}; border-radius: 8px; }}
QLabel#pingName {{ color: {TEXT}; font-size: 11px; font-weight: 600; }}
QLabel#chartTitle {{ color: {TEXT}; font-size: 12px; font-weight: 700; letter-spacing: 0.4px; }}
QLabel#footer {{ color: {MUTED}; font-size: 10px; font-family: {FONT_MONO}; }}
QLineEdit, QAbstractSpinBox, QSpinBox, QDoubleSpinBox, QComboBox {{ background-color: {INPUT_BG}; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 6px; padding: 4px 8px; font-size: 11px; selection-background-color: {ACCENT}; selection-color: #ffffff; }}
QLineEdit:focus, QAbstractSpinBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{ border: 1px solid {ACCENT}; background-color: {INPUT_BG}; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button, QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ width: 16px; border: none; background: #243047; }}
QAbstractSpinBox::up-arrow, QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: none; border-left: 4px solid transparent; border-right: 4px solid transparent; border-bottom: 5px solid {MUTED}; width: 0; height: 0; }}
QAbstractSpinBox::down-arrow, QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: none; border-left: 4px solid transparent; border-right: 4px solid transparent; border-top: 5px solid {MUTED}; width: 0; height: 0; }}
QComboBox {{ combobox-popup: 0; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox QAbstractItemView {{
    background-color: {INPUT_BG};
    color: {TEXT};
    border: 1px solid {BORDER};
    selection-background-color: {ACCENT};
    selection-color: #ffffff;
    outline: none;
    border-radius: 4px;
}}
QComboBox QAbstractItemView::item {{ padding: 5px 8px; background-color: {INPUT_BG}; color: {TEXT}; }}
QComboBox QAbstractItemView::item:hover {{ background-color: #1e293b; color: {TX}; }}
QComboBox QAbstractItemView::item:selected {{ background-color: {ACCENT}; color: #ffffff; }}
QMenu {{ background-color: {PANEL}; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 6px; padding: 4px; }}
QMenu::item {{ padding: 6px 12px; border-radius: 4px; }}
QMenu::item:selected {{ background-color: {ACCENT}; color: #ffffff; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 4px 0; }}
QPushButton {{ background-color: #1e293b; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 6px; padding: 5px 12px; font-size: 11px; font-weight: 500; }}
QPushButton:hover {{ background-color: #334155; border-color: #475569; color: #ffffff; }}
QPushButton#primaryBtn {{ background-color: #2563eb; color: #ffffff; border: 1px solid #3b82f6; font-weight: 600; }}
QPushButton#primaryBtn:hover {{ background-color: #1d4ed8; border-color: #60a5fa; }}
QTableWidget, QListWidget {{ background-color: {INPUT_BG}; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 6px; gridline-color: #1e293b; font-size: 11px; alternate-background-color: #0f172a; }}
QTableWidget::item, QListWidget::item {{ padding: 5px 8px; border-bottom: 1px solid #161f30; }}
QTableWidget::item:selected, QListWidget::item:selected {{ background-color: #1d4ed8; color: #ffffff; }}
QTableWidget::item:hover {{ background-color: #1e293b; }}
QHeaderView::section {{ background-color: {TOOLBAR}; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER}; border-right: 1px solid #1e293b; padding: 5px 8px; font-size: 10px; font-weight: 700; }}
QTabWidget::pane {{ background-color: {BG}; border: 1px solid {BORDER}; border-radius: 8px; top: -1px; }}
QTabBar::tab {{ background-color: #172033; color: #94a3b8; border: 1px solid {BORDER}; border-bottom: none; border-top-left-radius: 6px; border-top-right-radius: 6px; min-width: 92px; padding: 8px 14px; margin-right: 4px; font-size: 11px; font-weight: 600; }}
QTabBar::tab:hover {{ background-color: #1e293b; color: #e2e8f0; }}
QTabBar::tab:selected {{ background-color: #1d4ed8; color: #ffffff; border-color: #60a5fa; }}
QWidget#setupHint {{ background-color: #0f2745; border: 1px solid #1d4ed8; border-radius: 8px; }}
QLabel#setupHintTitle {{ color: #e0f2fe; font-size: 12px; font-weight: 700; }}
QLabel#setupHintText {{ color: #bae6fd; font-size: 11px; }}
QLabel#emptyState {{ color: #94a3b8; font-size: 11px; padding: 4px 0; }}
QProgressBar {{ background-color: {INPUT_BG}; border: 1px solid {BORDER}; border-radius: 4px; text-align: center; color: {TEXT}; font-family: {FONT_MONO}; font-size: 10px; }}
QProgressBar::chunk {{ background-color: {ACCENT}; border-radius: 3px; }}
QGroupBox {{ border: 1px solid #334155; border-radius: 10px; margin-top: 16px; font-weight: 600; padding: 16px 8px 8px; background-color: #131b2e; }}
QGroupBox::title {{ subcontrol-origin: border; subcontrol-position: top left; top: -8px; left: 12px; padding: 2px 8px; color: {TX}; font-size: 11px; font-weight: 700; background-color: #131b2e; border-radius: 4px; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: {BG}; width: 8px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #334155; border-radius: 4px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: #475569; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
"""


UI_SCALE = 1.0


def clamp_ui_scale(value) -> int:
    """Keep the UI scale inside the supported 75-125% range."""
    try:
        return max(75, min(125, int(value)))
    except (TypeError, ValueError):
        return 100


def scaled_qss(scale: float = UI_SCALE) -> str:
    """Return the app stylesheet with every pixel dimension scaled."""
    def scale_px(match):
        return f"{max(1, round(int(match.group(1)) * scale))}px"
    return re.sub(r"(\d+)px", scale_px, QSS)


# -- helpers ---------------------------------------------------------------
def _label(text: str, cls: str = "") -> QLabel:
    lbl = QLabel(text)
    if cls:
        lbl.setObjectName(cls)
    return lbl


def _card() -> QFrame:
    frame = QFrame()
    frame.setObjectName("card")
    return frame


def _vbox(widget) -> QVBoxLayout:
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(12, 8, 12, 8)
    layout.setSpacing(4)
    return layout


def _separator() -> QFrame:
    line = QFrame()
    line.setFrameShape(QFrame.HLine)
    line.setStyleSheet(f"background-color: {GRID}; border: none; max-height: 1px;")
    return line


class CollapsibleCard(QFrame):
    """Folds a dashboard widget while reusing one button for collapse and expand."""

    toggled = Signal(bool, bool)

    def __init__(self, key, title, description, icon_name, body, parent=None):
        super().__init__(parent)
        self.key = key
        self.title = title
        self.description = description
        self.body = body
        self._collapsed = False
        self._anim = None
        self.setObjectName("collapsibleCard")
        self.setToolTip(f"{title} — {description}")
        self._paint(False)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        body_layout = body.layout()
        if body_layout is None:
            body_layout = QVBoxLayout(body)
        first_item = body_layout.itemAt(0)
        self.header_layout = first_item.layout() if first_item is not None else None
        if self.header_layout is None:
            self.header_layout = QHBoxLayout()
            body_layout.insertLayout(0, self.header_layout)

        self.collapsed_bar = QWidget()
        self.collapsed_bar.setFixedHeight(34)
        collapsed_layout = QHBoxLayout(self.collapsed_bar)
        collapsed_layout.setContentsMargins(4, 0, 4, 0)
        collapsed_layout.setSpacing(0)
        self.collapsed_bar.hide()

        self.toggle_btn = QPushButton()
        self.toggle_btn.setIcon(qta.icon("fa5s.chevron-up", color="#cbd5e1"))
        self.toggle_btn.setIconSize(QSize(10, 10))
        self.toggle_btn.setFixedSize(18, 18)
        self.toggle_btn.setStyleSheet(
            "QPushButton { background-color: #1e293b; color: #e2e8f0; "
            "border: 1px solid #475569; border-radius: 4px; "
            "font-size: 13px; font-weight: 700; }"
            "QPushButton:hover { background-color: #334155; border-color: #38bdf8; color: #ffffff; }"
        )
        self.toggle_btn.setToolTip(f"Collapse {title}")
        self.toggle_btn.clicked.connect(self.toggle)
        self.header_layout.addWidget(self.toggle_btn)
        root.addWidget(self.collapsed_bar)
        root.addWidget(body)
        self._icon_name = icon_name

    def _paint(self, hovered: bool) -> None:
        color = ACCENT if hovered else "transparent"
        background = "#131b2e" if hovered else "transparent"
        self.setStyleSheet(
            f"QFrame#collapsibleCard {{ background: {background}; "
            f"border: 1px solid {color}; border-radius: 8px; }}"
        )

    def enterEvent(self, event):
        self._paint(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._paint(False)
        super().leaveEvent(event)

    def is_collapsed(self) -> bool:
        return self._collapsed

    def toggle(self) -> None:
        self.set_collapsed(not self._collapsed)

    def set_collapsed(self, collapsed: bool, animate: bool = True) -> None:
        if collapsed == self._collapsed:
            return
        self._collapsed = collapsed
        self._animate_flag = animate
        self._move_toggle_button(collapsed)
        if not animate:
            self._finish(collapsed)
            return
        if collapsed:
            self.collapsed_bar.show()
            self.toggle_btn.setFixedSize(30, 30)
            self.toggle_btn.setIconSize(QSize(16, 16))
            self.toggle_btn.setIcon(qta.icon(self._icon_name, color=ACCENT))
            target = 36
        else:
            self.collapsed_bar.hide()
            self.body.show()
            self.toggle_btn.setFixedSize(18, 18)
            self.toggle_btn.setIconSize(QSize(10, 10))
            self.toggle_btn.setIcon(qta.icon("fa5s.chevron-up", color="#cbd5e1"))
            target = self.sizeHint().height()
        anim = QPropertyAnimation(self, b"maximumHeight")
        anim.setDuration(240)
        anim.setStartValue(self.height())
        anim.setEndValue(target)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.finished.connect(lambda: self._finish(collapsed))
        self._anim = anim
        anim.start()

    def _finish(self, collapsed: bool) -> None:
        self._anim = None
        self.setMinimumHeight(0)
        self.setMaximumHeight(16777215)
        self.collapsed_bar.setVisible(collapsed)
        self.body.setVisible(not collapsed)
        if collapsed:
            self.toggle_btn.setFixedSize(30, 30)
            self.toggle_btn.setIconSize(QSize(16, 16))
            self.toggle_btn.setIcon(qta.icon(self._icon_name, color=ACCENT))
        else:
            self.toggle_btn.setFixedSize(18, 18)
            self.toggle_btn.setIconSize(QSize(10, 10))
            self.toggle_btn.setIcon(qta.icon("fa5s.chevron-up", color="#cbd5e1"))
        self.toggle_btn.setToolTip(f"{'Expand' if collapsed else 'Collapse'} {self.title}")
        self.toggled.emit(collapsed, getattr(self, "_animate_flag", True))

    def _move_toggle_button(self, collapsed: bool) -> None:
        if collapsed:
            self.header_layout.removeWidget(self.toggle_btn)
            self.toggle_btn.setParent(self.collapsed_bar)
            self.collapsed_bar.layout().addWidget(self.toggle_btn, 0, Qt.AlignLeft)
        else:
            self.collapsed_bar.layout().removeWidget(self.toggle_btn)
            self.toggle_btn.setParent(self.body)
            self.header_layout.addWidget(self.toggle_btn)


def _short_log_time(text) -> str:
    """Compact timestamp for the list; the detail window keeps the full value."""
    text = str(text or "").strip()
    if not text:
        return "--:--"
    parts = text.split()
    clock = ":".join(parts[-1].split(":")[:2])
    if len(parts) > 1:
        date_bits = parts[0].split("-")
        date = f"{date_bits[1]}-{date_bits[2]}" if len(date_bits) == 3 else parts[0]
        return f"{date} {clock}"
    return clock


def _format_log_entry(entry: dict, max_message: int = 60) -> str:
    """Compact monospace row: short time, topic and an elided message."""
    time = _short_log_time(entry.get("time"))
    topics = str(entry.get("topics", "") or "")
    message = str(entry.get("message", "") or "")
    if len(message) > max_message:
        message = message[: max_message - 1] + "…"
    return f"{time:<11}  {topics:<14}  {message}"


def _full_log_line(entry: dict) -> str:
    """Tab-separated full row, ready for the clipboard."""
    time = str(entry.get("time", "") or "")
    topics = str(entry.get("topics", "") or "")
    message = str(entry.get("message", "") or "")
    return f"{time}\t{topics}\t{message}"


def _filter_logs(entries, query: str) -> list:
    needle = (query or "").strip().lower()
    if not needle:
        return list(entries)
    return [e for e in entries if needle in str(e.get("message", "") or "").lower()]


class AlarmPlayer:
    """Plays an audio file once without blocking the UI."""

    def __init__(self, parent=None):
        self.player = QMediaPlayer(parent)
        self.audio = QAudioOutput(parent)
        self.player.setAudioOutput(self.audio)
        self.audio.setVolume(1.0)
        self.player.mediaStatusChanged.connect(self._on_status)
        self.player.errorOccurred.connect(self._on_error)
        self.last_error = ""

    def play(self, path, times: int = 1) -> None:
        self._remaining = times
        self.last_error = ""
        self.player.stop()
        self.player.setSource(QUrl.fromLocalFile(str(Path(path).resolve())))
        self.player.play()

    def _on_status(self, status) -> None:
        if status == QMediaPlayer.MediaStatus.EndOfMedia and self._remaining > 1:
            self._remaining -= 1
            self.player.setPosition(0)
            self.player.play()

    def _on_error(self, error, error_string: str) -> None:
        self.last_error = error_string or str(error)


_alarm_player = None
_warning_player = None


def _play_audio_once(path, holder_name: str) -> bool:
    holder = globals().get(holder_name)
    if path is not None and path.is_file():
        if QMediaPlayer is None:
            return False
        if holder is None:
            from PySide6.QtWidgets import QApplication
            holder = AlarmPlayer(QApplication.instance())
            globals()[holder_name] = holder
        holder.play(path, 1)
        return True

    # Fallback when the audio file or multimedia backend is unavailable.
    def fallback_beep():
        try:
            from PySide6.QtWidgets import QApplication
            QApplication.beep()
        except Exception:
            pass

    if sys.platform == "win32":
        try:
            import winsound

            def win_beep():
                try:
                    winsound.Beep(1000, 120)
                except Exception:
                    pass

            QTimer.singleShot(0, win_beep)
            return False
        except Exception:
            pass
    QTimer.singleShot(0, fallback_beep)
    return False


def _play_sound(choice: str, holder_name: str = "_alarm_player") -> bool:
    """Play a bundled or user-uploaded sound; fall back to a beep if missing."""
    choice = choice or ""
    if choice.startswith("bundled:"):
        relative = choice.split(":", 1)[1]
        path = resource_path(relative)
        if not path.is_file():
            legacy_path = resource_path(f"assets/Sounds/{Path(relative).name}")
            if legacy_path.is_file():
                path = legacy_path
    elif choice.startswith("custom:"):
        path = user_path(choice.split(":", 1)[1])
    elif choice.replace("\\", "/").startswith("alarms/"):
        path = user_path(choice)
    else:
        path = None
    return _play_audio_once(path, holder_name)


def _play_alarm() -> None:
    _play_sound(DEFAULT_ALARM_SOUND, "_alarm_player")


def _play_warning() -> None:
    _play_sound(DEFAULT_WARNING_SOUND, "_warning_player")


def _dns_loss_exceeded(pings) -> bool:
    """True when any DNS target has more than 1% packet loss."""
    return any(
        getattr(p, "loss_pct", None) is not None and p.loss_pct > 1.0
        for p in (pings or [])
    )


def _rgba(hexcolor: str, alpha: float) -> str:
    c = QColor(hexcolor)
    return f"rgba({c.red()},{c.green()},{c.blue()},{alpha})"


class TimeAxis(pg.AxisItem):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.enableAutoSIPrefix(False)

    def tickStrings(self, values, scale, spacing):
        out = []
        for v in values:
            try:
                number = float(v)
                out.append(
                    format_axis_clock(number, spacing < 60) if number > 1e8
                    else format_axis_ago(-number)
                )
            except (TypeError, ValueError):
                out.append(str(v))
        return out


class BpsAxis(pg.AxisItem):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.enableAutoSIPrefix(False)

    def tickStrings(self, values, scale, spacing):
        out = []
        for v in values:
            try:
                v = float(v)
                if v <= 0:
                    out.append("0")
                elif v >= 1e9:
                    d = 1 if (v % 1e9 != 0) else 0
                    out.append(f"{v/1e9:.{d}f} Gbps")
                elif v >= 1e6:
                    d = 1 if (v % 1e6 != 0) else 0
                    out.append(f"{v/1e6:.{d}f} Mbps")
                elif v >= 1e3:
                    d = 1 if (v % 1e3 != 0) else 0
                    out.append(f"{v/1e3:.{d}f} Kbps")
                else:
                    out.append(f"{v:.0f} bps")
            except (TypeError, ValueError):
                out.append(str(v))
        return out


# -- widgets ---------------------------------------------------------------
class StatusPill(QLabel):
    def __init__(self):
        super().__init__("WAITING")
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumWidth(84)
        self.setStyleSheet(
            f"background: {INPUT_BG}; color: {MUTED}; border: 1px solid {BORDER}; "
            "border-radius: 6px; padding: 3px 10px; font-size: 10px; font-weight: 700; letter-spacing: 0.5px;"
        )

    def set_state(self, state: str):
        state = (state or "").upper()
        if state == "ONLINE":
            color = GREEN
        elif state == "DEGRADED":
            color = AMBER
        elif state == "OFFLINE":
            color = RED
        else:
            color = MUTED
        self.setText(state or "WAITING")
        self.setStyleSheet(
            f"background: {INPUT_BG}; color: {color}; border: 1px solid {color}; "
            "border-radius: 6px; padding: 3px 10px; font-size: 10px; font-weight: 700; letter-spacing: 0.5px;"
        )


class SystemStatusLabel(QLabel):
    def __init__(self):
        super().__init__()
        self.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.setTextFormat(Qt.RichText)
        self.setStyleSheet("font-size: 9px;")
        self.set_state("CONNECTING", None)

    def set_state(self, state: str, uptime_s: float | None) -> None:
        state = (state or "WAITING").upper()
        color = {
            "ONLINE": GREEN,
            "DEGRADED": AMBER,
            "OFFLINE": RED,
        }.get(state, MUTED)
        self.setText(
            f'<span style="color:{color};font-weight:700;">{state}</span>'
            f'<span style="color:{MUTED};"> · UPTIME {format_uptime(uptime_s)}</span>'
        )


class MetricBar(QWidget):
    def __init__(self, title: str, color: str):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        head = QHBoxLayout()
        head.addWidget(_label(title, "section"))
        head.addStretch(1)
        self.value_label = _label("--", "metricSmall")
        head.addWidget(self.value_label)
        layout.addLayout(head)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.bar.setStyleSheet(f"QProgressBar::chunk {{ background-color: {color}; border-radius: 4px; }}")
        layout.addWidget(self.bar)
        self._color = color

    def set_value(self, value):
        if value is None:
            self.value_label.setText("--")
            self.bar.setValue(0)
            return
        self.value_label.setText(f"{value:.0f}%")
        self.bar.setValue(int(max(0, min(100, value))))


class StatTile(QWidget):
    def __init__(self, title: str, unit: str):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(_label(title, "section"))
        row = QHBoxLayout()
        row.setSpacing(4)
        self.value_label = _label("--", "big")
        row.addWidget(self.value_label)
        row.addWidget(_label(unit, "unit"))
        row.addStretch(1)
        layout.addLayout(row)

    def set_value(self, value):
        if value is None:
            self.value_label.setText("--")
            return
        self.value_label.setText(f"{value:.1f}")


class PingRow(QWidget):
    def __init__(self, target):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(6)
        left = QVBoxLayout()
        left.setSpacing(0)
        left.addWidget(_label(target.name, "pingName"))
        left.addWidget(_label(target.host, "muted"))
        layout.addLayout(left)
        layout.addStretch(1)
        right = QVBoxLayout()
        right.setSpacing(0)
        right.setAlignment(Qt.AlignRight)
        self.avg_label = _label("--", "metricSmall")
        self.avg_label.setAlignment(Qt.AlignRight)
        right.addWidget(self.avg_label)
        self.loss_label = _label("loss --", "muted")
        self.loss_label.setAlignment(Qt.AlignRight)
        right.addWidget(self.loss_label)
        layout.addLayout(right)
        self._target = target

    def update_stats(self, stats: PingStats):
        if stats.avg_ms is None:
            self.avg_label.setText("--")
        else:
            self.avg_label.setText(f"{stats.avg_ms:.1f} ms")
        loss = stats.loss_pct
        if loss is None:
            self.loss_label.setText("loss --")
            self.loss_label.setStyleSheet(f"color: {MUTED}; font-size: 10px;")
            return
        color = GREEN if loss <= 0.5 else AMBER if loss < 5 else RED
        self.loss_label.setText(f"loss {loss:.1f}%")
        self.loss_label.setStyleSheet(f"color: {color}; font-size: 10px;")


def _link_speed_text(mbps: float | None) -> str:
    if not mbps or mbps <= 0:
        return "--"
    if mbps >= 1000:
        return f"{mbps / 1000:.0f}G" if (mbps % 1000) < 1 else f"{mbps / 1000:.1f}G"
    return f"{mbps:.0f}M"


class PortRow(QWidget):
    """Compact per-port link status for SwOS switches."""

    def __init__(self, iface):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(6)
        layout.addWidget(_label(iface.label or iface.name, "pingName"))
        layout.addStretch(1)
        self.speed_lbl = _label("--", "metricSmall")
        self.speed_lbl.setAlignment(Qt.AlignRight)
        layout.addWidget(self.speed_lbl)
        self.status_lbl = _label("WAITING", "muted")
        self.status_lbl.setAlignment(Qt.AlignRight)
        layout.addWidget(self.status_lbl)

    def update(self, reading) -> None:
        if reading is None or reading.link_up is None:
            status, color, speed = "WAITING", MUTED, "--"
        elif reading.link_up:
            status, color = "LINK UP", GREEN
            speed = _link_speed_text(reading.speed_mbps)
        else:
            status, color, speed = "LINK DOWN", RED, "--"
        self.status_lbl.setText(status)
        self.status_lbl.setStyleSheet(f"color: {color}; font-size: 10px; font-weight: 700;")
        self.speed_lbl.setText(speed)


class TrafficChart(QFrame):
    def __init__(self, iface: InterfaceConfig, window_seconds: int):
        super().__init__()
        self.setObjectName("card")
        self.iface = iface
        self.window_seconds = window_seconds
        self._ymax = None
        self._link_text = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 8)
        root.setSpacing(4)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.dot = QLabel()
        self.dot.setFixedSize(8, 8)
        self.dot.setStyleSheet(f"background-color: {MUTED}; border-radius: 4px;")
        head.addWidget(self.dot)
        head.addWidget(_label(iface.label.upper() or iface.name.upper(), "chartTitle"))
        head.addWidget(_label(iface.name, "muted"))
        head.addStretch(1)
        self.link = QLabel("WAITING")
        self.link.setStyleSheet(f"color: {MUTED}; font-size: 10px; font-weight: 700;")
        head.addWidget(self.link)
        root.addLayout(head)

        rates = QHBoxLayout()
        rates.setSpacing(16)
        rates.addLayout(self._rate_block("RX", RX, "rx"))
        rates.addLayout(self._rate_block("TX", TX, "tx"))
        rates.addStretch(1)
        root.addLayout(rates)

        self.plot = pg.PlotWidget(axisItems={"left": BpsAxis("left"), "bottom": TimeAxis("bottom")})
        self.plot.setBackground(CARD_INNER)
        self.plot.setMinimumHeight(120)
        item = self.plot.getPlotItem()
        item.hideButtons()
        item.setMenuEnabled(False)
        item.setMouseEnabled(x=False, y=False)
        self.plot.setXRange(-window_seconds, 0, padding=0)
        self.plot.setYRange(0, 1_000_000, padding=0)
        self.plot.showGrid(x=True, y=True, alpha=0.06)
        for name in ("left", "bottom"):
            axis = self.plot.getAxis(name)
            axis.setPen(pg.mkPen(GRID))
            axis.setTextPen(pg.mkPen(MUTED))
            axis.setStyle(tickLength=3, tickTextOffset=4)
        self.plot.getAxis("left").setWidth(68)

        self.rx_curve = self.plot.plot(
            pen=pg.mkPen(RX, width=2), fillLevel=0, brush=pg.mkBrush(244, 63, 94, 35),
        )
        self.tx_curve = self.plot.plot(
            pen=pg.mkPen(TX, width=2), fillLevel=0, brush=pg.mkBrush(56, 189, 248, 35),
        )
        root.addWidget(self.plot)

        self._x_grid = []
        self._target_rx = []
        self._target_tx = []
        self._display_rx = []
        self._display_tx = []
        self._anim = QTimer(self)
        self._anim.setInterval(33)
        self._anim.timeout.connect(self._animate)

    def _rate_block(self, label: str, color: str, attr: str):
        layout = QVBoxLayout()
        layout.setSpacing(0)
        title = _label(label, "muted")
        title.setStyleSheet(f"color: {color}; font-size: 9px; font-weight: 700;")
        layout.addWidget(title)
        value = _label("--", "rate")
        value.setStyleSheet(f"color: {color}; font-family: {FONT_MONO}; font-size: 12px; font-weight: 700;")
        setattr(self, f"{attr}_value", value)
        layout.addWidget(value)
        return layout

    def _set_link(self, text: str, color: str):
        self.link.setText(text)
        self.link.setStyleSheet(f"color: {color}; font-size: 10px; font-weight: 700;")
        if hasattr(self, "dot"):
            self.dot.setStyleSheet(f"background-color: {color}; border-radius: 4px;")

    def _draw(self, history, now, wall_now=None):
        points = [p for p in history if (now - self.window_seconds - 1.0) <= p[0]]
        if not points:
            self.rx_curve.setData([], [])
            self.tx_curve.setData([], [])
            self._anim.stop()
            return
        if wall_now:
            right = float(wall_now)
            xs = [right - (now - p[0]) for p in points]
        else:
            right = 0.0
            xs = [p[0] - now for p in points]
        rx = median_filter([p[1] for p in points])
        tx = median_filter([p[2] for p in points])

        start = right - self.window_seconds
        # Hanya gambar rentang yang benar-benar memiliki sampel. Grid penuh
        # window + np.interp(left/right=...) mengisi waktu tanpa data dengan
        # nilai sampel pertama/terakhir, sehingga garis tampak memanjang
        # sampai NOW walaupun baru beberapa detik datanya masuk.
        first_x, last_x = xs[0], xs[-1]
        steps = max(1, int(round(last_x - first_x)))
        grid = list(np.linspace(first_x, last_x, steps + 1))
        self._x_grid = grid
        self._target_rx = list(np.interp(grid, xs, rx, left=rx[0], right=rx[-1]))
        self._target_tx = list(np.interp(grid, xs, tx, left=tx[0], right=tx[-1]))
        # Render directly; smooth_series already provides enough visual smoothing.
        self._display_rx = list(self._target_rx)
        self._display_tx = list(self._target_tx)

        peak = robust_peak(rx + tx)
        # A percentile alone hides a genuine sustained rise: if several recent
        # samples clearly exceed the current scale, follow them instead.
        reference = max(self._ymax if self._ymax is not None else peak, 1000.0)
        for curve in (rx, tx):
            tail = [v for v in curve[-5:] if v is not None]
            if sum(1 for v in tail if v > reference * 1.25) >= 2:
                peak = max(peak, max(tail))
        if peak > 0:
            target = nice_ceiling(peak * 1.15)
        else:
            target = 1_000_000.0
        if self._ymax is None or target > self._ymax:
            self._ymax = target
        else:
            self._ymax = self._ymax + (target - self._ymax) * 0.2
        self.plot.setXRange(start, right, padding=0)
        self.plot.setYRange(0, max(self._ymax, 1000.0), padding=0)
        self._apply_gradient()
        self._render_curves()

    def _apply_gradient(self) -> None:
        top = max(self._ymax or 1_000_000.0, 1000.0)
        for curve, color in ((self.rx_curve, RX), (self.tx_curve, TX)):
            base = QColor(color)
            gradient = QLinearGradient(0, 0, 0, top)
            gradient.setColorAt(0.0, QColor(base.red(), base.green(), base.blue(), 95))
            gradient.setColorAt(1.0, QColor(base.red(), base.green(), base.blue(), 4))
            curve.setBrush(QBrush(gradient))

    def _render_curves(self) -> None:
        if not self._x_grid:
            return
        sx, ry = smooth_series(self._x_grid, self._display_rx)
        _, ty = smooth_series(self._x_grid, self._display_tx)
        self.rx_curve.setData(sx, ry)
        self.tx_curve.setData(sx, ty)

    def _animate(self) -> None:
        if not self._x_grid:
            return
        factor = 0.28
        new_rx, new_tx = [], []
        moving = False
        for current, target in zip(self._display_rx, self._target_rx):
            value = current + (target - current) * factor
            if abs(target - value) > 1.0:
                moving = True
            new_rx.append(value)
        for current, target in zip(self._display_tx, self._target_tx):
            value = current + (target - current) * factor
            if abs(target - value) > 1.0:
                moving = True
            new_tx.append(value)
        self._display_rx, self._display_tx = new_rx, new_tx
        self._render_curves()
        if not moving:
            self._anim.stop()

    def update_reading(self, snapshot: Snapshot, history, error_msg: str = ""):
        iface = snapshot.interfaces.get(self.iface.name)
        if iface is not None:
            if iface.link_up is True:
                speed = iface.speed_mbps
                if speed and speed >= 1000:
                    text = f"{speed/1000:.0f}G" if (speed % 1000) < 1 else f"{speed/1000:.1f}G"
                elif speed:
                    text = f"{speed:.0f}M"
                else:
                    text = "LINK UP"
                self._set_link(text, GREEN)
            elif iface.link_up is False:
                self._set_link("Link Down", RED)
            else:
                self._set_link("WAITING", MUTED)
            if iface.rx_bps is not None:
                self.rx_value.setText(format_bps(iface.rx_bps))
            if iface.tx_bps is not None:
                self.tx_value.setText(format_bps(iface.tx_bps))
        if error_msg:
            self._set_link("NOT FOUND", RED)
        self._draw(history, snapshot.now, snapshot.wall_now)


class HeaderBar(QFrame):
    setup_clicked = Signal()
    settings_clicked = Signal()
    pause_clicked = Signal()
    scale_changed = Signal(int)

    def __init__(self, config: AppConfig):
        super().__init__()
        self.setObjectName("toolbar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(12)

        titles = QVBoxLayout()
        titles.setSpacing(1)
        titles.addWidget(_label("MikroTik Real-Time Monitor", "title"))
        _dev = config.router.ros_version if getattr(config.router, "device_type", "routeros") == "swos" else f"ROS {config.router.ros_version}"
        titles.addWidget(_label(f"{config.router.name}   ·   {config.router.host}   ·   {_dev}", "subtitle"))
        layout.addLayout(titles)
        layout.addStretch(1)

        control_height = 28
        self.pause_btn = QPushButton()
        self.pause_btn.setIcon(qta.icon("fa5s.pause", color="#dee2e6"))
        self.pause_btn.setToolTip("Pause updates")
        self.pause_btn.setAccessibleName("Pause updates")
        self.pause_btn.setFixedSize(34, control_height)
        self.pause_btn.setStyleSheet("QPushButton { padding: 3px; }")
        self.pause_btn.clicked.connect(self.pause_clicked.emit)
        layout.addWidget(self.pause_btn, 0, Qt.AlignVCenter)

        self.scale_btn = QPushButton("100%")
        self.scale_btn.setToolTip("UI scale")
        self.scale_btn.setFixedHeight(control_height)
        self.scale_menu = QMenu(self.scale_btn)
        for percent in (75, 85, 100, 110, 125):
            action = self.scale_menu.addAction(f"{percent}%")
            action.triggered.connect(lambda _, p=percent: self.scale_changed.emit(p))
        self.scale_btn.setMenu(self.scale_menu)
        layout.addWidget(self.scale_btn, 0, Qt.AlignVCenter)

        self.fullscreen_btn = QPushButton()
        self.fullscreen_btn.setIcon(qta.icon("fa5s.expand", color="#dee2e6"))
        self.fullscreen_btn.setFixedSize(34, control_height)
        self.fullscreen_btn.setToolTip("Toggle fullscreen")
        self.fullscreen_btn.setAccessibleName("Toggle fullscreen")
        self.fullscreen_btn.setStyleSheet("QPushButton { padding: 3px; }")
        self.fullscreen_btn.clicked.connect(self._toggle_fullscreen)
        layout.addWidget(self.fullscreen_btn, 0, Qt.AlignVCenter)

        self.settings_btn = QPushButton()
        self.settings_btn.setIcon(qta.icon("fa5s.cog", color="#38bdf8"))
        self.settings_btn.setToolTip("Settings")
        self.settings_btn.setAccessibleName("Settings")
        self.settings_btn.setFixedSize(34, control_height)
        self.settings_btn.setStyleSheet("QPushButton { padding: 3px; }")
        self.settings_btn.clicked.connect(self.settings_clicked.emit)
        layout.addWidget(self.settings_btn, 0, Qt.AlignVCenter)

        self.setup_btn = QPushButton()
        self.setup_btn.setIcon(qta.icon("fa5s.power-off", color="#f87171"))
        self.setup_btn.setToolTip("Disconnect from router")
        self.setup_btn.setAccessibleName("Disconnect from router")
        self.setup_btn.setFixedSize(34, control_height)
        self.setup_btn.setStyleSheet(
            "QPushButton { background: #1e293b; color: #f87171; border: 1px solid #7f1d1d; "
            "border-radius: 6px; padding: 3px; font-weight: 600; } "
            "QPushButton:hover { background: #334155; border-color: #ef4444; }"
        )
        self.setup_btn.clicked.connect(self.setup_clicked.emit)
        layout.addWidget(self.setup_btn, 0, Qt.AlignVCenter)

        self.pill = StatusPill()
        layout.addWidget(self.pill, 0, Qt.AlignVCenter)

        self.uptime_widget = QWidget()
        uptime = QVBoxLayout(self.uptime_widget)
        uptime.setContentsMargins(0, 0, 0, 0)
        uptime.setSpacing(1)
        uptime_label = _label("UPTIME", "muted")
        uptime_label.setAlignment(Qt.AlignRight)
        uptime.addWidget(uptime_label)
        self.uptime = _label("--:--:--", "metricSmall")
        self.uptime.setAlignment(Qt.AlignRight)
        uptime.addWidget(self.uptime)
        layout.addWidget(self.uptime_widget)
        if getattr(config.router, "device_type", "routeros") != "swos":
            self.pill.hide()
            self.uptime_widget.hide()

    def _toggle_fullscreen(self) -> None:
        window = self.window()
        if window.isFullScreen():
            window.showNormal()
            self.fullscreen_btn.setIcon(qta.icon("fa5s.expand", color="#dee2e6"))
            self.fullscreen_btn.setToolTip("Toggle fullscreen")
        else:
            window.showFullScreen()
            self.fullscreen_btn.setIcon(qta.icon("fa5s.compress", color="#dee2e6"))
            self.fullscreen_btn.setToolTip("Exit fullscreen")


class LogDetailWindow(QDialog):
    """Separate log window with the native OS title bar."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Router Logs — Detail")
        self.setStyleSheet(scaled_qss())
        self.setMinimumSize(640, 420)
        self.resize(900, 560)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        tools = QHBoxLayout()
        tools.setContentsMargins(12, 8, 12, 6)
        tools.setSpacing(8)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filter message…")
        self.search_edit.textChanged.connect(self._apply_filter)
        tools.addWidget(self.search_edit, 1)
        self.log_count_label = _label("0 entries", "muted")
        tools.addWidget(self.log_count_label)
        copy_btn = QPushButton("Copy selected")
        copy_btn.clicked.connect(self.copy_selected)
        tools.addWidget(copy_btn)
        root.addLayout(tools)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Time", "Topics", "Message"])
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 190)
        self.table.setColumnWidth(1, 180)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(True)
        root.addWidget(self.table, 1)
        self._logs = []
        self._visible = []

    def set_logs(self, entries) -> None:
        self._logs = list(entries or [])
        self._apply_filter()

    def _apply_filter(self) -> None:
        self._visible = _filter_logs(self._logs, self.search_edit.text())
        self.table.setRowCount(len(self._visible))
        for row, entry in enumerate(self._visible):
            values = (
                str(entry.get("time", "") or ""),
                str(entry.get("topics", "") or ""),
                str(entry.get("message", "") or ""),
            )
            for col, value in enumerate(values):
                self.table.setItem(row, col, QTableWidgetItem(value))
        suffix = f" / {len(self._logs)}" if len(self._visible) != len(self._logs) else ""
        self.log_count_label.setText(f"{len(self._visible)}{suffix} entries")

    def copy_selected(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()})
        if not rows:
            return
        lines = [_full_log_line(self._visible[i]) for i in rows if i < len(self._visible)]
        if lines:
            from PySide6.QtWidgets import QApplication
            QApplication.clipboard().setText("\n".join(lines))


class ApiRequestWorker(QThread):
    result = Signal(object)
    error = Signal(str)

    def __init__(self, fn):
        super().__init__()
        self._fn = fn

    def run(self) -> None:
        try:
            self.result.emit(self._fn())
        except Exception as exc:  # noqa: BLE001
            self.error.emit(str(exc))


class ActiveUserPollWorker(QThread):
    result = Signal(object)
    error = Signal(str)
    interval_seconds = 1.0

    def __init__(self, host: str, api_config: ApiConfig, service: str):
        super().__init__()
        self.host = host
        self.api_config = api_config
        self.service = service
        self._stop_event = threading.Event()
        self._refresh_event = threading.Event()

    def request_refresh(self) -> None:
        self._refresh_event.set()

    def stop(self) -> None:
        self._stop_event.set()
        self._refresh_event.set()

    @property
    def is_stopping(self) -> bool:
        return self._stop_event.is_set()

    def run(self) -> None:
        api = RouterOsApi(self.host, self.api_config)
        last_session_ids = None
        try:
            while not self._stop_event.is_set():
                started = time.monotonic()
                try:
                    if self.service == "pppoe":
                        users = api.list_active_users(
                            self.service, include_interface_stats=False,
                        )
                        session_ids = frozenset(user.session_id for user in users)
                        if session_ids != last_session_ids:
                            self.result.emit(users)
                            last_session_ids = session_ids
                        users = api.add_pppoe_interface_counters(users)
                    else:
                        users = api.list_active_users(self.service)
                    self.result.emit(users)
                except Exception as exc:  # noqa: BLE001
                    self.error.emit(str(exc))
                    api.close()
                wait = max(0.0, self.interval_seconds - (time.monotonic() - started))
                self._refresh_event.wait(wait)
                self._refresh_event.clear()
        finally:
            api.close()


class _NumericTableItem(QTableWidgetItem):
    def __lt__(self, other) -> bool:
        left = self.data(Qt.UserRole + 1)
        right = other.data(Qt.UserRole + 1)
        if left is not None and right is not None:
            return float(left) < float(right)
        if left is None and right is not None:
            return False
        if right is None and left is not None:
            return True
        return super().__lt__(other)


def _format_byte_count(value: int | None) -> str:
    if value is None:
        return "--"
    amount = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if amount < 1024 or unit == "TiB":
            return f"{amount:.0f} {unit}" if unit == "B" else f"{amount:.1f} {unit}"
        amount /= 1024
    return f"{amount:.1f} TiB"


def _run_router_api_action(host: str, config: ApiConfig, action):
    api = RouterOsApi(host, config)
    try:
        return action(api)
    finally:
        api.close()


class UserDetailPanel(QWidget):
    """Active PPPoE or HotSpot sessions and their traffic counters."""

    back_requested = Signal()

    def __init__(self, host: str, api_config: ApiConfig, service: str, parent=None):
        super().__init__(parent)
        self.host = host
        self.api_config = api_config
        self.service = service
        self._worker = None
        self._poll_worker = None
        self._request_kind = ""
        self._pending_refresh = False
        self._pending_reconnect = ""
        self._restart_polling_when_stopped = False
        self._counter_samples = {}
        self._users_by_id = {}
        self._user_rates = {}
        self._current_page = 0
        self._page_size = 10
        service_label = "PPPoE" if service == "pppoe" else "HotSpot"
        self.setWindowTitle(f"{service_label} Users")
        self.setStyleSheet(scaled_qss())

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        tools = QHBoxLayout()
        tools.setContentsMargins(12, 8, 12, 6)
        tools.setSpacing(8)
        self.back_btn = QPushButton("Back")
        self.back_btn.setIcon(qta.icon("fa5s.arrow-left", color="#38bdf8"))
        self.back_btn.clicked.connect(self.back_requested.emit)
        tools.addWidget(self.back_btn)
        self.service_title_label = _label(f"{service_label} Users", "title")
        tools.addWidget(self.service_title_label)
        self.status_label = _label("Connecting to RouterOS API…", "muted")
        tools.addWidget(self.status_label, 1)
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.setIcon(qta.icon("fa5s.sync-alt", color="#38bdf8"))
        self.refresh_btn.clicked.connect(self.refresh)
        tools.addWidget(self.refresh_btn)
        self.reconnect_btn = QPushButton("Reconnect")
        self.reconnect_btn.setIcon(qta.icon("fa5s.plug", color="#f59e0b"))
        self.reconnect_btn.setToolTip("Disconnect the selected session so the client can reconnect")
        self.reconnect_btn.setEnabled(False)
        self.reconnect_btn.clicked.connect(self._reconnect_selected)
        tools.addWidget(self.reconnect_btn)
        root.addLayout(tools)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels([
            "User", "Address", "Stats Tx", "Stats Rx", "Rx Rate", "Tx Rate",
        ])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        for column in range(2, 6):
            self.table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeToContents)
        header = self.table.horizontalHeader()
        header.setSortIndicatorShown(True)
        header.setSortIndicator(0, Qt.AscendingOrder)
        header.sectionClicked.connect(self._on_sort_section_clicked)
        self.table.setSortingEnabled(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.itemSelectionChanged.connect(self._update_reconnect_button)
        root.addWidget(self.table, 1)

        pagination = QHBoxLayout()
        pagination.setContentsMargins(12, 6, 12, 10)
        pagination.setSpacing(8)
        self.previous_page_btn = QPushButton("Previous")
        self.previous_page_btn.clicked.connect(lambda: self._change_page(-1))
        pagination.addWidget(self.previous_page_btn)
        self.page_label = _label("0 users · Page 1 of 1", "muted")
        pagination.addWidget(self.page_label, 1)
        pagination.addWidget(_label("Users per page:", "muted"))
        self.page_size_combo = QComboBox()
        self.page_size_combo.addItems(["10", "15", "20"])
        self.page_size_combo.setCurrentText(str(self._page_size))
        self.page_size_combo.currentTextChanged.connect(self._on_page_size_changed)
        pagination.addWidget(self.page_size_combo)
        self.next_page_btn = QPushButton("Next")
        self.next_page_btn.clicked.connect(lambda: self._change_page(1))
        pagination.addWidget(self.next_page_btn)
        root.addLayout(pagination)

    def refresh(self) -> None:
        if self._poll_worker is not None and self._poll_worker.isRunning():
            self.status_label.setText("Refreshing active users…")
            self._poll_worker.request_refresh()
        elif self.isVisible():
            self._start_polling()

    def set_users(self, users: list[ActiveUser], now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        selected = self._selected_session()
        selected_id = selected[0] if selected else ""
        samples = {}
        user_rates = {}
        for user in users:
            previous = self._counter_samples.get(user.session_id)
            tx_rate = rx_rate = None
            if previous is not None:
                elapsed = now - previous[2]
                tx_rate = compute_bps(previous[0], user.tx_bytes, elapsed)
                rx_rate = compute_bps(previous[1], user.rx_bytes, elapsed)
            if user.session_id:
                samples[user.session_id] = (user.tx_bytes, user.rx_bytes, now)
            user_rates[user.session_id] = (tx_rate, rx_rate)

        self._users_by_id = {user.session_id: user for user in users}
        self._user_rates = user_rates
        self._counter_samples = samples
        self._render_page(selected_id)
        status = f"{len(users)} active sessions · live rates (1 s)"
        if any(user.tx_bytes is None or user.rx_bytes is None for user in users):
            status += " · some traffic counters unavailable"
        self.status_label.setText(status)
        self._update_reconnect_button()

    def _ordered_users(self) -> list[ActiveUser]:
        header = self.table.horizontalHeader()
        column = header.sortIndicatorSection()
        descending = header.sortIndicatorOrder() == Qt.DescendingOrder
        rows = list(self._users_by_id.values())

        def sort_value(user: ActiveUser):
            tx_rate, rx_rate = self._user_rates.get(user.session_id, (None, None))
            return (
                tuple(
                    (1, int(part)) if part.isdigit() else (0, part.casefold())
                    for part in re.split(r"(\d+)", user.name)
                ) if column == 0 else
                user.address.casefold() if column == 1 else
                user.tx_bytes if column == 2 else
                user.rx_bytes if column == 3 else
                rx_rate if column == 4 else
                tx_rate
            )

        present = [user for user in rows if sort_value(user) is not None]
        missing = [user for user in rows if sort_value(user) is None]
        present.sort(key=sort_value, reverse=descending)
        missing.sort(key=lambda user: (
            tuple(
                (1, int(part)) if part.isdigit() else (0, part.casefold())
                for part in re.split(r"(\d+)", user.name)
            ),
            user.session_id,
        ))
        return present + missing

    def _render_page(self, selected_id: str = "") -> None:
        ordered_users = self._ordered_users()
        page_count = max(1, (len(ordered_users) + self._page_size - 1) // self._page_size)
        self._current_page = min(self._current_page, page_count - 1)
        if selected_id:
            selected_index = next(
                (index for index, user in enumerate(ordered_users)
                 if user.session_id == selected_id),
                None,
            )
            if selected_index is not None:
                self._current_page = selected_index // self._page_size

        start = self._current_page * self._page_size
        page_users = ordered_users[start:start + self._page_size]
        existing_rows = {}
        existing_order = []
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            session_id = str(item.data(Qt.UserRole) or "") if item is not None else ""
            if session_id:
                existing_rows[session_id] = row
                existing_order.append(session_id)
        rebuild = existing_order != [user.session_id for user in page_users]
        self.table.setUpdatesEnabled(False)
        try:
            if rebuild:
                self.table.setRowCount(len(page_users))
            for index, user in enumerate(page_users):
                tx_rate, rx_rate = self._user_rates.get(user.session_id, (None, None))
                row = index if rebuild else existing_rows[user.session_id]
                if rebuild:
                    items = (
                        QTableWidgetItem(user.name or "--"),
                        QTableWidgetItem(user.address or "--"),
                        _NumericTableItem(_format_byte_count(user.tx_bytes)),
                        _NumericTableItem(_format_byte_count(user.rx_bytes)),
                        _NumericTableItem(format_bps(rx_rate)),
                        _NumericTableItem(format_bps(tx_rate)),
                    )
                    items[0].setData(Qt.UserRole, user.session_id)
                    items[2].setToolTip("Total bytes sent by the router (bytes-out)")
                    items[3].setToolTip("Total bytes received by the router (bytes-in)")
                    items[4].setToolTip("Live Rx rate, measured since the previous sample")
                    items[5].setToolTip("Live Tx rate, measured since the previous sample")
                else:
                    items = tuple(self.table.item(row, column) for column in range(6))
                    values = (
                        user.name or "--",
                        user.address or "--",
                        _format_byte_count(user.tx_bytes),
                        _format_byte_count(user.rx_bytes),
                        format_bps(rx_rate),
                        format_bps(tx_rate),
                    )
                    numeric_values = (
                        None, None, user.tx_bytes, user.rx_bytes, rx_rate, tx_rate,
                    )
                    for column, item in enumerate(items):
                        if item.text() != values[column]:
                            item.setText(values[column])
                        if column >= 2:
                            item.setData(Qt.UserRole + 1, numeric_values[column])
                for column, item in enumerate(items):
                    if column >= 2:
                        numeric = (
                            user.tx_bytes if column == 2 else
                            user.rx_bytes if column == 3 else
                            rx_rate if column == 4 else
                            tx_rate
                        )
                        item.setData(Qt.UserRole + 1, numeric)
                    if rebuild:
                        self.table.setItem(row, column, item)
        finally:
            self.table.setUpdatesEnabled(True)
        if selected_id:
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                if item is not None and item.data(Qt.UserRole) == selected_id:
                    self.table.selectRow(row)
                    break

        first = start + 1 if ordered_users else 0
        last = min(start + len(page_users), len(ordered_users))
        self.page_label.setText(
            f"Showing {first}–{last} of {len(ordered_users)} · "
            f"Page {self._current_page + 1} of {page_count}"
        )
        self.previous_page_btn.setEnabled(self._current_page > 0)
        self.next_page_btn.setEnabled(self._current_page < page_count - 1)

    def _change_page(self, offset: int) -> None:
        page_count = max(
            1, (len(self._users_by_id) + self._page_size - 1) // self._page_size,
        )
        self._current_page = max(0, min(self._current_page + offset, page_count - 1))
        self.table.clearSelection()
        self._render_page()

    def _on_page_size_changed(self, value: str) -> None:
        self._page_size = int(value)
        self._current_page = 0
        self.table.clearSelection()
        self._render_page()

    def _on_sort_section_clicked(self, column: int) -> None:
        header = self.table.horizontalHeader()
        if column == header.sortIndicatorSection():
            order = (
                Qt.AscendingOrder
                if header.sortIndicatorOrder() == Qt.DescendingOrder
                else Qt.DescendingOrder
            )
        else:
            order = Qt.DescendingOrder
        header.setSortIndicator(column, order)
        selected = self._selected_session()
        self._render_page(selected[0] if selected else "")

    def _start_polling(self) -> None:
        if self._poll_worker is not None:
            if self._poll_worker.isRunning():
                if self._poll_worker.is_stopping:
                    self._restart_polling_when_stopped = True
                return
            self._poll_worker = None
        self._restart_polling_when_stopped = False
        worker = ActiveUserPollWorker(self.host, self.api_config, self.service)
        worker.result.connect(self._on_users_polled)
        worker.error.connect(self._on_poll_error)
        worker.finished.connect(self._on_poll_worker_finished)
        self._poll_worker = worker
        self.status_label.setText("Connecting to RouterOS API…")
        worker.start()

    def _on_users_polled(self, users: list[ActiveUser]) -> None:
        worker = self._poll_worker
        if worker is None or self.sender() is not worker or worker.is_stopping or not self.isVisible():
            return
        self.set_users(users)

    def _stop_polling(self, wait: bool = False) -> None:
        worker = self._poll_worker
        if worker is None:
            return
        worker.stop()
        self._counter_samples.clear()
        if wait and worker.isRunning():
            worker.wait()
        if not worker.isRunning() and self._poll_worker is worker:
            self._poll_worker = None
            self._restart_polling_when_stopped = False

    def _on_poll_worker_finished(self) -> None:
        worker = self.sender()
        if worker is not self._poll_worker:
            return
        self._poll_worker = None
        self._counter_samples.clear()
        if self._pending_reconnect:
            self._begin_reconnect()
        elif self.isVisible() and self._restart_polling_when_stopped:
            self._start_polling()
        else:
            self._restart_polling_when_stopped = False

    def _on_poll_error(self, message: str) -> None:
        worker = self._poll_worker
        if worker is None or self.sender() is not worker or worker.is_stopping or not self.isVisible():
            return
        self._counter_samples.clear()
        self.status_label.setText(f"RouterOS API error: {message}")

    def _start_request(self, kind: str, fn) -> None:
        self._request_kind = kind
        self.status_label.setText("Loading active users…" if kind == "list" else "Sending reconnect request…")
        self.refresh_btn.setEnabled(False)
        self.reconnect_btn.setEnabled(False)
        worker = ApiRequestWorker(fn)
        worker.result.connect(self._on_request_result)
        worker.error.connect(self._on_request_error)
        worker.finished.connect(self._on_request_finished)
        self._worker = worker
        worker.start()

    def _on_request_result(self, result) -> None:
        self.status_label.setText("Reconnect request sent")
        self._pending_refresh = True

    def _on_request_error(self, message: str) -> None:
        self.status_label.setText(f"RouterOS API error: {message}")
        if self._request_kind == "reconnect":
            self._pending_refresh = True

    def _on_request_finished(self) -> None:
        self.refresh_btn.setEnabled(True)
        self._update_reconnect_button()
        if self._pending_refresh:
            self._pending_refresh = False
            if self.isVisible():
                self._start_polling()

    def _selected_session(self) -> tuple[str, str] | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        if item is None:
            return None
        session_id = str(item.data(Qt.UserRole) or "")
        return (session_id, item.text()) if session_id else None

    def _update_reconnect_button(self) -> None:
        busy = self._worker is not None and self._worker.isRunning()
        self.reconnect_btn.setEnabled(not busy and self._selected_session() is not None)

    def _reconnect_selected(self) -> None:
        selected = self._selected_session()
        if selected is None or (self._worker is not None and self._worker.isRunning()):
            return
        session_id, name = selected
        service_label = "PPPoE" if self.service == "pppoe" else "HotSpot"
        answer = QMessageBox.question(
            self,
            "Reconnect user",
            f"Disconnect {service_label} user “{name}” now? The client must reconnect to restore access.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self._pending_reconnect = session_id
        self._stop_polling()
        if self._poll_worker is None:
            self._begin_reconnect()

    def _begin_reconnect(self) -> None:
        session_id = self._pending_reconnect
        if not session_id:
            return
        self._pending_reconnect = ""
        self._start_request(
            "reconnect",
            lambda: _run_router_api_action(
                self.host,
                self.api_config,
                lambda api: api.reconnect_user(self.service, session_id),
            ),
        )

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._start_polling()

    def hideEvent(self, event) -> None:
        self._stop_polling()
        super().hideEvent(event)

    def stop_polling(self, wait: bool = False) -> None:
        self._stop_polling(wait=wait)
        if wait and self._worker is not None and self._worker.isRunning():
            self._worker.wait()


class MonitorWindow(QMainWindow):
    LEFT_PANEL_WIDTH = 318

    setup_requested = Signal()  # acts as Disconnect
    settings_requested = Signal()
    config_applied = Signal(object)

    def __init__(self, config: AppConfig, state: MonitorState):
        super().__init__()
        self.config = config
        self.state = state
        self._stop = threading.Event()
        self._workers = []
        self._paused = False
        self._disconnecting = False
        self._log_detail = None
        self._last_logs = []
        self._alarm_seen = set()
        self._alarm_cooldowns = {}
        self.alarm_settings: AlarmSettings = AlarmStore().load()
        self._dns_warn_active = False
        self.collapsibles = {}
        self._user_detail_panels = {}
        self.left_scroll = None
        self.logs_collapsible = None
        self._width_anims = {}

        self.setWindowTitle("MikroTik Real-Time Monitor")
        self.setMinimumSize(1024, 680)
        from PySide6.QtGui import QIcon
        _ip = str(resource_path("assets/icon.png"))
        if os.path.exists(_ip):
            self.setWindowIcon(QIcon(_ip))
        screen = None
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None and app.primaryScreen() is not None:
            screen = app.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            self.resize(min(1280, available.width() - 40), min(820, available.height() - 60))
        else:
            self.resize(1280, 820)
        self.setStyleSheet(scaled_qss())

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.page_stack = QStackedWidget()
        layout.addWidget(self.page_stack, 1)

        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(8, 8, 8, 6)
        body_layout.setSpacing(6)
        self.dashboard_page = body
        self.page_stack.addWidget(body)

        self.header = HeaderBar(config)
        self.header.setup_clicked.connect(self._on_disconnect_clicked)
        self.header.settings_clicked.connect(self.settings_requested.emit)
        self.header.pause_clicked.connect(self.toggle_pause)
        self.header.scale_changed.connect(self._apply_ui_scale)
        body_layout.addWidget(self.header)

        body = QHBoxLayout()
        body.setSpacing(6)
        body_layout.addLayout(body, 1)

        left = QVBoxLayout()
        left.setContentsMargins(0, 9, 0, 9)
        left.setSpacing(4)
        _is_swos = getattr(self.config.router, "device_type", "routeros") == "swos"
        if _is_swos:
            self._add_collapsible(
                left, "latency", "Latency", "Ping latency & packet loss",
                "fa5s.wifi", self._build_ping_card(),
            )
            self._add_collapsible(
                left, "ports", "Switch Ports", "Status link & kecepatan port",
                "fa5s.network-wired", self._build_swos_ports_card(),
            )
        else:
            self._add_collapsible(
                left, "system", "System", "CPU, RAM, suhu & voltase",
                "fa5s.microchip", self._build_system_card(),
            )
            self._add_collapsible(
                left, "latency", "Latency", "Ping latency & packet loss",
                "fa5s.wifi", self._build_ping_card(),
            )
            self._add_collapsible(
                left, "users", "Active Users", "PPPoE, HotSpot & DHCP lease",
                "fa5s.users", self._build_users_card(),
            )
        left.addStretch(1)

        left_widget = QWidget()
        left_widget.setLayout(left)

        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setWidget(left_widget)
        left_scroll.setFrameShape(QFrame.NoFrame)
        left_scroll.viewport().setStyleSheet("background: transparent;")
        left_scroll.setFixedWidth(self.LEFT_PANEL_WIDTH)
        self.left_scroll = left_scroll
        body.addWidget(left_scroll)

        right = QHBoxLayout()
        right.setContentsMargins(0, 9, 9, 9)
        right.setSpacing(8)
        self.charts = {}
        self.chart_grid = None
        if len(config.interfaces) > 3:
            grid = QGridLayout()
            grid.setSpacing(8)
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 1)
            for index, iface in enumerate(config.interfaces):
                chart = TrafficChart(iface, config.polling.history_seconds)
                self.charts[iface.name] = chart
                grid.addWidget(chart, index // 2, index % 2)
            self.chart_grid = grid
            right.addLayout(grid, 1)
        else:
            charts_col = QVBoxLayout()
            charts_col.setSpacing(8)
            for iface in config.interfaces:
                chart = TrafficChart(iface, config.polling.history_seconds)
                self.charts[iface.name] = chart
                charts_col.addWidget(chart)
            charts_col.addStretch(1)
            right.addLayout(charts_col, 1)
        if not _is_swos:
            self.logs_collapsible = self._add_collapsible(
                right, "logs", "Router Logs", "Log RouterOS terbaru",
                "fa5s.clipboard-list", self._build_logs_card(),
            )
            self.logs_collapsible.setFixedWidth(380)
        right_widget = QWidget()
        right_widget.setLayout(right)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(right_widget)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.viewport().setStyleSheet("background: transparent;")
        body.addWidget(scroll, 1)

        self.footer = _label("", "footer")
        body_layout.addWidget(self.footer)

        self._timer = QTimer(self)
        self._timer.setInterval(max(250, int(config.polling.interval * 1000)))
        self._timer.timeout.connect(self._refresh)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if getattr(self, "chart_grid", None) is not None and self.logs_collapsible is not None:
            if not self.logs_collapsible.is_collapsed():
                self.logs_collapsible.setFixedWidth(self._preferred_logs_width(event.size().width()))

    def _preferred_logs_width(
        self, window_width: int | None = None, left_width: int | None = None
    ) -> int:
        if window_width is None:
            window_width = self.width()
        if left_width is None:
            left_width = (
                self.left_scroll.width()
                if self.left_scroll is not None else self.LEFT_PANEL_WIDTH
            )
        return max(240, min(380, window_width - left_width - 44 - 660 - 8))

    def _add_collapsible(self, layout, key, title, description, icon_name, body):
        card = CollapsibleCard(key, title, description, icon_name, body)
        card.toggled.connect(self._on_widget_collapsed)
        self.collapsibles[key] = card
        layout.addWidget(card)
        return card

    def _animate_width(self, widget, target: int, animate: bool = True) -> None:
        current = widget.width()
        if current == target:
            return
        if not animate:
            widget.setFixedWidth(target)
            return
        anim = QVariantAnimation()
        anim.setDuration(240)
        anim.setStartValue(current)
        anim.setEndValue(target)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.valueChanged.connect(lambda value: widget.setFixedWidth(int(value)))
        anim.finished.connect(lambda: widget.setFixedWidth(target))
        self._width_anims[id(widget)] = anim
        anim.start()

    def _on_widget_collapsed(self, collapsed: bool, animate: bool = True) -> None:
        left_keys = [k for k in ("system", "latency", "users", "ports") if k in self.collapsibles]
        left_target_width = None
        if left_keys and self.left_scroll is not None:
            all_collapsed = all(self.collapsibles[k].is_collapsed() for k in left_keys)
            left_target_width = 48 if all_collapsed else self.LEFT_PANEL_WIDTH
            self._animate_width(self.left_scroll, left_target_width, animate)
        if self.logs_collapsible is not None:
            if self.sender() is self.logs_collapsible:
                target = 48 if collapsed else (
                    self._preferred_logs_width(left_width=left_target_width)
                    if self.chart_grid is not None else 380
                )
                self._animate_width(self.logs_collapsible, target, animate)
            elif not self.logs_collapsible.is_collapsed():
                target = self._preferred_logs_width(left_width=left_target_width)
                self._animate_width(self.logs_collapsible, target, animate)

    def _apply_ui_scale(self, percent: int) -> None:
        global UI_SCALE
        percent = clamp_ui_scale(percent)
        UI_SCALE = percent / 100.0
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        for widget in app.topLevelWidgets() if app else []:
            try:
                widget.setStyleSheet(scaled_qss(UI_SCALE))
            except Exception:
                pass
        if app is not None:
            if not hasattr(self, "_base_font_point"):
                self._base_font_point = app.font().pointSize()
            font = app.font()
            font.setPointSize(max(1, round(self._base_font_point * UI_SCALE)))
            app.setFont(font)
        self.header.scale_btn.setText(f"{percent}%")

    def _check_dns_warning(self, snapshot) -> None:
        exceeded = _dns_loss_exceeded(snapshot.pings)
        if not self.alarm_settings.ping_warning_enabled:
            self._dns_warn_active = False
            return
        if exceeded and not self._dns_warn_active:
            self._dns_warn_active = True
            _play_sound(self.alarm_settings.ping_warning_sound, "_warning_player")
        elif not exceeded:
            self._dns_warn_active = False

    def _build_system_card(self) -> QFrame:
        card = _card()
        layout = _vbox(card)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(3)
        head = QHBoxLayout()
        sys_icon = QLabel()
        sys_icon.setPixmap(qta.icon("fa5s.microchip", color="#adb5bd").pixmap(12, 12))
        head.addWidget(sys_icon)
        head.addWidget(_label("SYSTEM", "section"))
        head.addStretch(1)
        self.system_status = SystemStatusLabel()
        head.addWidget(self.system_status)
        layout.addLayout(head)
        self.cpu_bar = MetricBar("CPU LOAD", ACCENT)
        self.mem_bar = MetricBar("MEM USED", PURPLE)
        layout.addWidget(self.cpu_bar)
        layout.addWidget(self.mem_bar)
        tiles = QHBoxLayout()
        tiles.setSpacing(18)
        self.temp_tile = StatTile("TEMP", "°C")
        self.volt_tile = StatTile("VOLT", "V")
        tiles.addWidget(self.temp_tile)
        tiles.addWidget(self.volt_tile)
        layout.addLayout(tiles)
        return card

    def _build_ping_card(self) -> QFrame:
        card = _card()
        layout = _vbox(card)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(3)
        head = QHBoxLayout()
        ping_icon = QLabel()
        ping_icon.setPixmap(qta.icon("fa5s.wifi", color="#adb5bd").pixmap(12, 12))
        head.addWidget(ping_icon)
        head.addWidget(_label("LATENCY", "section"))
        head.addStretch(1)
        head.addWidget(_label(f"{self.config.ping.window}s window", "muted"))
        layout.addLayout(head)
        self.ping_rows = {}
        if not self.config.ping.targets:
            layout.addWidget(_label("no ping targets configured", "muted"))
        for index, target in enumerate(self.config.ping.targets):
            if index:
                layout.addWidget(_separator())
            row = PingRow(target)
            self.ping_rows[target.name] = row
            layout.addWidget(row)
        return card

    def _build_swos_ports_card(self) -> QFrame:
        card = _card()
        layout = _vbox(card)
        head = QHBoxLayout()
        icon = QLabel()
        icon.setPixmap(qta.icon("fa5s.network-wired", color="#38bdf8").pixmap(12, 12))
        head.addWidget(icon)
        head.addWidget(_label("SWITCH PORTS", "section"))
        head.addStretch(1)
        head.addWidget(_label(f"{len(self.config.interfaces)} ports", "muted"))
        layout.addLayout(head)
        self.port_rows = {}
        for index, iface in enumerate(self.config.interfaces):
            if index:
                layout.addWidget(_separator())
            row = PortRow(iface)
            self.port_rows[iface.name] = row
            layout.addWidget(row)
        return card

    def _build_users_card(self) -> QFrame:
        card = _card()
        card.setObjectName("accentCard")
        layout = _vbox(card)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(2)
        head = QHBoxLayout()
        usr_icon = QLabel()
        usr_icon.setPixmap(qta.icon("fa5s.users", color="#adb5bd").pixmap(12, 12))
        head.addWidget(usr_icon)
        head.addWidget(_label("ACTIVE USERS", "section"))
        head.addStretch(1)
        self.users_source = _label("NO SOURCE", "muted")
        head.addWidget(self.users_source)
        layout.addLayout(head)

        total_row = QHBoxLayout()
        self.users_value = _label("--", "bigAccent")
        total_row.addWidget(self.users_value)
        total_row.addStretch(1)
        total_row.addWidget(_label("PPPoE + HotSpot", "muted"))
        layout.addLayout(total_row)

        split = QHBoxLayout()
        split.setSpacing(10)
        for caption, attr, button_attr, service, color in (
            ("PPPOE", "pppoe_value", "pppoe_view_btn", "pppoe", TX),
            ("HOTSPOT", "hotspot_value", "hotspot_view_btn", "hotspot", PURPLE),
        ):
            column = QVBoxLayout()
            column.setSpacing(0)
            column.addWidget(_label(caption, "section"))
            value = _label("--", "metricSmall")
            value.setStyleSheet(f"color: {color}; font-size: 14px; font-weight: 700;")
            setattr(self, attr, value)
            value_row = QHBoxLayout()
            value_row.setSpacing(4)
            value_row.addWidget(value)
            view_btn = QPushButton()
            view_btn.setIcon(qta.icon("fa5s.eye", color="#38bdf8"))
            view_btn.setIconSize(QSize(13, 13))
            view_btn.setFixedSize(24, 22)
            service_label = "PPPoE" if service == "pppoe" else "HotSpot"
            view_btn.setToolTip(
                f"View {service_label} users" if self.config.router.api.enabled
                else "Enable RouterOS API to view users"
            )
            view_btn.setEnabled(self.config.router.api.enabled)
            view_btn.clicked.connect(
                self._open_pppoe_user_details if service == "pppoe"
                else self._open_hotspot_user_details
            )
            setattr(self, button_attr, view_btn)
            value_row.addWidget(view_btn)
            value_row.addStretch(1)
            column.addLayout(value_row)
            split.addLayout(column)
        split.addStretch(1)
        layout.addLayout(split)

        layout.addWidget(_separator())
        dhcp_head = QHBoxLayout()
        dhcp_head.addWidget(_label("DHCP LEASES", "section"))
        dhcp_head.addStretch(1)
        self.dhcp_value = _label("--", "metricSmall")
        dhcp_head.addWidget(self.dhcp_value)
        layout.addLayout(dhcp_head)

        bar_row = QHBoxLayout()
        self.dhcp_bar = QProgressBar()
        self.dhcp_bar.setRange(0, 100)
        self.dhcp_bar.setValue(0)
        self.dhcp_bar.setTextVisible(False)
        self.dhcp_bar.setFixedHeight(6)
        bar_row.addWidget(self.dhcp_bar)
        self.dhcp_pct = _label("--", "metricSmall")
        self.dhcp_pct.setAlignment(Qt.AlignRight)
        bar_row.addWidget(self.dhcp_pct)
        layout.addLayout(bar_row)

        self.dhcp_warning = _label("", "muted")
        layout.addWidget(self.dhcp_warning)
        return card

    def _open_user_details(self, service: str) -> None:
        if not self.config.router.api.enabled:
            QMessageBox.warning(
                self, "RouterOS API required",
                "Enable RouterOS API in the profile to view active users.",
            )
            return
        panel = self._user_detail_panels.get(service)
        if panel is None:
            panel = UserDetailPanel(
                self.config.router.host, self.config.router.api, service, self,
            )
            panel.back_requested.connect(self._show_dashboard)
            self._user_detail_panels[service] = panel
            self.page_stack.addWidget(panel)
        self.page_stack.setCurrentWidget(panel)

    def _show_dashboard(self) -> None:
        self.page_stack.setCurrentWidget(self.dashboard_page)

    def _open_pppoe_user_details(self) -> None:
        self._open_user_details("pppoe")

    def _open_hotspot_user_details(self) -> None:
        self._open_user_details("hotspot")

    def _build_logs_card(self) -> QFrame:
        card = _card()
        layout = _vbox(card)
        self._logs_signature = None
        head = QHBoxLayout()
        log_icon = QLabel()
        log_icon.setPixmap(qta.icon("fa5s.clipboard-list", color="#38bdf8").pixmap(12, 12))
        head.addWidget(log_icon)
        head.addWidget(_label("ROUTER LOGS", "section"))
        head.addStretch(1)
        self.logs_source_lbl = _label("live", "muted")
        head.addWidget(self.logs_source_lbl)
        layout.addLayout(head)
        actions = QHBoxLayout()
        actions.setSpacing(6)
        actions.addStretch(1)
        copy_btn = QPushButton("Copy")
        copy_btn.setStyleSheet("QPushButton { padding: 2px 8px; font-size: 10px; }")
        copy_btn.clicked.connect(self._copy_selected_log)
        actions.addWidget(copy_btn)
        self.alarm_btn = QPushButton("Alarm on", checkable=True)
        self.alarm_btn.setChecked(True)
        self.alarm_btn.toggled.connect(self._on_alarm_toggled)
        self.alarm_btn.setStyleSheet(f"QPushButton {{ padding: 2px 8px; font-size: 10px; color: {GREEN}; }}")
        actions.addWidget(self.alarm_btn)
        detail_btn = QPushButton("View detail")
        detail_btn.setStyleSheet("QPushButton { padding: 2px 8px; font-size: 10px; }")
        detail_btn.clicked.connect(self._open_log_detail)
        actions.addWidget(detail_btn)
        layout.addLayout(actions)

        self.logs_list = QListWidget()
        self.logs_list.setMinimumHeight(120)
        self.logs_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.logs_list.setStyleSheet(
            "QListWidget { background-color: #0b0f19; border: 1px solid #334155; border-radius: 6px; padding: 2px; } "
            "QListWidget::item { padding: 3px 6px; border-bottom: 1px solid #161f30; font-family: 'Consolas', monospace; font-size: 10px; } "
            "QListWidget::item:hover { background-color: #1e293b; }"
        )
        layout.addWidget(self.logs_list)
        return card

    def _update_logs(self, snapshot: Snapshot) -> None:
        if not hasattr(self, "logs_list"):
            return
        entries = snapshot.logs or []
        signature = tuple(
            (str(e.get("time", "") or ""), str(e.get("topics", "") or ""), str(e.get("message", "") or ""))
            for e in entries
        )
        if signature == getattr(self, "_logs_signature", None):
            return
        self._logs_signature = signature
        self._last_logs = list(reversed(entries))  # newest first, in both views
        if self._log_detail is not None and self._log_detail.isVisible():
            self._log_detail.set_logs(self._last_logs)

        if len(self._alarm_seen) > 200:
            self._alarm_seen.clear()
        device_type = str(getattr(self.config.router, "device_type", "routeros")).lower()
        is_routeros = (
            device_type == "routeros"
            and str(self.config.router.ros_version).upper() in ("V6", "V7")
        )
        if is_routeros:
            fired = evaluate_entries(
                entries,
                self.alarm_settings.log_rules,
                self._alarm_seen,
                time.monotonic(),
                self._alarm_cooldowns,
                master_on=(
                    self.alarm_btn.isChecked()
                    if hasattr(self, "alarm_btn") else True
                ),
            )
            for rule in fired:
                _play_sound(rule.sound, "_alarm_player")

        self.logs_list.clear()
        api_enabled = self.config.router.api.enabled
        if self._last_logs:
            for entry in self._last_logs:
                self.logs_list.addItem(_format_log_entry(entry))
            self.logs_source_lbl.setText("live")
        else:
            placeholder = "waiting for API logs" if api_enabled else "API disabled"
            item = QListWidgetItem(placeholder)
            item.setForeground(QColor(MUTED))
            self.logs_list.addItem(item)
            self.logs_source_lbl.setText("waiting" if api_enabled else "off")

    def _on_alarm_toggled(self, checked: bool) -> None:
        self.alarm_btn.setText("Alarm on" if checked else "Alarm off")
        color = GREEN if checked else MUTED
        self.alarm_btn.setStyleSheet(f"QPushButton {{ padding: 2px 8px; font-size: 10px; color: {color}; }}")

    def _copy_selected_log(self) -> None:
        item = self.logs_list.currentItem()
        if item is None:
            return
        row = self.logs_list.row(item)
        if 0 <= row < len(self._last_logs):
            from PySide6.QtWidgets import QApplication
            QApplication.clipboard().setText(_full_log_line(self._last_logs[row]))

    def _open_log_detail(self) -> None:
        if self._log_detail is None:
            self._log_detail = LogDetailWindow(self)
        self._log_detail.set_logs(self._last_logs)
        self._log_detail.showMaximized()
        self._log_detail.raise_()
        self._log_detail.activateWindow()

    def apply_config(self, config: AppConfig) -> None:
        """Ask the application controller to rebuild this window with new config."""
        self.config_applied.emit(config)

    def start(self, demo: bool = False) -> None:
        self._workers = build_collectors(self.config, self.state, self._stop, demo=demo)
        for worker in self._workers:
            worker.start()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self._stop.set()
        for worker in self._workers:
            worker.join(timeout=2.0)
        self._workers = []

    def toggle_pause(self) -> None:
        self._paused = not self._paused
        if self._paused:
            self._timer.stop()
            self.header.pause_btn.setToolTip("Resume updates")
            self.header.pause_btn.setAccessibleName("Resume updates")
            self.header.pause_btn.setIcon(qta.icon("fa5s.play", color="#dee2e6"))
        else:
            self._timer.start()
            self.header.pause_btn.setToolTip("Pause updates")
            self.header.pause_btn.setAccessibleName("Pause updates")
            self.header.pause_btn.setIcon(qta.icon("fa5s.pause", color="#dee2e6"))

    def _on_disconnect_clicked(self) -> None:
        self._disconnecting = True
        self.setup_requested.emit()

    def closeEvent(self, event):
        for panel in self._user_detail_panels.values():
            panel.stop_polling(wait=True)
        self.stop()
        super().closeEvent(event)
        if not self._disconnecting:
            from PySide6.QtWidgets import QApplication
            app = QApplication.instance()
            if app:
                app.quit()

    def _refresh(self) -> None:
        snapshot = self.state.snapshot()
        self.header.pill.set_state(snapshot.status)
        self.header.uptime.setText(format_uptime(snapshot.uptime_s))
        if hasattr(self, "system_status"):
            self.system_status.set_state(snapshot.status, snapshot.uptime_s)
        if hasattr(self, "cpu_bar"):
            self.cpu_bar.set_value(snapshot.cpu_pct)
            self.mem_bar.set_value(snapshot.mem_pct)
            self.temp_tile.set_value(snapshot.temp_c)
            self.volt_tile.set_value(snapshot.volt_v)
        if hasattr(self, "users_value"):
            self.users_value.setText(str(snapshot.active_users) if snapshot.active_users is not None else "--")
            self.users_source.setText(snapshot.active_users_source.upper() if snapshot.active_users_source else "NO SOURCE")
            self.pppoe_value.setText(str(snapshot.pppoe_users) if snapshot.pppoe_users is not None else "--")
            self.hotspot_value.setText(str(snapshot.hotspot_users) if snapshot.hotspot_users is not None else "--")

            used, size = snapshot.dhcp_pool_used, snapshot.dhcp_pool_size
            if used is not None and size:
                leases = snapshot.dhcp_leases
                self.dhcp_value.setText(f"{leases} active" if leases is not None else "--")
                pct = min(100.0, used / size * 100.0)
                self.dhcp_bar.setValue(int(round(pct)))
                self.dhcp_pct.setText(f"{pct:.0f}%")
                color = GREEN if pct < 80 else AMBER if pct < 90 else RED
                self.dhcp_bar.setStyleSheet(
                    f"QProgressBar::chunk {{ background-color: {color}; border-radius: 3px; }}"
                )
                self.dhcp_pct.setStyleSheet(f"color: {color}; font-weight: 700;")
                detail = f"{used}/{size} IPs"
                self.dhcp_warning.setText(f"POOL NEARLY FULL · {detail}" if pct >= 80 else detail)
                self.dhcp_warning.setStyleSheet(
                    f"color: {color if pct >= 80 else MUTED}; font-size: 10px; font-weight: 700;"
                )
            else:
                self.dhcp_value.setText("--")
                self.dhcp_bar.setValue(0)
                self.dhcp_pct.setText("--")
                self.dhcp_warning.setText("")
        if hasattr(self, "port_rows"):
            for name, row in self.port_rows.items():
                row.update(snapshot.interfaces.get(name))
        for stats in snapshot.pings:
            row = self.ping_rows.get(stats.name)
            if row is not None:
                row.update_stats(stats)
        self._check_dns_warning(snapshot)
        if hasattr(self, "logs_list"):
            self._update_logs(snapshot)
        for iface in self.config.interfaces:
            chart = self.charts.get(iface.name)
            if chart is not None:
                chart.update_reading(snapshot, snapshot.history.get(iface.name, []), snapshot.interface_errors.get(iface.name, ""))
        self._update_footer(snapshot)

    def _update_footer(self, snapshot: Snapshot):
        detail = snapshot.status_detail or ""
        color = MUTED
        if snapshot.status == "DEGRADED":
            color = AMBER
        elif snapshot.status == "OFFLINE":
            color = RED
        parts = [snapshot.status]
        if detail:
            parts.append(detail)
        api_state = "API on" if self.config.router.api.enabled else "API off"
        parts.append(api_state)
        parts.append(f"SNMP {self.config.polling.interval:.1f}s")
        parts.append(f"{len(self.config.interfaces)} interfaces")
        parts.append(f"{len(self.config.ping.targets)} ping targets")
        text = "  ·  ".join(parts)
        self.footer.setText(text[:180])
        self.footer.setStyleSheet(f"color: {color}; font-size: 10px; font-family: {FONT_MONO};")
        self.footer.setToolTip(detail)

