"""千机链控制台入口。打包：见 build_exe.ps1。"""
import sys
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QIcon  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from console import theme  # noqa: E402


def schedule_selftest(win, app, out, later):
    def snap():
        try:
            win.raise_()
            win.activateWindow()
            g = win.frameGeometry()
            image = win.screen().grabWindow(0, g.x(), g.y(), g.width(), g.height())
            saved = image.save(out)
        except Exception:
            saved = False
        app.exit(0 if saved else 1)

    def check():
        if win.S is None:
            later(300, check)
        else:
            later(800, snap)

    later(30000, lambda: app.exit(1))
    later(500, check)


def main():
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("千机链控制台")
    theme.apply_theme()
    app.setStyleSheet(theme.EXTRA_QSS)
    from console.main_window import MainWindow

    icon_path = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "console" / "icon.ico"
    icon = QIcon(str(icon_path)) if icon_path.exists() else None
    if icon:
        app.setWindowIcon(icon)
    win = MainWindow(icon)
    win.show()
    if "--selftest" in sys.argv:  # 打包自检：数据加载完成后截图并退出
        from PySide6.QtCore import QTimer
        schedule_selftest(win, app, sys.argv[sys.argv.index("--selftest") + 1], QTimer.singleShot)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
