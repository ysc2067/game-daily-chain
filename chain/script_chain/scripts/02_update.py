# 千机链第②步：开跑前检查并更新脚本。由千机链以 "Python 脚本" 类型在调度器进程内执行，
# 此时第①步已经结束了所有游戏和脚本进程，替换文件不会冲突。
#
# - 鸣潮 ok-ww / 异环 ok-nte：链里绕过了它们的启动器，不会自更新，用 ok_auto_update.py
#   更新（冒烟测试通过才替换，首跑失败自动回滚）。
# - 星铁 三月七：命令行模式只提示新版本不安装，这里调用它自带的 March7th Updater.exe。
# - 绝区零 ZZZ-OD、崩坏3 mab：启动时自己会先更新再运行，不用在这里处理。
# - 原神 BetterGI：没有可无人值守运行的更新程序，需手动更新。
# 任何更新失败都只记日志、继续用旧版本，不影响当天日常。
import datetime
import json
import os
import runpy
import shutil
import subprocess
import time
import urllib.request

import psutil

SCRIPTS = r"D:\download\OneDragon-ScriptChainer-v1.3.0\config\script_chain\scripts"
LOG = r"D:\download\OneDragon-ScriptChainer-v1.3.0\.log\chain_cleanup.log"

M7_DIR = r"D:\download\March7thAssistant_full\March7thAssistant_full"
M7_UPDATER = os.path.join(M7_DIR, "March7th Updater.exe")
M7_VERSION = os.path.join(M7_DIR, "assets", "config", "version.txt")
M7_TIMEOUT = 20 * 60          # 正常约 2 分钟
M7_INSTALL_GRACE = 15 * 60    # 正在覆盖文件时不能强杀，最多再多等这么久


def say(msg):
    print(msg)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


# ---------------- 鸣潮 / 异环 ----------------
def update_ok_apps():
    mod = runpy.run_path(os.path.join(SCRIPTS, "ok_auto_update.py"))
    mod["update_all"](say)


def heal_daily_exes():
    """ok 的 python 目录被更新或重装后，补回链里用的改名 pythonw。"""
    # bgi-daily.exe：原神包装器 bgi_retry.py 借用 ok-ww 的 python（2026-11-09 加）
    for app, exe_name in (("ok-ww", "ok-ww-daily.exe"), ("ok-nte", "ok-nte-daily.exe"), ("ok-ww", "bgi-daily.exe")):
        py = rf"D:\{app}\data\apps\{app}\python"
        src = os.path.join(py, "pythonw.exe")
        dst = os.path.join(py, exe_name)
        try:
            if os.path.exists(src) and (
                not os.path.exists(dst) or os.path.getsize(src) != os.path.getsize(dst)
            ):
                shutil.copy2(src, dst)
                say(f"已重新生成 {dst}")
        except OSError as e:
            say(f"生成 {dst} 失败: {e}")


# ---------------- 星铁 三月七 ----------------
def _m7_say(msg):
    say("[三月七 自动更新] " + msg)


