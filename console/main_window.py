"""千机链控制台主窗口：今天 / 历史 / 脚本链。"""
from __future__ import annotations

import datetime as dt
from pathlib import PureWindowsPath

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QMainWindow, QMessageBox, QPushButton, QScrollArea,
                               QStackedWidget, QVBoxLayout, QWidget)

from dashboard import chain_config, control, state

from . import theme
from .dialogs import DayDialog, EditDialog, StepDialog, day_label
from .widgets import GameCard, Toggle, run_bg


def _scroll(inner: QWidget) -> QScrollArea:
    sa = QScrollArea()
    sa.setWidgetResizable(True)
    sa.setWidget(inner)
    return sa


def _clear(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().deleteLater()
        elif item.layout():
            _clear(item.layout())


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("千机链控制台")
        self.resize(1120, 780)
        self.setMinimumSize(860, 600)
        self.S: dict | None = None
        self.loading = False

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(28, 22, 28, 18)
        outer.setSpacing(10)

        # ---- 顶部 ----
        head = QHBoxLayout()
        left = QVBoxLayout()
        left.setSpacing(2)
        self.h1 = QLabel("千机链控制台")
        self.h1.setObjectName("h1")
        self.sub = QLabel("读取中…")
        self.sub.setObjectName("sub")
        self.sub.setTextFormat(Qt.RichText)
        left.addWidget(self.h1)
        left.addWidget(self.sub)
        head.addLayout(left)
        head.addStretch()
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.clicked.connect(self.refresh)
        self.btn_run = QPushButton("▶  运行全部")
        self.btn_run.setObjectName("primary")
        self.btn_run.clicked.connect(self.run_all)
        self.btn_stop = QPushButton("■  停止")
        self.btn_stop.setObjectName("danger")
        self.btn_stop.clicked.connect(self.stop)
        for b in (self.btn_refresh, self.btn_stop, self.btn_run):
            b.setMinimumHeight(34)
            head.addWidget(b)
        outer.addLayout(head)

        # ---- 页签 ----
        tabs = QHBoxLayout()
        self.tab_group = QButtonGroup(self)
        self.stack = QStackedWidget()
        for i, name in enumerate(("今天", "历史", "脚本链")):
            b = QPushButton(name)
            b.setObjectName("tab")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            self.tab_group.addButton(b, i)
            tabs.addWidget(b)
        tabs.addStretch()
        self.tab_group.button(0).setChecked(True)
        self.tab_group.idClicked.connect(self._switch)
        outer.addLayout(tabs)
        outer.addWidget(self.stack, 1)

        # 今天
        today = QWidget()
        tl = QVBoxLayout(today)
        tl.setContentsMargins(0, 6, 4, 0)
        tl.setSpacing(12)
        self.strip = QLabel()
        self.strip.setObjectName("sub")
        self.strip.setWordWrap(True)
        self.strip.setTextFormat(Qt.RichText)
        strip_box = QFrame()
        strip_box.setObjectName("panel")
        sl = QVBoxLayout(strip_box)
        sl.setContentsMargins(14, 10, 14, 10)
        sl.addWidget(self.strip)
        self.strip_box = strip_box
        tl.addWidget(strip_box)
        self.cards_grid = QGridLayout()
        self.cards_grid.setSpacing(12)
        tl.addLayout(self.cards_grid)
        self.cards: dict[str, GameCard] = {}
        hint = QLabel("点击卡片查看这次运行的经过、日志和截图，也可以单独重跑。")
        hint.setObjectName("muted")
        tl.addWidget(hint)
        tl.addStretch()
        self.stack.addWidget(_scroll(today))

        # 历史
        hist = QWidget()
        hl = QVBoxLayout(hist)
        hl.setContentsMargins(0, 6, 4, 0)
        hl.setSpacing(10)
        legend = QHBoxLayout()
        for st, txt in (("success", "成功"), ("partial", "部分失败"), ("failed", "失败/超时"),
                        ("skipped", "已跳过"), ("none", "无记录")):
            dot = QLabel()
            dot.setFixedSize(12, 12)
            dot.setStyleSheet(f"background: {theme.STATUS[st][2]}; border-radius: 3px;")
            legend.addWidget(dot)
            lab = QLabel(txt)
            lab.setObjectName("muted")
            legend.addWidget(lab)
            legend.addSpacing(12)
        legend.addStretch()
        hl.addLayout(legend)
        hist_box = QFrame()
        hist_box.setObjectName("panel")
        self.hist_grid = QGridLayout(hist_box)
        self.hist_grid.setContentsMargins(16, 14, 16, 14)
        self.hist_grid.setHorizontalSpacing(6)
        self.hist_grid.setVerticalSpacing(6)
        hl.addWidget(hist_box)
        hint2 = QLabel("点击日期或格子，查看那天的全部运行记录和自动更新记录。")
        hint2.setObjectName("muted")
        hl.addWidget(hint2)
        hl.addStretch()
        self.stack.addWidget(_scroll(hist))

        # 脚本链
        chain = QWidget()
        cl = QVBoxLayout(chain)
        cl.setContentsMargins(0, 6, 4, 0)
        cl.setSpacing(8)
        bar = QHBoxLayout()
        note = QLabel("从上到下依次运行。改动会立即保存到千机链配置（保存前自动备份）。")
        note.setObjectName("muted")
        bar.addWidget(note)
        bar.addStretch()
        add = QPushButton("＋  新增脚本")
        add.clicked.connect(self.add_item)
        bar.addWidget(add)
        cl.addLayout(bar)
        self.chain_list = QVBoxLayout()
        self.chain_list.setSpacing(8)
        cl.addLayout(self.chain_list)
        cl.addStretch()
        self.stack.addWidget(_scroll(chain))

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        self.refresh()
        self.load_chain()

    # ---------------- 数据刷新 ----------------
    def _switch(self, i):
        self.stack.setCurrentIndex(i)
        if i == 2:
            self.load_chain()

    def refresh(self):
        if self.loading:
            return
        self.loading = True
        run_bg(state.build_state, self._on_state, self._on_error)

    def _on_error(self, msg):
        self.loading = False
        self.sub.setText(f"<span style='color:{theme.STATUS['failed'][0]}'>读取失败：{msg}</span>")
        self.timer.start(20000)

    def _on_state(self, S):
        self.loading = False
        self.S = S
        self._render_header()
        self._render_today()
        self._render_history()
        self.timer.start(3000 if S["runner_alive"] else 15000)

    def _render_header(self):
        S = self.S
        games = [c for c in S["cards"] if c["kind"] == "game"]
        cnt = lambda sts: sum(1 for c in games if c["result"]["status"] in sts)  # noqa: E731
        ok, part, bad = cnt(("success",)), cnt(("partial",)), cnt(("failed", "timeout", "interrupted"))
        self.h1.setText(day_label(S["focus_day"]))
        runs = [r for r in S["focus_runs"] if r["kind"] == "full" and r["ran_game"]]
        bits = []
        if S["runner_alive"]:
            start = S["current_run"]["start"][:5] if S["current_run"] else ""
            kind = "单独运行" if S["current_run"] and S["current_run"]["kind"] == "debug" else "正在运行"
            bits.append(f"<b style='color:{theme.STATUS['running'][0]}'>{kind}</b> · {start} 开始")
        elif runs:
            last = runs[-1]
            bits.append(f"{last['start'][:5]} 开始 · " + (f"{last['end'][:5]} 结束" if last["end"] else "未正常结束"))
        else:
            bits.append("今天还没运行")
        s = f"<b>{ok}</b> 成功"
        if part:
            s += f" · <b style='color:{theme.STATUS['partial'][0]}'>{part}</b> 部分失败"
        if bad:
            s += f" · <b style='color:{theme.STATUS['failed'][0]}'>{bad}</b> 失败"
        bits.append(s)
        bits.append("下次运行 " + self._next_run_text(S["next_run"]))
        sep = f"<span style='color:{theme.TEXT_3}'>&nbsp;&nbsp;&nbsp;|&nbsp;&nbsp;&nbsp;</span>"
        self.sub.setText(sep.join(bits))
        self.btn_run.setVisible(not S["runner_alive"])
        self.btn_stop.setVisible(S["runner_alive"])

    @staticmethod
    def _next_run_text(iso):
        if not iso:
            return "未知"
        try:
            d = dt.datetime.fromisoformat(iso)
        except ValueError:
            return iso
        days = (d.date() - dt.date.today()).days
        prefix = "今天" if days == 0 else "明天" if days == 1 else f"{d.month}/{d.day}"
        return f"{prefix} {d:%H:%M}"

    def _render_today(self):
        S = self.S
        m = S["maintenance"]
        latest = {}
        for e in m:
            t = e["text"]
            if "已重新生成" in t:
                latest["启动程序 " + PureWindowsPath(t.split("已重新生成", 1)[1].strip()).name] = "已补回"
            elif "自动更新]" in t:
                key = t.split("]", 1)[0].strip("[").replace(" 自动更新", "")
                latest[key] = t.split("]", 1)[1].strip()
            elif "清理残留进程" in t or "开跑前检查" in t:
                latest["开跑前清理"] = t.split("：", 1)[-1]
        if latest:
            items = []
            for k, v in latest.items():
                hl = any(w in v for w in ("已更新", "发现新版本", "回滚", "失败", "出错"))
                color = theme.TEXT if hl else theme.TEXT_2
                items.append(f"<span style='color:{theme.TEXT_3}'>{k}</span>&nbsp;&nbsp;"
                             f"<span style='color:{color}'>{v}</span>")
            self.strip.setText(f"<b style='color:{theme.TEXT}'>开跑前检查与更新</b><br>" + "<br>".join(items))
            self.strip_box.show()
        else:
            self.strip_box.hide()

        games = [c for c in S["cards"] if c["kind"] == "game"]
        keys = [c["key"] for c in games]
        if list(self.cards) != keys:
            _clear(self.cards_grid)
            self.cards = {}
            for i, c in enumerate(games):
                card = GameCard()
                card.clicked.connect(lambda k=c["key"]: self._open_card(k))
                self.cards_grid.addWidget(card, i // 3, i % 3)
                self.cards[c["key"]] = card
            for col in range(3):
                self.cards_grid.setColumnStretch(col, 1)
        for c in games:
            self.cards[c["key"]].set_data(c)

    def _open_card(self, key):
        c = next((c for c in self.S["cards"] if c["key"] == key), None)
        if not c or not c["result"].get("run_id"):
            QMessageBox.information(self, c["label"] if c else "", "还没有运行记录。")
            return
        StepDialog(c["result"]["run_id"], c["result"]["step_index"], self).exec()
        self.refresh()

    def _render_history(self):
        h = self.S["history"]
        _clear(self.hist_grid)
        for j, d in enumerate(h["dates"]):
            x = dt.date.fromisoformat(d)
            b = QPushButton(f"{x.month}/{x.day}")
            b.setObjectName("icon")
            b.setCursor(Qt.PointingHandCursor)
            if d == self.S["today"]:
                b.setStyleSheet(f"color: {theme.ACCENT}; font-weight: 600;")
            b.clicked.connect(lambda _=False, dd=d: self._open_day(dd))
            self.hist_grid.addWidget(b, 0, j + 1, Qt.AlignCenter)
        for i, row in enumerate(h["rows"], start=1):
            lab = QLabel(row["label"])
            lab.setObjectName("sub")
            self.hist_grid.addWidget(lab, i, 0)
            for j, cell in enumerate(row["cells"]):
                b = QPushButton()
                b.setFixedSize(26, 26)
                st = cell["status"]
                color = theme.STATUS.get(st, theme.STATUS["none"])[2]
                b.setStyleSheet(f"QPushButton {{ background: {color}; border: none; border-radius: 5px; }}"
                                f"QPushButton:hover {{ border: 2px solid #8a929e; }}")
                if st == "none":
                    b.setToolTip(f"{cell['date']} 无记录")
                    b.setEnabled(False)
                else:
                    tip = f"{cell['date']}  {cell['status_text']}"
                    if cell.get("duration"):
                        tip += f" · {theme.fmt_duration(cell['duration'])}"
                    if cell.get("reason"):
                        tip += f"\n{cell['reason']}"
                    b.setToolTip(tip)
                    b.setCursor(Qt.PointingHandCursor)
                    b.clicked.connect(lambda _=False, dd=cell["date"]: self._open_day(dd))
                self.hist_grid.addWidget(b, i, j + 1, Qt.AlignCenter)
        self.hist_grid.setColumnStretch(len(h["dates"]) + 1, 1)

    def _open_day(self, date):
        DayDialog(date, self).exec()

    # ---------------- 运行控制 ----------------
    def run_all(self):
        if QMessageBox.question(self, "运行全部", "现在运行全部日常？") != QMessageBox.Yes:
            return
        self._do(control.run_all)

    def stop(self):
        if QMessageBox.question(self, "停止运行", "停止正在运行的日常？正在进行的游戏和脚本会被直接关闭。") != QMessageBox.Yes:
            return
        self._do(control.stop)

    def _do(self, fn):
        def ok(msg):
            self.statusBar().showMessage(msg, 5000)
            QTimer.singleShot(2000, self.refresh)

        run_bg(fn, ok, lambda msg: QMessageBox.warning(self, "操作失败", msg))

    # ---------------- 脚本链 ----------------
    def load_chain(self):
        try:
            self.items = chain_config.load()
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "读取脚本链失败", str(e))
            return
        _clear(self.chain_list)
        for i, it in enumerate(self.items):
            self.chain_list.addWidget(self._chain_row(i, it))

    def _chain_row(self, i, it):
        info = chain_config.describe(it, i)
        row = QFrame()
        row.setObjectName("row")
        lay = QHBoxLayout(row)
        lay.setContentsMargins(14, 10, 12, 10)
        lay.setSpacing(8)
        kind = QLabel("内置" if info["kind"] == "python" else "游戏")
        kind.setFixedWidth(40)
        kind.setAlignment(Qt.AlignCenter)
        kind.setStyleSheet(f"background: {theme.PANEL_2}; color: {theme.TEXT_2}; border-radius: 4px; padding: 2px 0; font-size: 12px;")
        lay.addWidget(kind)
        lay.addSpacing(6)
        names = QVBoxLayout()
        names.setSpacing(0)
        name = QLabel(info["label"])
        name.setStyleSheet("font-size: 15px; font-weight: 600;")
        names.addWidget(name)
        sub_txt = info["script_name"]
        if info["kind"] == "game":
            sub_txt += f"　·　超时 {info['timeout_minutes']} 分钟"
        bad = chain_config.invalid_message(it)
        sub = QLabel(sub_txt + (f"　·　{bad}" if bad else ""))
        sub.setObjectName("muted")
        if bad:
            sub.setStyleSheet(f"color: {theme.STATUS['failed'][0]};")
        sub.setToolTip(it.get("script_path", ""))
        names.addWidget(sub)
        lay.addLayout(names, 1)

        def icon_btn(text, tip, fn, enabled=True):
            b = QPushButton(text)
            b.setObjectName("icon")
            b.setToolTip(tip)
            b.setCursor(Qt.PointingHandCursor)
            b.setEnabled(enabled)
            b.clicked.connect(fn)
            lay.addWidget(b)

        icon_btn("↑", "上移", lambda: self.move_item(i, -1), i > 0)
        icon_btn("↓", "下移", lambda: self.move_item(i, 1), i < len(self.items) - 1)
        icon_btn("▶", "单独运行这一项", lambda: self.run_item(i))
        icon_btn("✎", "编辑", lambda: self.edit_item(i))
        icon_btn("🗑", "删除", lambda: self.delete_item(i))
        lay.addSpacing(8)
        tog = Toggle(bool(it.get("enabled", True)))
        tog.setToolTip("启用 / 关闭")
        tog.toggled.connect(lambda on: self.toggle_item(i, on))
        lay.addWidget(tog)
        return row

    def _save(self, items):
        try:
            chain_config.save_items(items)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "保存失败", str(e))
        self.load_chain()
        self.refresh()

    def toggle_item(self, i, on):
        items = chain_config.load()
        items[i]["enabled"] = on
        self._save(items)
        self.statusBar().showMessage(("已启用 " if on else "已关闭 ") + chain_config.step_label(items[i]), 3000)

    def move_item(self, i, d):
        items = chain_config.load()
        j = i + d
        items[i], items[j] = items[j], items[i]
        self._save(items)

    def edit_item(self, i):
        items = chain_config.load()
        dlg = EditDialog(items[i], self)
        if dlg.exec():
            items[i] = dlg.result_item()
            self._save(items)

    def add_item(self):
        dlg = EditDialog(None, self)
        if dlg.exec():
            items = chain_config.load()
            items.append(dlg.result_item())
            self._save(items)

    def delete_item(self, i):
        items = chain_config.load()
        label = chain_config.step_label(items[i])
        if QMessageBox.question(self, "删除脚本", f"从脚本链中删除「{label}」？（原配置已自动备份）") != QMessageBox.Yes:
            return
        items.pop(i)
        self._save(items)

    def run_item(self, i):
        label = chain_config.step_label(chain_config.load()[i])
        if QMessageBox.question(self, "单独运行", f"现在单独运行「{label}」？") != QMessageBox.Yes:
            return
        self._do(lambda: control.run_step(i))
