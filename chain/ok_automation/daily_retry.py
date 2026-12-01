"""千机链调用的 OK 系列日常包装器：单次超时 + 失败自动重试。

千机链只会按进程名判断脚本是否结束，且失败不会重试。本脚本作为千机链的
"脚本进程"运行（用改名后的 pythonw：ok-ww-daily.exe / ok-nte-daily.exe），
内部启动 daily_bootstrap.py，并根据 ok 日志判断是否真正完成：

- 子进程正常退出（rc=0）且日志出现 "Successfully Executed Task" 才算成功；
- 子进程提前退出（如鸣潮更新后游戏重启导致 ok 退出）视为失败，清理后重试；
- 单次运行超时，或异环启动器长时间找不到"开始游戏"按钮，视为卡死，清理后重试；
- 异环启动器正在下载游戏更新时不判卡死，等下载完成后重启启动器再试；
- 游戏停服维护（屏幕中间弹"服务器维护中，预计 X 点开启"）：游戏开着时定期截屏 OCR，
  认出来就立即结束、不再重试（重试也进不去，2026-11-26 异环因此白等 33 分钟），
  并且不把这次失败记成"新版本有问题"，免得开跑前的自动更新器误回滚。

每次尝试前后都会清理本游戏安装目录下的残留进程（游戏、启动器）。
运行记录追加写入同目录的 daily_retry.log。
"""
from __future__ import annotations

import datetime
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import psutil

INSTALL_ROOT = Path(__file__).resolve().parent.parent  # {{OK_WW}} 或 {{OK_NTE}}
APP_NAME = INSTALL_ROOT.name
APP_ROOT = INSTALL_ROOT / "data" / "apps" / APP_NAME
PYTHONW = APP_ROOT / "python" / "pythonw.exe"
BOOTSTRAP = INSTALL_ROOT / "automation" / "daily_bootstrap.py"
OK_LOG = APP_ROOT / "working" / "logs" / "ok-script.log"
RUN_LOG = INSTALL_ROOT / "automation" / "daily_retry.log"

SUCCESS_MARK = "Successfully Executed Task"
# ok-nte 结束时的汇总行，供看板区分"完成"和"部分失败"
STATS_RE = re.compile(r"成功 \d+ 项 \| 失败 \d+ 项(?: \| 跳过 \d+ 项)?")

PROFILES = {
    "ok-ww": {
        "label": "鸣潮",
        # 用类名而不是序号 "1"：ok-ww v3.7.20 起（ok-script 框架）用数字序号启动时，
        # 任务会在游戏启动期间被误判为"已取消"，游戏开了却不做日常（2026-11-12/13 失败即此）。
        # 按名字启动走另一条代码路径，不受影响。
        "task": "DailyTask",
        "game_dirs": [r"{{GAME_WW}}"],
        "game_exe": "Client-Win64-Shipping.exe",
        "login_stuck_mark": None,
        "attempts": 2,
        "attempt_timeout": 30 * 60,
        "stuck_mark": None,
        "launcher_log": None,
        "reset_hour": 4,  # 鸣潮每天 04:00 刷新
    },
    "ok-nte": {
        "label": "异环",
        "task": "2",
        "game_dirs": [r"{{GAME_NTE}}"],
        "game_exe": "HTGame.exe",
        # 没登录时 ok-nte 每 3 秒点一次"进入游戏"并打这行；平时一天 1~4 次，
        # 停服维护那天（11-26）30 分钟打了 511 次。连续 60 次（约 3 分钟）视为卡在登录界面。
        "login_stuck_mark": ("found login_setting", 60),
        "attempts": 2,
        "attempt_timeout": 30 * 60,
        # ok-nte 找不到启动器按钮时每 2 分钟打一次这行，连续 4 次（约 8 分钟）视为卡死
        "stuck_mark": ("click start game timeout", 4),
        "launcher_log": r"{{GAME_NTE}}\NTELauncher\UserData\Log\NTEGame.log",
        # 异环每天 05:00 刷新（不是 04:00）。05:00 前跑，游戏里还是前一天：
        # 活跃度已满，ok-nte 会判定"已达标"全部跳过（2026-11-08 04:22 实际发生过）
        "reset_hour": 5,
    },
}
RESET_MARGIN = 2 * 60  # 刷新后再等 2 分钟，避开服务器刷新瞬间
RESET_WAIT_MAX = 70 * 60  # 只在刷新前 70 分钟内等待；更早说明是有意的手动运行，不拦
PROFILE = PROFILES[APP_NAME]
# 整个包装器的硬上限（含等待游戏更新下载），必须小于千机链里该脚本的运行超时
TOTAL_LIMIT = 80 * 60
UPDATE_EXTRA_LIMIT = 50 * 60  # 启动器下载更新时，单次尝试最多额外等待的时间
POLL = 5

