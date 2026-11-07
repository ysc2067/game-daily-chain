"""通用组件：后台任务、游戏图标、状态标签、统计卡片、游戏卡片。"""
from __future__ import annotations

import os

from PySide6.QtCore import QFileInfo, QObject, QRectF, QRunnable, QSize, Qt, QThreadPool, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QFileIconProvider, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (BodyLabel, CaptionLabel, CardWidget, FluentIcon, IconWidget,
                            IndeterminateProgressBar, ProgressBar, SimpleCardWidget,
                            StrongBodyLabel, TitleLabel)

from dashboard import paths

from . import theme

# ---------------- 后台任务 ----------------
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
    done = lambda *_: _running_tasks.discard(task)  # noqa: E731
    task.signals.ok.connect(on_ok)
    task.signals.ok.connect(done)
    if on_fail:
        task.signals.fail.connect(on_fail)
    task.signals.fail.connect(done)
    task.setAutoDelete(False)
    QThreadPool.globalInstance().start(task)


# ---------------- 游戏图标 ----------------
_icon_cache: dict = {}
ICON_DIR = paths.DATA_DIR / "icons"


def _base_icon(game_process: str) -> QPixmap | None:
    """游戏官方图标：首次从游戏程序提取 256px 并缓存为 PNG。"""
    if game_process in _icon_cache:
        return _icon_cache[game_process]
    pm = None
    cached = ICON_DIR / (game_process + ".png")
    if cached.exists():
        pm = QPixmap(str(cached))
    else:
        exe = (paths.GAMES.get(game_process) or {}).get("icon_exe")
        if exe and os.path.exists(exe):
            icon = QFileIconProvider().icon(QFileInfo(exe))
            pm = icon.pixmap(QSize(256, 256))
            if not pm.isNull():
                ICON_DIR.mkdir(parents=True, exist_ok=True)
                pm.save(str(cached))
    _icon_cache[game_process] = pm if pm and not pm.isNull() else None
    return _icon_cache[game_process]


def rounded(pm: QPixmap, size: int, radius: float) -> QPixmap:
    ratio = 2.0  # 高分屏下保持清晰
    out = QPixmap(int(size * ratio), int(size * ratio))
    out.fill(Qt.transparent)
    out.setDevicePixelRatio(ratio)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, size, size), radius, radius)
    p.setClipPath(path)
    p.drawPixmap(QRectF(0, 0, size, size), pm, QRectF(pm.rect()))
    p.end()
    return out


class GameIcon(QLabel):
    """圆角游戏图标；拿不到图标时显示首字母色块，内置步骤显示代码图标。"""

    def __init__(self, game_process: str, label: str, size: int = 48, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        radius = size * 0.22
        base = _base_icon(game_process) if game_process else None
        if base is not None:
            self.setPixmap(rounded(base, size, radius))
            return
        ratio = 2.0
        pm = QPixmap(int(size * ratio), int(size * ratio))
        pm.fill(Qt.transparent)
        pm.setDevicePixelRatio(ratio)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 22))
        p.drawRoundedRect(QRectF(0, 0, size, size), radius, radius)
        if game_process:
            p.setPen(QColor(255, 255, 255, 220))
            f = QFont("Microsoft YaHei UI")
            f.setPixelSize(int(size * 0.42))
            f.setBold(True)
            p.setFont(f)
            p.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, (label or "?")[:1])
        else:
            FluentIcon.CODE.render(p, QRectF(size * 0.27, size * 0.27, size * 0.46, size * 0.46))
        p.end()
        self.setPixmap(pm)


# ---------------- 状态标签 ----------------
class Pill(QLabel):
    def __init__(self, status: str = "none", text: str = "", parent=None):
        super().__init__(text, parent)
        self.setObjectName("pill")
        self.setAlignment(Qt.AlignCenter)
        self.set_status(status, text)

    def set_status(self, status: str, text: str):
        self.setText(text)
        self.setStyleSheet(theme.pill_qss(status))


