"""千机链控制台入口。打包：见 build_exe.ps1。"""
import sys
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtGui import QIcon  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from console import theme  # noqa: E402
from console.main_window import MainWindow  # noqa: E402


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("千机链控制台")
    app.setStyleSheet(theme.QSS)
    icon = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "console" / "icon.ico"
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    win = MainWindow()
    win.show()
    if "--selftest" in sys.argv:  # 打包自检：数据加载完成后截图并退出
        from PySide6.QtCore import QTimer
        out = sys.argv[sys.argv.index("--selftest") + 1]

        def check():
            if win.S is None:
                QTimer.singleShot(300, check)
                return
            win.grab().save(out)
            app.quit()

        QTimer.singleShot(500, check)
        QTimer.singleShot(30000, app.quit)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
