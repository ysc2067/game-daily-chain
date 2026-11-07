"""千机链控制台入口。打包：见 build_exe.ps1。"""
import sys
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QIcon  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from console import theme  # noqa: E402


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
        out = sys.argv[sys.argv.index("--selftest") + 1]

        def check():
            if win.S is None:
                QTimer.singleShot(300, check)
                return
            def snap():
                # 云母材质由系统合成，只能截屏幕上窗口所在区域
                win.raise_()
                win.activateWindow()
                g = win.frameGeometry()
                win.screen().grabWindow(0, g.x(), g.y(), g.width(), g.height()).save(out)
                app.quit()

            QTimer.singleShot(800, snap)

        QTimer.singleShot(500, check)
        QTimer.singleShot(30000, app.quit)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
