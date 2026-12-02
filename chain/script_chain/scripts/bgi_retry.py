"""千机链调用的原神（BetterGI）日常包装器：卡在登录界面时截图留证、清理后重试。

背景（2026-11-09）：05:10 BetterGI 启动原神后，游戏停在"点击进入"登录界面，
BetterGI 一直等"进入主界面"，没有任何日志，直到千机链 60 分钟超时。白天单独重跑
1 分钟内就自动进了游戏，没能复现。所以不猜原因，改为兜底：

- 启动 `BetterGI.exe startOneDragon`，盯 BetterGI 当天日志；
- 出现"一条龙任务执行"即视为已进游戏；ENTER_LIMIT 内没进游戏 → 截屏留证 → 结束 BetterGI
  和原神 → 重试（最多 ATTEMPTS 次）；
- 原神或 BetterGI 退出即一轮结束（BetterGI 做完一条龙会关游戏）；BetterGI 没有非零退出、
  进过游戏且日志里有整轮结束记录才算成功；
- 单次运行有上限，防止中途卡死。

由千机链以外部脚本方式运行：用 ok-ww 的 pythonw 改名副本 bgi-daily.exe（进程名唯一），
参数 `-I <本文件>`。运行记录写 {{BGI|\\}}\\automation\\bgi_retry.log，截图同目录。
"""
from __future__ import annotations

import datetime
import os
import subprocess
import sys
import time
from pathlib import Path

import psutil

BGI_DIR = Path(r"{{BGI}}")
BGI_EXE = BGI_DIR / "BetterGI.exe"
BGI_ARGS = ["startOneDragon"]
GAME_NAME = "yuanshen.exe"
OUT_DIR = BGI_DIR / "automation"
RUN_LOG = OUT_DIR / "bgi_retry.log"

ENTERED_MARK = "一条龙任务执行"
FINISHED_MARK = "一条龙和配置组任务结束"
# 2026-11-15：至冬秘境门口的交互项变成"1. 进入 2. 称赞"，BetterGI 选不中秘境，三次"前往目标位置处超时"
# 后跳过自动秘境、照常走完一条龙并正常退出，树脂没花却报成功。开始过自动秘境就必须看到正常结束标记
# （树脂用完或轮次达标都会打这一句），否则这次运行算失败、重试一次。
DOMAIN_START = "自动秘境任务：执行"
DOMAIN_DONE = "结束自动秘境"
DOMAIN_TIMEOUT = "前往目标位置处超时"
# 2026-12-01：地脉花打到一半回血，被传送到须弥神像后没回到蒙德就接着走原路线，自动地脉花报错退出，
# 一条龙照常走完却报成功（11-17/19/29 也有同类失败）。出现失败标记就算这次运行失败；
# "领取奖励失败"可能是树脂用完或背包满了，重跑没用，只报失败、不重试。
LEYLINE_FAIL = "自动地脉花执行失败:"
LEYLINE_CLAIM_FAIL = "领取奖励失败"
ATTEMPTS = 2
ENTER_LIMIT = 6 * 60          # 启动后多久还没进游戏开始做任务就算卡住
ATTEMPT_LIMIT = 50 * 60       # 单次运行上限（平时 8 分钟左右）
POLL = 5


def log(msg: str) -> None:
    line = f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} [原神] {msg}"
    print(line, flush=True)
    try:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        with RUN_LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def bgi_log_path() -> Path:
    return BGI_DIR / "log" / f"better-genshin-impact{datetime.date.today():%Y%m%d}.log"


def read_new(path: Path, offset: int, final: bool = False) -> tuple[str, int]:
    """读新增日志。平时只取到最后一个换行，没写完的半行留到下次；final 时全取。

    暂时读不到时 offset 不能归零，否则下次会把当天更早那次运行的结束记录当成这次的。
    """
    try:
        if path.stat().st_size < offset:
            offset = 0
        with path.open("rb") as f:
            f.seek(offset)
            data = f.read()
    except OSError:
        return "", offset
    if not final:
        data = data[:data.rfind(b"\n") + 1]
    return data.decode("utf-8", errors="replace"), offset + len(data)


