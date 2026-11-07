"""运行历史：解析调度器日志并持久化到 data/history.json。

调度器日志按天轮转、只保留几天；已轮转的文件内容不再变化，解析一次存下来，
当前日志（script_chainer_runner.log）每次按大小/修改时间变化重解析。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
from pathlib import Path

from . import log_parser, paths

_lock = threading.Lock()
_cache: dict = {"current_sig": None, "current_runs": [], "alive": None}
ROTATED_RE = re.compile(re.escape(paths.RUNNER_LOG_PREFIX) + r"\.(\d{4}-\d{2}-\d{2})$")
HISTORY_FILE = paths.DATA_DIR / "history.json"


def _load_store() -> dict:
    try:
        return json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"parsed_files": [], "runs": {}}


def _save_store(store: dict) -> None:
    paths.DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = HISTORY_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(store, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, HISTORY_FILE)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _current_log_date(path: Path) -> str:
    """当前日志对应的日期：取文件最后修改日期（日志在午夜轮转）。"""
    return dt.date.fromtimestamp(path.stat().st_mtime).isoformat()


def all_runs(runner_alive: bool) -> list[dict]:
    """返回全部运行（按开始时间升序）。"""
    with _lock:
        store = _load_store()
        changed = False
        for f in paths.LOG_DIR.glob(paths.RUNNER_LOG_PREFIX + ".*"):
            m = ROTATED_RE.search(f.name)
            if not m or f.name in store["parsed_files"]:
                continue
            for r in log_parser.parse(_read(f), m.group(1)):
                store["runs"][r["id"]] = r
            store["parsed_files"].append(f.name)
            changed = True
        if changed:
            _save_store(store)

        current = paths.LOG_DIR / paths.RUNNER_LOG_PREFIX
        current_runs = []
        if current.exists():
            st = current.stat()
            sig = (st.st_size, st.st_mtime_ns, runner_alive)
            if sig != _cache["current_sig"]:
                _cache["current_runs"] = log_parser.parse(_read(current), _current_log_date(current), runner_alive)
                _cache["current_sig"] = sig
                # 已结束的运行写入持久存储，日志轮转/删除后仍可查看
                finished = {r["id"]: r for r in _cache["current_runs"] if not r["running"]}
                if any(store["runs"].get(k) != v for k, v in finished.items()):
                    store["runs"].update(finished)
                    _save_store(store)
            current_runs = _cache["current_runs"]

        merged = dict(store["runs"])
        for r in current_runs:
            merged[r["id"]] = r
        return sorted(merged.values(), key=lambda r: r["id"])


def find_run(run_id: str, runner_alive: bool) -> dict | None:
    return next((r for r in all_runs(runner_alive) if r["id"] == run_id), None)
