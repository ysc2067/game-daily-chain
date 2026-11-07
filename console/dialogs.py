"""对话框：某次步骤的详情、某一天的运行记录、编辑/新增脚本。"""
from __future__ import annotations

import datetime as dt
import html
import os
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
                               QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from dashboard import chain_config, control, state

from . import theme
from .widgets import pill, run_bg

LEVEL_COLOR = {"good": theme.STATUS["success"][0], "bad": theme.STATUS["failed"][0], "info": theme.TEXT_2}


def day_label(date: str) -> str:
    d = dt.date.fromisoformat(date)
    diff = (dt.date.today() - d).days
    md = f"{d.month}月{d.day}日"
    return f"今天 · {md}" if diff == 0 else f"昨天 · {md}" if diff == 1 else md


def _section(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("section")
    lab.setContentsMargins(0, 12, 0, 4)
    return lab


class ClickLabel(QLabel):
    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.path = path
        self.setCursor(Qt.PointingHandCursor)

    def mouseReleaseEvent(self, e):
        os.startfile(self.path)


class StepDialog(QDialog):
    """某次运行中某个步骤的详情。"""

    def __init__(self, run_id: str, index: int, parent=None):
        super().__init__(parent)
        self.run_id, self.index = run_id, index
        self.setWindowTitle("运行详情")
        self.resize(820, 700)
        self.data = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 18, 22, 18)
        head = QHBoxLayout()
        self.title = QLabel()
        self.title.setObjectName("h1")
        self.status = QLabel()
        head.addWidget(self.title)
        head.addWidget(self.status)
        head.addStretch()
        self.btn_run = QPushButton("▶  单独运行这一项")
        self.btn_run.clicked.connect(self.run_single)
        head.addWidget(self.btn_run)
        outer.addLayout(head)
        self.info = QLabel()
        self.info.setObjectName("sub")
        self.info.setWordWrap(True)
        self.info.setTextFormat(Qt.RichText)
        outer.addWidget(self.info)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        self.body = QVBoxLayout(body)
        self.body.setContentsMargins(0, 0, 6, 0)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        self.timeline = QLabel()
        self.timeline.setTextFormat(Qt.RichText)
        self.timeline.setWordWrap(True)
        self.timeline.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.shots_row = QHBoxLayout()
        self.shots_box = QWidget()
        self.shots_box.setLayout(self.shots_row)
        self.log_pick = QComboBox()
        self.log_pick.currentIndexChanged.connect(self._show_log)
        self.log_text = QPlainTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setMinimumHeight(280)
        self.log_text.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.btn_folder = QPushButton("打开日志所在文件夹")
        self.btn_folder.clicked.connect(self._open_folder)

        self.body.addWidget(_section("经过"))
        self.body.addWidget(self.timeline)
        self.shots_title = _section("失败截图（点击查看原图）")
        self.body.addWidget(self.shots_title)
        self.body.addWidget(self.shots_box)
        logs_head = QHBoxLayout()
        logs_head.addWidget(_section("工具日志"))
        logs_head.addStretch()
        logs_head.addWidget(self.btn_folder)
        self.body.addLayout(logs_head)
        self.body.addWidget(self.log_pick)
        self.body.addWidget(self.log_text, 1)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.load)
        self.load()

    def load(self):
        run_bg(lambda: state.step_detail(self.run_id, self.index), self.render,
               lambda msg: QMessageBox.warning(self, "读取失败", msg))

    def render(self, d: dict):
        first = self.data is None
        self.data = d
        self.title.setText(d["label"])
        self.status.setText(d["status_text"])
        self.status.setStyleSheet(theme.pill_style(d["status"]))
        bits = [day_label(d["date"]) + ("（单独运行）" if d["run_kind"] == "debug" else ""),
                f"{d['start']} – {d['end'] or '进行中'}，用时 {theme.fmt_duration(d['duration'])}"]
        if d["attempts"] > 1:
            bits.append(f"共尝试 {d['attempts']} 次")
        if d["stats"]:
            bits.append(d["stats"].replace("任务统计：", ""))
        info = "　·　".join(html.escape(b) for b in bits)
        if d["reason"]:
            info += f"<br><span style='color:{theme.STATUS[d['status']][0]}'>{html.escape(d['reason'])}</span>"
        self.info.setText(info)
        self.btn_run.setVisible(d["config_index"] is not None)

        rows = "".join(
            f"<tr><td style='color:{theme.TEXT_3};padding-right:14px'>{html.escape(e['time'])}</td>"
            f"<td style='color:{LEVEL_COLOR.get(e['level'], theme.TEXT_2)}'>{html.escape(e['text'])}</td></tr>"
            for e in d["events"])
        self.timeline.setText(f"<table cellspacing=3>{rows}</table>" if rows else "（无记录）")

        while self.shots_row.count():
            w = self.shots_row.takeAt(0).widget()
            if w:
                w.deleteLater()
        for s in d["screenshots"][:6]:
            lab = ClickLabel(s["path"])
            pm = QPixmap(s["path"])
            if not pm.isNull():
                lab.setPixmap(pm.scaled(QSize(240, 135), Qt.KeepAspectRatio, Qt.SmoothTransformation))
            lab.setToolTip(f"{s['time']}  {s['name']}")
            self.shots_row.addWidget(lab)
        self.shots_row.addStretch()
        has_shots = bool(d["screenshots"])
        self.shots_title.setVisible(has_shots)
        self.shots_box.setVisible(has_shots)

        keep = self.log_pick.currentIndex()
        self.log_pick.blockSignals(True)
        self.log_pick.clear()
        for log in d["logs"]:
            self.log_pick.addItem(f"{Path(log['file']).name}　（{len(log['lines'])} 行）　{log['file']}")
        self.log_pick.blockSignals(False)
        if d["logs"]:
            self.log_pick.setCurrentIndex(keep if 0 <= keep < len(d["logs"]) and not first else len(d["logs"]) - 1)
            self._show_log()
        else:
            self.log_text.setPlainText("（这个步骤没有对应的工具日志）")

        if d["status"] == "running" and not self.timer.isActive():
            self.timer.start(3000)
        elif d["status"] != "running":
            self.timer.stop()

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

    def run_single(self):
        d = self.data
        if QMessageBox.question(self, "单独运行", f"现在单独运行「{d['label']}」？") != QMessageBox.Yes:
            return
        try:
            QMessageBox.information(self, "单独运行", control.run_step(d["config_index"]))
            self.accept()
        except RuntimeError as e:
            QMessageBox.warning(self, "无法运行", str(e))