# 停服维护检查：游戏进程在时每分钟截一次主屏中间区域做 OCR（ok 自带的 onnxocr，单次约 0.1 秒）。
# 只在每次尝试的前 20 分钟（登录阶段）查，之后只在判超时/卡登录前再查一次，
# 避免进游戏后邮件、公告里的字误判。只认"维护中"：启动器公告"停服维护公告"之类不算。
MAINT_RE = re.compile(r"维护中")
MAINT_TIME_RE = re.compile(r"预计[^，。！!,]{0,12}?(?:开启|开服|开放|结束|恢复)")
MAINT_CHECK_INTERVAL = 60
MAINT_CHECK_WINDOW = 20 * 60
SHOT_DIR = INSTALL_ROOT / "automation"
_ocr = None
_ocr_broken = False


def log(msg: str) -> None:
    line = f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} [{PROFILE['label']}] {msg}"
    print(line, flush=True)
    try:
        with RUN_LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def _under(path: str | None, dirs: list[str]) -> bool:
    if not path:
        return False
    p = os.path.normcase(os.path.abspath(path))
    return any(p.startswith(os.path.normcase(os.path.abspath(d)) + os.sep) for d in dirs)


def kill_tree(proc: psutil.Process) -> None:
    try:
        children = proc.children(recursive=True)
    except psutil.Error:
        children = []
    for p in [*children, proc]:
        try:
            p.kill()
        except psutil.Error:
            pass
    psutil.wait_procs([*children, proc], timeout=10)


def cleanup(reason: str) -> None:
    """结束本游戏安装目录下的所有进程，以及本 ok 应用残留的 python 进程（不含自己）。"""
    me = os.getpid()
    ok_python_dir = str(APP_ROOT / "python")
    victims = []
    for p in psutil.process_iter(["pid", "name", "exe"]):
        if p.info["pid"] == me:
            continue
        exe = p.info.get("exe")
        if _under(exe, PROFILE["game_dirs"]):
            victims.append(p)
        elif _under(exe, [ok_python_dir]) and (p.info.get("name") or "").lower() in ("python.exe", "pythonw.exe"):
            victims.append(p)
    if victims:
        log(f"清理残留进程（{reason}）：" + ", ".join(f"{p.info['name']}({p.info['pid']})" for p in victims))
        for p in victims:
            kill_tree(p)
        time.sleep(3)


def read_new_log(offset: int, final: bool = False) -> tuple[str, int]:
    """读新增日志。平时只取到最后一个换行，没写完的半行留到下次，免得标记被切成两段认不出；final 时全取。"""
    try:
        if OK_LOG.stat().st_size < offset:  # 日志被轮转
            offset = 0
        with OK_LOG.open("rb") as f:
            f.seek(offset)
            data = f.read()
    except OSError:  # 暂时读不到（如正在轮转），下次再读
        return "", offset
    if not final:
        data = data[:data.rfind(b"\n") + 1]
    return data.decode("utf-8", errors="replace"), offset + len(data)


