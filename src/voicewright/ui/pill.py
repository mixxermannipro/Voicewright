"""Small floating status pill: listening, working, done, error.

It never takes focus (``WindowDoesNotAcceptFocus``, shown without
activation), so the text still goes into the window you were typing in. On
Wayland the compositor decides the position. Disable it in the settings if it
gets in the way.
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter
from PySide6.QtWidgets import QWidget

from voicewright.ui.icons import COLORS

TEXTS = {
    "recording": "Hört zu …",
    "processing": "Verarbeite …",
    "done": "Eingefügt",
    "clipboard": "In Zwischenablage – Strg+V drücken",
    "error": "Fehler",
    "nospeech": "Nichts gehört",
    "cancelled": "Abgebrochen",
}


class Pill(QWidget):
    def __init__(self) -> None:
        flags = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                 | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        if QGuiApplication.platformName() == "xcb":
            flags |= Qt.WindowType.BypassWindowManagerHint
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.state = "idle"
        self.detail = ""
        self.level = 0.0
        self.resize(280, 44)
        self._hide = QTimer(self)
        self._hide.setSingleShot(True)
        self._hide.timeout.connect(self.hide)

    def _place(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        g = screen.availableGeometry()
        self.move(g.center().x() - self.width() // 2, g.bottom() - self.height() - 48)

    def set_state(self, state: str, detail: str = "", timeout_ms: int = 0) -> None:
        self.state, self.detail = state, detail
        if state == "idle":
            self.hide()
            return
        self._place()
        if not self.isVisible():
            self.show()
        self.update()
        self._hide.stop()
        if timeout_ms:
            self._hide.start(timeout_ms)

    def set_level(self, level: float) -> None:
        self.level = 0.6 * self.level + 0.4 * level
        if self.state == "recording":
            self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setBrush(QColor(24, 26, 31, 235))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        key = {"clipboard": "processing", "nospeech": "idle", "cancelled": "idle"}.get(self.state, self.state)
        radius = 7 + (6 * self.level if self.state == "recording" else 0)
        p.setBrush(QColor(COLORS.get(key, COLORS["idle"])))
        p.drawEllipse(QRectF(22 - radius, r.center().y() - radius, 2 * radius, 2 * radius))
        p.setPen(QColor("white"))
        f = QFont()
        f.setPointSizeF(10.5)
        p.setFont(f)
        text = TEXTS.get(self.state, self.state)
        if self.detail:
            text = f"{text}  ·  {self.detail}"
        p.drawText(r.adjusted(40, 0, -14, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   p.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, int(r.width() - 56)))
        p.end()