class DayDialog(QDialog):
    """某一天的全部运行记录与开跑前检查/更新记录。"""

    def __init__(self, date: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{day_label(date)} 的运行记录")
        self.resize(640, 640)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 18, 22, 18)
        title = QLabel(day_label(date))
        title.setObjectName("h1")
        outer.addWidget(title)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        self.lay = QVBoxLayout(body)
        self.lay.setContentsMargins(0, 6, 6, 0)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        run_bg(lambda: state.day_detail(date), self.render,
               lambda msg: QMessageBox.warning(self, "读取失败", msg))

    def render(self, d: dict):
        if not d["runs"]:
            self.lay.addWidget(QLabel("这天没有运行记录"))
        for r in reversed(d["runs"]):
            box = QFrame()
            box.setObjectName("panel")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(14, 10, 14, 10)
            kind = f"单独运行 {r['debug_target']}" if r["kind"] == "debug" else "完整运行"
            end = r["end"][:5] if r["end"] else "进行中"
            tail = "运行中" if r["running"] else ("" if r["finished"] else "未正常结束")
            head = QLabel(f"{r['start'][:5]} – {end}　{kind}　{tail}")
            head.setObjectName("sub")
            bl.addWidget(head)
            steps = [s for s in r["steps"] if s["status"] != "skipped"]
            if not steps:
                none = QLabel("这次运行没有执行任何步骤")
                none.setObjectName("muted")
                bl.addWidget(none)
            for s in steps:
                btn = QPushButton()
                btn.setObjectName("icon")
                btn.setCursor(Qt.PointingHandCursor)
                row = QHBoxLayout(btn)
                row.setContentsMargins(6, 2, 6, 2)
                row.addWidget(QLabel(s["label"]))
                row.addStretch()
                dur = QLabel(theme.fmt_duration(s["duration"]) if s["duration"] else "")
                dur.setObjectName("muted")
                row.addWidget(dur)
                row.addWidget(pill(s["status"], s["status_text"]))
                btn.setMinimumHeight(34)
                btn.clicked.connect(lambda _=False, rid=r["id"], i=s["step_index"]: StepDialog(rid, i, self).exec())
                bl.addWidget(btn)
            self.lay.addWidget(box)
        if d["maintenance"]:
            self.lay.addWidget(_section("开跑前检查与自动更新"))
            rows = "".join(
                f"<tr><td style='color:{theme.TEXT_3};padding-right:12px'>{html.escape(e['time'])}</td>"
                f"<td>{html.escape(e['text'])}</td></tr>" for e in d["maintenance"])
            lab = QLabel(f"<table cellspacing=3>{rows}</table>")
            lab.setTextFormat(Qt.RichText)
            lab.setWordWrap(True)
            self.lay.addWidget(lab)
        self.lay.addStretch()


