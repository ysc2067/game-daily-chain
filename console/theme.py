"""控制台视觉规范：Fluent 深色 + 云母底，状态色、字号与通用格式化。

参考：本机的绝区零一条龙（ZZZ-OD）、三月七、MFW 都基于 PySide6-Fluent-Widgets，
控制台沿用同一套组件与 Windows 11 Fluent 设计语言，保持一致的观感。
"""
from qfluentwidgets import Theme, setTheme, setThemeColor

ACCENT = "#3fc6e8"          # 沿用原千机链配置器的青色
TEXT_2 = "rgba(255,255,255,0.72)"
TEXT_3 = "rgba(255,255,255,0.50)"
LINE = "rgba(255,255,255,0.08)"

# 状态 -> (文字色, 半透明底色, 实心色)
STATUS = {
    "success": ("#7fdc8a", "rgba(108,203,95,0.16)", "#5fb85a"),
    "partial": ("#f7c46c", "rgba(247,185,85,0.16)", "#e0a43c"),
    "failed": ("#ff9ba5", "rgba(255,99,115,0.16)", "#e5606e"),
    "timeout": ("#ff9ba5", "rgba(255,99,115,0.16)", "#e5606e"),
    "interrupted": ("#ff9ba5", "rgba(255,99,115,0.13)", "#c9566a"),
    "running": ("#8fdcf2", "rgba(63,198,232,0.18)", ACCENT),
    "waiting": ("rgba(255,255,255,0.70)", "rgba(255,255,255,0.07)", "#5a5f68"),
    "skipped": ("rgba(255,255,255,0.55)", "rgba(255,255,255,0.05)", "#4a4f57"),
    "none": ("rgba(255,255,255,0.45)", "rgba(255,255,255,0.04)", "rgba(255,255,255,0.06)"),
}

# 自定义部件补充样式（Fluent 组件自身样式由库负责）
EXTRA_QSS = f"""
QLabel#pill {{ border-radius: 11px; padding: 2px 10px; font-size: 12px; font-weight: 600; }}
QPlainTextEdit#log {{ font-family: "Cascadia Mono", Consolas, monospace; font-size: 12px; }}
"""


def apply_theme():
    setTheme(Theme.DARK)
    setThemeColor(ACCENT)


def pill_qss(status: str) -> str:
    fg, bg, _ = STATUS.get(status, STATUS["none"])
    return (f"QLabel#pill {{ background: {bg}; color: {fg}; border-radius: 11px; padding: 0 12px;"
            f" font-size: 12px; font-weight: 600; min-height: 22px; max-height: 22px; }}")


def fmt_duration(sec: int) -> str:
    sec = int(round(sec or 0))
    if sec < 60:
        return f"{sec} 秒"
    m, s = divmod(sec, 60)
    if m < 60:
        return f"{m} 分 {s} 秒" if s else f"{m} 分"
    h, m = divmod(m, 60)
    return f"{h} 小时 {m} 分"