# ---------------- 统计卡片 ----------------
class StatCard(SimpleCardWidget):
    def __init__(self, icon: FluentIcon, title: str, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(92)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(14)
        self.icon = IconWidget(icon)
        self.icon.setFixedSize(26, 26)
        lay.addWidget(self.icon, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.title = CaptionLabel(title)
        self.title.setTextColor(QColor(255, 255, 255, 150), QColor(255, 255, 255, 150))
        self.value = TitleLabel("—")
        self.note = CaptionLabel("")
        self.note.setTextColor(QColor(255, 255, 255, 120), QColor(255, 255, 255, 120))
        col.addWidget(self.title)
        col.addWidget(self.value)
        col.addWidget(self.note)
        lay.addLayout(col, 1)

    def set_value(self, value: str, note: str = "", color: str | None = None):
        self.value.setText(value)
        if color:
            c = QColor(color)
            self.value.setTextColor(c, c)
        else:
            self.value.setTextColor(QColor(255, 255, 255), QColor(255, 255, 255))
        self.note.setText(note)
        self.note.setVisible(bool(note))


# ---------------- 游戏卡片 ----------------
class GameCard(CardWidget):
    def __init__(self, card: dict, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(132)
        self.setCursor(Qt.PointingHandCursor)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(12)
        top.addWidget(GameIcon(card["game_process"], card["label"], 46))
        names = QVBoxLayout()
        names.setSpacing(0)
        self.name = StrongBodyLabel(card["label"])
        f = self.name.font()
        f.setPixelSize(16)
        self.name.setFont(f)
        self.tool = CaptionLabel(card["tool"])
        self.tool.setTextColor(QColor(255, 255, 255, 130), QColor(255, 255, 255, 130))
        names.addStretch()
        names.addWidget(self.name)
        names.addWidget(self.tool)
        names.addStretch()
        top.addLayout(names, 1)
        self.pill = Pill()
        top.addWidget(self.pill, 0, Qt.AlignTop)
        lay.addLayout(top)

        bottom = QHBoxLayout()
        self.duration = BodyLabel("")
        self.meta = CaptionLabel("")
        self.meta.setTextColor(QColor(255, 255, 255, 130), QColor(255, 255, 255, 130))
        bottom.addWidget(self.duration)
        bottom.addStretch()
        bottom.addWidget(self.meta)
        lay.addLayout(bottom)

        self.reason = CaptionLabel("")
        self.reason.setWordWrap(True)
        lay.addWidget(self.reason)
        self.bar = ProgressBar()
        self.ibar = IndeterminateProgressBar()
        lay.addWidget(self.bar)
        lay.addWidget(self.ibar)
        self.set_data(card)

    def set_data(self, card: dict):
        r = card["result"]
        st = r["status"]
        running = st == "running"
        self.pill.set_status(st, r["status_text"])
        if not card["enabled"]:
            self.duration.setText("已在脚本链中关闭")
            self.meta.setText("")
        else:
            dur = theme.fmt_duration(r["duration"]) if r.get("duration") else ""
            self.duration.setText(("已运行 " + dur) if running else (dur or "今天还没运行"))
            meta = []
            if r.get("start") and not running:
                meta.append(r["start"][:5] + " 开始")
            if r.get("attempts", 0) > 1:
                meta.append(f"重试 {r['attempts'] - 1} 次")
            if r.get("run_kind") == "debug":
                meta.append("单独运行")
            self.meta.setText(" · ".join(meta))
        reason = r.get("reason") if st not in ("success", "running") else ""
        self.reason.setText(reason or "")
        c = QColor(theme.STATUS.get(st, theme.STATUS["none"])[0])
        self.reason.setTextColor(c, c)
        self.reason.setVisible(bool(reason))
        typical = card.get("typical") or 0
        self.bar.setVisible(running and bool(typical))
        self.ibar.setVisible(running and not typical)
        if running and typical:
            self.bar.setValue(min(95, int(r["duration"] * 100 / typical)))
        self.setProperty("dim", not card["enabled"])
        self.setWindowOpacity(1.0)
        self.duration.setEnabled(card["enabled"])


class Section(QWidget):
    """分区标题：粗体标题 + 可选说明。"""

    def __init__(self, title: str, note: str = "", parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 8, 2, 0)
        t = StrongBodyLabel(title)
        lay.addWidget(t)
        if note:
            n = CaptionLabel(note)
            n.setTextColor(QColor(255, 255, 255, 120), QColor(255, 255, 255, 120))
            lay.addSpacing(8)
            lay.addWidget(n)
        lay.addStretch()