class EditDialog(QDialog):
    """编辑或新增脚本链中的一项，字段与千机链配置一致。"""

    def __init__(self, item: dict | None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("编辑脚本" if item else "新增脚本")
        self.resize(620, 0)
        self.item = dict(chain_config.DEFAULT_ITEM, **(item or {}))
        it = self.item
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)

        self.type = QComboBox()
        self.type.addItem("外部程序（游戏脚本）", "external")
        self.type.addItem("Python 脚本（在调度器内执行）", "python")
        self.type.setCurrentIndex(1 if it["script_type"] == "python" else 0)
        self.type.currentIndexChanged.connect(self._sync)
        form.addRow("类型", self.type)

        self.name = QLineEdit(it.get("display_name") or "")
        self.name.setPlaceholderText("留空则显示游戏名或文件名")
        form.addRow("显示名称", self.name)

        path_row = QHBoxLayout()
        self.path = QLineEdit(it.get("script_path") or "")
        browse = QPushButton("浏览…")
        browse.clicked.connect(self._browse)
        path_row.addWidget(self.path, 1)
        path_row.addWidget(browse)
        form.addRow("脚本路径", path_row)

        self.args = QLineEdit(it.get("script_arguments") or "")
        form.addRow("启动参数", self.args)

        self.script_proc = QLineEdit(it.get("script_process_name") or "")
        self.script_proc.setPlaceholderText("例如 BetterGI.exe，必须和任务管理器里的进程名完全一致")
        form.addRow("脚本进程名", self.script_proc)

        self.game_proc = QComboBox()
        self.game_proc.setEditable(True)
        for proc, label in chain_config.KNOWN_GAMES:
            self.game_proc.addItem(f"{proc}", proc)
        self.game_proc.setCurrentText(it.get("game_process_name") or "")
        self.game_proc.lineEdit().setPlaceholderText("游戏本体的进程名，例如 YuanShen.exe")
        form.addRow("游戏进程名", self.game_proc)

        self.check_done = QComboBox()
        for k, v in chain_config.CHECK_DONE.items():
            self.check_done.addItem(v, k)
        idx = self.check_done.findData(it.get("check_done"))
        self.check_done.setCurrentIndex(max(0, idx))
        form.addRow("什么时候算完成", self.check_done)

        self.timeout = QSpinBox()
        self.timeout.setRange(1, 24 * 60)
        self.timeout.setSuffix(" 分钟")
        self.timeout.setValue(max(1, round(int(it.get("run_timeout_seconds") or 3600) / 60)))
        form.addRow("运行超时", self.timeout)

        checks = QHBoxLayout()
        self.kill_script = QCheckBox("结束后关闭脚本")
        self.kill_script.setChecked(bool(it.get("kill_script_after_done")))
        self.kill_game = QCheckBox("结束后关闭游戏")
        self.kill_game.setChecked(bool(it.get("kill_game_after_done")))
        self.enabled = QCheckBox("启用")
        self.enabled.setChecked(bool(it.get("enabled", True)))
        for c in (self.kill_script, self.kill_game, self.enabled):
            checks.addWidget(c)
        checks.addStretch()
        form.addRow("", checks)

        self.err = QLabel()
        self.err.setStyleSheet(f"color: {theme.STATUS['failed'][0]};")
        self.err.setWordWrap(True)

        btns = QHBoxLayout()
        btns.addStretch()
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("保存")
        ok.setObjectName("primary")
        ok.clicked.connect(self._accept)
        btns.addWidget(cancel)
        btns.addWidget(ok)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 20)
        outer.addLayout(form)
        outer.addWidget(self.err)
        outer.addLayout(btns)
        self._external_widgets = [self.args, self.script_proc, self.game_proc, self.check_done,
                                  self.timeout, self.kill_script, self.kill_game]
        self._sync()

    def _sync(self):
        external = self.type.currentData() == "external"
        for w in self._external_widgets:
            w.setEnabled(external)

    def _browse(self):
        flt = "Python 脚本 (*.py)" if self.type.currentData() == "python" else "程序 (*.exe *.bat *.cmd);;所有文件 (*)"
        start = os.path.dirname(self.path.text()) or "D:\\"
        f, _ = QFileDialog.getOpenFileName(self, "选择脚本", start, flt)
        if f:
            self.path.setText(os.path.normpath(f))
            if self.type.currentData() == "external" and not self.script_proc.text():
                self.script_proc.setText(os.path.basename(f))

    def result_item(self) -> dict:
        it = dict(self.item)
        it.update(
            script_type=self.type.currentData(),
            display_name=self.name.text().strip(),
            script_path=self.path.text().strip().strip('"'),
            script_arguments=self.args.text().strip(),
            script_process_name=self.script_proc.text().strip(),
            game_process_name=self.game_proc.currentText().strip(),
            check_done=self.check_done.currentData(),
            run_timeout_seconds=self.timeout.value() * 60,
            kill_script_after_done=self.kill_script.isChecked(),
            kill_game_after_done=self.kill_game.isChecked(),
            enabled=self.enabled.isChecked(),
        )
        if it["script_type"] == "python":
            it.update(check_done="", script_process_name="", game_process_name="",
                      kill_script_after_done=False, kill_game_after_done=False)
        return it

    def _accept(self):
        msg = chain_config.invalid_message(self.result_item())
        if msg:
            self.err.setText(msg + "（千机链会跳过不合法的项）")
            return
        self.accept()
