"""三个页面：今天 / 历史 / 脚本链。"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import PureWindowsPath

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (BodyLabel, CaptionLabel, CardWidget, FluentIcon, IconWidget, PrimaryPushButton,
                            PushButton, ScrollArea, SimpleCardWidget, StrongBodyLabel, SwitchButton,
                            TitleLabel, ToolTipFilter, TransparentToolButton)

from dashboard import chain_config, log_parser, settings

from . import theme
from .dialogs import day_label
from .widgets import GameCard, GameIcon, Pill, Section, StatCard


def _muted(label, alpha=140):
    label.setTextColor(QColor(255, 255, 255, alpha), QColor(255, 255, 255, alpha))
    return label


def _clear(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().deleteLater()
        elif item.layout():
            _clear(item.layout())


def _tip(w, text):
    w.setToolTip(text)
    w.installEventFilter(ToolTipFilter(w, 300))
    return w


# ---------------------------------------------------------------- 开跑前检查 / 收尾记录
RESTORE_KEYS = ("HDR 恢复", "蓝牙恢复", "性能监测恢复")
_BAD_WORDS = ("失败", "出错")
# 收尾恢复的记录（开跑时的"已关闭…跑完会重新打开"不算）
_RESTORE_PREFIXES = ("已重新打开", "重新打开", "收尾")


def _bad(v: str) -> bool:
    return any(w in v for w in _BAD_WORDS)


def maintenance_items(entries) -> dict:
    """把 chain_cleanup.log 的记录归并成 {项目: (显示文字, 种类)}，种类为 ok / up / fix / bad，同一项取最后一条。"""
    latest = {}
    for e in entries:
        t = e["text"]
        if "已重新生成" in t:
            exe = PureWindowsPath(t.split("已重新生成", 1)[1].strip()).name
            latest[exe.replace("-daily.exe", "") + " 启动程序"] = (f"{exe} 丢失，已自动补回", "fix")
        elif "自动更新]" in t:
            k = t.split("]", 1)[0].strip("[").replace(" 自动更新", "")
            v = t.split("]", 1)[1].strip()
            kind = "up" if any(w in v for w in ("已更新", "发现新版本")) else "bad" if any(
                w in v for w in ("失败", "出错", "回滚")) else "ok"
            latest[k] = (v, kind)
        elif "清理残留进程" in t or "开跑前检查" in t:
            latest["残留进程"] = (t.split("：", 1)[-1], "fix" if "清理残留进程：" in t else "ok")
        elif t.startswith("系统已静音") or t.startswith("静音失败"):
            latest["静音"] = ("已静音" if t.startswith("系统已静音") else t, "ok" if t.startswith("系统已静音") else "bad")
        elif "PageUp" in t:
            # 收尾：按 PageUp 把开跑时隐藏的 Afterburner 性能监测调出来
            ok = t.startswith("已按")
            latest["性能监测恢复"] = ("已按 PageUp 调出性能监测" if ok else t, "ok" if ok else "bad")
        elif "PageDown" in t:
            latest["性能监测"] = ("已按 PageDown 隐藏" if t.startswith("已按") else t, "ok" if t.startswith("已按") else "bad")
        elif t.startswith("屏幕分辨率"):
            v = t.split("：", 1)[-1]
            latest["屏幕分辨率"] = (v, "ok" if "正常" in v else "fix" if "已改回" in v else "bad")
        elif "保存的分辨率不对" in t:
            latest[t.split(" ", 1)[0] + " 分辨率"] = (t.split("，", 1)[-1], "fix")
        elif t.startswith("分辨率检查出错"):
            latest["分辨率检查"] = (t, "bad")
        elif t.startswith("HDR："):
            v = t.split("：", 1)[1]
            if v.startswith(_RESTORE_PREFIXES):
                latest["HDR 恢复"] = (v, "bad" if _bad(v) else "ok")
            else:
                latest["HDR"] = (v, "bad" if _bad(v) else "fix" if v.startswith("已关闭") else "ok")
        elif t.startswith("蓝牙："):
            v = t.split("：", 1)[1]
            if v.startswith(_RESTORE_PREFIXES):
                latest["蓝牙恢复"] = (v, "bad" if _bad(v) else "ok")
            else:
                latest["蓝牙"] = (v, "bad" if _bad(v) else "fix" if v.startswith("已关闭") else "ok")
    return latest


def restore_failures(latest: dict) -> list[str]:
    """收尾恢复（HDR / 蓝牙 / 性能监测）最后一次失败的项目。"""
    return [k for k in RESTORE_KEYS if k in latest and latest[k][1] == "bad"]


def history_signature(S: dict) -> str:
    """历史页用到的数据的内容签名；不变就不用重建 14 天格子。"""
    payload = {"today": S.get("today"), "history": S.get("history"), "recent": S.get("recent_runs")}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.blake2b(raw.encode("utf-8"), digest_size=16).hexdigest()


class Page(ScrollArea):
    """页面骨架：透明滚动区（透出云母底）+ 标题行。"""

    def __init__(self, name: str, title: str, parent=None):
        super().__init__(parent)
        self.setObjectName(name)
        self.setWidgetResizable(True)
        self.enableTransparentBackground()
        self.body = QWidget()
        self.body.setStyleSheet("background: transparent")
        self.setWidget(self.body)
        self.vbox = QVBoxLayout(self.body)
        self.vbox.setContentsMargins(36, 28, 36, 28)
        self.vbox.setSpacing(14)
        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(4)
        self.title = TitleLabel(title)
        self.subtitle = _muted(BodyLabel(""), 165)
        self.subtitle.setTextFormat(Qt.RichText)
        titles.addWidget(self.title)
        titles.addWidget(self.subtitle)
        head.addLayout(titles, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        head.addLayout(self.actions)
        self.vbox.addLayout(head)
        self.vbox.addSpacing(4)


# ---------------------------------------------------------------- 今天
class TodayPage(Page):
    open_step = Signal(str, int)
    run_all = Signal()
    stop = Signal()
    refresh = Signal()

    def __init__(self, parent=None):
        super().__init__("todayPage", "今天", parent)
        self.btn_refresh = PushButton(FluentIcon.SYNC, "刷新")
        self.btn_stop = PushButton(FluentIcon.PAUSE, "停止运行")
        self.btn_run = PrimaryPushButton(FluentIcon.PLAY, "运行全部")
        self.btn_refresh.clicked.connect(self.refresh)
        self.btn_stop.clicked.connect(self.stop)
        self.btn_run.clicked.connect(self.run_all)
        for b in (self.btn_refresh, self.btn_stop, self.btn_run):
            self.actions.addWidget(b)
        self.btn_stop.hide()

        stats = QHBoxLayout()
        stats.setSpacing(12)
        self.st_ok = StatCard(FluentIcon.ACCEPT, "成功")
        self.st_bad = StatCard(FluentIcon.INFO, "需要关注")
        self.st_time = StatCard(FluentIcon.STOP_WATCH, "本轮用时")
        self.st_next = StatCard(FluentIcon.CALENDAR, "下次运行")
        for s in (self.st_ok, self.st_bad, self.st_time, self.st_next):
            stats.addWidget(s, 1)
        self.vbox.addLayout(stats)

        self.vbox.addWidget(Section("游戏", "点击卡片查看经过、日志与截图"))
        self.grid = QGridLayout()
        self.grid.setSpacing(12)
        for c in range(3):
            self.grid.setColumnStretch(c, 1)
        self.vbox.addLayout(self.grid)
        self.cards: dict = {}

        self.vbox.addWidget(Section("开跑前检查与更新"))
        self.maint_card = SimpleCardWidget()
        self.maint = QVBoxLayout(self.maint_card)
        self.maint.setContentsMargins(18, 12, 18, 12)
        self.maint.setSpacing(8)
        self.vbox.addWidget(self.maint_card)
        self.vbox.addStretch()

    def render(self, S: dict):
        games = [c for c in S["cards"] if c["kind"] == "game"]
        self.title.setText(day_label(S["focus_day"]))
        runs = [r for r in S["focus_runs"] if r["kind"] == "full" and r["ran_game"]]
        if S["runner_alive"] and S["current_run"]:
            kind = "单独运行" if S["current_run"]["kind"] == "debug" else "正在运行"
            sub = f"<span style='color:{theme.STATUS['running'][0]}'>● {kind}</span>　{S['current_run']['start'][:5]} 开始"
        elif runs:
            last = runs[-1]
            sub = f"{last['start'][:5]} 开始　·　" + (f"{last['end'][:5]} 结束" if last["end"] else "未正常结束")
        else:
            sub = "今天还没运行"
        self.subtitle.setText(sub)
        self.btn_run.setVisible(not S["runner_alive"])
        self.btn_stop.setVisible(S["runner_alive"])

        ok = sum(1 for c in games if c["result"]["status"] == "success")
        part = sum(1 for c in games if c["result"]["status"] == "partial")
        bad = sum(1 for c in games if c["result"]["status"] in ("failed", "timeout", "interrupted"))
        self.st_ok.set_value(f"{ok} / {len(games)}", "个游戏完成日常", theme.STATUS["success"][0] if ok else None)
        note = "全部正常" if not (part or bad) else "　".join(
            x for x in (f"{bad} 个失败" if bad else "", f"{part} 个部分失败" if part else "") if x)
        color = theme.STATUS["failed"][0] if bad else theme.STATUS["partial"][0] if part else None
        self.st_bad.set_value(str(part + bad), note, color)
        if runs and runs[-1]["end"]:
            self.st_time.set_value(theme.fmt_duration(log_parser.duration_seconds(runs[-1]["start"], runs[-1]["end"])),
                                   "最近一次完整运行")
        else:
            self.st_time.set_value("—", "")
        nxt = S["next_run"]
        try:
            d = dt.datetime.fromisoformat(nxt)
            days = (d.date() - dt.date.today()).days
            self.st_next.set_value(f"{d:%H:%M}", "今天" if days == 0 else "明天" if days == 1 else f"{d.month}月{d.day}日")
        except (TypeError, ValueError):
            self.st_next.set_value("—", "")

        keys = [c["key"] for c in games]
        if list(self.cards) != keys:
            _clear(self.grid)
            self.cards = {}
            for i, c in enumerate(games):
                card = GameCard(c)
                card.clicked.connect(lambda k=c["key"]: self._click(k))
                self.grid.addWidget(card, i // 3, i % 3)
                self.cards[c["key"]] = card
        for c in games:
            self.cards[c["key"]].set_data(c)
        self._games = {c["key"]: c for c in games}
        self._render_maint(S["maintenance"])

    def _click(self, key):
        r = self._games[key]["result"]
        if r.get("run_id"):
            self.open_step.emit(r["run_id"], r["step_index"])

    def _render_maint(self, entries):
        latest = maintenance_items(entries)
        sig = tuple(latest.items())
        if sig == getattr(self, "_maint_sig", None):
            return
        self._maint_sig = sig
        _clear(self.maint)
        if not latest:
            self.maint.addWidget(_muted(CaptionLabel("这天没有开跑前检查记录")))
            return
        failed = restore_failures(latest)
        if failed:
            warn = BodyLabel("收尾恢复没成功，需要手动处理：" + "、".join(failed))
            warn.setWordWrap(True)
            c = QColor(theme.STATUS["failed"][0])
            warn.setTextColor(c, c)
            self.maint.addWidget(warn)
        icons = {"ok": FluentIcon.ACCEPT, "up": FluentIcon.UPDATE, "fix": FluentIcon.BROOM, "bad": FluentIcon.INFO}
        colors = {"ok": theme.STATUS["success"][0], "up": theme.STATUS["running"][0],
                  "fix": theme.STATUS["partial"][0], "bad": theme.STATUS["failed"][0]}
        for k, (v, kind) in latest.items():
            row = QHBoxLayout()
            row.setSpacing(10)
            ic = IconWidget(icons[kind])
            ic.setFixedSize(16, 16)
            row.addWidget(ic)
            name = BodyLabel(k)
            name.setFixedWidth(170)
            row.addWidget(name)
            val = BodyLabel(v)
            c = QColor(colors[kind]) if kind != "ok" else QColor(255, 255, 255, 170)
            val.setTextColor(c, c)
            row.addWidget(val, 1)
            self.maint.addLayout(row)


# ---------------------------------------------------------------- 历史
class _Cell(QLabel):
    clicked = Signal()

    def __init__(self, status, tip, parent=None):
        super().__init__(parent)
        self.setFixedSize(24, 24)
        color = theme.STATUS.get(status, theme.STATUS["none"])[2]
        self.setStyleSheet(f"background: {color}; border-radius: 6px;")
        if status != "none":
            self.setCursor(Qt.PointingHandCursor)
        _tip(self, tip)
        self.status = status

    def mouseReleaseEvent(self, e):
        if self.status != "none":
            self.clicked.emit()


class HistoryPage(Page):
    open_day = Signal(str)

    def __init__(self, parent=None):
        super().__init__("historyPage", "历史", parent)
        self.subtitle.setText("最近两周每个游戏每天的结果，点格子或日期查看当天详情")
        self.stability = BodyLabel()
        self.stability.setTextFormat(Qt.PlainText)
        self.stability.setWordWrap(True)
        self.stability.hide()
        self.vbox.addWidget(self.stability)
        self.grid_card = SimpleCardWidget()
        self.grid = QGridLayout(self.grid_card)
        self.grid.setContentsMargins(20, 16, 20, 16)
        self.grid.setHorizontalSpacing(8)
        self.grid.setVerticalSpacing(8)
        self.vbox.addWidget(self.grid_card)
        legend = QHBoxLayout()
        legend.setSpacing(6)
        for st, txt in (("success", "成功"), ("partial", "部分失败"), ("failed", "失败 / 超时"),
                        ("skipped", "已跳过"), ("none", "无记录")):
            dot = QLabel()
            dot.setFixedSize(12, 12)
            dot.setStyleSheet(f"background: {theme.STATUS[st][2]}; border-radius: 3px;")
            legend.addWidget(dot)
            legend.addWidget(_muted(CaptionLabel(txt)))
            legend.addSpacing(14)
        legend.addStretch()
        self.vbox.addLayout(legend)
        self.vbox.addWidget(Section("最近运行", "点击查看当天全部记录"))
        self.recent = QVBoxLayout()
        self.recent.setSpacing(8)
        self.vbox.addLayout(self.recent)
        self.vbox.addStretch()

    def render(self, S: dict) -> bool:
        """数据有变化才重建；返回是否重建了。"""
        sig = history_signature(S)
        if sig == getattr(self, "_history_sig", None):
            return False
        self._rebuild(S)
        self._history_sig = sig
        return True

    def _rebuild(self, S: dict):
        h = S["history"]
        summary = h.get("stability", "")
        self.stability.setText(summary)
        self.stability.setVisible(bool(summary))
        _clear(self.grid)
        for j, d in enumerate(h["dates"]):
            x = dt.date.fromisoformat(d)
            b = TransparentToolButton()
            b.setText(f"{x.month}/{x.day}")
            b.setFixedHeight(28)
            b.setMinimumWidth(40)
            if d == S["today"]:
                b.setStyleSheet(f"color: {theme.ACCENT}; font-weight: 600;")
            b.clicked.connect(lambda _=False, dd=d: self.open_day.emit(dd))
            self.grid.addWidget(b, 0, j + 1, Qt.AlignCenter)
        for i, row in enumerate(h["rows"], start=1):
            name = QHBoxLayout()
            name.setSpacing(8)
            name.addWidget(GameIcon(row["game_process"], row["label"], 22))
            name.addWidget(BodyLabel(row["label"]))
            name.addStretch()
            self.grid.addLayout(name, i, 0)
            for j, cell in enumerate(row["cells"]):
                if cell["status"] == "none":
                    tip = f"{cell['date']}  无记录"
                else:
                    tip = f"{cell['date']}  {cell['status_text']}"
                    if cell.get("duration"):
                        tip += f" · {theme.fmt_duration(cell['duration'])}"
                    if cell.get("reason"):
                        tip += f"\n{cell['reason']}"
                c = _Cell(cell["status"], tip)
                c.clicked.connect(lambda dd=cell["date"]: self.open_day.emit(dd))
                self.grid.addWidget(c, i, j + 1, Qt.AlignCenter)
        self.grid.setColumnMinimumWidth(0, 120)
        self.grid.setColumnStretch(len(h["dates"]) + 1, 1)

        _clear(self.recent)
        for r in S["recent_runs"]:
            card = CardWidget()
            card.setCursor(Qt.PointingHandCursor)
            card.setFixedHeight(56)
            lay = QHBoxLayout(card)
            lay.setContentsMargins(18, 8, 18, 8)
            lay.setSpacing(12)
            ic = IconWidget(FluentIcon.PLAY if r["kind"] == "debug" else FluentIcon.DATE_TIME)
            ic.setFixedSize(18, 18)
            lay.addWidget(ic)
            when = BodyLabel(f"{day_label(r['date'])}　{r['start'][:5]} – {r['end'][:5] if r['end'] else '进行中'}")
            when.setFixedWidth(240)
            lay.addWidget(when)
            if r["kind"] == "debug" and r["steps"]:
                kind = "单独运行 · " + r["steps"][0]["label"]
            else:
                kind = "完整运行" + ("" if r["finished"] or r["running"] else " · 未正常结束")
            lay.addWidget(_muted(CaptionLabel(kind)))
            lay.addStretch()
            for m in r["steps"]:
                dot = QLabel()
                dot.setFixedSize(12, 12)
                dot.setStyleSheet(f"background: {theme.STATUS.get(m['status'], theme.STATUS['none'])[2]}; border-radius: 6px;")
                _tip(dot, f"{m['label']}：{m['status_text']}")
                lay.addWidget(dot)
            card.clicked.connect(lambda dd=r["date"]: self.open_day.emit(dd))
            self.recent.addWidget(card)


# ---------------------------------------------------------------- 脚本链
class ChainPage(Page):
    changed = Signal()
    run_item = Signal(int)
    edit_item = Signal(int)
    delete_item = Signal(int)
    add_item = Signal()

    def __init__(self, parent=None):
        super().__init__("chainPage", "脚本链", parent)
        self.subtitle.setText("从上到下依次运行　·　改动立即保存到千机链配置，保存前自动备份")
        add = PrimaryPushButton(FluentIcon.ADD, "新增脚本")
        add.clicked.connect(self.add_item)
        self.actions.addWidget(add)
        self.vbox.addWidget(self._options_card())
        self.list = QVBoxLayout()
        self.list.setSpacing(8)
        self.vbox.addLayout(self.list)
        self.vbox.addStretch()

    def _options_card(self):
        card = SimpleCardWidget()
        lay = QHBoxLayout(card)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(14)
        ic = IconWidget(FluentIcon.BRIGHTNESS)
        ic.setFixedSize(20, 20)
        lay.addWidget(ic)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(StrongBodyLabel("跑时关闭 HDR"))
        texts.addWidget(_muted(CaptionLabel(
            "开跑时 Windows HDR 开着就先关掉（HDR 下游戏截图颜色不对，识图会失败），"
            "整条链跑完、单独运行结束或手动停止后再打开；开跑前本来就是关的则不动")))
        lay.addLayout(texts, 1)
        sw = SwitchButton()
        sw.setOnText("开")
        sw.setOffText("关")
        sw.setChecked(bool(settings.load()["hdr_off_during_run"]))
        sw.checkedChanged.connect(lambda on: settings.set_value("hdr_off_during_run", bool(on)))
        lay.addWidget(sw)
        return card

    def render(self, items: list):
        _clear(self.list)
        for i, it in enumerate(items):
            self.list.addWidget(self._row(i, it, len(items)))

    def _row(self, i, it, total):
        info = chain_config.describe(it, i)
        card = CardWidget()
        card.setFixedHeight(72)
        lay = QHBoxLayout(card)
        lay.setContentsMargins(16, 10, 16, 10)
        lay.setSpacing(14)
        num = _muted(CaptionLabel(f"{i + 1:02d}"), 110)
        num.setFixedWidth(20)
        lay.addWidget(num)
        lay.addWidget(GameIcon(info["game_process"] if info["kind"] == "game" else "", info["label"], 40))
        names = QVBoxLayout()
        names.setSpacing(2)
        names.addWidget(StrongBodyLabel(info["label"]))
        sub = info["script_name"] + ("　·　内置步骤" if info["kind"] == "python" else
                                     f"　·　{info['tool']}　·　超时 {info['timeout_minutes']} 分钟")
        bad = chain_config.invalid_message(it)
        sub_label = CaptionLabel(sub + (f"　·　{bad}" if bad else ""))
        if bad:
            c = QColor(theme.STATUS["failed"][0])
            sub_label.setTextColor(c, c)
        else:
            _muted(sub_label)
        _tip(sub_label, it.get("script_path", ""))
        names.addWidget(sub_label)
        lay.addLayout(names, 1)

        def tool(icon, tip, fn, enabled=True):
            b = TransparentToolButton(icon)
            b.setEnabled(enabled)
            b.clicked.connect(fn)
            _tip(b, tip)
            lay.addWidget(b)

        tool(FluentIcon.UP, "上移", lambda: self._move(i, -1), i > 0)
        tool(FluentIcon.DOWN, "下移", lambda: self._move(i, 1), i < total - 1)
        tool(FluentIcon.PLAY, "单独运行这一项", lambda: self.run_item.emit(i))
        tool(FluentIcon.EDIT, "编辑", lambda: self.edit_item.emit(i))
        tool(FluentIcon.DELETE, "删除", lambda: self.delete_item.emit(i))
        lay.addSpacing(6)
        sw = SwitchButton()
        sw.setOnText("启用")
        sw.setOffText("关闭")
        sw.setChecked(bool(it.get("enabled", True)))
        sw.checkedChanged.connect(lambda on: self._toggle(i, on))
        lay.addWidget(sw)
        return card

    def _toggle(self, i, on):
        items = chain_config.load()
        items[i]["enabled"] = on
        chain_config.save_items(items)
        self.changed.emit()

    def _move(self, i, d):
        items = chain_config.load()
        items[i], items[i + d] = items[i + d], items[i]
        chain_config.save_items(items)
        self.changed.emit()