def launcher_downloading(since: float = 0) -> bool:
    """异环启动器日志显示正在下载游戏更新且尚未完成。

    启动器每次启动都会新建 NTEGame.log；只认 since 之后写过的日志，
    避免把上一次被杀掉的启动器留下的"下载中"状态当成当前状态。
    """
    path = PROFILE["launcher_log"]
    if not path or not os.path.exists(path):
        return False
    try:
        if os.path.getmtime(path) < since:
            return False
        text = Path(path).read_bytes().decode("gbk", errors="replace")
    except OSError:
        return False
    start = text.rfind("begin download")
    if start < 0:
        return False
    return text.rfind("patcherResUpdateFinsh") < start


def game_running() -> bool:
    name = PROFILE["game_exe"].lower()
    for p in psutil.process_iter(["name", "exe"]):
        if (p.info.get("name") or "").lower() == name and _under(p.info.get("exe"), PROFILE["game_dirs"]):
            return True
    return False


def game_in_foreground() -> bool:
    """最前面的窗口是不是游戏。别的窗口（如 Claude、控制台）压在上面时不截屏判断，
    否则窗口里恰好有"维护中"字样就会误判（实测 Claude 对话窗口就能触发）。"""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return False
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    try:
        return psutil.Process(pid.value).name().lower() == PROFILE["game_exe"].lower()
    except psutil.Error:
        return False


def _ocr_texts(image) -> list[str]:
    global _ocr
    import numpy as np
    if _ocr is None:
        import logging
        from onnxocr.onnx_paddleocr import ONNXPaddleOcr
        quiet = logging.getLogger("daily_retry.ocr")
        quiet.addHandler(logging.NullHandler())
        quiet.propagate = False
        # onnxocr 把 openvino 模型缓存放在"当前目录\cache"，借用 ok 自己的 working 目录
        old_cwd = os.getcwd()
        try:
            os.chdir(APP_ROOT / "working")
            _ocr = ONNXPaddleOcr(logger=quiet, use_angle_cls=False, use_openvino=True)
        finally:
            os.chdir(old_cwd)
    w, h = image.size
    crop = image.convert("RGB").crop((int(w * .2), int(h * .25), int(w * .8), int(h * .75)))
    crop.thumbnail((1280, 1280))
    res = _ocr.ocr(np.array(crop)[:, :, ::-1])
    return [r[1][0] for r in (res[0] if res and res[0] else [])]


def check_maintenance(image=None) -> str | None:
    """看屏幕中间有没有"维护中"弹窗；有就存一张截图并返回原因文字。出任何错都当没看到。"""
    global _ocr_broken
    if _ocr_broken:
        return None
    try:
        if image is None:
            from PIL import ImageGrab
            image = ImageGrab.grab()
        text = "".join(_ocr_texts(image))
    except Exception as e:  # noqa: BLE001  截图/OCR 不可用时退回原来的超时逻辑
        _ocr_broken = True
        log(f"停服维护检查不可用，跳过：{type(e).__name__}: {e}")
        return None
    if not MAINT_RE.search(text):
        return None
    try:
        shot = image.convert("RGB")
        shot.thumbnail((1920, 1920))
        path = SHOT_DIR / f"maintenance_{datetime.datetime.now():%Y%m%d-%H%M%S}.jpg"
        shot.save(path, quality=85)
        log(f"停服维护截图：{path}")
    except OSError:
        pass
    m = MAINT_TIME_RE.search(text)
    return f"游戏停服维护中（{m.group(0)}）" if m else "游戏停服维护中"


