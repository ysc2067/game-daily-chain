"""控制台依赖的所有外部路径，集中在这里。各工具/游戏的位置读仓库根目录 machine.json。"""
import json
import sys
from pathlib import Path


def _find_root() -> Path:
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parent.parent
    # 打包后 __file__ 在临时解压目录里；exe 放在 <仓库>\dist 下，数据仍放仓库目录
    here = Path(sys.executable).resolve().parent.parent
    if (here / "machine.json").exists() or (here / "machine.example.json").exists():
        return here
    return Path(r"D:\script-chain-dashboard")


ROOT = _find_root()


def _load_machine() -> dict:
    for name in ("machine.json", "machine.example.json"):
        p = ROOT / name
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}
    return {}


_MACHINE = _load_machine()


def _m(key: str, default: str) -> str:
    return _MACHINE.get(key) or default


CHAINER_DIR = Path(_m("CHAINER", r"D:\download\OneDragon-ScriptChainer-v1.3.0"))
_BGI = _m("BGI", r"D:\BetterGI")
_ZZZ = _m("ZZZ_OD", r"D:\ZZZ-OD")
_M7 = _m("M7", r"D:\download\March7thAssistant_full\March7thAssistant_full")
_MAB = _m("MAB", r"D:\download\Maa_bbb-win-x86_64-v1.13.4")
_OK_WW = _m("OK_WW", r"D:\ok-ww")
_OK_NTE = _m("OK_NTE", r"D:\ok-nte")
_MHY = _m("GAME_MIHOYO", r"D:\miHoYo Launcher\games")
_WW = _m("GAME_WW", r"D:\Wuthering Waves")
_NTE = _m("GAME_NTE", r"D:\Neverness To Everness")

DATA_DIR = ROOT / "data"
STATIC_DIR = ROOT / "static"
CONFIG_BACKUP_DIR = ROOT / "config_backups"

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
# current 为当天正在写的日志，rotated 为轮转后的历史日志）、截图来源（目录 + 文件名通配，不递归）
GAMES = {
    "YuanShen.exe": {
        "label": "原神", "tool": "BetterGI",
        "icon_exe": _MHY + r"\Genshin Impact Game\YuanShen.exe",
        "logs": [{"current": _BGI + r"\log\better-genshin-impact{ymd}.log"},
                 {"current": _BGI + r"\automation\bgi_retry.log"}],
        # bgi_retry.py 卡住 / 超时时保存的截图
        "shots": [{"dir": _BGI + r"\automation", "glob": "*.png"}],
    },
    "ZenlessZoneZero.exe": {
        "label": "绝区零", "tool": "ZZZ-OD",
        "icon_exe": _MHY + r"\ZenlessZoneZero Game\ZenlessZoneZero.exe",
        "logs": [{"current": _ZZZ + r"\.log\log.txt", "rotated": _ZZZ + r"\.log\log.txt.{date}"}],
    },
    "StarRail.exe": {
        "label": "星穹铁道", "tool": "三月七",
        "icon_exe": _MHY + r"\Star Rail Game\StarRail.exe",
        "logs": [{"current": _M7 + r"\userdata\logs\{date}.log"}],
    },
    "Client-Win64-Shipping.exe": {
        "label": "鸣潮", "tool": "ok-ww",
        "icon_exe": _WW + r"\Wuthering Waves Game\Wuthering Waves.exe",
        "logs": [
            {"current": _OK_WW + r"\automation\daily_retry.log"},
            {"current": _OK_WW + r"\data\apps\ok-ww\working\logs\ok-script.log",
             "rotated": _OK_WW + r"\data\apps\ok-ww\working\logs\ok-script.{date}.log"},
        ],
        "shots": [{"dir": _OK_WW + r"\data\apps\ok-ww\working\screenshots", "glob": "*.png"},
                  # daily_retry.py 检测到停服维护时保存的截图
                  {"dir": _OK_WW + r"\automation", "glob": "*.jpg"}],
    },
    "HTGame.exe": {
        "label": "异环", "tool": "ok-nte",
        "icon_exe": _NTE + r"\NTELauncher\NTEGame.exe",
        "logs": [
            {"current": _OK_NTE + r"\automation\daily_retry.log"},
            {"current": _OK_NTE + r"\data\apps\ok-nte\working\logs\ok-script.log",
             "rotated": _OK_NTE + r"\data\apps\ok-nte\working\logs\ok-script.{date}.log"},
        ],
        "shots": [{"dir": _OK_NTE + r"\data\apps\ok-nte\working\screenshots", "glob": "*.png"},
                  {"dir": _OK_NTE + r"\automation", "glob": "*.jpg"}],
    },
    "BH3.exe": {
        "label": "崩坏3", "tool": "mab",
        "icon_exe": _MHY + r"\Honkai Impact 3rd Game\BH3.exe",
        "logs": [{"current": _MAB + r"\debug\gui.log",
                  "rotated": _MAB + r"\debug\gui.log.{date}"}],
    },
}

# 只允许读这些目录下的图片（即各游戏的截图来源目录）
ALLOWED_FILE_DIRS = [Path(src["dir"]) for g in GAMES.values() for src in g.get("shots", [])]