def procs(names: set[str]) -> list[psutil.Process]:
    out = []
    for p in psutil.process_iter(["pid", "name"]):
        if (p.info["name"] or "").lower() in names:
            out.append(p)
    return out


def cleanup(reason: str) -> None:
    victims = procs({"betterGI.exe".lower(), GAME_NAME})
    if victims:
        log(f"清理进程（{reason}）：" + ", ".join(f"{p.info['name']}({p.info['pid']})" for p in victims))
        for p in victims:
            try:
                p.kill()
            except psutil.Error:
                pass
        psutil.wait_procs(victims, timeout=15)
        time.sleep(3)


def screenshot(tag: str) -> None:
    """整屏截图留证（不依赖第三方库，用 PowerShell）。"""
    out = OUT_DIR / f"{datetime.datetime.now():%Y%m%d_%H%M%S}_{tag}.png"
    ps = (
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
        "$b=[System.Windows.Forms.SystemInformation]::VirtualScreen;"
        "$m=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
        "$g=[System.Drawing.Graphics]::FromImage($m);$g.CopyFromScreen($b.Left,$b.Top,0,0,$m.Size);"
        "$s=New-Object System.Drawing.Bitmap $m,([int]($b.Width/2)),([int]($b.Height/2));"
        f"$s.Save('{out}',[System.Drawing.Imaging.ImageFormat]::Png)"
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], timeout=30,
                       creationflags=0x08000000)
        log(f"已截屏：{out}")
    except Exception as e:  # noqa: BLE001
        log(f"截屏失败：{e!r}")


_PC = None
_front_logged = set()


def _load_pc():
    global _PC
    if _PC is None:
        import runpy
        _PC = runpy.run_path(str(Path(__file__).resolve().parent / "pc_prepare.py"))
    return _PC


def _ensure_resolution() -> None:
    """每轮启动前确认桌面和原神注册表分辨率为 3840x2160（2026-12-02：第 1 轮异常切 1024x768 会写进注册表，连累第 2 轮）。"""
    try:
        pc = _load_pc()
        pc["ensure_resolutions"](log)
    except Exception as e:  # noqa: BLE001
        log(f"检查分辨率出错（忽略）：{e!r}")


def _ensure_front(pids: set[int]) -> None:
    """借用 pc_prepare.bring_to_front；失败不影响主流程。"""
    try:
        pc = _load_pc()
        was_front = pc["_windows_of"](pids) and \
            __import__("ctypes").windll.user32.GetForegroundWindow() in pc["_windows_of"](pids)
        ok = pc["bring_to_front"](pids)
        if not was_front and "switched" not in _front_logged:
            log("原神窗口不在前台，已切到前台" if ok else "原神窗口不在前台，尝试切换失败")
            _front_logged.add("switched")
    except Exception as e:  # noqa: BLE001
        if "error" not in _front_logged:
            log(f"切换原神窗口到前台出错（忽略）：{e!r}")
            _front_logged.add("error")


def leyline_failure(line: str) -> str:
    """这一行是自动地脉花的失败记录就返回失败原因，否则返回空串。"""
    if LEYLINE_FAIL not in line:
        return ""
    return line.split(LEYLINE_FAIL, 1)[1].strip() or "原因不明"


