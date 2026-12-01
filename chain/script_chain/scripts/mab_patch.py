"""崩坏3 mab 的乐土商店补丁，以及在 mab 运行期间守着补丁的小程序。

问题：乐土商店新版本加了很多晋升勋章，列表变长；mab 的节点
"乐土每周商店-尝试滑动直到将将商品尽收入眼底"每次只滑一点、最多 10 次（max_hit=10），
滑不到要买的商品，"乐土每周商店购买"每次失败（2026-11-07 起，v1.13.18 仍未修）。上限改 60 后正常。

难点：mab 每次启动先自动更新（热更新会删掉并重写整个 pipeline 目录），约 2 秒后才加载资源。
开跑前打的补丁会在这一步被覆盖（2026-11-10 实际发生：更新到 v1.13.18，当天该任务又失败）。
所以除了开跑前打一次，还要在 mab 运行期间盯着文件，被覆盖后立刻补回，赶在它加载资源之前。

顺带：守护进程同时盯 mab 的 debug 目录下的 gui.log。游戏停服维护（或需在启动器里更新）时 mab 会
一直刷"停服维护中"直到 30 分钟超时（2026-11-26 实际发生），持续 45 秒就直接结束 mab 和游戏，
链提前进入下一步；控制台据 mab 输出里的"停服维护中"把这一步标成失败。

用法：
    被 02_update.py / run_step_task.py 用 runpy 加载：patch(say)、spawn_watcher(wait_seconds)
    守护进程：mab-watch.exe -I mab_patch.py --watch [等待 mab 出现的秒数]
              （mab-watch.exe 是 ok-ww 的 pythonw 改名副本，02_update 的 heal_daily_exes 会补回）
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time

MAB_DIR = r"{{MAB}}"
PIPELINE = os.path.join(MAB_DIR, "resource", "base", "pipeline", "商店", "乐土商店", "乐土商店.json")
NODE = '"乐土每周商店-尝试滑动直到将将商品尽收入眼底"'
TARGET = 60
WATCH_EXE = r"{{OK_WW}}\data\apps\ok-ww\python\mab-watch.exe"
LOG = r"{{CHAINER}}\.log\chain_cleanup.log"
MAB_PROCESS = "mab.exe"
GAME_PROCESS = "BH3.exe"
GUI_LOG = os.path.join(MAB_DIR, "debug", "gui.log")
MAINT_MARK = "停服维护中".encode("utf-8")
MAINT_GRACE = 45  # 维护提示持续刷这么多秒才动手，避免偶发一行就杀
MAINT_GAP = 15    # 两次提示隔这么久就不算连续，重新计时（真维护时每秒刷几行）


def _log(msg: str) -> None:
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def patch(say=print, quiet_if_ok: bool = True) -> str:
    """把滑动上限改为 TARGET。返回 'ok'（已是目标值）/'patched'/'skip'（结构变了）/'retry'（文件暂不可读）。"""
    try:
        with open(PIPELINE, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return "retry"  # 更新过程中文件可能暂时不存在
    i = text.find(NODE)
    if i < 0:
        # 文件写到一半时也找不到节点；由调用方决定是否重试
        return "retry" if len(text) < 2000 else "skip"
    j = text.find("}", i)  # 节点里没有嵌套对象，第一个右花括号即节点结尾
    if j < 0:
        return "retry"
    block = text[i:j]
    m = re.search(r'"max_hit"\s*:\s*(\d+)', block)
    if not m:
        return "skip"
    if int(m.group(1)) >= TARGET:
        return "ok"
    new_block = block[:m.start(1)] + str(TARGET) + block[m.end(1):]
    tmp = PIPELINE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text[:i] + new_block + text[j:])
        os.replace(tmp, PIPELINE)
    except OSError:
        return "retry"
    say(f"[崩坏3 补丁] 乐土商店滑动次数 {m.group(1)} -> {TARGET}")
    return "patched"


def spawn_watcher(wait_seconds: int = 4 * 3600) -> bool:
    """启动守护进程（独立于调用者，不随调用者退出）。"""
    if not os.path.exists(WATCH_EXE):
        return False
    import psutil
    if any((p.info["name"] or "").lower() == "mab-watch.exe" for p in psutil.process_iter(["name"])):
        return True  # 已有守护进程在等 mab，不重复启动
    DETACHED = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED_PROCESS | NEW_PROCESS_GROUP | NO_WINDOW
    env = {k: v for k, v in os.environ.items()
           if k not in ("__PYVENV_LAUNCHER__", "VIRTUAL_ENV", "PYTHONHOME", "PYTHONPATH", "PYTHONEXECUTABLE")}
    subprocess.Popen([WATCH_EXE, "-I", SELF,
                      "--watch", str(int(wait_seconds))],
                     creationflags=DETACHED, close_fds=True, env=env,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


SELF = r"{{CHAINER}}\config\script_chain\scripts\mab_patch.py"


def _mab_running() -> bool:
    import psutil
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower() == MAB_PROCESS:
            return True
    return False


class MaintWatch:
    """跟踪 gui.log 新增内容，"停服维护中"持续刷 MAINT_GRACE 秒返回 True（只触发一次）。"""

    def __init__(self, path: str = GUI_LOG):
        self.path = path
        try:
            self.offset = os.path.getsize(path)  # 只看 mab 这次启动之后写的
        except OSError:
            self.offset = 0
        self.first = self.last = None
        self.fired = False

    def poll(self, now: float) -> bool:
        if self.fired:
            return False
        try:
            size = os.path.getsize(self.path)
            if size < self.offset:  # 日志被轮转
                self.offset = 0
            with open(self.path, "rb") as f:
                f.seek(self.offset)
                data = f.read()
            self.offset += len(data)
        except OSError:
            return False
        if MAINT_MARK in data:
            if self.last is None or now - self.last >= MAINT_GAP:
                self.first = now
            self.last = now
        if self.first is not None and self.last - self.first >= MAINT_GRACE:
            self.fired = True
            return True
        return False


def _kill_mab_and_game() -> None:
    import psutil
    targets = {MAB_PROCESS.lower(), GAME_PROCESS.lower()}
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower() in targets:
            try:
                p.kill()
            except psutil.Error:
                subprocess.run(["taskkill", "/f", "/pid", str(p.pid)], capture_output=True,
                               creationflags=0x08000000)


def watch(wait_seconds: int) -> None:
    """等 mab 出现；出现后每 0.1 秒看一次文件，被覆盖就补回；mab 退出 60 秒后结束。"""
    deadline = time.time() + wait_seconds
    seen = False
    gone_since = None
    last_sig = None
    last_proc_check = 0.0
    alive = False
    maint = None
    last_maint_check = 0.0
    while True:
        now = time.time()
        if maint and alive and now - last_maint_check >= 2:
            last_maint_check = now
            if maint.poll(now):
                _log("[崩坏3] 游戏停服维护中（或需要在启动器里更新），mab 一直进不去，已提前结束 mab 和游戏；"
                     "维护结束后请单独补跑")
                _kill_mab_and_game()
        if now - last_proc_check > (1.0 if seen else 2.0):
            alive = _mab_running()
            last_proc_check = now
            if alive:
                if not seen:
                    _log("[崩坏3 补丁] mab 已启动，开始守护乐土商店补丁")
                    maint = MaintWatch()
                seen, gone_since = True, None
            elif seen:
                gone_since = gone_since or now
                if now - gone_since > 60:
                    return
            elif now > deadline:
                return
        if not seen:
            time.sleep(1.0)
            continue
        try:
            st = os.stat(PIPELINE)
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            sig = None
        if sig != last_sig:
            r = patch(_log)
            if r == "retry":
                last_sig = None        # 文件还没写完/暂不存在，下一轮再试
            else:
                try:
                    st = os.stat(PIPELINE)
                    last_sig = (st.st_mtime_ns, st.st_size)
                except OSError:
                    last_sig = None
                if r == "skip":
                    _log("[崩坏3 补丁] 乐土商店滑动节点结构变了，不再打补丁")
        time.sleep(0.1)


if __name__ == "__main__":
    if "--watch" in sys.argv:
        i = sys.argv.index("--watch")
        secs = int(sys.argv[i + 1]) if len(sys.argv) > i + 1 else 4 * 3600
        try:
            watch(secs)
        except Exception as e:  # noqa: BLE001
            _log(f"[崩坏3 补丁] 守护进程出错：{type(e).__name__}: {e}")
    else:
        print(patch())
