# 千机链开跑前清理：结束上一次（或手动游玩）残留的游戏、启动器和自动化工具进程。
# 由千机链以 "Python 脚本" 类型在调度器进程内执行。
# 原因：残留的游戏进程会让调度器直接判定"正在运行"，自动化工具接上一个
# 停在奇怪界面的游戏后会一直空等到超时（2026-11-07 原神即是如此）。
import os
import time

import psutil

KILL_NAMES = {
    # 游戏本体
    "yuanshen.exe", "zenlesszonezero.exe", "starrail.exe", "bh3.exe",
    # 自动化工具
    "bettergi.exe", "march7th assistant.exe", "march7th launcher.exe", "mab.exe",
    "ok-ww-daily.exe", "ok-nte-daily.exe", "bgi-daily.exe", "mab-watch.exe",
}
KILL_DIRS = [
    r"{{GAME_WW}}",            # 鸣潮游戏与启动器
    r"{{GAME_NTE}}",      # 异环游戏与启动器
    r"{{OK_WW}}\data\apps\ok-ww\python",
    r"{{OK_NTE}}\data\apps\ok-nte\python",
    r"{{ZZZ_OD}}\.venv",               # 绝区零一条龙的 python
]
KILL_EXES = [r"{{ZZZ_OD}}\OneDragon-Launcher.exe"]


def _norm(p):
    return os.path.normcase(os.path.abspath(p))


def _should_kill(info):
    name = (info.get("name") or "").lower()
    if name in KILL_NAMES:
        return True
    exe = info.get("exe")
    if not exe:
        return False
    exe = _norm(exe)
    if exe in {_norm(e) for e in KILL_EXES}:
        return True
    return any(exe.startswith(_norm(d) + os.sep) for d in KILL_DIRS)


_LOG = r"{{CHAINER}}\.log\chain_cleanup.log"


def say(msg):
    print(msg)
    try:
        with open(_LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


me = os.getpid()
victims = []
for proc in psutil.process_iter(["pid", "name", "exe"]):
    try:
        if proc.info["pid"] != me and _should_kill(proc.info):
            victims.append(proc)
    except psutil.Error:
        continue

if not victims:
    say("开跑前检查：没有残留的游戏或脚本进程")
else:
    say("开跑前清理残留进程：" + ", ".join(f"{p.info['name']}({p.info['pid']})" for p in victims))
    for proc in victims:
        try:
            proc.kill()
        except psutil.Error as e:
            say(f"结束进程失败 {proc.info['name']}({proc.info['pid']}): {e}")
    psutil.wait_procs(victims, timeout=10)
    time.sleep(5)

# 开跑前准备：系统静音 + 按 PageDown 隐藏 MSI Afterburner 性能监测（监测浮层会干扰识图）。
# 跑完不恢复声音（用户自己开）。实测静音不影响 ok-nte 按进程抓游戏声音判断闪避。
import runpy as _runpy
try:
    _pc = _runpy.run_path(r"{{CHAINER}}\config\script_chain\scripts\pc_prepare.py")
    _pc["prepare"](say)
    # 控制台打开了"跑时关闭 HDR"选项时：HDR 开着就关掉（HDR 下截图颜色变了，识图全挂，2026-11-15），
    # 链最后的收尾步骤再打开。放在分辨率检查前面：切 HDR 时显示模式会重设一次
    _pc["hdr_off_for_run"](say)
    # 关电脑蓝牙，断开手柄：手柄连着时星铁进手柄模式，三月七点不进"点击进入"（2026-11-20）。收尾步骤再打开
    _pc["bt_off_for_run"](say)
    # 桌面和各游戏保存的分辨率都确认为 3840x2160（2026-11-12 鸣潮被存成 2560x1600 后卡满超时）
    _pc["ensure_resolutions"](say)
    # 调度器控制台会压在游戏上面，独占全屏的游戏拿不到前台就黑屏（2026-11-12）
    _pc["minimize_console"](say)
except Exception as _e:
    say(f"开跑前准备失败（忽略，继续）：{_e!r}")
