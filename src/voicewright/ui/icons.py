"""Tray and window icons, drawn with QPainter (no image files needed)."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap

COLORS = {
    "idle": "#5b6b7f",
    "recording": "#e5484d",
    "processing": "#f5a524",
    "done": "#30a46c",
    "error": "#e5484d",
    "disabled": "#9aa4b2",
}


def mic_pixmap(state: str = "idle", size: int = 64) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(COLORS.get(state, COLORS["idle"])))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(QRectF(2, 2, size - 4, size - 4))
    s = size / 64
    p.setBrush(QColor("white"))
    body = QPainterPath()
    body.addRoundedRect(QRectF(24 * s, 12 * s, 16 * s, 26 * s), 8 * s, 8 * s)
    p.drawPath(body)
    pen = QPen(QColor("white"), 3.2 * s)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawArc(QRectF(18 * s, 20 * s, 28 * s, 26 * s), 200 * 16, 140 * 16)
    p.drawLine(QPointF(32 * s, 46 * s), QPointF(32 * s, 52 * s))
    p.drawLine(QPointF(25 * s, 52 * s), QPointF(39 * s, 52 * s))
    p.end()
    return pm


def mic_icon(state: str = "idle") -> QIcon:
    icon = QIcon()
    for size in (16, 22, 24, 32, 48, 64, 128):
        icon.addPixmap(mic_pixmap(state, size))
    return icon
