"""界面自检：打开主窗口，等数据加载后把各页面与对话框截图到 data/ui_snapshots/。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from console import theme  # noqa: E402
from console.dialogs import DayDialog, EditDialog, StepDialog  # noqa: E402
from console.main_window import MainWindow  # noqa: E402
from dashboard import chain_config  # noqa: E402

OUT = ROOT / "data" / "ui_snapshots"
OUT.mkdir(parents=True, exist_ok=True)

app = QApplication(sys.argv)
app.setStyleSheet(theme.QSS)
win = MainWindow()
win.show()
steps = []


def shot(widget, name):
    widget.grab().save(str(OUT / f"{name}.png"))
    print("saved", name, flush=True)


def after_load():
    if win.S is None:
        QTimer.singleShot(500, after_load)
        return
    shot(win, "1_today")
    win.tab_group.button(1).click()
    QTimer.singleShot(400, lambda: (shot(win, "2_history"), win.tab_group.button(2).click(),
                                    QTimer.singleShot(400, page3)))


def page3():
    shot(win, "3_chain")
    card = next(c for c in win.S["cards"] if c["label"] == "异环")
    dlg = StepDialog(card["result"]["run_id"], card["result"]["step_index"], win)
    dlg.show()
    QTimer.singleShot(2500, lambda: (shot(dlg, "4_step"), dlg.close(), day()))


def day():
    dlg = DayDialog(win.S["focus_day"], win)
    dlg.show()
    QTimer.singleShot(2000, lambda: (shot(dlg, "5_day"), dlg.close(), edit()))


def edit():
    dlg = EditDialog(chain_config.load()[5], win)
    dlg.show()
    QTimer.singleShot(500, lambda: (shot(dlg, "6_edit"), dlg.close(), app.quit()))


QTimer.singleShot(800, after_load)
QTimer.singleShot(30000, app.quit)
app.exec()
