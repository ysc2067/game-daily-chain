"""启动 / 停止千机链，查询下次计划运行时间。"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import time
import uuid

import psutil

from . import chain_config, paths, run_lock

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_CONSOLE = 0x00000010
_next_run_cache = {"at": 0.0, "value": ""}


def runner_processes() -> list[psutil.Process]:
    out = []
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower() == paths.RUNNER_PROCESS_NAME.lower():
            out.append(p)
    return out


def runner_alive() -> bool:
    return bool(runner_processes())


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def run_all() -> str:
    if runner_alive():
        raise RuntimeError("已经有一轮在运行了")
    if run_lock.busy():
        raise RuntimeError("单独运行正在准备或运行中，等它结束再运行全部")
    _schtasks_run(paths.SCHEDULED_TASK)
    return "已开始运行全部"


def run_step(config_index: int) -> str:
    """写下请求后触发计划任务"千机链单独运行"，运行与看板进程互不影响。

    请求里带上目标步骤的稳定标识（脚本路径），run_step_task 消费时核对，
    防止投递后用户改了步骤顺序而跑错游戏。"""
    if runner_alive():
        raise RuntimeError("已经有一轮在运行了，等它结束再单独重跑")
    if run_lock.busy():
        raise RuntimeError("已有一个单独运行在准备或运行中，等它结束再试")
    index = int(config_index)
    try:
        step = next((s for s in chain_config.list_steps() if s["index"] == index), None)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"读不了脚本链配置，无法确认要运行的步骤：{e}") from e
    if step is None:
        raise RuntimeError("找不到这个步骤，请刷新页面后再试")
    now = time.time()
    write_step_request({
        "request_id": uuid.uuid4().hex,
        "index": index,
        "step_key": step["key"],
        "step_name": step["label"],
        "script_path": step["script_path"],
        "requested_at": now,
        "created_at": now,
    })
    _schtasks_run(paths.STEP_TASK)
    return "已开始单独运行"


def write_step_request(req: dict, path=None) -> None:
    """原子写单跑请求：先写同目录临时文件再 os.replace，读方不会读到半截 JSON。"""
    path = path or paths.DATA_DIR / "run_step_request.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{req.get('request_id') or os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(req, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


# 控制台 OEM 代码页、系统 ANSI 代码页（中文 Windows 都是 GBK/cp936），最后兜底 GBK；非 Windows 没有前两个，自动跳过
_LEGACY_ENCODINGS = ("oem", "mbcs", "gbk")


def _decode_output(raw: bytes | str | None) -> str:
    """解码 schtasks 输出：UTF-16 BOM / UTF-8（含 BOM）/ 系统代码页依次尝试，最后兜底替换乱码。"""
    if not raw:
        return ""
    if isinstance(raw, str):
        return raw.strip()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace").strip()
    try:
        return raw.decode("utf-8-sig").strip()  # 控制台代码页 65001 时是 UTF-8
    except UnicodeDecodeError:
        pass
    for enc in _LEGACY_ENCODINGS:
        try:
            return raw.decode(enc).strip()
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace").strip()


def _schtasks_run(task: str) -> None:
    r = subprocess.run(["schtasks", "/run", "/tn", task],
                       capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=30)
    if r.returncode != 0:
        # 拒绝访问、任务不存在等真实原因写在 stderr 里，不能只看 stdout
        detail = " | ".join(t for t in (_decode_output(r.stderr), _decode_output(r.stdout)) if t)
        raise RuntimeError(f"启动计划任务「{task}」失败（返回码 {r.returncode}）：{detail or '没有输出'}")


def stop() -> str:
    result = _stop()  # 没在运行或没停成会抛错，此时不动 HDR/蓝牙（链可能还在跑）
    restore_hdr()
    return result


def restore_hdr() -> None:
    """手动停止后，把开跑时为识图关掉的 HDR 打开（没关过则什么都不做）。"""
    import runpy
    try:
        pc = runpy.run_path(str(paths.CHAINER_DIR / "config" / "script_chain" / "scripts" / "pc_prepare.py"))
        pc["hdr_restore_after_run"](lambda _msg: None)
        pc["bt_restore_after_run"](lambda _msg: None)  # 开跑时关掉的蓝牙也打开
        pc["show_osd"](lambda _msg: None)  # PageUp 调出 Afterburner 性能监测
    except Exception:
        pass


def _stop() -> str:
    procs = runner_processes()
    if not procs:
        raise RuntimeError("当前没有在运行")
    if not is_admin():
        # 调度器以管理员身份运行，普通权限结束不了，交给"千机链停止"计划任务
        _schtasks_run(paths.STOP_TASK)
        for _ in range(20):
            time.sleep(0.5)
            if not runner_alive():
                return "已停止运行"
        raise RuntimeError("已发出停止指令，但调度器还没退出")
    victims = []
    for p in procs:
        try:
            victims += p.children(recursive=True)
        except psutil.Error:
            pass
        victims.append(p)
    for p in victims:
        try:
            p.kill()
        except psutil.Error:
            pass
    _, alive = psutil.wait_procs(victims, timeout=10)
    if alive:
        raise RuntimeError(f"停止未完成，仍有 {len(alive)} 个进程在运行")
    return "已停止运行"


def next_run() -> str:
    """计划任务下次运行时间（ISO 字符串），缓存 5 分钟。"""
    if time.time() - _next_run_cache["at"] < 300:
        return _next_run_cache["value"]
    value = ""
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             f"(Get-ScheduledTaskInfo -TaskName '{paths.SCHEDULED_TASK}').NextRunTime.ToString('s')"],
            capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=20,
        )
        value = r.stdout.decode("utf-8", "replace").strip()
    except Exception:
        pass
    _next_run_cache.update(at=time.time(), value=value)
    return value
