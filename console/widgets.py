"""通用小组件：后台任务、开关、状态标签、游戏卡片。"""
from __future__ import annotations

from PySide6.QtCore import (QObject, QPropertyAnimation, QRectF, QRunnable, QSize, Qt,
                            QThreadPool, Signal, Property)
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QAbstractButton, QFrame, QHBoxLayout, QLabel, QProgressBar,
                               QVBoxLayout)

from . import theme

_running_tasks: set = set()


class _Signals(QObject):
    ok = Signal(object)
    fail = Signal(str)


class _Task(QRunnable):
    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.signals = _Signals()

    def run(self):
        try:
            result = self.fn()
        except Exception as e:  # noqa: BLE001 - 交给界面显示
            self.signals.fail.emit(str(e) or type(e).__name__)
            return
        self.signals.ok.emit(result)


def run_bg(fn, on_ok, on_fail=None):
    """在线程池里执行 fn，结果回到界面线程。"""
    task = _Task(fn)
    _running_tasks.add(task)

    def _done(*_):
        _running_tasks.discard(task)

    task.signals.ok.connect(on_ok)
    task.signals.ok.connect(_done)
    if on_fail:
        task.signals.fail.connect(on_fail)
    task.signals.fail.connect(_done)
    task.setAutoDelete(False)
    QThreadPool.globalInstance().start(task)


class Toggle(QAbstractButton):
    """圆角开关。"""

    def __init__(self, checked=False, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.PointingHandCursor)
        self._pos = 1.0 if checked else 0.0
        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setDuration(140)
        self.toggled.connect(self._animate)

    def sizeHint(self):
        return QSize(44, 24)

    def _animate(self, on):
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def _get(self):
        return self._pos

    def _set(self, v):
        self._pos = v
        self.update()

    knob = Property(float, _get, _set)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(1, 2, 42, 20)
        track = QColor(theme.ACCENT) if self.isChecked() else QColor("#4a4f58")
        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(r, 10, 10)
        x = 4 + self._pos * 20
        p.setBrush(QColor("#ffffff") if self.isChecked() else QColor("#c9ced6"))
        p.drawEllipse(QRectF(x, 5, 14, 14))


def pill(status: str, text: str) -> QLabel:
    lab = QLabel(text)
    lab.setStyleSheet(theme.pill_style(status))
    lab.setAlignment(Qt.AlignCenter)
    return lab


class GameCard(QFrame):
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(118)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(4)
        top = QHBoxLayout()
        names = QVBoxLayout()
        names.setSpacing(0)
        self.name = QLabel()
        self.name.setStyleSheet("font-size: 16px; font-weight: 600;")
        self.tool = QLabel()
        self.tool.setObjectName("muted")
        names.addWidget(self.name)
        names.addWidget(self.tool)
        top.addLayout(names)
        top.addStretch()
        self.status = QLabel()
        top.addWidget(self.status, 0, Qt.AlignTop)
        lay.addLayout(top)
        lay.addSpacing(6)
        self.meta = QLabel()
        self.meta.setObjectName("sub")
        lay.addWidget(self.meta)
        self.reason = QLabel()
        self.reason.setObjectName("muted")
        self.reason.setWordWrap(True)
        lay.addWidget(self.reason)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(4)
        self.bar.setStyleSheet(
            f"QProgressBar {{ background: {theme.PANEL_2}; border: none; border-radius: 2px; }}"
            f"QProgressBar::chunk {{ background: {theme.STATUS['running'][2]}; border-radius: 2px; }}")
        lay.addWidget(self.bar)
        lay.addStretch()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)

    def set_data(self, card: dict):
        r = card["result"]
        st = r["status"]
        self.name.setText(card["label"])
        self.tool.setText(card["tool"])
        self.status.setText(r["status_text"])
        self.status.setStyleSheet(theme.pill_style(st))
        running = st == "running"
        self.setObjectName("cardRunning" if running else "card")
        self.style().unpolish(self)
        self.style().polish(self)
        meta = []
        if not card["enabled"]:
            meta = ["已在脚本链中关闭"]
        else:
            if r.get("duration"):
                meta.append(("已运行 " if running else "") + theme.fmt_duration(r["duration"]))
            if r.get("start") and not running:
                meta.append(r["start"][:5])
            if r.get("attempts", 0) > 1:
                meta.append(f"重试 {r['attempts'] - 1} 次")
            if r.get("run_kind") == "debug":
                meta.append("单独运行")
        self.meta.setText(" · ".join(meta))
        reason = r.get("reason") if st not in ("success", "running") else ""
        self.reason.setText(reason or "")
        self.reason.setVisible(bool(reason))
        self.bar.setVisible(running)
        if running:
            typical = card.get("typical") or 0
            if typical:
                self.bar.setRange(0, 100)
                self.bar.setValue(min(95, int(r["duration"] * 100 / typical)))
            else:
                self.bar.setRange(0, 0)  # 不确定进度
        self.setEnabled(True)
        self.setGraphicsEffect(None)
        if not card["enabled"]:
            self.setStyleSheet("QLabel { color: #6f7680; }")
        else:
            self.setStyleSheet("")
