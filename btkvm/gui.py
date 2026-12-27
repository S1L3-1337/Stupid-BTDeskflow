"""Modern Qt (PySide6) desktop UI for btkvm.

Run with:  python3 -m btkvm gui
"""
from __future__ import annotations

import errno
import math
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import (
    QEvent, QPointF, QPropertyAnimation, QRectF, QSettings, Qt, QTimer,
    Signal, QObject,
)
from PySide6.QtGui import (
    QAction, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath,
    QPen, QPixmap,
)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog,
    QDialogButtonBox, QFrame, QGraphicsOpacityEffect, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMenu, QPlainTextEdit,
    QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QSystemTrayIcon,
    QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from . import proto, transport
from .edge import DEFAULT_EDGE_DELAY_MS, DEFAULT_EDGE_PUSH, EDGE_PRESETS
from .input_linux import InputSetupError, LocalInput, VirtualInput, list_devices
from .link import (DEFAULT_WIFI_PORT, LinkConfig, LinkError, LinkManager,
                   local_lan_ip, parse_wifi_address)
from .node import Node
from .screen import detect_screen, parse_size
from .session import make_info

APP_NAME = "btkvm"
APP_TAGLINE = "Keyboard & mouse sharing over Bluetooth + Wi-Fi"

# --------------------------------------------------------------------------- #
# Palette / stylesheet
# --------------------------------------------------------------------------- #
THEMES = {
    "dark": {
        "BG": "#0b0d13", "CARD": "#11141c", "CARD_2": "#0d1017",
        "BORDER": "#232a39", "TEXT": "#eef1f8", "MUTED": "#8b94a8",
        "FAINT": "#5b6478", "ACCENT": "#7c5cff", "ACCENT_2": "#22d3ee",
        "GREEN": "#34d399", "AMBER": "#fbbf24", "RED": "#f87171",
        "ROOT0": "#0a0c11", "ROOT1": "#0b0e16", "ROOT2": "#111326",
        "CARD_SOFT": "#0f121a", "CARD_SOFT_BORDER": "#1e2533",
        "BTN": "#171c27", "BTN_HOVER": "#1d2432", "BTN_PRESSED": "#141923",
        "BTN_DISABLED": "#121620", "BTN_DISABLED_BORDER": "#1d2330",
        "FIELD": "#0d1017", "FIELD_BORDER": "#2a3142", "FIELD_HOVER": "#3b4560",
        "LOG_BG": "#090b10", "LOG_TEXT": "#9aa4ba", "LOG_BORDER": "#1e2533",
        "MENU_BG": "#141925", "MENU_BORDER": "#2a3142", "MENU_SEL": "#2b2455",
        "SEG_BG": "#222944", "SEG_BORDER": "#39426a",
        "SCROLL": "#2b3346", "SCROLL_HOVER": "#3a4560",
        "PILL_BG": "rgba(255, 255, 255, 0.045)",
        "PILL_BORDER": "rgba(255, 255, 255, 0.075)",
        "MON_BG": "#0c0f16", "MON_EDGE": "#333c51",
        "MON_L": "#1a2030", "MON_P": "#151a25", "MON_DARK": "#0d1119",
        "LINK": "#2c3446",
    },
    "light": {
        "BG": "#f2f4fa", "CARD": "#ffffff", "CARD_2": "#e9edf5",
        "BORDER": "#d5dbe8", "TEXT": "#1b2233", "MUTED": "#5a6380",
        "FAINT": "#8a94aa", "ACCENT": "#6a4bff", "ACCENT_2": "#0a9dc0",
        "GREEN": "#0d8f68", "AMBER": "#b45309", "RED": "#dc2626",
        "ROOT0": "#eef1f8", "ROOT1": "#f1f3fa", "ROOT2": "#e8ecf6",
        "CARD_SOFT": "#f6f8fc", "CARD_SOFT_BORDER": "#d9dfea",
        "BTN": "#eef1f7", "BTN_HOVER": "#e2e7f1", "BTN_PRESSED": "#d8deeb",
        "BTN_DISABLED": "#f1f3f8", "BTN_DISABLED_BORDER": "#dfe4ee",
        "FIELD": "#eef1f7", "FIELD_BORDER": "#cdd5e4", "FIELD_HOVER": "#b9c3d8",
        "LOG_BG": "#f7f9fd", "LOG_TEXT": "#4b556b", "LOG_BORDER": "#dce2ec",
        "MENU_BG": "#ffffff", "MENU_BORDER": "#d5dbe8", "MENU_SEL": "#e6defc",
        "SEG_BG": "#e5defa", "SEG_BORDER": "#b8a7ff",
        "SCROLL": "#c5cddd", "SCROLL_HOVER": "#a9b4cc",
        "PILL_BG": "rgba(20, 30, 60, 0.05)",
        "PILL_BORDER": "rgba(20, 30, 60, 0.10)",
        "MON_BG": "#10141d", "MON_EDGE": "#6a7387",
        "MON_L": "#1f2740", "MON_P": "#1b2236", "MON_DARK": "#0e1119",
        "LINK": "#9aa6bd",
    },
}

_THEME: dict[str, str] = dict(THEMES["dark"])
BG = _THEME["BG"]
CARD = _THEME["CARD"]
CARD_2 = _THEME["CARD_2"]
BORDER = _THEME["BORDER"]
TEXT = _THEME["TEXT"]
MUTED = _THEME["MUTED"]
FAINT = _THEME["FAINT"]
ACCENT = _THEME["ACCENT"]
ACCENT_2 = _THEME["ACCENT_2"]
GREEN = _THEME["GREEN"]
AMBER = _THEME["AMBER"]
RED = _THEME["RED"]


def theme_color(key: str) -> str:
    return _THEME.get(key, key)


def build_style() -> str:
    t = _THEME
    return f"""
* {{
    font-family: "Noto Sans", "Inter", "DejaVu Sans";
    font-size: 13px;
    color: {t["TEXT"]};
}}
QWidget#Root {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 {t["ROOT0"]}, stop:0.55 {t["ROOT1"]}, stop:1 {t["ROOT2"]});
}}
QFrame#Card {{
    background: {t["CARD"]};
    border: 1px solid {t["BORDER"]};
    border-radius: 18px;
}}
QFrame#CardSoft {{
    background: {t["CARD_SOFT"]};
    border: 1px solid {t["CARD_SOFT_BORDER"]};
    border-radius: 14px;
}}
QFrame#Segmented {{
    background: {t["CARD_2"]};
    border: 1px solid {t["BORDER"]};
    border-radius: 12px;
}}
QFrame#Pill {{
    background: {t["PILL_BG"]};
    border: 1px solid {t["PILL_BORDER"]};
    border-radius: 12px;
}}
QLabel#H1 {{ font-size: 24px; font-weight: 700; }}
QLabel#H2 {{ font-size: 19px; font-weight: 700; }}
QLabel#H3 {{ font-size: 15px; font-weight: 600; }}
QLabel#Sub {{ color: {t["MUTED"]}; font-size: 12px; }}
QLabel#Section {{
    color: {t["FAINT"]};
    font-size: 10px;
    font-weight: 700;
}}
QLabel#Muted {{ color: {t["MUTED"]}; }}
QLabel#Faint {{ color: {t["FAINT"]}; font-size: 11px; }}
QLabel#Value {{ font-weight: 600; }}
QLabel#Error {{
    color: #b91c1c;
    background: rgba(220, 38, 38, 0.10);
    border: 1px solid rgba(220, 38, 38, 0.35);
    border-radius: 10px;
    padding: 8px 10px;
}}
QPushButton {{
    background: {t["BTN"]};
    border: 1px solid {t["FIELD_BORDER"]};
    border-radius: 10px;
    padding: 8px 13px;
    font-weight: 600;
}}
QPushButton:hover {{ background: {t["BTN_HOVER"]}; border-color: {t["FIELD_HOVER"]}; }}
QPushButton:pressed {{ background: {t["BTN_PRESSED"]}; }}
QPushButton:disabled {{ color: {t["FAINT"]}; background: {t["BTN_DISABLED"]}; border-color: {t["BTN_DISABLED_BORDER"]}; }}
QPushButton#Primary {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 {t["ACCENT"]}, stop:1 #4f8cff);
    border: none;
    border-radius: 12px;
    padding: 11px 18px;
    font-size: 14px;
    font-weight: 700;
    color: white;
}}
QPushButton#Primary:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #8d72ff, stop:1 #66a0ff);
}}
QPushButton#Primary:disabled {{ background: {t["BTN_DISABLED"]}; color: {t["FAINT"]}; }}
QPushButton#Danger {{
    background: rgba(220, 38, 38, 0.10);
    border: 1px solid rgba(220, 38, 38, 0.35);
    color: {t["RED"]};
}}
QPushButton#Danger:hover {{ background: rgba(220, 38, 38, 0.16); }}
QPushButton#Segment {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 7px 10px;
    color: {t["MUTED"]};
    font-weight: 600;
}}
QPushButton#Segment:hover {{ background: rgba(0,0,0,0.04); color: {t["TEXT"]}; }}
QPushButton#Segment:checked {{
    background: {t["SEG_BG"]};
    border-color: {t["SEG_BORDER"]};
    color: {t["TEXT"]};
}}
QToolButton#Disclosure {{
    background: transparent;
    border: none;
    color: {t["MUTED"]};
    padding: 4px 0;
    font-weight: 600;
    text-align: left;
}}
QToolButton#Disclosure:hover {{ color: {t["TEXT"]}; }}
QToolButton#MenuButton {{
    background: {t["BTN"]};
    border: 1px solid {t["FIELD_BORDER"]};
    border-radius: 10px;
    padding: 6px 10px;
    font-size: 16px;
    font-weight: 700;
}}
QToolButton#MenuButton:hover {{ background: {t["BTN_HOVER"]}; }}
QMenu {{
    background: {t["MENU_BG"]};
    border: 1px solid {t["MENU_BORDER"]};
    border-radius: 10px;
    padding: 6px;
}}
QMenu::item {{ padding: 7px 22px; border-radius: 7px; color: {t["TEXT"]}; }}
QMenu::item:selected {{ background: {t["MENU_SEL"]}; }}
QComboBox, QLineEdit {{
    background: {t["FIELD"]};
    border: 1px solid {t["FIELD_BORDER"]};
    border-radius: 10px;
    padding: 7px 10px;
    min-height: 22px;
    selection-background-color: {t["ACCENT"]};
}}
QComboBox:hover, QLineEdit:hover {{ border-color: {t["FIELD_HOVER"]}; }}
QComboBox:focus, QLineEdit:focus {{ border-color: {t["ACCENT"]}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox QAbstractItemView {{
    background: {t["MENU_BG"]};
    border: 1px solid {t["MENU_BORDER"]};
    border-radius: 10px;
    padding: 4px;
    outline: none;
    selection-background-color: {t["MENU_SEL"]};
}}
QCheckBox {{ color: {t["TEXT"]}; }}
QCheckBox::indicator {{
    width: 16px; height: 16px; border-radius: 4px;
    border: 1px solid {t["FIELD_BORDER"]}; background: {t["FIELD"]};
}}
QCheckBox::indicator:checked {{ background: {t["ACCENT"]}; border-color: {t["ACCENT"]}; }}
QTabWidget::pane {{ border: 1px solid {t["BORDER"]}; border-radius: 12px; top: -1px; }}
QTabBar::tab {{
    padding: 8px 16px; color: {t["MUTED"]}; border-radius: 9px; font-weight: 600;
}}
QTabBar::tab:selected {{ background: {t["SEG_BG"]}; color: {t["TEXT"]}; }}
QPlainTextEdit#Log {{
    background: {t["LOG_BG"]};
    border: 1px solid {t["LOG_BORDER"]};
    border-radius: 10px;
    color: {t["LOG_TEXT"]};
    font-family: "Noto Sans Mono", "JetBrains Mono", monospace;
    font-size: 11px;
    padding: 8px;
    selection-background-color: {t["ACCENT"]};
}}
QScrollBar:vertical {{
    background: transparent;
    width: 9px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {t["SCROLL"]};
    border-radius: 4px;
    min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{ background: {t["SCROLL_HOVER"]}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
"""


def set_theme(dark: bool) -> None:
    global _THEME, BG, CARD, CARD_2, BORDER, TEXT, MUTED, FAINT, ACCENT,         ACCENT_2, GREEN, AMBER, RED, STYLE
    _THEME = dict(THEMES["dark"] if dark else THEMES["light"])
    BG, CARD, CARD_2, BORDER = (_THEME["BG"], _THEME["CARD"],
                                _THEME["CARD_2"], _THEME["BORDER"])
    TEXT = _THEME["TEXT"]
    MUTED, FAINT = _THEME["MUTED"], _THEME["FAINT"]
    ACCENT, ACCENT_2 = _THEME["ACCENT"], _THEME["ACCENT_2"]
    GREEN, AMBER, RED = _THEME["GREEN"], _THEME["AMBER"], _THEME["RED"]
    STYLE = build_style()


