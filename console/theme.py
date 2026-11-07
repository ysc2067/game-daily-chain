"""控制台的配色与样式（深色，沿用原配置器的青色强调色）。"""

BG = "#1e2025"
PANEL = "#272a30"
PANEL_HOVER = "#2e3238"
PANEL_2 = "#32363d"
LINE = "#363a42"
TEXT = "#e8eaee"
TEXT_2 = "#a3abb7"
TEXT_3 = "#717a86"
ACCENT = "#3dd6f5"
ACCENT_TEXT = "#0d1b20"

STATUS = {  # 状态 -> (文字色, 背景色, 实心色)
    "success": ("#5fd38d", "#1b3326", "#3fb872"),
    "partial": ("#f0b453", "#3a2d14", "#d99a2b"),
    "failed": ("#f27c7c", "#3d1f22", "#e05555"),
    "timeout": ("#f27c7c", "#3d1f22", "#e05555"),
    "interrupted": ("#f27c7c", "#3d1f22", "#c25050"),
    "running": ("#6cb8ff", "#1b2c42", "#3d8fe6"),
    "waiting": ("#a3abb7", "#30343b", "#454a53"),
    "skipped": ("#8a929e", "#2c3036", "#454a53"),
    "none": ("#717a86", "#262a30", "#2b2f36"),
}

QSS = f"""
* {{ font-family: "Microsoft YaHei UI", "Segoe UI"; color: {TEXT}; }}
QMainWindow, QDialog, #root {{ background: {BG}; }}
QLabel {{ background: transparent; }}
QLabel#h1 {{ font-size: 22px; font-weight: 600; }}
QLabel#sub {{ color: {TEXT_2}; font-size: 13px; }}
QLabel#muted {{ color: {TEXT_3}; font-size: 12px; }}
QLabel#section {{ font-size: 14px; font-weight: 600; color: {TEXT_2}; }}
QFrame#panel {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 10px; }}
QFrame#card {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 10px; }}
QFrame#card:hover {{ background: {PANEL_HOVER}; border-color: #4a505a; }}
QFrame#cardRunning {{ background: {PANEL}; border: 1px solid #3d8fe6; border-radius: 10px; }}
QFrame#row {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 8px; }}
QFrame#row:hover {{ background: {PANEL_HOVER}; }}
QPushButton {{ background: {PANEL_2}; border: 1px solid #424751; border-radius: 6px; padding: 6px 14px; font-size: 13px; }}
QPushButton:hover {{ background: #3b4048; }}
QPushButton:pressed {{ background: #2c3037; }}
QPushButton:disabled {{ color: {TEXT_3}; background: {PANEL}; }}
QPushButton#primary {{ background: {ACCENT}; color: {ACCENT_TEXT}; border: none; font-weight: 600; }}
QPushButton#primary:hover {{ background: #6fe2f8; }}
QPushButton#danger {{ background: transparent; color: #f27c7c; border: 1px solid #e05555; }}
QPushButton#danger:hover {{ background: #3d1f22; }}
QPushButton#icon {{ background: transparent; border: none; padding: 4px 6px; font-size: 15px; color: {TEXT_2}; }}
QPushButton#icon:hover {{ background: {PANEL_2}; color: {TEXT}; border-radius: 6px; }}
QPushButton#tab {{ background: transparent; border: none; border-bottom: 2px solid transparent; border-radius: 0;
                   padding: 8px 4px; margin-right: 18px; font-size: 14px; color: {TEXT_2}; }}
QPushButton#tab:checked {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; font-weight: 600; }}
QPushButton#tab:hover {{ color: {TEXT}; }}
QCheckBox, QRadioButton {{ spacing: 8px; background: transparent; margin-right: 14px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid #5a606b; border-radius: 4px; background: #1a1c20; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QCheckBox::indicator:disabled {{ background: {PANEL}; border-color: {LINE}; }}
QLineEdit, QSpinBox, QComboBox, QPlainTextEdit {{ background: #1a1c20; border: 1px solid #424751; border-radius: 6px;
    padding: 5px 8px; selection-background-color: #2b5f73; }}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QComboBox QAbstractItemView {{ background: {PANEL}; border: 1px solid {LINE}; selection-background-color: {PANEL_2}; }}
QPlainTextEdit {{ font-family: "Cascadia Mono", Consolas, monospace; font-size: 12px; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #464b55; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #464b55; border-radius: 4px; min-width: 30px; }}
QToolTip {{ background: {PANEL_2}; color: {TEXT}; border: 1px solid {LINE}; padding: 4px 6px; }}
QMessageBox {{ background: {BG}; }}
"""


def pill_style(status: str) -> str:
    fg, bg, _ = STATUS.get(status, STATUS["none"])
    return (f"background: {bg}; color: {fg}; border-radius: 10px; padding: 2px 10px;"
            f" font-size: 12px; font-weight: 600;")


def fmt_duration(sec: int) -> str:
    sec = int(round(sec or 0))
    if sec < 60:
        return f"{sec} 秒"
    m, s = divmod(sec, 60)
    if m < 60:
        return f"{m} 分 {s} 秒" if s else f"{m} 分"
    h, m = divmod(m, 60)
    return f"{h} 小时 {m} 分"
