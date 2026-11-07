"""生成控制台图标 console/icon.ico（青色圆角方块 + 三节链条）。"""
import sys
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen

app = QGuiApplication(sys.argv)
size = 256
img = QImage(size, size, QImage.Format_ARGB32)
img.fill(Qt.transparent)
p = QPainter(img)
p.setRenderHint(QPainter.Antialiasing)
p.setPen(Qt.NoPen)
p.setBrush(QColor("#1e2025"))
p.drawRoundedRect(QRectF(8, 8, 240, 240), 52, 52)
pen = QPen(QColor("#3dd6f5"), 22)
pen.setCapStyle(Qt.RoundCap)
p.setPen(pen)
p.setBrush(Qt.NoBrush)
for i, x in enumerate((40, 98, 156)):
    p.drawRoundedRect(QRectF(x, 98, 60, 60), 22, 22)
p.end()
out = Path(__file__).resolve().parent.parent / "console" / "icon.ico"
print(img.save(str(out)), out)