def run_attempt(n: int) -> tuple[bool, bool]:
    """跑一次。返回（是否成功，失败后值不值得重试）。"""
    cleanup(f"第 {n} 次运行前")
    _ensure_resolution()
    path = bgi_log_path()
    offset = path.stat().st_size if path.exists() else 0
    log(f"第 {n} 次运行开始：{BGI_EXE} {' '.join(BGI_ARGS)}")
    child = subprocess.Popen([str(BGI_EXE), *BGI_ARGS], cwd=str(BGI_DIR))
    started = time.time()
    entered = False
    game_seen = False
    progress = ""
    domain_started = domain_done = False
    domain_timeouts = 0
    leyline_error = ""
    claim_failed = finished = False
    exited = False
    rc = None

    def consume_log(final=False):
        nonlocal path, offset, progress, domain_started, domain_done, domain_timeouts
        nonlocal leyline_error, claim_failed, finished
        today = bgi_log_path()
        rolled = today != path and today.exists()  # 跨过零点，BetterGI 换了新日志文件
        text, offset = read_new(path, offset, final or rolled)
        if rolled:
            path = today
            more, offset = read_new(path, 0, final)
            text += "\n" + more
        finished |= FINISHED_MARK in text
        for line in text.splitlines():
            if ENTERED_MARK in line:
                progress = line.strip()
            if DOMAIN_START in line:
                domain_started = True
            elif DOMAIN_DONE in line:
                domain_done = True
            elif DOMAIN_TIMEOUT in line and "七天神像" not in line:
                domain_timeouts += 1
            error = leyline_failure(line)
            if error:
                claim_failed |= LEYLINE_CLAIM_FAIL in error
                leyline_error = error

    while True:
        time.sleep(POLL)
        consume_log()
        if progress and not entered:
            entered = True
            log(f"已进入游戏开始做任务（用时 {(time.time() - started) / 60:.1f} 分钟）")
        game_procs = procs({GAME_NAME})
        game_alive = bool(game_procs)
        game_seen = game_seen or game_alive
        elapsed = time.time() - started
        # 进游戏前把原神窗口切到前台：独占全屏拿不到前台就黑屏，BetterGI 认不出登录界面（2026-11-12）
        if game_alive and not entered:
            _ensure_front({p.pid for p in game_procs})

        # 进游戏前原神可能自己重启，只有开始做任务后游戏消失才算一轮结束
        if child.poll() is not None or (entered and game_seen and not game_alive):
            time.sleep(2)  # 等 BetterGI 把最后的日志写完
            consume_log(final=True)
            rc = child.poll()
            exited = True
            reason = f"BetterGI 已退出 rc={rc}" if rc is not None else "原神已关闭"
            break
        if not entered and elapsed > ENTER_LIMIT:
            log(f"启动 {elapsed / 60:.0f} 分钟还没进游戏，判定卡住")
            screenshot("stuck_before_enter")
            reason = "没能进入游戏"
            break
        if elapsed > ATTEMPT_LIMIT:
            screenshot("attempt_timeout")
            reason = f"单次运行超过 {elapsed / 60:.0f} 分钟"
            break

    # 超时、没进游戏、非零退出：原因以这些为准；下面的秘境/地脉花问题只作补充
    abnormal = not exited or rc not in (None, 0)
    ok = not abnormal and bool(progress) and finished
    problems = []
    if domain_started and not domain_done:
        problems.append("自动秘境没打成（树脂没花）" + (f"，进秘境超时 {domain_timeouts} 次" if domain_timeouts else ""))
    retry = not claim_failed
    if leyline_error:
        problems.append(f"自动地脉花没打完（{leyline_error}）"
                        + ("" if retry else "；领取奖励失败，请检查树脂和背包，不重试"))
    if problems:  # 优先于结束记录：一条龙照常走完也算失败
        ok = False
        reason = "；".join([reason, *problems] if abnormal else problems)
    elif not abnormal and not ok:
        reason = "缺少本轮一条龙结束记录" if progress else "没有开始执行一条龙任务"
    cleanup("本次运行结束")
    if progress:
        log(f"最后进度：{progress.split(ENTERED_MARK, 1)[-1].strip(' :：')}")
    log(f"第 {n} 次运行{'成功' if ok else '失败'}：{reason}，用时 {(time.time() - started) / 60:.1f} 分钟")
    return ok, retry


def main() -> int:
    begin = time.time()
    ok = False
    for n in range(1, ATTEMPTS + 1):
        ok, retry = run_attempt(n)
        if ok or not retry:
            break
        if n < ATTEMPTS:
            time.sleep(10)
    log(f"结束：{'成功' if ok else '失败'}，总用时 {(time.time() - begin) / 60:.1f} 分钟")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
