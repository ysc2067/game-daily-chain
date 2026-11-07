"""千机链控制台主窗口：Fluent 左侧导航 + 云母材质。"""
from __future__ import annotations

from PySide6.QtCore import QSize, QTimer
from PySide6.QtGui import QIcon
from qfluentwidgets import FluentIcon, InfoBar, InfoBarPosition, MSFluentWindow, NavigationItemPosition

from dashboard import chain_config, control, state

from .dialogs import DayDialog, EditDialog, StepDialog, confirm
from .pages import ChainPage, HistoryPage, TodayPage
from .widgets import run_bg


class MainWindow(MSFluentWindow):
    def __init__(self, icon: QIcon | None = None):
        super().__init__()
        self.setWindowTitle("千机链控制台")
        if icon:
            self.setWindowIcon(icon)
        self.resize(1240, 860)
        self.setMinimumSize(QSize(1000, 680))
        self.S: dict | None = None
        self.loading = False

        self.today = TodayPage(self)
        self.history = HistoryPage(self)
        self.chain = ChainPage(self)
        self.addSubInterface(self.today, FluentIcon.HOME, "今天")
        self.addSubInterface(self.history, FluentIcon.HISTORY, "历史")
        self.addSubInterface(self.chain, FluentIcon.LIBRARY, "脚本链")
        self.navigationInterface.addItem("refresh", FluentIcon.SYNC, "刷新", onClick=self.refresh,
                                         selectable=False, position=NavigationItemPosition.BOTTOM)
        self.setMicaEffectEnabled(True)

        self.today.refresh.connect(self.refresh)
        self.today.run_all.connect(self.run_all)
        self.today.stop.connect(self.stop)
        self.today.open_step.connect(self.open_step)
        self.history.open_day.connect(self.open_day)
        self.chain.changed.connect(self._chain_changed)
        self.chain.run_item.connect(self.run_item)
        self.chain.edit_item.connect(self.edit_item)
        self.chain.delete_item.connect(self.delete_item)
        self.chain.add_item.connect(self.add_item)

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        self.refresh()
        self.load_chain()

    # ---------------- 数据 ----------------
    def refresh(self):
        if self.loading:
            return
        self.loading = True
        run_bg(state.build_state, self._on_state, self._on_error)

    def _on_error(self, msg):
        self.loading = False
        self.toast("读取运行记录失败", msg, error=True)
        self.timer.start(20000)

    def _on_state(self, S):
        self.loading = False
        self.S = S
        self.today.render(S)
        self.history.render(S)
        self.timer.start(3000 if S["runner_alive"] else 15000)

    def load_chain(self):
        try:
            self.chain.render(chain_config.load())
        except Exception as e:  # noqa: BLE001
            self.toast("读取脚本链失败", str(e), error=True)

    def _chain_changed(self):
        self.load_chain()
        self.refresh()
        self.toast("已保存", "脚本链配置已更新（原配置已自动备份）")

    def toast(self, title, content, error=False):
        (InfoBar.error if error else InfoBar.success)(
            title, content, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=4000 if error else 2500)

    # ---------------- 运行控制 ----------------
    def _do(self, fn, done_title):
        run_bg(fn, lambda msg: (self.toast(done_title, msg), QTimer.singleShot(2000, self.refresh)),
               lambda msg: self.toast("操作失败", msg, error=True))

    def run_all(self):
        if confirm(self, "运行全部", "现在依次运行脚本链里的全部日常？", "开始运行"):
            self._do(control.run_all, "已开始")

    def stop(self):
        if confirm(self, "停止运行", "停止正在运行的日常？正在进行的游戏和脚本会被直接关闭。", "停止"):
            self._do(control.stop, "已停止")

    def run_item(self, i):
        label = chain_config.step_label(chain_config.load()[i])
        if confirm(self, "单独运行", f"现在单独运行「{label}」？", "开始运行"):
            self._do(lambda: control.run_step(i), "已开始")

    # ---------------- 对话框 ----------------
    def open_step(self, run_id, idx):
        dlg = StepDialog(run_id, idx, self)
        if dlg.exec() and dlg.data and dlg.data["config_index"] is not None:
            self.run_item(dlg.data["config_index"])
        self.refresh()

    def open_day(self, date):
        dlg = DayDialog(date, self)
        if dlg.exec() and dlg.selected:
            self.open_step(*dlg.selected)

    def edit_item(self, i):
        items = chain_config.load()
        dlg = EditDialog(items[i], self)
        if dlg.exec():
            items[i] = dlg.result_item()
            chain_config.save_items(items)
            self._chain_changed()

    def add_item(self):
        dlg = EditDialog(None, self)
        if dlg.exec():
            items = chain_config.load()
            items.append(dlg.result_item())
            chain_config.save_items(items)
            self._chain_changed()

    def delete_item(self, i):
        items = chain_config.load()
        label = chain_config.step_label(items[i])
        if confirm(self, "删除脚本", f"从脚本链中删除「{label}」？原配置会自动备份。", "删除"):
            items.pop(i)
            chain_config.save_items(items)
            self._chain_changed()