def run_attempt(n: int, deadline: float) -> str:
    """返回 "ok" / "fail" / "maintenance"。"""
    cleanup(f"第 {n} 次运行前")
    offset = OK_LOG.stat().st_size if OK_LOG.exists() else 0
    cmd = [str(PYTHONW), "-I", str(BOOTSTRAP), "-t", PROFILE["task"], "-e"]
    log(f"第 {n} 次运行开始：{' '.join(cmd)}")
    child = subprocess.Popen(cmd, cwd=str(INSTALL_ROOT))
    proc = psutil.Process(child.pid)

    started = time.time()
    attempt_deadline = min(started + PROFILE["attempt_timeout"], deadline)
    update_deadline = min(started + PROFILE["attempt_timeout"] + UPDATE_EXTRA_LIMIT, deadline)
    seen_success = False
    stuck_count = 0
    login_count = 0
    last_maint_check = started
    maintenance = None
    waiting_update_logged = False
    result_reason = ""

    stats = None
    normal_exit = False

    def consume_log(final=False):
        nonlocal offset, stats, seen_success, stuck_count, login_count
        text, offset = read_new_log(offset, final)
        found = STATS_RE.findall(text)
        if found:
            stats = found[-1]
        if SUCCESS_MARK in text:
            seen_success = True
        if PROFILE["stuck_mark"]:
            stuck_count += text.count(PROFILE["stuck_mark"][0])
        if PROFILE["login_stuck_mark"]:
            login_count += text.count(PROFILE["login_stuck_mark"][0])

    while True:
        consume_log()
        if child.poll() is not None:
            # 给 ok 一点时间把最后的日志刷到文件
            time.sleep(2)
            consume_log(final=True)
            normal_exit = child.returncode == 0
            result_reason = f"进程已退出 rc={child.returncode}"
            break

        now = time.time()
        downloading = launcher_downloading(since=started)
        if downloading:
            if not waiting_update_logged:
                log("检测到异环启动器正在下载游戏更新，等待下载完成")
                waiting_update_logged = True
            if now > update_deadline:
                result_reason = "等待游戏更新下载超时"
                break
        else:
            if waiting_update_logged:
                log("游戏更新下载已结束，重启启动器后重试")
                result_reason = "游戏更新完成，需重启启动器"
                break
            if PROFILE["stuck_mark"] and stuck_count >= PROFILE["stuck_mark"][1]:
                result_reason = f"启动器 {stuck_count} 次找不到开始游戏按钮"
                break
            login_stuck = bool(PROFILE["login_stuck_mark"]) and login_count >= PROFILE["login_stuck_mark"][1]
            timed_out = now > attempt_deadline
            # 维护检查：前 20 分钟每分钟一次；卡登录/超时要结束这次尝试前再查一次
            if (login_stuck or timed_out or (now - last_maint_check >= MAINT_CHECK_INTERVAL
                                             and now - started <= MAINT_CHECK_WINDOW)):
                last_maint_check = now
                if game_running() and game_in_foreground() and (maintenance := check_maintenance()):
                    result_reason = maintenance
                    break
            if login_stuck:
                result_reason = f"卡在登录界面进不去（ok 点了 {login_count} 次进入游戏）"
                break
            if timed_out:
                result_reason = f"单次运行超过 {int(now - started) // 60} 分钟"
                break
        time.sleep(POLL)

    if child.poll() is None:
        kill_tree(proc)

    minutes = (time.time() - started) / 60
    if stats:
        log(f"任务统计：{stats}")
    # 优先级：停服维护 > 超时/卡住/非零退出 > 正常退出且有完成标记（完成标记不能压过前两类）
    if not maintenance and normal_exit and seen_success:
        log(f"第 {n} 次运行成功（{result_reason}，用时 {minutes:.1f} 分钟）")
        return "ok"
    log(f"第 {n} 次运行失败：{result_reason}，用时 {minutes:.1f} 分钟")
    return "maintenance" if maintenance else "fail"


def seconds_until_reset(now: datetime.datetime | None = None) -> float:
    """距离游戏每日刷新（再加 RESET_MARGIN）还有多少秒；不在等待窗口内返回 0。"""
    now = now or datetime.datetime.now()
    hour = PROFILE.get("reset_hour")
    if hour is None:
        return 0
    target = now.replace(hour=hour, minute=0, second=0, microsecond=0) + datetime.timedelta(seconds=RESET_MARGIN)
    wait = (target - now).total_seconds()
    return wait if 0 < wait <= RESET_WAIT_MAX + RESET_MARGIN else 0


