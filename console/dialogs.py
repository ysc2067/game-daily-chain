"""窗口内蒙层对话框（Fluent MessageBoxBase）：运行详情、某天记录、编辑脚本、确认框。"""
from __future__ import annotations

import datetime as dt
import html
import os
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QIntValidator, QPixmap
from PySide6.QtWidgets import QFileDialog, QFormLayout, QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget
from qfluentwidgets import (BodyLabel, CaptionLabel, CardWidget, CheckBox, ComboBox, EditableComboBox,
                            FlowLayout, FluentIcon, ImageLabel, LineEdit, MessageBox, MessageBoxBase,
                            PlainTextEdit, PushButton, ScrollArea, SegmentedWidget, SimpleCardWidget,
                            StrongBodyLabel, SubtitleLabel, ToolTipFilter)

from dashboard import chain_config, details, state

from . import theme
from .widgets import GameIcon, Pill, run_bg

POLL_MS = 3000          # 运行中每隔这么久刷新一次详情
POLL_RETRY_MS = 10000   # 运行中读取失败后隔这么久再试
MAX_SHOTS = 12          # 详情里最多显示这么多张截图（保留最新的）


def plan_shot_update(shown: list[str], shots: list[dict], limit: int = MAX_SHOTS) -> tuple[list[dict], list[str]]:
    """截图增量刷新计划。shots 按时间升序；保留最新的 limit 张。
    返回 (要新增的截图, 要移除的已显示路径)；已显示且仍保留的不动。"""
    keep = shots[-limit:] if limit > 0 else []
    keep_paths = {s["path"] for s in keep}
    shown_set = set(shown)
    add = [s for s in keep if s["path"] not in shown_set]
    remove = [p for p in shown if p not in keep_paths]
    return add, remove


LEVEL_COLOR = {"good": theme.STATUS["success"][0], "bad": theme.STATUS["failed"][0], "info": "rgba(255,255,255,0.80)"}


def day_label(date: str) -> str:
    d = dt.date.fromisoformat(date)
    diff = (dt.date.today() - d).days
    md = f"{d.month}月{d.day}日"
    return f"今天 · {md}" if diff == 0 else f"昨天 · {md}" if diff == 1 else f"{md}"


def confirm(parent, title: str, content: str, yes: str = "确定") -> bool:
    box = MessageBox(title, content, parent.window())
    box.yesButton.setText(yes)
    box.cancelButton.setText("取消")
    return bool(box.exec())


def _muted(label, alpha=140):
    label.setTextColor(QColor(255, 255, 255, alpha), QColor(255, 255, 255, alpha))
    return label


def _timeline_html(events) -> str:
    if not events:
        return "<span style='color:rgba(255,255,255,0.5)'>（无记录）</span>"
    rows = "".join(
        f"<tr><td style='color:rgba(255,255,255,0.45);padding:3px 16px 3px 0'>{html.escape(e['time'])}</td>"
        f"<td style='color:{LEVEL_COLOR.get(e['level'], LEVEL_COLOR['info'])};padding:3px 0'>{html.escape(e['text'])}</td></tr>"
        for e in events)
    return f"<table cellspacing=0>{rows}</table>"


class ClickImage(ImageLabel):
    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.path = path
        self.setCursor(Qt.PointingHandCursor)

    def mouseReleaseEvent(self, e):
        if details.is_allowed_file(self.path):
            os.startfile(self.path)


