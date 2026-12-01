"""计划任务"千机链单独运行"的入口：读取看板写下的请求，单独运行脚本链中的某一项。

单独运行交给计划任务启动，而不是由看板进程直接拉起，这样看板重启或退出时
不会把正在运行的游戏一起结束（2026-11-07 曾因此中断过一次单独运行）。
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dashboard import chain_config, paths  # noqa: E402

REQUEST = paths.DATA_DIR / "run_step_request.json"


def main() -> int:
    try:
        req = json.loads(REQUEST.read_text(encoding="utf-8"))
        REQUEST.unlink()
    except (OSError, ValueError):
        return 1
    # 只接受 2 分钟内的请求，防止误触发时跑到很久以前的请求
    if time.time() - float(req.get("requested_at", 0)) > 120:
        return 2
    index = int(req["index"])
    pc = _pc_prepare()
    try:
        if pc:  # 和完整运行一样：静音 + 隐藏 Afterburner 监测（跑完不恢复声音，用户自己开）
            pc["prepare"](print)
            pc["hdr_off_for_run"](print)  # "跑时关闭 HDR"选项打开时关掉 HDR，跑完再打开
            pc["bt_off_for_run"](print)  # 关蓝牙断开手柄（星铁手柄模式点不进去），跑完再打开
            pc["ensure_resolutions"](print)  # 桌面与各游戏分辨率确认为 3840x2160
        if _is_bh3(index):
            _mab_patch_guard()
        return subprocess.run(
            [str(paths.RUNNER_EXE), "--chain", paths.CHAIN_NAME, "--debug-index", str(index)],
            cwd=str(paths.CHAINER_DIR),
            env=_clean_env(),
        ).returncode
    finally:
        for name in ("hdr_restore_after_run", "bt_restore_after_run", "show_osd") if pc else ():
            try:  # 一项出错不能挡住后面的（和 99_finish.py 一样）；show_osd 是 PageUp 调出 Afterburner 监测
                pc[name](print)
            except Exception as e:  # noqa: BLE001
                print(f"收尾 {name} 出错：{e!r}")


def _is_bh3(index: int) -> bool:
    """要单独运行的是不是崩坏3。读不了配置就当不是，不影响单独运行。"""
    try:
        return any(s["index"] == index and s["game_process"].lower() == "bh3.exe"
                   for s in chain_config.list_steps())
    except Exception:  # noqa: BLE001
        return False


def _clean_env() -> dict:
    """去掉本 venv 的 Python 留下的变量，不让它们传给各游戏工具。

    venv 的 python.exe 会设置 __PYVENV_LAUNCHER__；绝区零一条龙的 Python 3.11 继承后
    会按这个路径找 pyvenv.cfg，误加载本环境 3.13 的标准库而崩溃（2026-11-09 单独运行绝区零即如此）。
    """
    env = dict(os.environ)
    for k in ("__PYVENV_LAUNCHER__", "VIRTUAL_ENV", "PYTHONHOME", "PYTHONPATH", "PYTHONEXECUTABLE"):
        env.pop(k, None)
    return env


def _mab_patch_guard() -> None:
    """单独运行时也打上崩坏3 乐土商店补丁并启动守护（mab 启动时的自动更新会覆盖补丁，见 mab_patch.py）。

    守护进程最多等 10 分钟让 mab 启动。
    """
    import runpy
    try:
        m = runpy.run_path(str(paths.CHAINER_DIR / "config" / "script_chain" / "scripts" / "mab_patch.py"))
        m["patch"](print)
        m["spawn_watcher"](600)
    except Exception:  # 补丁出问题不影响单独运行
        pass


def _pc_prepare():
    import runpy
    try:
        return runpy.run_path(str(paths.CHAINER_DIR / "config" / "script_chain" / "scripts" / "pc_prepare.py"))
    except Exception:  # 准备脚本出问题不影响单独运行
        return None


if __name__ == "__main__":
    sys.exit(main())