STYLE = build_style()

# --------------------------------------------------------------------------- #
# Small painted widgets
# --------------------------------------------------------------------------- #
class StatusDot(QWidget):
    def __init__(self, color: str = FAINT, parent=None) -> None:
        super().__init__(parent)
        self._color = QColor(color)
        self._pulse = False
        self._phase = 0.0
        self.setFixedSize(12, 12)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(70)

    def set_color(self, color: str, pulse: bool = False) -> None:
        self._color = QColor(color)
        self._pulse = pulse
        self.update()

    def _tick(self) -> None:
        if self._pulse:
            self._phase = (self._phase + 0.09) % (2 * math.pi)
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = QRectF(1, 1, self.width() - 2, self.height() - 2)
        if self._pulse:
            alpha = 45 + int(35 * (0.5 + 0.5 * math.sin(self._phase)))
            glow = QColor(self._color)
            glow.setAlpha(alpha)
            p.setPen(Qt.NoPen)
            p.setBrush(glow)
            p.drawEllipse(c.adjusted(-3, -3, 3, 3))
        p.setPen(Qt.NoPen)
        p.setBrush(self._color)
        p.drawEllipse(c)


class Pill(QFrame):
    def __init__(self, text: str = "", color: str = FAINT, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Pill")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 4, 11, 4)
        lay.setSpacing(7)
        self.dot = StatusDot(color)
        self.label = QLabel(text)
        self.label.setStyleSheet("font-size: 11px; font-weight: 600;")
        lay.addWidget(self.dot)
        lay.addWidget(self.label)

    def set(self, text: str, color: str, pulse: bool = False) -> None:
        self.label.setText(text)
        self.dot.set_color(color, pulse)


class Logo(QWidget):
    """App mark: two overlapping screens joined by a handover link."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(46, 46)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(1, 1, self.width() - 2, self.height() - 2)
        grad = QLinearGradient(r.topLeft(), r.bottomRight())
        grad.setColorAt(0, QColor(ACCENT))
        grad.setColorAt(1, QColor(ACCENT_2))
        p.setPen(Qt.NoPen)
        p.setBrush(grad)
        p.drawRoundedRect(r, 13, 13)

        # soft gloss across the top
        gloss = QPainterPath()
        gloss.addRoundedRect(r, 13, 13)
        p.setClipPath(gloss)
        p.setBrush(QColor(255, 255, 255, 34))
        p.drawEllipse(QRectF(-4, -14, 54, 34))
        p.setClipping(False)

        # back screen
        back = QRectF(9, 13, 21, 16)
        p.setPen(QPen(QColor(255, 255, 255, 150), 2.0))
        p.setBrush(QColor("#0e131c"))
        p.drawRoundedRect(back, 4, 4)
        p.setPen(QPen(QColor(255, 255, 255, 120), 1.6))
        p.drawLine(QPointF(back.center().x(), back.bottom()),
                   QPointF(back.center().x(), back.bottom() + 3))
        p.drawLine(QPointF(back.center().x() - 5, back.bottom() + 3),
                   QPointF(back.center().x() + 5, back.bottom() + 3))

        # front screen (brighter, on top)
        front = QRectF(23, 24, 25, 19)
        p.setPen(QPen(QColor(255, 255, 255, 245), 2.6))
        p.setBrush(QColor("#0b0f16"))
        p.drawRoundedRect(front, 5, 5)
        p.setPen(QPen(QColor(255, 255, 255, 150), 1.8))
        p.drawLine(QPointF(front.center().x(), front.bottom()),
                   QPointF(front.center().x(), front.bottom() + 3))
        p.drawLine(QPointF(front.center().x() - 6, front.bottom() + 3),
                   QPointF(front.center().x() + 6, front.bottom() + 3))

        # little cursor on the front screen
        cur = QPainterPath()
        cur.moveTo(31, 31)
        cur.lineTo(31, 40)
        cur.lineTo(34.5, 36.8)
        cur.lineTo(37, 41)
        cur.lineTo(39, 40)
        cur.lineTo(36.5, 36)
        cur.lineTo(41, 35)
        cur.closeSubpath()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(ACCENT_2))
        p.drawPath(cur)

        # link between the screens
        p.setPen(QPen(QColor(255, 255, 255, 210), 2.0))
        p.setBrush(Qt.NoBrush)
        path = QPainterPath()
        path.moveTo(31, 20)
        path.cubicTo(40, 18, 42, 26, 36, 30)
        p.drawPath(path)
        p.setBrush(QColor(255, 255, 255, 235))
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(36, 30), 2.6, 2.6)


def make_status_icon(state: str) -> QIcon:
    """Tray/window icon tinted by link state: idle, busy, active, warn, error."""
    colors = {
        "idle": "#9aa4bb",
        "busy": AMBER,
        "active": GREEN,
        "warn": AMBER,
        "error": RED,
    }
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    r = QRectF(4, 4, 56, 56)
    grad = QLinearGradient(r.topLeft(), r.bottomRight())
    grad.setColorAt(0, QColor(ACCENT))
    grad.setColorAt(1, QColor(ACCENT_2))
    p.setPen(Qt.NoPen)
    p.setBrush(grad)
    p.drawRoundedRect(r, 16, 16)

    back = QRectF(13, 17, 24, 18)
    p.setPen(QPen(QColor(255, 255, 255, 160), 3.0))
    p.setBrush(QColor("#0e131c"))
    p.drawRoundedRect(back, 5, 5)
    front = QRectF(27, 30, 27, 21)
    p.setPen(QPen(QColor(255, 255, 255, 245), 3.4))
    p.setBrush(QColor("#0b0f16"))
    p.drawRoundedRect(front, 6, 6)

    # status bead with a dark ring so it reads at 16 px
    p.setPen(QPen(QColor("#0b0d13"), 5))
    p.setBrush(QColor(colors.get(state, "#9aa4bb")))
    p.drawEllipse(QPointF(51, 51), 9, 9)
    p.end()
    return QIcon(pm)


class ScreenLink(QWidget):
    """A visual of the two monitors, the shared edge and who is in control.

    The monitor positions can be changed by dragging one monitor onto another
    edge, which emits `placementChanged` with the new placement.
    """

    placementChanged = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.placement = "off"
        self.peer_name = "Peer"
        self.local_size = (1920, 1080)
        self.peer_size: tuple[int, int] | None = None
        self.active = False
        self.active_side: str | None = None   # "local" | "peer"
        self._phase = 0.0
        self.setMinimumHeight(128)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setMouseTracking(True)
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self._drag = None

    def set_data(self, placement: str, peer_name: str, local_size,
                 peer_size=None, active: bool = False,
                 active_side: str | None = None) -> None:
        self.placement = placement
        self.peer_name = peer_name or "Peer"
        self.local_size = local_size
        self.peer_size = peer_size
        self.active = active
        self.active_side = active_side
        if active and not self._timer.isActive():
            self._timer.start()
        elif not active and self._timer.isActive():
            self._timer.stop()
        self.update()

    def _tick(self) -> None:
        if self.active:
            self._phase = (self._phase + 0.012) % 1.0
            self.update()

    @staticmethod
    def _fmt(size) -> str:
        return f"{size[0]} × {size[1]}" if size else ""

    # -- geometry -----------------------------------------------------------
    def _geometry(self) -> dict:
        rect = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        w, h = rect.width(), rect.height()
        geo = {
            "rect": rect, "horizontal": self.placement in ("left", "right", "off"),
            "local": QRectF(), "peer": QRectF(),
            "local_label": QRectF(), "peer_label": QRectF(),
            "local_align": Qt.AlignHCenter, "peer_align": Qt.AlignHCenter,
            "start": QPointF(), "end": QPointF(),
        }
        if w < 120 or h < 80:
            return geo
        horizontal = geo["horizontal"]
        if horizontal:
            gap = 62
            mw = min(205.0, (w - gap) / 2)
            mh = min(84.0, max(30.0, h - 32.0))
            top_y = rect.top() + max(2.0, (h - (mh + 20.0)) / 2.0)
            if self.placement == "left":
                lx, px = rect.left() + 4, rect.left() + 4 + mw + gap
            elif self.placement == "right":
                px, lx = rect.left() + 4, rect.left() + 4 + mw + gap
            else:
                lx, px = rect.left() + 4, rect.left() + 4 + mw + gap
            local = QRectF(lx, top_y, mw, mh)
            peer = QRectF(px, top_y, mw, mh)
            geo.update({
                "local": local, "peer": peer,
                "local_label": QRectF(local.left() - 6, local.bottom() + 5,
                                      local.width() + 12, 14),
                "peer_label": QRectF(peer.left() - 6, peer.bottom() + 5,
                                     peer.width() + 12, 14),
            })
            if self.placement == "left":
                geo["start"], geo["end"] = (
                    QPointF(local.right(), local.center().y()),
                    QPointF(peer.left(), peer.center().y()))
            elif self.placement == "right":
                geo["start"], geo["end"] = (
                    QPointF(local.left(), local.center().y()),
                    QPointF(peer.right(), peer.center().y()))
            else:
                geo["start"], geo["end"] = (
                    QPointF(local.right(), local.center().y()),
                    QPointF(peer.left(), peer.center().y()))
        else:
            gap = 10
            mw = min(175.0, w * 0.46)
            mh = min(48.0, max(20.0, (h - 2 * 19.0 - gap - 4.0) / 2.0))
            total = 2.0 * (mh + 19.0) + gap
            top_y = rect.top() + max(2.0, (h - total) / 2.0)
            cx = rect.center().x() - 78.0
            peer_top = top_y + mh + 19.0 + gap
            local = QRectF(cx - mw / 2, top_y, mw, mh)
            peer = QRectF(cx - mw / 2, peer_top, mw, mh)
            geo.update({
                "local": local, "peer": peer,
                "local_label": QRectF(local.right() + 10,
                                      local.center().y() - 7, 190, 14),
                "peer_label": QRectF(peer.right() + 10,
                                     peer.center().y() - 7, 190, 14),
                "local_align": Qt.AlignLeft, "peer_align": Qt.AlignLeft,
            })
            if self.placement == "above":
                geo["start"], geo["end"] = (
                    QPointF(local.center().x(), local.bottom()),
                    QPointF(peer.center().x(), peer.top()))
            else:
                geo["start"], geo["end"] = (
                    QPointF(local.center().x(), local.top()),
                    QPointF(peer.center().x(), peer.bottom()))
        return geo

    # -- drag & drop placement ---------------------------------------------
    def _placement_for_delta(self, dx: float, dy: float) -> str:
        if max(abs(dx), abs(dy)) < 14.0:
            return "off"
        if abs(dx) >= abs(dy):
            return "left" if dx < 0 else "right"
        return "above" if dy < 0 else "below"

    def mousePressEvent(self, event) -> None:
        pos = event.position()
        geo = self._geometry()
        side = None
        if geo["local"].adjusted(-6, -6, 6, 6).contains(pos):
            side = "local"
        elif geo["peer"].adjusted(-6, -6, 6, 6).contains(pos):
            side = "peer"
        if side is not None:
            self._drag = (side, pos, self.placement)
            self.setCursor(Qt.ClosedHandCursor)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag is None:
            return
        side, press, _old = self._drag
        pos = event.position()
        geo = self._geometry()
        local, peer = geo["local"].center(), geo["peer"].center()
        if side == "local":
            dx = pos.x() - press.x()
            dy = pos.y() - press.y()
            # Move the local monitor; keep peer stationary.
            delta_x = local.x() + dx - peer.x()
            delta_y = local.y() + dy - peer.y()
        else:
            dx = pos.x() - press.x()
            dy = pos.y() - press.y()
            delta_x = peer.x() + dx - local.x()
            delta_y = peer.y() + dy - local.y()
        placement = self._placement_for_delta(delta_x, delta_y)
        if placement != self.placement:
            self.placement = placement
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag is not None:
            self._drag = None
            self.setCursor(Qt.ClosedHandCursor if False else Qt.OpenHandCursor)
            self.placementChanged.emit(self.placement)
        super().mouseReleaseEvent(event)

    def enterEvent(self, event) -> None:
        self.setCursor(Qt.OpenHandCursor)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.setCursor(Qt.ArrowCursor)
        super().leaveEvent(event)

    # -- painting ----------------------------------------------------------
    @staticmethod
    def _monitor(p: QPainter, body: QRectF, local: bool, label: str,
                 label_rect: QRectF, accent: str, align=Qt.AlignHCenter,
                 glow: str | None = None) -> None:
        border_color = QColor(accent) if local else QColor(theme_color("MON_EDGE"))
        border_width = 2.0 if local else 1.3
        if glow is not None:
            halo = QColor(glow)
            halo.setAlpha(70)
            p.setPen(Qt.NoPen)
            p.setBrush(halo)
            p.drawRoundedRect(body.adjusted(-4, -4, 4, 4), 11, 11)
        p.setPen(QPen(border_color, border_width))
        p.setBrush(QColor(theme_color("MON_BG")))
        p.drawRoundedRect(body, 8, 8)

        screen = body.adjusted(5, 5, -5, -5)
        sg = QLinearGradient(screen.topLeft(), screen.bottomRight())
        sg.setColorAt(0, QColor(theme_color("MON_L") if local else theme_color("MON_P")))
        sg.setColorAt(1, QColor(theme_color("MON_DARK")))
        p.setPen(Qt.NoPen)
        p.setBrush(sg)
        p.drawRoundedRect(screen, 5, 5)

        p.setBrush(QColor(accent))
        p.setOpacity(0.16 if local else 0.09)
        p.drawRoundedRect(screen.adjusted(6, 6, -6, -screen.height() * 0.42), 3, 3)
        p.setOpacity(1.0)
        p.setBrush(QColor(accent))
        bar_h = max(1.5, screen.height() * 0.035)
        p.drawRoundedRect(
            QRectF(screen.left() + 6, screen.bottom() - 5 - bar_h,
                   max(10.0, screen.width() * 0.30), bar_h), 1, 1)

        cx = body.center().x()
        p.setPen(QPen(QColor(theme_color("MON_EDGE")), 1.5))
        p.drawLine(QPointF(cx, body.bottom()), QPointF(cx, body.bottom() + 4))
        p.drawLine(QPointF(cx - 9, body.bottom() + 4), QPointF(cx + 9, body.bottom() + 4))

        p.setPen(QColor(TEXT if local else MUTED))
        f = QFont(p.font())
        f.setPointSizeF(9.0)
        f.setWeight(QFont.DemiBold)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 0.4 if local else 0.0)
        p.setFont(f)
        p.drawText(label_rect, align | Qt.AlignVCenter, label)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        geo = self._geometry()
        if geo["local"].width() <= 0:
            return
        rect = geo["rect"]
        w, h = rect.width(), rect.height()
        local_accent = ACCENT_2 if self.active else ACCENT
        horizontal = geo["horizontal"]
        start, end = geo["start"], geo["end"]

        # connection line
        line_pen = QPen(QColor(theme_color("LINK")), 2.0, Qt.DashLine)
        line_pen.setDashPattern([3, 4])
        p.setPen(line_pen)
        p.drawLine(start, end)
        if self.active:
            g = QLinearGradient(start, end)
            g.setColorAt(0.0, QColor(ACCENT))
            g.setColorAt(1.0, QColor(ACCENT_2))
            pen = QPen(g, 2.4)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawLine(start, end)
            t = self._phase
            pt = QPointF(start.x() + (end.x() - start.x()) * t,
                         start.y() + (end.y() - start.y()) * t)
            for radius, alpha in ((11, 26), (6, 70), (3, 235)):
                c = QColor(ACCENT_2)
                c.setAlpha(alpha)
                p.setPen(Qt.NoPen)
                p.setBrush(c)
                p.drawEllipse(pt, radius, radius)

        # shared edge accent on local monitor
        edge_pen = QPen(QColor(local_accent), 2.6)
        edge_pen.setCapStyle(Qt.RoundCap)
        p.setPen(edge_pen)
        if self.placement == "left":
            p.drawLine(QPointF(geo["local"].right(), geo["local"].top() + 9),
                       QPointF(geo["local"].right(), geo["local"].bottom() - 9))
        elif self.placement == "right":
            p.drawLine(QPointF(geo["local"].left(), geo["local"].top() + 9),
                       QPointF(geo["local"].left(), geo["local"].bottom() - 9))
        elif self.placement == "above":
            p.drawLine(QPointF(geo["local"].left() + 9, geo["local"].bottom()),
                       QPointF(geo["local"].right() - 9, geo["local"].bottom()))
        elif self.placement == "below":
            p.drawLine(QPointF(geo["local"].left() + 9, geo["local"].top()),
                       QPointF(geo["local"].right() - 9, geo["local"].top()))

        glow_local = glow_peer = None
        if self.active and self.active_side == "local":
            glow_local = ACCENT
        elif self.active and self.active_side == "peer":
            glow_peer = ACCENT

        local_label = "THIS MACHINE"
        if glow_local:
            local_label = "THIS MACHINE · ACTIVE"
        peer_label = self.peer_name
        if glow_peer:
            peer_label = f"{self.peer_name} · ACTIVE"

        self._monitor(p, geo["local"], True, local_label, geo["local_label"],
                      local_accent, geo["local_align"], glow=glow_local)
        self._monitor(p, geo["peer"], False, peer_label, geo["peer_label"],
                      local_accent, geo["peer_align"], glow=glow_peer)

        if w > 260:
            hint = "drag a monitor to rearrange" if not self.active else ""
            if hint:
                p.setPen(QColor(MUTED))
                f = QFont(self.font())
                f.setPointSizeF(8.5)
                p.setFont(f)
                p.drawText(QRectF(rect.left(), rect.top() - 1, rect.width(), 12),
                           Qt.AlignHCenter, hint)

class ScrollPage(QWidget):
    """Host widget for QScrollArea.

    QScrollArea treats a layout's heightForWidth (which is based on sizeHints,
    not minimums) as a hard floor, which forces a scrollbar even when the
    content fits. Returning -1 lets the page shrink to the viewport and only
    scroll when the real minimum height is exceeded.
    """

    def hasHeightForWidth(self) -> bool:
        return False

    def heightForWidth(self, _width: int) -> int:
        return -1


# --------------------------------------------------------------------------- #
# Segmented control
# --------------------------------------------------------------------------- #
class Segmented(QFrame):
    changed = Signal(str)

    def __init__(self, options, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Segmented")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons = {}
        for value, label in options:
            b = QPushButton(label)
            b.setObjectName("Segment")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            b.clicked.connect(lambda _=False, v=value: self._pick(v))
            self.group.addButton(b)
            lay.addWidget(b)
            self.buttons[value] = b

    def _pick(self, value: str) -> None:
        self.changed.emit(value)

    def set_value(self, value: str) -> None:
        b = self.buttons.get(value)
        if b is not None:
            b.setChecked(True)

    def value(self) -> str:
        for v, b in self.buttons.items():
            if b.isChecked():
                return v
        return ""


# --------------------------------------------------------------------------- #
# Autostart / preferences
# --------------------------------------------------------------------------- #
def _autostart_path() -> Path:
    return Path.home() / ".config" / "autostart" / "btkvm.desktop"


def _autostart_enabled() -> bool:
    return _autostart_path().exists()


def _launcher_args() -> list[str]:
    launcher = Path.home() / ".local" / "bin" / "btkvm-gui"
    if launcher.exists():
        return [str(launcher), "--hidden"]
    python = shutil.which("python3")
    if python:
        return [python, "-m", "btkvm", "gui", "--hidden"]
    return ["python3", "-m", "btkvm", "gui", "--hidden"]


def _set_autostart(enabled: bool) -> None:
    path = _autostart_path()
    if not enabled:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    args = _launcher_args()
    exec_line = " ".join(f'"{a}"' for a in args)
    path.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=btkvm\n"
        "Comment=Share a keyboard and mouse between Linux machines\n"
        f"Exec={exec_line}\n"
        "Icon=btkvm\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n"
    )


class PreferencesDialog(QDialog):
    """Everything that used to live in Advanced settings, plus general options."""

    themeChanged = Signal(str)
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} preferences")
        self.setMinimumSize(600, 520)
        self.resize(680, 560)
        self._fade_anim: QPropertyAnimation | None = None
        self._geo_loaded = False
        tabs = QTabWidget(self)
        tabs.addTab(self._general_tab(), "General")
        tabs.addTab(self._appearance_tab(), "Appearance")
        tabs.addTab(self._devices_tab(), "Devices")
        tabs.addTab(self._network_tab(), "Network")
        tabs.addTab(self._screen_tab(), "Screen & edge")
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
        lay.addWidget(buttons)

    def showEvent(self, event) -> None:
        if not self._geo_loaded:
            self._geo_loaded = True
            geo = QSettings("btkvm", "gui").value("prefs_geometry")
            if geo is not None:
                self.restoreGeometry(geo)
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            self.resize(min(self.width(), max(avail.width() - 40, 400)),
                        min(self.height(), max(avail.height() - 40, 300)))
        if self.width() < 620 or self.height() < 520:
            self.resize(680, 560)
        effect = QGraphicsOpacityEffect(self)
        effect.setOpacity(0.0)
        self.setGraphicsEffect(effect)
        anim = QPropertyAnimation(effect, b"opacity", self)
        anim.setDuration(160)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.start()
        self._fade_anim = anim
        super().showEvent(event)

    def accept(self) -> None:
        QSettings("btkvm", "gui").setValue("prefs_geometry", self.saveGeometry())
        super().accept()

    # -- tabs ---------------------------------------------------------------
    def _general_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(9)
        self.autostart_check = QCheckBox("Start with the desktop session")
        self.auto_start_check = QCheckBox("Start sharing automatically on launch")
        self.close_check = QCheckBox("Close window hides to tray")
        self.minimize_check = QCheckBox("Minimizing hides to tray")
        self.start_minimized_check = QCheckBox("Start minimized to tray")
        for box in (self.autostart_check, self.auto_start_check, self.close_check,
                    self.minimize_check, self.start_minimized_check):
            box.setCursor(Qt.PointingHandCursor)
            lay.addWidget(box)
        self.autostart_check.toggled.connect(_set_autostart)
        for box in (self.auto_start_check, self.close_check,
                    self.minimize_check, self.start_minimized_check):
            box.toggled.connect(lambda _=False: self.changed.emit())
        note = QLabel("Autostart launches btkvm hidden to the tray so sharing "
                      "keeps working after login.")
        note.setObjectName("Faint")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addStretch(1)
        return page

    def _appearance_tab(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(9)
        lay.addWidget(QLabel("Theme"))
        self.theme_combo = Segmented([("dark", "Dark"), ("light", "Light")])
        self.theme_combo.changed.connect(self._theme_picked)
        lay.addWidget(self.theme_combo)
        note = QLabel("The theme applies immediately and is saved with your "
                      "other preferences.")
        note.setObjectName("Faint")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addStretch(1)
        return page

    def _devices_tab(self) -> QWidget:
        page = QWidget()
        lay = QGridLayout(page)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setVerticalSpacing(8)
        lay.setHorizontalSpacing(8)
        self.kbd_combo = QComboBox()
        self.mouse_combo = QComboBox()
        for combo in (self.kbd_combo, self.mouse_combo):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(8)
        rescan = QPushButton("Rescan input devices")
        rescan.setCursor(Qt.PointingHandCursor)
        rescan.clicked.connect(self.refresh_devices)
        lay.addWidget(QLabel("Keyboard"), 0, 0)
        lay.addWidget(self.kbd_combo, 0, 1)
        lay.addWidget(QLabel("Mouse / touchpad"), 1, 0)
        lay.addWidget(self.mouse_combo, 1, 1)
        lay.addWidget(rescan, 2, 0, 1, 2)
        note = QLabel("Choose explicit devices only if auto-detection picks "
                      "the wrong one.")
        note.setObjectName("Faint")
        note.setWordWrap(True)
        lay.addWidget(note, 3, 0, 1, 2)
        lay.setRowStretch(4, 1)
        return page

    def _network_tab(self) -> QWidget:
        page = QWidget()
        lay = QGridLayout(page)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setVerticalSpacing(8)
        lay.setHorizontalSpacing(8)
        self.channel_combo = QComboBox()
        for ch in range(1, 31):
            self.channel_combo.addItem(f"Channel {ch}", ch)
        self.transport_combo = QComboBox()
        for value, text in (("bt", "Bluetooth only"),
                            ("both", "Bluetooth + Wi-Fi"),
                            ("wifi", "Wi-Fi only")):
            self.transport_combo.addItem(text, value)
        self.wifi_edit = QLineEdit()
        self.wifi_edit.setPlaceholderText(
            "Client: leave blank to auto-discover; server: blank = all interfaces")
        self.wifi_port_edit = QLineEdit()
        self.wifi_port_edit.setPlaceholderText("24801")
        self.wifi_port_edit.setMaximumWidth(110)
        self.wifi_local_label = QLabel(
            f"This machine's IPv4 address: {local_lan_ip() or 'unavailable'}")
        self.wifi_local_label.setObjectName("Faint")
        self.wifi_local_label.setWordWrap(True)
        lay.addWidget(QLabel("RFCOMM channel"), 0, 0)
        lay.addWidget(self.channel_combo, 0, 1)
        lay.addWidget(QLabel("Link mode"), 1, 0)
        lay.addWidget(self.transport_combo, 1, 1)
        lay.addWidget(QLabel("Wi-Fi peer"), 2, 0)
        lay.addWidget(self.wifi_edit, 2, 1)
        lay.addWidget(QLabel("Wi-Fi port"), 3, 0)
        lay.addWidget(self.wifi_port_edit, 3, 1)
        lay.addWidget(self.wifi_local_label, 4, 0, 1, 2)
        self.copy_ip_btn = QPushButton("Copy IP")
        self.copy_ip_btn.setCursor(Qt.PointingHandCursor)
        self.copy_ip_btn.clicked.connect(self._copy_ip)
        lay.addWidget(self.copy_ip_btn, 4, 2, 1, 2)
        lay.setColumnStretch(2, 1)
        note = QLabel("Bluetooth + Wi-Fi sends every event over both carriers; "
                      "a lost carrier is reattached automatically. On the "
                      "client, a blank Wi-Fi peer is learned from Bluetooth.")
        note.setObjectName("Faint")
        note.setWordWrap(True)
        lay.addWidget(note, 5, 0, 1, 2)
        lay.setRowStretch(6, 1)
        return page

    def _screen_tab(self) -> QWidget:
        page = QWidget()
        lay = QGridLayout(page)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setVerticalSpacing(8)
        lay.setHorizontalSpacing(8)
        self.screen_edit = QLineEdit()
        self.screen_edit.setPlaceholderText("e.g. 1920x1080")
        self.screen_edit.setMinimumWidth(110)
        self.edge_combo = QComboBox()
        for key, (label, _delay, _push) in EDGE_PRESETS.items():
            self.edge_combo.addItem(label, key)
        self.edge_combo.setToolTip(
            "How deliberate an edge crossing must be: pushed past the edge and "
            "held briefly before switching.")
        lay.addWidget(QLabel("This screen"), 0, 0)
        lay.addWidget(self.screen_edit, 0, 1)
        lay.addWidget(QLabel("Edge resistance"), 1, 0)
        lay.addWidget(self.edge_combo, 1, 1)
        edge_note = QLabel("Edge switching waits for a deliberate push and a "
                           "brief hold. Firm push avoids accidents near screen "
                           "borders; Instant restores immediate switching.")
        edge_note.setObjectName("Faint")
        edge_note.setWordWrap(True)
        lay.addWidget(edge_note, 2, 0, 1, 2)
        lay.setRowStretch(3, 1)
        return page

    def _copy_ip(self) -> None:
        ip = local_lan_ip()
        if not ip:
            return
        QApplication.clipboard().setText(ip)
        self.copy_ip_btn.setText("Copied!")
        QTimer.singleShot(1500, lambda: self.copy_ip_btn.setText("Copy IP"))

    def _theme_picked(self, value: str) -> None:
        self.themeChanged.emit(value)
        self.changed.emit()

    def refresh_devices(self) -> None:
        try:
            rows = list(list_devices())
        except Exception:
            rows = []
        for combo, kind in ((self.kbd_combo, "keyboard"),
                            (self.mouse_combo, "mouse")):
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("Auto-detect", None)
            for path, name, k in rows:
                if k == kind:
                    combo.addItem(f"{name}  —  {path}", path)
            combo.blockSignals(False)

    def load(self, settings: QSettings) -> None:
        self.autostart_check.setChecked(_autostart_enabled())
        self.close_check.setChecked(bool(settings.value("close_to_tray", True, type=bool)))
        self.minimize_check.setChecked(
            bool(settings.value("minimize_to_tray", True, type=bool)))
        self.start_minimized_check.setChecked(
            bool(settings.value("start_minimized", False, type=bool)))
        self.auto_start_check.setChecked(
            bool(settings.value("auto_start", False, type=bool)))
        theme = str(settings.value("theme", "dark"))
        self.theme_combo.set_value(theme if theme in ("dark", "light") else "dark")

        channel = settings.value("channel", 12, type=int)
        idx = self.channel_combo.findData(channel)
        if idx >= 0:
            self.channel_combo.setCurrentIndex(idx)
        mode = str(settings.value("transport_mode", "bt"))
        idx = self.transport_combo.findData(mode)
        if idx < 0:
            idx = self.transport_combo.findData("bt")
        self.transport_combo.setCurrentIndex(max(0, idx))

        legacy_wifi = str(settings.value("wifi_peer", ""))
        connect_host = str(settings.value("wifi_peer_connect", legacy_wifi))
        bind_host = str(settings.value("wifi_bind_host", ""))
        self._wifi_connect_host = connect_host
        self._wifi_bind_host = bind_host
        role = str(settings.value("role", "serve"))
        self.wifi_edit.setText(connect_host if role == "connect" else bind_host)
        self.wifi_port_edit.setText(
            str(settings.value("wifi_port", DEFAULT_WIFI_PORT)))

        saved_screen = str(settings.value("screen", ""))
        if saved_screen:
            self.screen_edit.setText(saved_screen)
        else:
            detected = detect_screen()
            if detected:
                self.screen_edit.setText(f"{detected[0]}x{detected[1]}")

        saved_edge = str(settings.value("edge_preset", "balanced"))
        idx = self.edge_combo.findData(saved_edge)
        if idx < 0:
            idx = self.edge_combo.findData("balanced")
        self.edge_combo.setCurrentIndex(max(0, idx))

        self.refresh_devices()
        saved_kbd = str(settings.value("keyboard", ""))
        saved_mouse = str(settings.value("mouse", ""))
        for combo, saved in ((self.kbd_combo, saved_kbd),
                             (self.mouse_combo, saved_mouse)):
            if saved:
                idx = combo.findData(saved)
                if idx >= 0:
                    combo.setCurrentIndex(idx)

    def save(self, settings: QSettings) -> None:
        current_wifi = self.wifi_edit.text().strip()
        settings.setValue("theme", self.theme_combo.value() or "dark")
        settings.setValue("close_to_tray", self.close_check.isChecked())
        settings.setValue("minimize_to_tray", self.minimize_check.isChecked())
        settings.setValue("start_minimized", self.start_minimized_check.isChecked())
        settings.setValue("auto_start", self.auto_start_check.isChecked())
        settings.setValue("channel", self.channel_combo.currentData())
        settings.setValue("transport_mode", self.transport_combo.currentData() or "bt")
        settings.setValue("wifi_peer", current_wifi)
        settings.setValue("wifi_peer_connect", self._wifi_connect_host)
        settings.setValue("wifi_bind_host", self._wifi_bind_host)
        settings.setValue("wifi_port", self.wifi_port_edit.text().strip())
        settings.setValue("screen", self.screen_edit.text().strip())
        settings.setValue("edge_preset", self.edge_combo.currentData() or "balanced")
        settings.setValue("keyboard", self.kbd_combo.currentData() or "")
        settings.setValue("mouse", self.mouse_combo.currentData() or "")


# --------------------------------------------------------------------------- #
# Session runner
# --------------------------------------------------------------------------- #
@dataclass
class SessionConfig:
    role: str                 # "serve" | "connect"
    peer: str
    edge: str | None
    channel: int
    screen: tuple[int, int]
    keyboard: str | None
    mouse: str | None
    edge_delay_ms: int = DEFAULT_EDGE_DELAY_MS
    edge_push: int = DEFAULT_EDGE_PUSH
    transport_mode: str = "bt"     # "both" | "bt" | "wifi"
    wifi_host: str = ""
    wifi_port: int = DEFAULT_WIFI_PORT


class Bridge(QObject):
    log = Signal(str)
    phase = Signal(str, str)          # phase, detail
    state = Signal(str)               # idle | sending | receiving
    rtt = Signal(int)
    connected = Signal(str, int, int)
    paths = Signal(list)
    failed = Signal(str)
    finished = Signal()


RECONNECT_BASE_DELAY = 0.8
RECONNECT_MAX_DELAY = 5.0


class SessionRunner:
    def __init__(self, bridge: Bridge, cfg: SessionConfig) -> None:
        self.bridge = bridge
        self.cfg = cfg
        self.cancel = threading.Event()
        self.link: LinkManager | None = None
        self.transport = None
        self.node: Node | None = None
        self._ever_connected = False
        self._reconnect_attempt = 0
        self._reconnect_announced = False
        self.thread = threading.Thread(target=self._run, daemon=True,
                                       name="btkvm-session")

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.cancel.set()
        if self.link is not None:
            self.link.close()
        if self.node is not None:
            self.node.stop.set()
        trans = self.transport
        if trans is not None:
            try:
                trans.close()
            except Exception:
                pass

    def _cleanup_attempt(self, local, virtual) -> None:
        node = self.node
        self.node = None
        if node is not None:
            try:
                node.close()
            except Exception:
                pass
        else:
            for obj in (local, virtual):
                if obj is not None:
                    try:
                        obj.close()
                    except Exception:
                        pass
        if self.transport is not None:
            try:
                self.transport.close()
            except Exception:
                pass
            self.transport = None

    def _reconnect_detail(self) -> str:
        if self.cfg.role == "serve":
            return "Waiting for the other computer to come back…"
        return f"Trying to reach {self.cfg.peer or 'the peer'} again…"

    def _announce_reconnect(self) -> None:
        if self._reconnect_announced:
            return
        self._reconnect_announced = True
        self.bridge.log.emit("Connection lost — reconnecting automatically…")
        self.bridge.phase.emit("reconnecting", self._reconnect_detail())

    def _retry_delay(self) -> float:
        delay = min(
            RECONNECT_MAX_DELAY,
            RECONNECT_BASE_DELAY * (2 ** min(self._reconnect_attempt, 3)),
        )
        self._reconnect_attempt += 1
        return delay

    def _run(self) -> None:
        error = ""
        try:
            info = make_info(self.cfg.screen, self.cfg.edge)
            link_cfg = LinkConfig(
                role=self.cfg.role,
                bt_mac=self.cfg.peer,
                bt_channel=self.cfg.channel,
                use_bt=self.cfg.transport_mode in ("both", "bt"),
                use_wifi=self.cfg.transport_mode in ("both", "wifi"),
                wifi_host=self.cfg.wifi_host,
                wifi_port=self.cfg.wifi_port,
            )
            self.link = LinkManager(
                link_cfg, info, self.cancel,
                on_log=self.bridge.log.emit,
                on_paths=self.bridge.paths.emit,
            )
            while not self.cancel.is_set():
                local = None
                virtual = None
                retry = False
                try:
                    if not self._ever_connected:
                        if self.cfg.role == "serve":
                            self.bridge.phase.emit("waiting", "")
                            self.bridge.log.emit("Waiting for the other computer…")
                        else:
                            self.bridge.phase.emit("connecting", "")
                            self.bridge.log.emit(
                                f"Connecting to {self.cfg.peer or 'the peer'}…")
                    else:
                        self.bridge.phase.emit("reconnecting",
                                               self._reconnect_detail())
                    if self.cancel.is_set():
                        break

                    self.transport, peer, labels = self.link.open()
                    if self.cancel.is_set():
                        break
                    name = str(peer.get("name", "peer"))
                    via = " + ".join(labels)
                    if self._ever_connected:
                        self.bridge.log.emit(
                            f"Reconnected to {name} ({peer['w']}×{peer['h']}) "
                            f"via {via}.")
                    else:
                        self.bridge.log.emit(
                            f"Connected to {name} ({peer['w']}×{peer['h']}) "
                            f"via {via}.")
                    self.bridge.paths.emit(labels)

                    # Resolve Auto-detect (None) paths and open hardware before
                    # creating virtual devices so a failure does not leave
                    # transient uinput nodes behind.
                    local = LocalInput(self.cfg.keyboard, self.cfg.mouse)
                    virtual = VirtualInput()
                    self.node = Node(
                        self.transport, info, peer, virtual, local,
                        edge=self.cfg.edge,
                        edge_delay_ms=self.cfg.edge_delay_ms,
                        edge_push=self.cfg.edge_push,
                        quiet=True,
                        on_log=self.bridge.log.emit,
                        on_state=self.bridge.state.emit,
                        on_rtt=self.bridge.rtt.emit,
                    )
                    self._ever_connected = True
                    self._reconnect_attempt = 0
                    self._reconnect_announced = False
                    self.bridge.connected.emit(name, int(peer["w"]),
                                               int(peer["h"]))
                    self.node.run()
                    if self.cancel.is_set():
                        break
                    # Peer disconnected / Bluetooth dropped / local device went
                    # away. Keep the session runner alive and reconnect.
                    self._announce_reconnect()
                    retry = True
                except InputSetupError as ex:
                    if not self.cancel.is_set():
                        self.bridge.log.emit(
                            f"session error: {type(ex).__name__}: {ex}")
                        error = self._friendly(ex)
                    break
                except PermissionError as ex:
                    if not self.cancel.is_set():
                        self.bridge.log.emit(
                            f"session error: {type(ex).__name__}: {ex}")
                        error = self._friendly(ex)
                    break
                except (LinkError, OSError, transport.TransportClosed,
                        proto.ProtocolError) as ex:
                    if self.cancel.is_set():
                        break
                    if not self._ever_connected:
                        self.bridge.log.emit(
                            f"session error: {type(ex).__name__}: {ex}")
                        error = self._friendly(ex)
                        break
                    self._announce_reconnect()
                    self.bridge.log.emit(
                        f"Reconnect attempt failed: {type(ex).__name__}: {ex}")
                    retry = True
                except Exception as ex:  # noqa: BLE001 - surfaced in the UI
                    if not self.cancel.is_set():
                        self.bridge.log.emit(
                            f"session error: {type(ex).__name__}: {ex}")
                        error = self._friendly(ex)
                    break
                finally:
                    self._cleanup_attempt(local, virtual)

                if not retry or self.cancel.is_set():
                    break
                if self.cancel.wait(self._retry_delay()):
                    break
        except Exception as ex:  # noqa: BLE001 - surfaced in the UI
            if not self.cancel.is_set():
                self.bridge.log.emit(f"session error: {type(ex).__name__}: {ex}")
                error = self._friendly(ex)
        finally:
            self._cleanup_attempt(None, None)
            if self.link is not None:
                self.link.close()
                self.link = None
            if error:
                self.bridge.failed.emit(error)
            self.bridge.finished.emit()

    def _friendly(self, ex: Exception) -> str:
        if isinstance(ex, PermissionError):
            return ("Cannot bind the RFCOMM channel (permission denied). "
                    "Run `sudo python3 -m btkvm serve …` in a terminal instead.")
        if isinstance(ex, InputSetupError):
            return str(ex)
        if isinstance(ex, transport.TransportClosed):
            return ("The other computer closed the connection before the "
                    "session started. Try again.")
        if isinstance(ex, LinkError):
            return str(ex)
        if isinstance(ex, proto.ProtocolError):
            return f"Link handshake failed: {ex}"
        if isinstance(ex, TimeoutError):
            return ("Timed out connecting to the other computer. Make sure it "
                    "is running Wait for peer, the Bluetooth/Wi-Fi settings "
                    "match, and both addresses are reachable.")
        if isinstance(ex, OSError):
            if ex.errno in (errno.EADDRINUSE, errno.EBUSY):
                return ("A Bluetooth RFCOMM or Wi-Fi port is already in use. "
                        "Pick a different channel/port in Advanced settings on "
                        "both machines.")
            if ex.errno in (errno.ECONNREFUSED, errno.ECONNABORTED,
                            errno.ETIMEDOUT, errno.EHOSTUNREACH,
                            errno.ENETUNREACH, errno.EHOSTDOWN):
                return ("Could not reach the other computer. Start Wait for peer "
                        "first, check that Bluetooth is paired/trusted/connected "
                        "and that the Wi-Fi address/port and firewall allow TCP.")
        return str(ex)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _bt(args: list[str], timeout: float = 4.0) -> str:
    try:
        out = subprocess.run(["bluetoothctl", *args], capture_output=True,
                             text=True, timeout=timeout)
        return (out.stdout or "") + (out.stderr or "")
    except Exception:
        return ""


def _parse_info(text: str) -> dict:
    data = {}
    for line in text.splitlines():
        line = line.strip()
        if ":" in line:
            k, v = line.split(":", 1)
            k = k.strip()
            if k not in data:
                data[k] = v.strip()
    return data


def _paired_devices() -> list[tuple[str, str]]:
    text = _bt(["devices", "Paired"])
    rows = []
    for line in text.splitlines():
        m = re.match(r"Device\s+([0-9A-Fa-f:]{17})\s*(.*)", line.strip())
        if m:
            rows.append((m.group(1).upper(), m.group(2).strip() or m.group(1).upper()))

    # Put computers first (and the currently connected one before the rest),
    # so the default choice is the other btkvm machine rather than a headset.
    def rank(row: tuple[str, str]) -> tuple[int, int, str]:
        mac, name = row
        info = _parse_info(_bt(["info", mac], timeout=2.0))
        is_computer = info.get("Icon", "").lower() in ("computer", "laptop", "desktop")
        connected = info.get("Connected") == "yes"
        return (0 if is_computer else 1, 0 if connected else 1, name.lower())

    rows.sort(key=rank)
    return rows


def _edge_for_placement(placement: str) -> str | None:
    """The local edge to leave through, given where this screen sits."""
    return {
        "left": "right",
        "right": "left",
        "above": "bottom",
        "below": "top",
        "off": None,
    }.get(placement)


# --------------------------------------------------------------------------- #
# Main window
# --------------------------------------------------------------------------- #
class MainWindow(QMainWindow):
    bt_info = Signal(str, str)
    bt_reconnected = Signal(bool)
    peers_loaded = Signal(int, list)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} — {APP_TAGLINE}")
        self.setMinimumSize(720, 520)
        self.resize(1040, 680)

        self.settings = QSettings("btkvm", "gui")
        self.bridge = Bridge()
        self.bridge.log.connect(self._on_log)
        self.bridge.phase.connect(self._on_phase)
        self.bridge.state.connect(self._on_state)
        self.bridge.rtt.connect(self._on_rtt)
        self.bridge.connected.connect(self._on_connected)
        self.bridge.paths.connect(self._on_paths)
        self.bridge.failed.connect(self._on_failed)
        self.bridge.finished.connect(self._on_finished)
        self.bt_info.connect(self._apply_bt_status)
        self.bt_reconnected.connect(self._on_bt_reconnected)
        self.peers_loaded.connect(self._apply_peers)

        self.runner: SessionRunner | None = None
        self.node: Node | None = None
        self.phase = "idle"
        self.control_state = "idle"
        self.peer_name = ""
        self.peer_w = 0
        self.peer_h = 0
        self._log_lines: list[str] = []
        self._bt_reconnecting = False
        self._bt_checking = False
        self._peers_seq = 0
        self._peer_target = ""
        self._wifi_connect_host = ""
        self._wifi_bind_host = ""
        self._last_role: str | None = None
        self._force_quit = False
        self._start_minimized = False
        self.tray: QSystemTrayIcon | None = None
        self.focus: str | None = None   # "local" | "peer" — where input lands
        self._prev_control_state = ""
        self._auto_start = False

        theme = str(QSettings("btkvm", "gui").value("theme", "dark"))
        set_theme(theme != "light")

        self._build_ui()
        self.prefs = PreferencesDialog(self)
        self.kbd_combo = self.prefs.kbd_combo
        self.mouse_combo = self.prefs.mouse_combo
        self.channel_combo = self.prefs.channel_combo
        self.screen_edit = self.prefs.screen_edit
        self.edge_combo = self.prefs.edge_combo
        self.transport_combo = self.prefs.transport_combo
        self.wifi_edit = self.prefs.wifi_edit
        self.wifi_port_edit = self.prefs.wifi_port_edit
        self.wifi_local_label = self.prefs.wifi_local_label
        self.prefs.changed.connect(self._update_placement_visual)
        self.prefs.themeChanged.connect(self._apply_theme)

        self._restore_settings()
        self._auto_start = bool(
            self.settings.value("auto_start", False, type=bool))
        self._refresh_peers(select_saved=True)
        self._update_placement_visual()
        self._update_bt_status()
        self._set_phase("idle")
        self._refresh_tray()

        self._bt_timer = QTimer(self)
        self._bt_timer.timeout.connect(self._update_bt_status)
        self._bt_timer.start(6000)

    # -- UI construction ----------------------------------------------------
    def _card(self) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(7)
        return card, lay

    def _section(self, text: str) -> QLabel:
        lab = QLabel(text.upper())
        lab.setObjectName("Section")
        return lab

    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("Root")
        root.setAttribute(Qt.WA_StyledBackground, True)
        root.setMinimumWidth(960)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(24, 20, 24, 20)
        outer.setSpacing(16)

        # Header
        header = QHBoxLayout()
        header.setSpacing(12)
        logo = Logo()
        header.addWidget(logo)
        titles = QVBoxLayout()
        titles.setSpacing(1)
        title = QLabel(APP_NAME)
        title.setStyleSheet("font-size: 22px; font-weight: 800;")
        subtitle = QLabel(APP_TAGLINE)
        subtitle.setObjectName("Sub")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        header.addLayout(titles)
        header.addStretch(1)
        self.bt_pill = Pill("Bluetooth", FAINT)
        header.addWidget(self.bt_pill)
        self.menu_btn = QToolButton()
        self.menu_btn.setObjectName("MenuButton")
        self.menu_btn.setText("☰")
        self.menu_btn.setCursor(Qt.PointingHandCursor)
        self.menu_btn.setToolTip("Menu")
        self.menu = QMenu(self)
        self.act_show = self.menu.addAction("Show window")
        self.act_start_stop = self.menu.addAction("Start sharing")
        self.act_start_stop.triggered.connect(self._start_stop_from_menu)
        self.menu.addSeparator()
        self.act_prefs = self.menu.addAction("Preferences…")
        self.menu.addSeparator()
        self.act_quit = self.menu.addAction("Quit")
        self.act_show.triggered.connect(self._show_window)
        self.act_prefs.triggered.connect(self._open_preferences)
        self.act_quit.triggered.connect(self._quit_app)
        self.menu_btn.clicked.connect(
            lambda: self.menu.exec(self.menu_btn.mapToGlobal(
                QPointF(0, self.menu_btn.height()).toPoint())))
        header.addWidget(self.menu_btn)
        outer.addLayout(header)

        body = QHBoxLayout()
        body.setSpacing(16)
        outer.addLayout(body, 1)

        # Left: setup / session stack
        self.stack = QStackedWidget()
        self.stack.addWidget(self._scroll_wrap(self._build_setup_page()))
        self.stack.addWidget(self._scroll_wrap(self._build_session_page()))
        body.addWidget(self.stack, 1)

        # Right: status column (scrolls if the window is very short)
        body.addWidget(self._build_sidebar())

        # Horizontal fallback: if the window is too narrow, scroll sideways
        # instead of cutting off the sidebar.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QScrollArea > QWidget > QWidget { background: transparent; }")
        scroll.viewport().setAutoFillBackground(False)
        scroll.setWidget(root)
        self.setCentralWidget(scroll)

    def _scroll_wrap(self, page: QWidget, *, fit_content: bool = False) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QScrollArea > QWidget > QWidget { background: transparent; }")
        scroll.viewport().setAutoFillBackground(False)
        if fit_content:
            # Use the widget's own heightForWidth (accurate for wrapped labels)
            # so a tall sidebar scrolls instead of squeezing its cards.
            scroll.setWidget(page)
            return scroll
        body = ScrollPage()
        body.setObjectName("ScrollBody")
        inner = QVBoxLayout(body)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(0)
        inner.addWidget(page)
        scroll.setWidget(body)
        return scroll

    def _build_setup_page(self) -> QWidget:
        card, lay = self._card()
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        title = QLabel("Share this keyboard & mouse")
        title.setObjectName("H1")
        sub = QLabel("One keyboard and mouse, two computers — over Bluetooth, "
                     "Wi-Fi, or both at once.")
        sub.setObjectName("Sub")
        lay.addWidget(title)
        lay.addWidget(sub)
        lay.addSpacing(4)

        lay.addWidget(self._section("Connection"))
        self.role_seg = Segmented([("serve", "Wait for peer"),
                                   ("connect", "Connect to peer")])
        self.role_seg.changed.connect(self._on_role_changed)
        lay.addWidget(self.role_seg)

        peer_row = QHBoxLayout()
        peer_row.setSpacing(8)
        self.peer_combo = QComboBox()
        self.peer_combo.setMinimumWidth(260)
        self.peer_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.peer_combo.setMinimumContentsLength(18)
        self.peer_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.peer_combo.currentIndexChanged.connect(self._on_peer_changed)
        peer_row.addWidget(self.peer_combo, 1)
        refresh = QPushButton("Refresh")
        refresh.setCursor(Qt.PointingHandCursor)
        refresh.clicked.connect(lambda: self._refresh_peers(select_saved=False))
        peer_row.addWidget(refresh)
        lay.addLayout(peer_row)

        lay.addSpacing(2)
        lay.addWidget(self._section("Screen layout"))
        self.link = ScreenLink()
        self.link.setMinimumHeight(132)
        lay.addWidget(self.link, 1)
        self.placement_seg = Segmented([
            ("left", "Left"), ("right", "Right"), ("above", "Above"),
            ("below", "Below"), ("off", "Off"),
        ])
        self.placement_seg.changed.connect(self._on_placement_changed)
        lay.addWidget(self.placement_seg)
        self.placement_hint = QLabel("")
        self.placement_hint.setObjectName("Faint")
        self.placement_hint.setWordWrap(True)
        lay.addWidget(self.placement_hint)
        self.link.placementChanged.connect(self._on_placement_drag)

        self.error_label = QLabel("")
        self.error_label.setObjectName("Error")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        lay.addWidget(self.error_label)

        lay.addStretch(1)
        self.start_btn = QPushButton("Start sharing")
        self.start_btn.setObjectName("Primary")
        self.start_btn.setCursor(Qt.PointingHandCursor)
        self.start_btn.setMinimumHeight(44)
        self.start_btn.clicked.connect(self._start)
        lay.addWidget(self.start_btn)
        self.start_hint = QLabel("")
        self.start_hint.setObjectName("Faint")
        self.start_hint.setAlignment(Qt.AlignHCenter)
        lay.addWidget(self.start_hint)
        return card

    def _build_session_page(self) -> QWidget:
        card, lay = self._card()
        self.session_title = QLabel("Session active")
        self.session_title.setObjectName("H1")
        lay.addWidget(self.session_title)
        self.session_sub = QLabel("")
        self.session_sub.setObjectName("Sub")
        lay.addWidget(self.session_sub)
        lay.addSpacing(2)

        self.session_link = ScreenLink()
        self.session_link.setMinimumHeight(138)
        lay.addWidget(self.session_link, 1)

        self.session_state = QLabel("Control is on this machine")
        self.session_state.setObjectName("H2")
        lay.addWidget(self.session_state)
        self.session_detail = QLabel("")
        self.session_detail.setObjectName("Sub")
        self.session_detail.setWordWrap(True)
        lay.addWidget(self.session_detail)

        chips = QHBoxLayout()
        chips.setSpacing(8)
        self.latency_pill = Pill("RTT —", FAINT)
        self.peer_pill = Pill("Peer", FAINT)
        self.path_pill = Pill("Link —", FAINT)
        chips.addWidget(self.latency_pill)
        chips.addWidget(self.peer_pill)
        chips.addWidget(self.path_pill)
        chips.addStretch(1)
        lay.addLayout(chips)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.handover_btn = QPushButton("Hand control over")
        self.handover_btn.setCursor(Qt.PointingHandCursor)
        self.handover_btn.clicked.connect(self._toggle_control)
        self.stop_btn = QPushButton("Stop sharing")
        self.stop_btn.setObjectName("Danger")
        self.stop_btn.setCursor(Qt.PointingHandCursor)
        self.stop_btn.clicked.connect(self._stop)
        buttons.addWidget(self.handover_btn, 1)
        buttons.addWidget(self.stop_btn)
        lay.addLayout(buttons)
        hint = QLabel("Ctrl+Alt+Q hands control over or takes it back at any time; "
                      "with a screen layout set, moving back across the shared edge also returns it.")
        hint.setWordWrap(True)
        hint.setObjectName("Faint")
        lay.addWidget(hint)
        self.handover_btn.setToolTip(
            "Same as Ctrl+Alt+Q: hand control to the other computer or bring it back. "
            "When control is on the other computer, use Ctrl+Alt+Q or the shared "
            "screen edge to return (local input is grabbed while sharing).")

        log_actions = QHBoxLayout()
        log_actions.setSpacing(6)
        copy_log = QPushButton("Copy log")
        copy_log.setCursor(Qt.PointingHandCursor)
        copy_log.clicked.connect(self._copy_log)
        clear_log = QPushButton("Clear")
        clear_log.setCursor(Qt.PointingHandCursor)
        clear_log.clicked.connect(self._clear_log)
        log_actions.addStretch(1)
        log_actions.addWidget(copy_log)
        log_actions.addWidget(clear_log)
        lay.addLayout(log_actions)
        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("Log")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(300)
        self.log_view.setMinimumHeight(78)
        lay.addWidget(self.log_view, 1)
        return card

    def _build_sidebar(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("Sidebar")
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)
        lay.addWidget(self._build_status_card())
        lay.addWidget(self._build_bt_card())
        lay.addWidget(self._build_tips_card())
        lay.addStretch(1)
        scroll = self._scroll_wrap(panel, fit_content=True)
        scroll.setFixedWidth(264)
        return scroll

    def _build_status_card(self) -> QWidget:
        card, lay = self._card()
        lay.addWidget(self._section("Session"))
        row = QHBoxLayout()
        row.setSpacing(9)
        self.status_dot = StatusDot(FAINT)
        self.status_title = QLabel("Not connected")
        self.status_title.setObjectName("H3")
        row.addWidget(self.status_dot, 0, Qt.AlignVCenter)
        row.addWidget(self.status_title, 1)
        lay.addLayout(row)
        self.status_detail = QLabel("Choose a computer and start sharing.")
        self.status_detail.setObjectName("Sub")
        self.status_detail.setWordWrap(True)
        lay.addWidget(self.status_detail)
        lay.addSpacing(4)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        self.stat_peer = QLabel("—")
        self.stat_screen = QLabel("—")
        self.stat_edge = QLabel("—")
        self.stat_channel = QLabel("—")
        for i, (k, w) in enumerate((("Peer", self.stat_peer),
                                    ("This screen", self.stat_screen),
                                    ("Edge", self.stat_edge),
                                    ("Channel", self.stat_channel))):
            kl = QLabel(k)
            kl.setObjectName("Muted")
            grid.addWidget(kl, i, 0)
            w.setObjectName("Value")
            w.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            grid.addWidget(w, i, 1)
        lay.addLayout(grid)
        lay.addStretch(1)
        return card

    def _build_bt_card(self) -> QWidget:
        card, lay = self._card()
        lay.addWidget(self._section("Link status"))
        self.bt_name = QLabel("No peer selected")
        self.bt_name.setObjectName("H3")
        lay.addWidget(self.bt_name)
        self.bt_detail = QLabel("")
        self.bt_detail.setObjectName("Faint")
        self.bt_detail.setWordWrap(True)
        lay.addWidget(self.bt_detail)
        buttons = QVBoxLayout()
        buttons.setSpacing(6)
        self.reconnect_btn = QPushButton("Reconnect Bluetooth")
        self.reconnect_btn.setCursor(Qt.PointingHandCursor)
        self.reconnect_btn.clicked.connect(self._reconnect_bt)
        self.wifi_reconnect_btn = QPushButton("Reconnect Wi-Fi")
        self.wifi_reconnect_btn.setCursor(Qt.PointingHandCursor)
        self.wifi_reconnect_btn.clicked.connect(self._reconnect_wifi)
        self.wifi_reconnect_btn.setEnabled(False)
        buttons.addWidget(self.reconnect_btn)
        buttons.addWidget(self.wifi_reconnect_btn)
        lay.addLayout(buttons)
        return card

    def _build_tips_card(self) -> QWidget:
        card, lay = self._card()
        lay.addWidget(self._section("Quick tips"))
        for text in (
            "Push firmly past the shared edge and hold briefly to switch screens.",
            "Ctrl+Alt+Q (or the handover button) hands control over or takes it back.",
            "With a screen layout set, cross back over the shared edge to return control.",
            "☰ menu → Preferences lets you add Wi-Fi as a second carrier.",
        ):
            lab = QLabel(f"<span style='color:{ACCENT}'>●</span>&nbsp;&nbsp;{text}")
            lab.setWordWrap(True)
            lab.setStyleSheet(f"font-size: 11.5px; color: {MUTED};")
            lay.addWidget(lab)
        return card

    # -- settings -----------------------------------------------------------
    def _restore_settings(self) -> None:
        role = str(self.settings.value("role", "serve"))
        if role not in ("serve", "connect"):
            role = "serve"
        self.role_seg.set_value(role)

        placement = str(self.settings.value("placement", "off"))
        if placement not in ("left", "right", "above", "below", "off"):
            placement = "off"
        self.placement_seg.set_value(placement)

        self.prefs.load(self.settings)
        self._wifi_connect_host = self.prefs._wifi_connect_host
        self._wifi_bind_host = self.prefs._wifi_bind_host
        self._saved_peer = str(self.settings.value("peer", ""))

        geo = self.settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)

        self._on_role_changed(role, save=False)
        self._on_placement_changed(placement, save=False)

    def _save_settings(self) -> None:
        self.settings.setValue("role", self.role_seg.value())
        self.settings.setValue("placement", self.placement_seg.value())
        self.settings.setValue("peer", self.peer_combo.currentData() or "")
        current_wifi = self.wifi_edit.text().strip()
        if self._last_role == "connect":
            self._wifi_connect_host = current_wifi
        elif self._last_role == "serve":
            self._wifi_bind_host = current_wifi
        if hasattr(self, "prefs"):
            self.prefs._wifi_connect_host = self._wifi_connect_host
            self.prefs._wifi_bind_host = self._wifi_bind_host
            self.prefs.save(self.settings)

    def _edge_tuning(self) -> tuple[int, int]:
        preset = EDGE_PRESETS.get(str(self.edge_combo.currentData() or ""))
        if preset is not None:
            return int(preset[1]), int(preset[2])
        return DEFAULT_EDGE_DELAY_MS, DEFAULT_EDGE_PUSH

    def _wifi_settings(self, role: str, mode: str) -> tuple[str, int]:
        if mode not in ("both", "wifi"):
            return "", DEFAULT_WIFI_PORT
        text = self.wifi_edit.text().strip()
        port_text = self.wifi_port_edit.text().strip()
        try:
            port = int(port_text or DEFAULT_WIFI_PORT)
        except ValueError:
            raise ValueError("Wi-Fi port must be a number (default 24801).")
        if not 1 <= port <= 65535:
            raise ValueError("Wi-Fi port must be between 1 and 65535.")
        try:
            host, port = parse_wifi_address(text, port)
        except ValueError as ex:
            raise ValueError(str(ex))
        if role == "connect" and not host and mode == "wifi":
            raise ValueError("Enter the other computer's Wi-Fi IP/name.")
        return host, port

    def _on_paths(self, labels: list) -> None:
        names = [str(x) for x in labels if x]
        if not names:
            self.path_pill.set("Link —", FAINT)
            return
        both_requested = self.transport_combo.currentData() == "both"
        color = AMBER if both_requested and len(names) == 1 else GREEN
        self.path_pill.set(" + ".join(names), color)

    # -- peers / devices ----------------------------------------------------
    def _refresh_peers(self, select_saved: bool = True) -> None:
        """Scan paired Bluetooth devices in the background (never block the UI)."""
        current = self.peer_combo.currentData()
        self._peer_target = (self._saved_peer if select_saved
                             else (str(current) if current else ""))
        self._peers_seq += 1
        seq = self._peers_seq
        if self.peer_combo.count() == 0:
            self.peer_combo.blockSignals(True)
            self.peer_combo.addItem("Scanning paired devices…", None)
            self.peer_combo.blockSignals(False)

        def work() -> None:
            try:
                rows = _paired_devices()
            except Exception:
                rows = []
            self.peers_loaded.emit(seq, rows)

        threading.Thread(target=work, daemon=True, name="btkvm-peers").start()

    def _apply_peers(self, seq: int, rows: list) -> None:
        if seq != self._peers_seq:
            return
        target = self._peer_target
        self.peer_combo.blockSignals(True)
        self.peer_combo.clear()
        for mac, name in rows:
            self.peer_combo.addItem(f"{name}   ·   {mac}", mac)
        if not rows:
            self.peer_combo.addItem("No paired devices found", None)
        idx = -1
        if target:
            idx = self.peer_combo.findData(target)
        if idx < 0 and rows:
            idx = 0
        if idx >= 0:
            self.peer_combo.setCurrentIndex(idx)
        self.peer_combo.blockSignals(False)
        self._on_peer_changed(self.peer_combo.currentIndex())

    def _refresh_devices(self) -> None:
        self.prefs.refresh_devices()
        saved_kbd = str(self.settings.value("keyboard", ""))
        saved_mouse = str(self.settings.value("mouse", ""))
        for combo, saved in ((self.kbd_combo, saved_kbd),
                             (self.mouse_combo, saved_mouse)):
            if saved:
                idx = combo.findData(saved)
                if idx >= 0:
                    combo.setCurrentIndex(idx)

    def _peer_mac(self) -> str:
        data = self.peer_combo.currentData()
        return str(data) if data else ""

    def _peer_label(self) -> str:
        data = self.peer_combo.currentData()
        if not data:
            return "Peer"
        text = self.peer_combo.currentText()
        return text.split("   ·   ")[0].strip() or "Peer"

    def _update_bt_status(self) -> None:
        """Ask bluetoothctl about the selected peer without blocking the UI."""
        mac = self._peer_mac()
        if not mac:
            self.bt_pill.set("Bluetooth", FAINT)
            self.bt_name.setText("No peer selected")
            self.bt_detail.setText("Pick a paired computer above.")
            self.reconnect_btn.setEnabled(False)
            return
        if self._bt_checking:
            return
        self._bt_checking = True
        if not self.bt_name.text() or self.bt_name.text() == "No peer selected":
            self.bt_detail.setText("Checking Bluetooth link…")

        def work() -> None:
            out = _bt(["info", mac], timeout=2.5)
            self.bt_info.emit(mac, out)

        threading.Thread(target=work, daemon=True).start()

    def _apply_bt_status(self, mac: str, out: str) -> None:
        self._bt_checking = False
        if mac != self._peer_mac():
            self._update_bt_status()
            return
        info = _parse_info(out)
        if not info:
            self.bt_name.setText(self._peer_label())
            self.bt_pill.set("Bluetooth · status unavailable", FAINT)
            self.bt_detail.setText(
                f"{mac}\nCould not query bluetoothctl. Is BlueZ running?")
            self.reconnect_btn.setEnabled(True)
            return
        name = info.get("Name") or self._peer_label()
        paired = info.get("Paired") == "yes"
        trusted = info.get("Trusted") == "yes"
        connected = info.get("Connected") == "yes"
        self.bt_name.setText(name)
        if connected:
            bits = ["Paired" if paired else "Not paired"]
            if trusted:
                bits.append("Trusted")
            bits.append("Connected")
            self.bt_pill.set(f"Bluetooth · {name} connected", GREEN, pulse=True)
            self.bt_detail.setText(f"{mac}\n{' · '.join(bits)}")
            self.reconnect_btn.setEnabled(False)
        elif paired:
            self.bt_pill.set(f"Bluetooth · {name} not connected", AMBER)
            self.bt_detail.setText(
                f"{mac}\nPaired{' · Trusted' if trusted else ''} · Not connected")
            self.reconnect_btn.setEnabled(not self._bt_reconnecting)
        else:
            self.bt_pill.set("Bluetooth · not paired", RED)
            self.bt_detail.setText(
                f"{mac}\nPair the machines in System Settings → Bluetooth.")
            self.reconnect_btn.setEnabled(False)

    def _reconnect_wifi(self) -> None:
        if self.runner is None or self.runner.link is None:
            self._append_log("Start a session first, then retry the Wi-Fi link.")
            return
        self._append_log("Retrying the Wi-Fi link…")
        threading.Thread(
            target=self.runner.link.retry_now, args=("Wi-Fi",),
            daemon=True, name="btkvm-retry-wifi",
        ).start()

    def _reconnect_bt(self) -> None:
        mac = self._peer_mac()
        if not mac or self._bt_reconnecting:
            return
        self._bt_reconnecting = True
        self.reconnect_btn.setEnabled(False)
        self.reconnect_btn.setText("Reconnecting…")
        self._append_log(f"Connecting Bluetooth to {mac}…")

        def work() -> None:
            out = _bt(["connect", mac], timeout=20)
            ok = "Connection successful" in out or "Connected: yes" in out
            self.bt_reconnected.emit(ok)

        threading.Thread(target=work, daemon=True).start()

    def _on_bt_reconnected(self, ok: bool) -> None:
        self._bt_reconnecting = False
        self.reconnect_btn.setText("Reconnect Bluetooth")
        self._append_log("Bluetooth connected." if ok else
                         "Bluetooth connect failed. Check that the other machine is on and discoverable.")
        self._update_bt_status()

    # -- UI state -----------------------------------------------------------
    def _append_log(self, text: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        line = f"{stamp}  {text}"
        self._log_lines.append(line)
        self.log_view.appendPlainText(line)

    def _on_log(self, text: str) -> None:
        self._append_log(text)

    def _copy_log(self) -> None:
        QApplication.clipboard().setText("\n".join(self._log_lines))

    def _clear_log(self) -> None:
        self._log_lines.clear()
        self.log_view.clear()

    def _on_role_changed(self, role: str, save: bool = True) -> None:
        old = self._last_role
        if old is not None and old != role:
            current = self.wifi_edit.text().strip()
            if old == "connect":
                self._wifi_connect_host = current
            else:
                self._wifi_bind_host = current
            self.wifi_edit.setText(
                self._wifi_connect_host if role == "connect"
                else self._wifi_bind_host)
        self._last_role = role
        if hasattr(self, "prefs"):
            self.prefs._wifi_connect_host = self._wifi_connect_host
            self.prefs._wifi_bind_host = self._wifi_bind_host
        if save:
            self._save_settings()
        if role == "serve":
            self.start_hint.setText("Start this first. The other computer will connect to it.")
        else:
            self.start_hint.setText("Start the other computer in “Wait for peer” mode first.")
        self._update_placement_visual()

    def _on_placement_changed(self, placement: str, save: bool = True) -> None:
        if save:
            self._save_settings()
        self._update_placement_visual()

    def _on_placement_drag(self, placement: str) -> None:
        self.placement_seg.set_value(placement)
        self._on_placement_changed(placement)

    def _apply_theme(self, value: str) -> None:
        dark = value != "light"
        set_theme(dark)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(STYLE)
        self._theme_flash(dark)
        self.update()
        if hasattr(self, "prefs"):
            self._update_placement_visual()
            self._set_phase(self.phase)
            self._on_state(self.control_state)

    def _theme_flash(self, dark: bool) -> None:
        """A quick crossfade overlay so the theme switch feels animated."""
        if not self.isVisible():
            return
        overlay = QFrame(self)
        rgb = "255, 255, 255" if dark else "0, 0, 0"
        overlay.setStyleSheet(
            f"background: rgba({rgb}, 0.42); border: none;")
        overlay.setGeometry(self.rect())
        overlay.show()
        overlay.raise_()
        effect = QGraphicsOpacityEffect(overlay)
        overlay.setGraphicsEffect(effect)
        anim = QPropertyAnimation(effect, b"opacity", self)
        anim.setDuration(340)
        anim.setStartValue(0.45)
        anim.setEndValue(0.0)
        anim.finished.connect(overlay.deleteLater)
        anim.start()
        self._flash_anim = anim

    def _on_screen_changed(self, _text: str) -> None:
        self._update_placement_visual()

    def _on_peer_changed(self, _index: int) -> None:
        self._save_settings()
        self._update_placement_visual()
        self._update_bt_status()

    def _toggle_advanced(self) -> None:
        """Removed: settings now live in the Preferences dialog (☰ menu)."""

    def _update_placement_visual(self) -> None:
        placement = self.placement_seg.value() or "off"
        peer = self._peer_label()
        screen = parse_size(self.screen_edit.text()) or detect_screen() or (1920, 1080)
        peer_size = (self.peer_w, self.peer_h) if self.peer_w and self.peer_h else None
        self.link.set_data(placement, peer, screen, peer_size, active=False)
        side = self.focus if self.phase == "active" else None
        self.session_link.set_data(placement, peer, screen, peer_size,
                                   active=self.phase == "active",
                                   active_side=side)
        edge = _edge_for_placement(placement)
        if placement == "off":
            hint = "Edge switching is off — use Ctrl+Alt+Q to hand control over."
            edge_text = "Hotkey only"
        else:
            hint = (f"This screen is {placement} of {peer}. "
                    f"Push firmly past the {edge} edge to hand control over.")
            edge_text = f"{edge.capitalize()} edge"
        self.placement_hint.setText(hint)
        self.stat_peer.setText(peer if self._peer_mac() else "—")
        self.stat_screen.setText(f"{screen[0]} × {screen[1]}")
        self.stat_edge.setText(edge_text)
        self.stat_channel.setText(str(self.channel_combo.currentData()))
        self.start_btn.setText("Start waiting" if self.role_seg.value() == "serve"
                               else "Connect & share")
        if self.phase == "active":
            self.session_link.active = True

    def _set_phase(self, phase: str, detail: str = "") -> None:
        self.phase = phase
        if phase == "idle":
            self.status_dot.set_color(FAINT)
            self.status_title.setText("Not connected")
            self.status_detail.setText("Choose a computer and start sharing.")
            self.stack.setCurrentIndex(0)
            self.start_btn.setEnabled(True)
            self.start_btn.setText("Start waiting" if self.role_seg.value() == "serve"
                                   else "Connect & share")
            self.handover_btn.setEnabled(False)
        elif phase == "starting":
            self.status_dot.set_color(ACCENT, pulse=True)
            self.status_title.setText("Starting…")
            self.status_detail.setText(detail or "Preparing the session.")
        elif phase == "waiting":
            self.status_dot.set_color(ACCENT, pulse=True)
            self.status_title.setText("Waiting for peer")
            self.status_detail.setText("Start the other computer in Connect mode.")
        elif phase == "connecting":
            self.status_dot.set_color(ACCENT, pulse=True)
            self.status_title.setText("Connecting…")
            self.status_detail.setText("Talking to the other machine over Bluetooth.")
        elif phase == "reconnecting":
            self.status_dot.set_color(AMBER, pulse=True)
            self.status_title.setText("Reconnecting…")
            self.status_detail.setText(
                detail or "Trying to restore the Bluetooth link.")
            self.stack.setCurrentIndex(1)
            self.handover_btn.setEnabled(False)
            self.latency_pill.set("RTT —", FAINT)
            self.path_pill.set("Link —", FAINT)
            self.session_title.setText("Reconnecting…")
            self.session_sub.setText(
                "The link dropped — keep both apps open; the session resumes "
                "automatically.")
            self.session_state.setText("Connection lost")
            self.session_detail.setText(
                detail or "Waiting for the other computer to come back…")
            self.session_link.active = False
            self.session_link.update()
            if self.tray is not None:
                self.tray.showMessage(
                    APP_NAME, "Link lost — reconnecting…",
                    QSystemTrayIcon.Warning, 2500)
        elif phase == "active":
            self.status_dot.set_color(GREEN, pulse=True)
            self.status_title.setText("Session active")
            self.status_detail.setText("Press Ctrl+Alt+Q to move control.")
            self.stack.setCurrentIndex(1)
        elif phase == "stopping":
            self.status_dot.set_color(AMBER, pulse=True)
            self.status_title.setText("Stopping…")
        elif phase == "error":
            self.status_dot.set_color(RED)
            self.status_title.setText("Could not start")
            self.status_detail.setText(detail or "Check the message and try again.")
        self._refresh_tray()

    def _on_phase(self, phase: str, detail: str) -> None:
        self._set_phase(phase, detail)

    def _on_connected(self, name: str, w: int, h: int) -> None:
        self.peer_name = name
        self.peer_w, self.peer_h = w, h
        self.focus = None
        self._prev_control_state = ""
        self.settings.setValue("peer_w", w)
        self.settings.setValue("peer_h", h)
        self.peer_pill.set(f"{name} · {w}×{h}", GREEN)
        self.session_title.setText(f"Sharing with {name}")
        self.session_sub.setText("Push firmly past the shared edge, or press Ctrl+Alt+Q.")
        self.session_link.set_data(self.placement_seg.value() or "off", name,
                                   parse_size(self.screen_edit.text()) or (1920, 1080),
                                   (w, h), active=True)
        if _edge_for_placement(self.placement_seg.value() or "off"):
            self.session_sub.setText(
                "Push firmly past the shared edge, or press Ctrl+Alt+Q.")
        else:
            self.session_sub.setText(
                "Press Ctrl+Alt+Q to hand control over or take it back.")
        self._set_phase("active")
        self._on_state("idle")
        if self.tray is not None:
            self.tray.showMessage(
                APP_NAME, f"Keyboard & mouse are on {name}.",
                QSystemTrayIcon.Information, 2500)

    def _on_state(self, state: str) -> None:
        prev = self.control_state
        if state == "sending":
            self.focus = "peer"          # input lands on the peer's screen
        elif state == "receiving":
            self.focus = "local"         # input lands on this machine's screen
        elif state == "idle":
            if prev == "sending":
                self.focus = "local"     # the sender kept its own screen
            elif prev == "receiving":
                self.focus = "peer"      # the remote machine kept its own screen
        self.control_state = state
        peer = self.peer_name or self._peer_label()
        edge = _edge_for_placement(self.placement_seg.value() or "off")

        if state == "idle":
            if self.focus == "peer":
                self.session_state.setText(f"{peer} has the keyboard & mouse")
                self.session_detail.setText(
                    f"The other machine holds the keyboard & mouse. Press "
                    f"Ctrl+Alt+Q to take them back.")
                self.status_dot.set_color(GREEN)
                self.status_title.setText(f"Keyboard & mouse on {peer}")
            elif self.focus == "local":
                self.session_state.setText("This machine has the keyboard & mouse")
                if edge:
                    self.session_detail.setText(
                        "Push firmly past the shared edge, or press "
                        f"Ctrl+Alt+Q, to move the keyboard & mouse to {peer}.")
                else:
                    self.session_detail.setText(
                        f"Press Ctrl+Alt+Q (or the button below) to move the "
                        f"keyboard & mouse to {peer}.")
                self.status_dot.set_color(GREEN)
                self.status_title.setText("Keyboard & mouse here")
            else:
                self.session_state.setText("Press Ctrl+Alt+Q to share")
                self.session_detail.setText(
                    "Neither machine has taken control yet.")
                self.status_dot.set_color(FAINT)
                self.status_title.setText("No one holding the keyboard & mouse")
            self.handover_btn.setText(
                "Take them back" if self.focus == "peer"
                else f"Move to {peer}" if self.focus == "local"
                else "Grab the keyboard & mouse")
            self.handover_btn.setEnabled(True)
        elif state == "sending":
            self.session_state.setText(f"{peer} has the keyboard & mouse")
            if edge:
                self.session_detail.setText(
                    "Your keyboard & mouse are driving the other screen. "
                    "Move back across the shared edge or press Ctrl+Alt+Q "
                    "to bring them back.")
            else:
                self.session_detail.setText(
                    "Your keyboard & mouse are driving the other screen. "
                    "Press Ctrl+Alt+Q to bring them back.")
            self.handover_btn.setText("Bring them back")
            self.handover_btn.setEnabled(True)
            self.status_dot.set_color(ACCENT_2, pulse=True)
            self.status_title.setText(f"Keyboard & mouse on {peer}")
        else:  # receiving
            self.session_state.setText("This machine has the keyboard & mouse")
            self.session_detail.setText(
                "The keyboard & mouse are here now. Press Ctrl+Alt+Q to "
                "move them back to the other machine.")
            self.handover_btn.setText("Move them back")
            self.handover_btn.setEnabled(True)
            self.status_dot.set_color(ACCENT_2, pulse=True)
            self.status_title.setText("Keyboard & mouse here")
        self._update_placement_visual()
        self._refresh_tray()

    def _on_rtt(self, ms: int) -> None:
        color = GREEN if ms < 20 else AMBER if ms < 60 else RED
        self.latency_pill.set(f"RTT {ms} ms", color)

    def _on_failed(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)
        self._append_log(f"Error: {message}")
        self._set_phase("error", message)
        self.stack.setCurrentIndex(0)
        self.start_btn.setEnabled(True)

    def _on_finished(self) -> None:
        was_running = self.runner is not None
        self.runner = None
        self.node = None
        self.focus = None
        self._prev_control_state = ""
        if self.phase not in ("error",):
            self._set_phase("idle")
        self.session_link.active = False
        self.session_link.update()
        self.handover_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.latency_pill.set("RTT —", FAINT)
        self.path_pill.set("Link —", FAINT)
        self.start_btn.setEnabled(True)
        self._refresh_tray()
        if was_running and self.tray is not None and self.phase != "error":
            self.tray.showMessage(
                APP_NAME, "Session stopped.",
                QSystemTrayIcon.Information, 2000)

    # -- actions ------------------------------------------------------------
    def _start(self) -> None:
        self.error_label.setVisible(False)
        role = self.role_seg.value() or "serve"
        mode = str(self.transport_combo.currentData() or "bt")
        mac = self._peer_mac()
        if role == "connect" and mode in ("both", "bt") and not mac:
            self._show_error("Choose a paired computer to connect to.")
            return
        try:
            wifi_host, wifi_port = self._wifi_settings(role, mode)
        except ValueError as ex:
            self._show_error(str(ex))
            return
        screen = parse_size(self.screen_edit.text())
        if not screen:
            detected = detect_screen()
            if detected:
                screen = detected
                self.screen_edit.setText(f"{screen[0]}x{screen[1]}")
            else:
                self._show_error("Enter this screen's resolution, e.g. 1920x1080.")
                return
        channel = int(self.channel_combo.currentData() or 12)
        edge = _edge_for_placement(self.placement_seg.value() or "off")
        self._save_settings()
        self._log_lines.clear()
        self.log_view.clear()
        self._append_log("Starting session…")
        edge_delay, edge_push = self._edge_tuning()
        mode_text = {"both": "Bluetooth + Wi-Fi", "wifi": "Wi-Fi only"}.get(
            mode, "Bluetooth only")
        self._append_log(
            f"Local screen {screen[0]}×{screen[1]}, edge "
            f"{edge or 'hotkey only'}, {mode_text}, RFCOMM channel {channel}.")
        if mode in ("both", "wifi"):
            if role == "connect" and not wifi_host:
                self._append_log(
                    "Wi-Fi peer: auto-discover over an active Bluetooth link.")
            else:
                self._append_log(
                    f"Wi-Fi {'peer' if role == 'connect' else 'bind'}: "
                    f"{wifi_host or 'all interfaces'}:{wifi_port}.")
        if edge:
            self._append_log(
                f"Edge resistance: {edge_push} counts, {edge_delay} ms"
                + (" (instant)." if not edge_delay and not edge_push else "."))
        self.stack.setCurrentIndex(1)
        self.session_title.setText("Starting session")
        self.session_sub.setText("Setting up links and virtual input…")
        self.session_link.set_data(self.placement_seg.value() or "off", self._peer_label(),
                                   screen, (self.peer_w, self.peer_h) if self.peer_w else None,
                                   active=False)
        self._set_phase("starting")
        cfg = SessionConfig(
            role=role, peer=mac, edge=edge, channel=channel, screen=screen,
            keyboard=self.kbd_combo.currentData(),
            mouse=self.mouse_combo.currentData(),
            edge_delay_ms=edge_delay,
            edge_push=edge_push,
            transport_mode=mode,
            wifi_host=wifi_host,
            wifi_port=wifi_port,
        )
        self.runner = SessionRunner(self.bridge, cfg)
        self.runner.start()

    def _stop(self) -> None:
        if self.runner is None:
            return
        self._append_log("Stopping session…")
        self._set_phase("stopping")
        self.stop_btn.setEnabled(False)
        self.runner.stop()
        QTimer.singleShot(1200, lambda: self.stop_btn.setEnabled(True))

    def _toggle_control(self) -> None:
        node = self.runner.node if self.runner is not None else self.node
        if node is not None:
            node.toggle_control()

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)
        self.stack.setCurrentIndex(0)

    # -- tray / menu --------------------------------------------------------
    def setup_tray(self) -> None:
        if self.tray is not None or not QSystemTrayIcon.isSystemTrayAvailable():
            return
        icon_path = Path(__file__).resolve().parent.parent / "assets" / "btkvm.svg"
        if not icon_path.exists():
            return
        self.tray = QSystemTrayIcon(QIcon(str(icon_path)))
        tray_menu = QMenu(self)
        for action in (self.act_show, self.act_start_stop, self.act_prefs):
            tray_menu.addAction(action)
        tray_menu.addSeparator()
        tray_menu.addAction(self.act_quit)
        self.tray.setContextMenu(tray_menu)
        self.tray.setToolTip(APP_NAME)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()
        self._refresh_tray()

    def _tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._show_window()

    def _show_window(self) -> None:
        if not self.isVisible():
            self.showNormal()
        self._fit_to_screen()
        self.activateWindow()
        self.raise_()

    def _fit_to_screen(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        width = min(self.width(), avail.width() - 24)
        height = min(self.height(), avail.height() - 24)
        width = max(width, 400)
        height = max(height, 300)
        x = max(avail.left(), min(self.x(), avail.right() - width))
        y = max(avail.top(), min(self.y(), avail.bottom() - height))
        self.setGeometry(x, y, width, height)

    def _refresh_tray(self) -> None:
        active = self.runner is not None and self.phase not in ("idle", "error")
        if hasattr(self, "wifi_reconnect_btn"):
            self.wifi_reconnect_btn.setEnabled(active)
        if self.tray is None:
            return
        if self.phase == "error":
            state = "error"
        elif self.phase == "reconnecting":
            state = "warn"
        elif self.phase == "active":
            state = "active"
        elif self.phase in ("starting", "waiting", "connecting", "stopping"):
            state = "busy"
        else:
            state = "idle"
        self.tray.setIcon(make_status_icon(state))
        self.act_start_stop.setText("Stop sharing" if active else "Start sharing")
        self.act_start_stop.setEnabled(True)
        if self.focus == "peer":
            status = f"Keyboard & mouse on {self.peer_name or 'peer'}"
        elif self.focus == "local":
            status = "Keyboard & mouse on this machine"
        elif self.phase == "active":
            status = "Session active"
        elif self.phase in ("waiting", "connecting", "reconnecting"):
            status = self.status_title.text()
        else:
            status = self.status_title.text()
        self.tray.setToolTip(f"{APP_NAME} — {status}")

    def _start_stop_from_menu(self) -> None:
        if self.runner is None:
            self._show_window()
            self._start()
        else:
            self._stop()

    def _open_preferences(self) -> None:
        self._show_window()
        if self.prefs.exec():
            self._save_settings()
            self._refresh_devices()
            self._update_placement_visual()
            self._refresh_tray()

    def _quit_app(self) -> None:
        self._force_quit = True
        if self.runner is not None:
            self.runner.stop()
        self.close()
        app = QApplication.instance()
        if app is not None:
            QTimer.singleShot(30, app.quit)

    def changeEvent(self, event) -> None:
        if (event.type() == QEvent.Type.WindowStateChange and self.isMinimized()
                and self.tray is not None
                and getattr(self, "prefs", None) is not None
                and self.prefs.minimize_check.isChecked()):
            QTimer.singleShot(0, self.hide)
        super().changeEvent(event)

    def closeEvent(self, event) -> None:
        self._save_settings()
        self.settings.setValue("geometry", self.saveGeometry())
        if (self.tray is not None
                and self.prefs.close_check.isChecked()
                and not self._force_quit):
            event.ignore()
            self.hide()
            if self.tray is not None:
                self.tray.showMessage(
                    APP_NAME, "Still running in the tray.", QSystemTrayIcon.Information, 2000)
            return
        if self.runner is not None:
            self.runner.stop()
            self.runner.thread.join(timeout=1.2)
        super().closeEvent(event)


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #
SOCKET_NAME = "btkvm-gui"


def _already_running() -> bool:
    """True if another btkvm GUI is already running (asks it to show itself)."""
    sock = QLocalSocket()
    sock.connectToServer(SOCKET_NAME)
    if not sock.waitForConnected(250):
        return False
    sock.write(b"show")
    sock.flush()
    sock.waitForBytesWritten(250)
    sock.disconnectFromServer()
    return True


def _serve_single_instance(win: "MainWindow") -> QLocalServer:
    QLocalServer.removeServer(SOCKET_NAME)
    server = QLocalServer()

    def on_new_connection() -> None:
        conn = server.nextPendingConnection()
        if conn is None:
            return
        conn.readyRead.connect(lambda c=conn: (c.readAll(), c.close()))
        win._show_window()

    server.newConnection.connect(on_new_connection)
    if not server.listen(SOCKET_NAME):
        return None
    return server


def _palette():
    from PySide6.QtGui import QPalette
    pal = QPalette()
    pal.setColor(QPalette.Window, QColor(BG))
    pal.setColor(QPalette.Base, QColor(CARD_2))
    pal.setColor(QPalette.Text, QColor(TEXT))
    pal.setColor(QPalette.WindowText, QColor(TEXT))
    pal.setColor(QPalette.Button, QColor(CARD))
    pal.setColor(QPalette.ButtonText, QColor(TEXT))
    pal.setColor(QPalette.Highlight, QColor(ACCENT))
    pal.setColor(QPalette.HighlightedText, QColor("white"))
    return pal


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    hidden = "--hidden" in argv
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName("btkvm")
    app.setStyle("Fusion")
    app.setPalette(_palette())

    if _already_running():
        return 0

    icon_path = Path(__file__).resolve().parent.parent / "assets" / "btkvm.svg"
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    app.setStyleSheet(STYLE)
    win = MainWindow()
    app.setPalette(_palette())
    app.setStyleSheet(STYLE)
    instance_server = _serve_single_instance(win)
    if instance_server is None:
        # Another instance won the race; don't create a second tray.
        win.deleteLater()
        return 0
    win._instance_server = instance_server
    win.setup_tray()
    win.show()
    win._fit_to_screen()
    if hidden and win.tray is not None:
        win.hide()
    if win._auto_start and "--screenshot" not in argv:
        QTimer.singleShot(500, win._start)

    if "--screenshot" in argv:
        out = (argv[argv.index("--screenshot") + 1]
               if len(argv) > argv.index("--screenshot") + 1
               else "btkvm-gui.png")

        def snap():
            win.grab().save(out)
            app.quit()

        QTimer.singleShot(600, snap)

    return app.exec()


