"""界面自检：打开主窗口，等数据加载后把各页面与对话框截图到 data/ui_snapshots/。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from console import theme  # noqa: E402

OUT = ROOT / "data" / "ui_snapshots"
OUT.mkdir(parents=True, exist_ok=True)

app = QApplication(sys.argv)
theme.apply_theme()
app.setStyleSheet(theme.EXTRA_QSS)
from console.dialogs import DayDialog, EditDialog, StepDialog  # noqa: E402
from console.main_window import MainWindow  # noqa: E402
from dashboard import chain_config  # noqa: E402

win = MainWindow()
win.show()


def shot(name):
    # 云母材质由系统合成在窗口背后，widget.grab() 拿不到，只能截屏幕上窗口所在区域
    win.raise_()
    win.activateWindow()
    g = win.frameGeometry()
    win.screen().grabWindow(0, g.x(), g.y(), g.width(), g.height()).save(str(OUT / f"{name}.png"))
    print("saved", name, flush=True)


def seq(steps, delay=700):
    if not steps:
        app.quit()
        return
    fn = steps.pop(0)
    fn()
    QTimer.singleShot(delay, lambda: seq(steps, delay))


def start():
    if win.S is None:
        QTimer.singleShot(400, start)
        return
    card = next(c for c in win.S["cards"] if c["label"] == "异环")
    dlg = {}
    seq([
        lambda: shot("1_today"),
        lambda: win.switchTo(win.history),
        lambda: shot("2_history"),
        lambda: win.switchTo(win.chain),
        lambda: shot("3_chain"),
        lambda: win.switchTo(win.today),
        lambda: dlg.update(s=StepDialog(card["result"]["run_id"], card["result"]["step_index"], win)) or dlg["s"].show(),
        lambda: None,
        lambda: shot("4_step_timeline"),
        lambda: dlg["s"].seg.setCurrentItem("logs") or dlg["s"].stack.setCurrentIndex(1),
        lambda: shot("4_step_logs"),
        lambda: dlg["s"].seg.setCurrentItem("shots") or dlg["s"].stack.setCurrentIndex(2),
        lambda: shot("4_step_shots"),
        lambda: dlg["s"].close(),
        lambda: dlg.update(d=DayDialog(win.S["focus_day"], win)) or dlg["d"].show(),
        lambda: None,
        lambda: shot("5_day"),
        lambda: dlg["d"].close(),
        lambda: dlg.update(e=EditDialog(chain_config.load()[5], win)) or dlg["e"].show(),
        lambda: shot("6_edit"),
        lambda: dlg["e"].close(),
    ])


QTimer.singleShot(800, start)
QTimer.singleShot(60000, app.quit)
app.exec()