def wait_for_daily_reset() -> None:
    wait = seconds_until_reset()
    if wait <= 0:
        return
    until = datetime.datetime.now() + datetime.timedelta(seconds=wait)
    log(f"游戏每天 {PROFILE['reset_hour']:02d}:00 刷新，现在跑会算成前一天，等到 {until:%H:%M} 再开始")
    time.sleep(wait)


def main() -> int:
    wait_for_daily_reset()  # 等待时间不计入 TOTAL_LIMIT（千机链里该步骤超时已留出余量）
    begin = time.time()
    deadline = begin + TOTAL_LIMIT
    status = "fail"
    for n in range(1, PROFILE["attempts"] + 1):
        if time.time() > deadline - 120:
            log("剩余时间不足，放弃重试")
            break
        status = run_attempt(n, deadline)
        if status == "ok":
            break
        if status == "maintenance":
            log("游戏在停服维护，重试也进不去，不再重试；维护结束后请在控制台单独补跑")
            break
        if n < PROFILE["attempts"]:
            time.sleep(10)
    ok = status == "ok"
    cleanup("运行结束")
    log(f"结束：{'成功' if ok else '失败'}，总用时 {(time.time() - begin) / 60:.1f} 分钟")
    record_result(ok, maintenance=status == "maintenance")
    return 0 if ok else 1


def record_result(ok: bool, maintenance: bool = False) -> None:
    """供开跑前的自动更新器判断：刚更新的版本是否运行失败、需要回滚。

    停服维护导致的失败记 ok=None（不是新版本的问题，自动更新器只在 ok 为 False 时回滚）。
    """
    import json
    data = {"version": None, "ok": None if maintenance else ok, "time": datetime.datetime.now().isoformat()}
    if maintenance:
        data["reason"] = "maintenance"
    try:
        data["version"] = json.loads((APP_ROOT / "app.json").read_text(encoding="utf-8")).get("current_version")
        (INSTALL_ROOT / "automation" / "last_result.json").write_text(
            json.dumps(data, ensure_ascii=False), encoding="utf-8")
        if data["ok"] is True:  # 新版本首次跑通，解除自动更新器的回滚观察
            state_path = INSTALL_ROOT / "automation" / "auto_update_state.json"
            state = json.loads(state_path.read_text(encoding="utf-8"))
            if (state.get("pending_first_run") is True and state.get("current_version") == data["version"]
                    and data["time"] > state.get("updated_at", "")):
                state["pending_first_run"] = False
                tmp = state_path.with_suffix(f".{os.getpid()}.tmp")
                try:
                    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
                    tmp.replace(state_path)
                finally:
                    tmp.unlink(missing_ok=True)
    except (OSError, ValueError, AttributeError, TypeError):  # 文件缺失或内容不对都不影响当天结果
        pass


if __name__ == "__main__":
    if "--check-maint" in sys.argv:  # 调试：--check-maint [图片]，不给图片就截当前屏幕
        i = sys.argv.index("--check-maint")
        img = None
        if len(sys.argv) > i + 1:
            from PIL import Image
            img = Image.open(sys.argv[i + 1])
        SHOT_DIR = Path(os.environ.get("TEMP", str(SHOT_DIR)))  # 测试的截图和日志不放进正式目录
        RUN_LOG = SHOT_DIR / "check_maint_test.log"
        print("maintenance=", check_maintenance(img))
        sys.exit(0)
    if "--check" in sys.argv:
        print(APP_NAME, PROFILE["label"], PYTHONW.exists(), BOOTSTRAP.exists(), OK_LOG.exists(),
              "downloading=", launcher_downloading())
        sys.exit(0)
    sys.exit(main())