class StepDialog(MessageBoxBase):
    """某次运行中某个步骤的详情。accept 表示"单独运行这一项"。"""

    def __init__(self, run_id: str, index: int, parent=None):
        super().__init__(parent)
        self.run_id, self.index, self.data = run_id, index, None
        self.widget.setMinimumSize(860, 600)

        head = QHBoxLayout()
        head.setSpacing(12)
        self.icon_box = QHBoxLayout()
        head.addLayout(self.icon_box)
        names = QVBoxLayout()
        names.setSpacing(2)
        self.title = SubtitleLabel("读取中…")
        self.info = _muted(CaptionLabel(""))
        names.addWidget(self.title)
        names.addWidget(self.info)
        head.addLayout(names, 1)
        self.pill = Pill()
        head.addWidget(self.pill, 0, Qt.AlignTop)
        self.viewLayout.addLayout(head)
        self.reason = BodyLabel("")
        self.reason.setWordWrap(True)
        self.viewLayout.addWidget(self.reason)

        self.seg = SegmentedWidget()
        self.stack = QStackedWidget()
        # 经过
        self.timeline = BodyLabel()
        self.timeline.setTextFormat(Qt.RichText)
        self.timeline.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.timeline.setTextInteractionFlags(Qt.TextSelectableByMouse)
        tl_scroll = ScrollArea()
        tl_scroll.setWidget(self.timeline)
        tl_scroll.setWidgetResizable(True)
        tl_scroll.enableTransparentBackground()
        # 日志
        logs = QWidget()
        ll = QVBoxLayout(logs)
        ll.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.log_pick = ComboBox()
        self.log_pick.currentIndexChanged.connect(self._show_log)
        folder = PushButton(FluentIcon.FOLDER, "打开所在文件夹")
        folder.clicked.connect(self._open_folder)
        row.addWidget(self.log_pick, 1)
        row.addWidget(folder)
        ll.addLayout(row)
        self.log_text = PlainTextEdit()
        self.log_text.setObjectName("log")
        self.log_text.setReadOnly(True)
        self.log_text.setLineWrapMode(PlainTextEdit.NoWrap)
        ll.addWidget(self.log_text, 1)
        # 截图
        shots = QWidget()
        self.shots_flow = FlowLayout(shots, needAni=False)
        self.shots_flow.setHorizontalSpacing(12)
        self.shots_flow.setVerticalSpacing(12)
        self.shots_empty = _muted(CaptionLabel("这次运行没有保存截图"))
        sc_scroll = ScrollArea()
        sc_scroll.setWidget(shots)
        sc_scroll.setWidgetResizable(True)
        sc_scroll.enableTransparentBackground()
        for key, text, w in (("timeline", "经过", tl_scroll), ("logs", "工具日志", logs), ("shots", "截图", sc_scroll)):
            self.stack.addWidget(w)
            self.seg.addItem(key, text, onClick=lambda w=w: self.stack.setCurrentWidget(w))
        self.seg.setCurrentItem("timeline")
        self.viewLayout.addWidget(self.seg, 0, Qt.AlignLeft)
        self.viewLayout.addWidget(self.stack, 1)

        self.yesButton.setText("单独运行这一项")
        self.yesButton.setIcon(FluentIcon.PLAY)
        self.cancelButton.setText("关闭")
        self._shots: dict = {}   # 已显示的截图：路径 -> 控件
        self._seq = 0            # 最近一次读取的序号，迟到的旧结果不覆盖新结果
        self._inflight = False   # 同一详情最多一个在途读取
        self._closed = False
        # 和主窗口一样用单次定时：上一次读取回来后再排下一次，不会越积越多
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.load)
        self.load()

    # ---------------- 读取 ----------------
    def load(self):
        if self._closed or self._inflight:
            return
        self._inflight = True
        self._seq += 1
        seq = self._seq
        run_bg(lambda: state.step_detail(self.run_id, self.index),
               lambda d: self._loaded(seq, d), lambda msg: self._failed(seq, msg))

    def _loaded(self, seq: int, d: dict):
        if seq != self._seq:
            return  # 旧请求迟到的结果
        self._inflight = False
        if self._closed:
            return
        self.render(d)
        self._schedule(d.get("status") == "running")

    def _failed(self, seq: int, msg: str):
        if seq != self._seq:
            return
        self._inflight = False
        if self._closed:
            return
        if self.data is None:
            self.title.setText("读取失败：" + msg)
        # 运行中读取失败（例如日志正被写入）就稍后再试，已结束的不再重试
        self._schedule(bool(self.data) and self.data.get("status") == "running", POLL_RETRY_MS)

    def _schedule(self, running: bool, delay: int | None = None):
        if running and not self._closed:
            self.timer.start(delay or POLL_MS)
        else:
            self.timer.stop()

    def _stop_polling(self):
        self._closed = True
        self.timer.stop()

    def done(self, code):
        self._stop_polling()
        super().done(code)

    def closeEvent(self, e):
        self._stop_polling()
        super().closeEvent(e)

    def render(self, d: dict):
        first = self.data is None
        self.data = d
        if first:
            self.icon_box.addWidget(GameIcon(d.get("game_process", ""), d["label"], 44))
        self.title.setText(d["label"])
        self.pill.set_status(d["status"], d["status_text"])
        bits = [day_label(d["date"]) + ("（单独运行）" if d["run_kind"] == "debug" else ""),
                f"{d['start']} – {d['end'] or '进行中'}", f"用时 {theme.fmt_duration(d['duration'])}"]
        if d["attempts"] > 1:
            bits.append(f"共尝试 {d['attempts']} 次")
        if d["stats"]:
            bits.append(d["stats"].replace("任务统计：", ""))
        self.info.setText("  ·  ".join(bits))
        c = QColor(theme.STATUS.get(d["status"], theme.STATUS["none"])[0])
        self.reason.setTextColor(c, c)
        self.reason.setText(d["reason"])
        self.reason.setVisible(bool(d["reason"]))
        self.yesButton.setVisible(d["config_index"] is not None)
        self.timeline.setText(_timeline_html(d["events"]))

        keep = self.log_pick.currentIndex()
        self.log_pick.blockSignals(True)
        self.log_pick.clear()
        for log in d["logs"]:
            self.log_pick.addItem(f"{Path(log['file']).name}（{len(log['lines'])} 行）")
        self.log_pick.blockSignals(False)
        if d["logs"]:
            self.log_pick.setCurrentIndex(keep if (not first and 0 <= keep < len(d["logs"])) else len(d["logs"]) - 1)
            self._show_log()
        else:
            self.log_text.setPlainText("（这个步骤没有对应的工具日志）")

        self._sync_shots(d["screenshots"])

    def _sync_shots(self, shots: list[dict]):
        """按路径增量刷新截图：只加新出现的、去掉超出数量的旧图，不全量重建。"""
        add, remove = plan_shot_update(list(self._shots), shots, MAX_SHOTS)
        for path in remove:
            w = self._shots.pop(path)
            self.shots_flow.removeWidget(w)
            w.deleteLater()
        for s in add:
            img = ClickImage(s["path"])
            img.setImage(QPixmap(s["path"]))
            img.scaledToWidth(250)
            img.setBorderRadius(8, 8, 8, 8)
            img.setToolTip(f"{s['time']}  {s['name']}  点击查看原图")
            img.installEventFilter(ToolTipFilter(img))
            self.shots_flow.addWidget(img)
            self._shots[s["path"]] = img
        has_empty = self.shots_flow.indexOf(self.shots_empty) >= 0
        if self._shots and has_empty:
            self.shots_flow.removeWidget(self.shots_empty)
            self.shots_empty.hide()
        elif not self._shots and not has_empty:
            self.shots_flow.addWidget(self.shots_empty)
            self.shots_empty.show()
        self.seg.items["shots"].setText(f"截图（{len(shots)}）")

    def _show_log(self):
        if not self.data or not self.data["logs"]:
            return
        i = max(0, self.log_pick.currentIndex())
        bar = self.log_text.verticalScrollBar()
        at_end = bar.value() >= bar.maximum() - 4
        self.log_text.setPlainText("\n".join(self.data["logs"][i]["lines"]))
        if at_end:
            bar.setValue(bar.maximum())

    def _open_folder(self):
        if self.data and self.data["logs"]:
            i = max(0, self.log_pick.currentIndex())
            os.startfile(str(Path(self.data["logs"][i]["file"]).parent))


