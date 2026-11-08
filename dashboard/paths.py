"""控制台依赖的所有外部路径，集中在这里。"""
import sys
from pathlib import Path

# 打包成 exe 后 __file__ 在临时解压目录里，数据仍固定放在项目目录
ROOT = Path(r"D:\script-chain-dashboard") if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
STATIC_DIR = ROOT / "static"
CONFIG_BACKUP_DIR = ROOT / "config_backups"

CHAINER_DIR = Path(r"D:\download\OneDragon-ScriptChainer-v1.3.0")
RUNNER_EXE = CHAINER_DIR / "OneDragon ScriptChainer Runner.exe"
RUNNER_PROCESS_NAME = "OneDragon ScriptChainer Runner.exe"
CHAIN_NAME = "01"
CHAIN_CONFIG = CHAINER_DIR / "config" / "script_chain" / f"{CHAIN_NAME}.yml"
LOG_DIR = CHAINER_DIR / ".log"
RUNNER_LOG_PREFIX = "script_chainer_runner.log"
MAINTENANCE_LOG = LOG_DIR / "chain_cleanup.log"
SCHEDULED_TASK = "启动"            # 每天 05:01 的完整运行（原有任务；异环 05:00 才刷新，2026-11-08 从 04:01 改来）
STEP_TASK = "千机链单独运行"        # 控制台"单独运行"用，读取 data/run_step_request.json
STOP_TASK = "千机链停止"            # 控制台非管理员身份时用它结束调度器进程树

# 各游戏：显示名、工具名、工具日志（{date} 为 YYYY-MM-DD，{ymd} 为 YYYYMMDD；
# current 为当天正在写的日志，rotated 为轮转后的历史日志）、截图目录
GAMES = {
    "YuanShen.exe": {
        "label": "原神", "tool": "BetterGI",
        "icon_exe": r"D:\miHoYo Launcher\games\Genshin Impact Game\YuanShen.exe",
        "logs": [{"current": r"D:\BetterGI\log\better-genshin-impact{ymd}.log"}],
    },
    "ZenlessZoneZero.exe": {
        "label": "绝区零", "tool": "ZZZ-OD",
        "icon_exe": r"D:\miHoYo Launcher\games\ZenlessZoneZero Game\ZenlessZoneZero.exe",
        "logs": [{"current": r"D:\ZZZ-OD\.log\log.txt", "rotated": r"D:\ZZZ-OD\.log\log.txt.{date}"}],
    },
    "StarRail.exe": {
        "label": "星穹铁道", "tool": "三月七",
        "icon_exe": r"D:\miHoYo Launcher\games\Star Rail Game\StarRail.exe",
        "logs": [{"current": r"D:\download\March7thAssistant_full\March7thAssistant_full\logs\{date}.log"}],
    },
    "Client-Win64-Shipping.exe": {
        "label": "鸣潮", "tool": "ok-ww",
        "icon_exe": r"D:\Wuthering Waves\Wuthering Waves Game\Wuthering Waves.exe",
        "logs": [
            {"current": r"D:\ok-ww\automation\daily_retry.log"},
            {"current": r"D:\ok-ww\data\apps\ok-ww\working\logs\ok-script.log",
             "rotated": r"D:\ok-ww\data\apps\ok-ww\working\logs\ok-script.{date}.log"},
        ],
        "screenshots": r"D:\ok-ww\data\apps\ok-ww\working\screenshots",
    },
    "HTGame.exe": {
        "label": "异环", "tool": "ok-nte",
        "icon_exe": r"D:\Neverness To Everness\NTELauncher\NTEGame.exe",
        "logs": [
            {"current": r"D:\ok-nte\automation\daily_retry.log"},
            {"current": r"D:\ok-nte\data\apps\ok-nte\working\logs\ok-script.log",
             "rotated": r"D:\ok-nte\data\apps\ok-nte\working\logs\ok-script.{date}.log"},
        ],
        "screenshots": r"D:\ok-nte\data\apps\ok-nte\working\screenshots",
    },
    "BH3.exe": {
        "label": "崩坏3", "tool": "mab",
        "icon_exe": r"D:\miHoYo Launcher\games\Honkai Impact 3rd Game\BH3.exe",
        "logs": [{"current": r"D:\download\Maa_bbb-win-x86_64-v1.13.4\debug\gui.log",
                  "rotated": r"D:\download\Maa_bbb-win-x86_64-v1.13.4\debug\gui.log.{date}"}],
    },
}

# /api/file 只允许读这些目录下的图片
ALLOWED_FILE_DIRS = [Path(g["screenshots"]) for g in GAMES.values() if "screenshots" in g]