def _m7_version():
    try:
        with open(M7_VERSION, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _m7_latest():
    req = urllib.request.Request(
        "https://api.github.com/repos/moesnow/March7thAssistant/releases/latest",
        headers={"User-Agent": "script-chain-updater", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r).get("tag_name", "")


def _m7_kill_apps():
    names = {"march7th assistant.exe", "march7th launcher.exe", "m7a.exe"}
    for p in psutil.process_iter(["pid", "name"]):
        if (p.info["name"] or "").lower() in names:
            try:
                p.kill()
            except psutil.Error:
                pass


def _m7_new_log(path, offset):
    try:
        with open(path, "rb") as f:
            f.seek(offset)
            data = f.read()
        return data.decode("utf-8", "replace"), offset + len(data)
    except OSError:
        return "", offset


def update_march7th():
    current = _m7_version()
    try:
        latest = _m7_latest()
    except Exception as e:
        _m7_say(f"查询最新版本失败，跳过：{e}")
        return
    if not latest or latest == current:
        _m7_say(f"已是最新 {current}")
        return
    _m7_say(f"发现新版本 {current} -> {latest}，开始更新")
    _m7_kill_apps()

    log_path = os.path.join(M7_DIR, "logs", f"{datetime.date.today():%Y-%m-%d}.log")
    offset = os.path.getsize(log_path) if os.path.exists(log_path) else 0
    started = time.time()
    proc = subprocess.Popen([M7_UPDATER], cwd=M7_DIR)
    installing = False
    reason = ""
    while proc.poll() is None:
        time.sleep(3)
        text, offset = _m7_new_log(log_path, offset)
        if "开始覆盖安装" in text:
            installing = True
        if "覆盖完成" in text:
            installing = False
        if "更新过程出错" in text or "更新被文件占用阻止" in text:
            # 出错后更新程序会停在提示窗口等人点，不会再写文件
            reason = "更新程序报错"
            break
        elapsed = time.time() - started
        if elapsed > M7_TIMEOUT and (not installing or elapsed > M7_TIMEOUT + M7_INSTALL_GRACE):
            reason = "更新超时"
            break
    if proc.poll() is None:
        _m7_say(f"{reason}，结束更新程序")
        proc.kill()

    # 更新成功后会延迟拉起新版界面，持续 60 秒检查并关掉
    for _ in range(30):
        time.sleep(2)
        _m7_kill_apps()

    after = _m7_version()
    if after != current:
        _m7_say(f"已更新到 {after}，用时 {time.time() - started:.0f} 秒")
    else:
        _m7_say(f"更新未生效，继续使用 {after}")


for _name, _fn in (("鸣潮/异环", update_ok_apps), ("三月七", update_march7th)):
    try:
        _fn()
    except Exception as e:
        say(f"[{_name} 自动更新] 出错，继续使用当前版本：{type(e).__name__}: {e}")

# 必须放在 ok 更新之后：更新可能整体替换了 python 目录
heal_daily_exes()


# ---------------- 崩坏3 mab 补丁 ----------------
# 乐土商店新版本加了很多晋升勋章，列表变长；mab v1.13.17 的"尝试滑动"每次只滑一点、
# 最多 10 次，到不了要买的商品处，"乐土每周商店购买"每次失败（11-07 起）。上限改 60 后验证通过。
# mab 自动更新会覆盖资源文件，所以每天在这里检查并重新打补丁；作者改了结构就不再动它。
def patch_mab_elysia_shop():
    import re
    path = (r"D:\download\Maa_bbb-win-x86_64-v1.13.4\resource\base\pipeline"
            r"\商店\乐土商店\乐土商店.json")
    node = '"乐土每周商店-尝试滑动直到将将商品尽收入眼底"'
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        say(f"[崩坏3 补丁] 读取乐土商店配置失败：{e}")
        return
    i = text.find(node)
    if i < 0:
        say("[崩坏3 补丁] 没找到乐土商店滑动节点（作者可能已改结构），不打补丁")
        return
    j = text.find("}", i)  # 节点里没有嵌套对象，第一个右花括号即节点结尾
    block = text[i:j]
    m = re.search(r'"max_hit"\s*:\s*(\d+)', block)
    if not m:
        say("[崩坏3 补丁] 乐土商店滑动节点没有 max_hit，不打补丁")
        return
    if int(m.group(1)) >= 60:
        return  # 已打过补丁或作者已调大
    new_block = block[:m.start(1)] + "60" + block[m.end(1):]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text[:i] + new_block + text[j:])
    os.replace(tmp, path)
    say(f"[崩坏3 补丁] 乐土商店滑动次数 {m.group(1)} -> 60（mab 更新后被覆盖，已重新打上）")


try:
    patch_mab_elysia_shop()
except Exception as e:  # 补丁失败不影响跑日常
    say(f"[崩坏3 补丁] 出错：{type(e).__name__}: {e}")