class _RunRow(CardWidget):
    def __init__(self, s: dict, on_click, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(48)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 6, 14, 6)
        lay.setSpacing(10)
        lay.addWidget(GameIcon(s.get("game_process", ""), s["label"], 28))
        lay.addWidget(BodyLabel(s["label"]), 1)
        if s["duration"]:
            lay.addWidget(_muted(CaptionLabel(theme.fmt_duration(s["duration"]))))
        lay.addWidget(Pill(s["status"], s["status_text"]))
        self.clicked.connect(on_click)


class DayDialog(MessageBoxBase):
    """某一天的全部运行记录与开跑前检查/更新记录。选中某步骤后 accept，selected 为 (run_id, index)。"""

    def __init__(self, date: str, parent=None):
        super().__init__(parent)
        self.selected = None
        self.widget.setMinimumSize(640, 560)
        self.viewLayout.addWidget(SubtitleLabel(day_label(date) + " 的运行记录"))
        scroll = ScrollArea()
        scroll.setWidgetResizable(True)
        scroll.enableTransparentBackground()
        body = QWidget()
        self.lay = QVBoxLayout(body)
        self.lay.setContentsMargins(0, 4, 8, 0)
        self.lay.setSpacing(8)
        scroll.setWidget(body)
        self.viewLayout.addWidget(scroll, 1)
        self.yesButton.hide()
        self.cancelButton.setText("关闭")
        run_bg(lambda: state.day_detail(date), self.render)

    def _pick(self, run_id, idx):
        self.selected = (run_id, idx)
        self.accept()

    def render(self, d: dict):
        if not d["runs"]:
            self.lay.addWidget(_muted(BodyLabel("这天没有运行记录")))
        for r in reversed(d["runs"]):
            kind = f"单独运行 · {r['debug_target']}" if r["kind"] == "debug" else "完整运行"
            end = r["end"][:5] if r["end"] else "进行中"
            tail = "  ·  运行中" if r["running"] else ("" if r["finished"] else "  ·  未正常结束")
            self.lay.addWidget(_muted(StrongBodyLabel(f"{r['start'][:5]} – {end}   {kind}{tail}"), 200))
            steps = [s for s in r["steps"] if s["status"] != "skipped"]
            if not steps:
                self.lay.addWidget(_muted(CaptionLabel("这次运行没有执行任何步骤")))
            for s in steps:
                self.lay.addWidget(_RunRow(s, lambda rid=r["id"], i=s["step_index"]: self._pick(rid, i)))
            self.lay.addSpacing(6)
        if d["maintenance"]:
            self.lay.addWidget(StrongBodyLabel("开跑前检查与自动更新"))
            card = SimpleCardWidget()
            cl = QVBoxLayout(card)
            cl.setContentsMargins(14, 10, 14, 10)
            t = BodyLabel(_timeline_html([{"time": e["time"], "text": e["text"], "level": "info"} for e in d["maintenance"]]))
            t.setTextFormat(Qt.RichText)
            t.setWordWrap(True)
            cl.addWidget(t)
            self.lay.addWidget(card)
        self.lay.addStretch()


