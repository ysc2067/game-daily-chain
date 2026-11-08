"""计划任务"千机链单独运行"的入口：读取看板写下的请求，单独运行脚本链中的某一项。

单独运行交给计划任务启动，而不是由看板进程直接拉起，这样看板重启或退出时
不会把正在运行的游戏一起结束（2026-11-07 曾因此中断过一次单独运行）。
"""
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dashboard import paths  # noqa: E402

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
    if pc:  # 和完整运行一样：静音 + 隐藏 Afterburner 监测，跑完恢复声音
        pc["prepare"](print)
    try:
        return subprocess.run(
            [str(paths.RUNNER_EXE), "--chain", paths.CHAIN_NAME, "--debug-index", str(index)],
            cwd=str(paths.CHAINER_DIR),
        ).returncode
    finally:
        if pc:
            pc["restore"](print)


def _pc_prepare():
    import runpy
    try:
        return runpy.run_path(str(paths.CHAINER_DIR / "config" / "script_chain" / "scripts" / "pc_prepare.py"))
    except Exception:  # 准备脚本出问题不影响单独运行
        return None


if __name__ == "__main__":
    sys.exit(main())