class EditDialog(MessageBoxBase):
    """编辑或新增脚本链中的一项，字段与千机链配置一致，按千机链规则校验。"""

    def __init__(self, item: dict | None, parent=None):
        super().__init__(parent)
        self.widget.setMinimumWidth(640)
        self.item = dict(chain_config.DEFAULT_ITEM, **(item or {}))
        it = self.item
        self.viewLayout.addWidget(SubtitleLabel("编辑脚本" if item else "新增脚本"))
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(12)

        def label(t):
            return _muted(BodyLabel(t), 200)

        self.type = ComboBox()
        self.type.addItem("外部程序（游戏脚本）", userData="external")
        self.type.addItem("Python 脚本（在调度器内执行）", userData="python")
        self.type.setCurrentIndex(1 if it["script_type"] == "python" else 0)
        self.type.currentIndexChanged.connect(self._sync)
        form.addRow(label("类型"), self.type)
        self.name = LineEdit()
        self.name.setText(it.get("display_name") or "")
        self.name.setPlaceholderText("留空则显示游戏名或文件名")
        form.addRow(label("显示名称"), self.name)
        path_row = QHBoxLayout()
        self.path = LineEdit()
        self.path.setText(it.get("script_path") or "")
        browse = PushButton(FluentIcon.FOLDER, "浏览")
        browse.clicked.connect(self._browse)
        path_row.addWidget(self.path, 1)
        path_row.addWidget(browse)
        form.addRow(label("脚本路径"), path_row)
        self.args = LineEdit()
        self.args.setText(it.get("script_arguments") or "")
        form.addRow(label("启动参数"), self.args)
        self.script_proc = LineEdit()
        self.script_proc.setText(it.get("script_process_name") or "")
        self.script_proc.setPlaceholderText("和任务管理器里的进程名完全一致，例如 BetterGI.exe")
        form.addRow(label("脚本进程名"), self.script_proc)
        self.game_proc = EditableComboBox()
        for proc, lab in chain_config.KNOWN_GAMES:
            self.game_proc.addItem(proc)
        self.game_proc.setText(it.get("game_process_name") or "")
        self.game_proc.setPlaceholderText("游戏本体的进程名，例如 YuanShen.exe")
        form.addRow(label("游戏进程名"), self.game_proc)
        self.check_done = ComboBox()
        for k, v in chain_config.CHECK_DONE.items():
            self.check_done.addItem(v, userData=k)
        self.check_done.setCurrentIndex(max(0, self.check_done.findData(it.get("check_done"))))
        form.addRow(label("什么时候算完成"), self.check_done)
        # Fluent 的 SpinBox 在深色蒙层对话框里不显示数字，改用只收整数的输入框
        self.timeout = LineEdit()
        self.timeout.setValidator(QIntValidator(1, 24 * 60, self.timeout))
        self.timeout.setText(str(max(1, round(int(it.get("run_timeout_seconds") or 3600) / 60))))
        self.timeout.setFixedWidth(120)
        t_row = QHBoxLayout()
        t_row.addWidget(self.timeout)
        t_row.addWidget(_muted(BodyLabel("分钟（超过就强制结束这一项）"), 170))
        t_row.addStretch()
        form.addRow(label("运行超时"), t_row)
        checks = QHBoxLayout()
        checks.setSpacing(24)
        self.kill_script = CheckBox("结束后关闭脚本")
        self.kill_script.setChecked(bool(it.get("kill_script_after_done")))
        self.kill_game = CheckBox("结束后关闭游戏")
        self.kill_game.setChecked(bool(it.get("kill_game_after_done")))
        self.enabled = CheckBox("启用")
        self.enabled.setChecked(bool(it.get("enabled", True)))
        for c in (self.kill_script, self.kill_game, self.enabled):
            checks.addWidget(c)
        checks.addStretch()
        form.addRow(label(""), checks)
        self.viewLayout.addLayout(form)
        self.err = CaptionLabel("")
        c = QColor(theme.STATUS["failed"][0])
        self.err.setTextColor(c, c)
        self.err.setWordWrap(True)
        self.err.hide()
        self.viewLayout.addWidget(self.err)
        self.yesButton.setText("保存")
        self.cancelButton.setText("取消")
        self._external = [self.args, self.script_proc, self.game_proc, self.check_done,
                          self.timeout, self.kill_script, self.kill_game]
        self._sync()

    def _sync(self):
        external = self.type.currentData() == "external"
        for w in self._external:
            w.setEnabled(external)

    def _browse(self):
        flt = "Python 脚本 (*.py)" if self.type.currentData() == "python" else "程序 (*.exe *.bat *.cmd);;所有文件 (*)"
        f, _ = QFileDialog.getOpenFileName(self, "选择脚本", os.path.dirname(self.path.text()) or "D:\\", flt)
        if f:
            self.path.setText(os.path.normpath(f))
            if self.type.currentData() == "external" and not self.script_proc.text():
                self.script_proc.setText(os.path.basename(f))

    def result_item(self) -> dict:
        it = dict(self.item)
        it.update(
            script_type=self.type.currentData(), display_name=self.name.text().strip(),
            script_path=self.path.text().strip().strip('"'), script_arguments=self.args.text().strip(),
            script_process_name=self.script_proc.text().strip(), game_process_name=self.game_proc.text().strip(),
            check_done=self.check_done.currentData(),
            run_timeout_seconds=max(1, int(self.timeout.text() or 0)) * 60 if self.timeout.text().isdigit() else 0,
            kill_script_after_done=self.kill_script.isChecked(), kill_game_after_done=self.kill_game.isChecked(),
            enabled=self.enabled.isChecked(),
        )
        if it["script_type"] == "python":
            it.update(check_done="", script_process_name="", game_process_name="",
                      kill_script_after_done=False, kill_game_after_done=False)
        return it

    def validate(self) -> bool:
        msg = chain_config.invalid_message(self.result_item())
        self.err.setText((msg + "（千机链会跳过不合法的项）") if msg else "")
        self.err.setVisible(bool(msg))
        return not msg
