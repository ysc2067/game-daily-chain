"""某个步骤的详情：对应工具日志在该时间段内的内容、失败截图。"""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

from . import paths

TIME_RE = re.compile(r"(\d{2}):(\d{2}):(\d{2})")
NOISE_RE = re.compile(
    r"read_from_json|find_one_feature|_should_show_by_resource|_get_display_name|"
    r"i18n_service|_translate_interface|registry\.py|pyappify|UpdateCard|^\s*$"
)
MAX_LINES = 120


def _log_file(spec: dict, date: str) -> Path | None:
    today = dt.date.today().isoformat()
    ymd = date.replace("-", "")
    candidates = []
    if date != today and spec.get("rotated"):
        candidates.append(spec["rotated"])
    candidates.append(spec["current"])
    for c in candidates:
        p = Path(c.format(date=date, ymd=ymd))
        if p.exists():
            return p
    return None


def _line_time(line: str) -> str | None:
    m = TIME_RE.search(line[:40])
    return ":".join(m.groups()) if m else None


def _window(lines: list[str], start: str, end: str) -> list[str]:
    out, inside = [], False
    for line in lines:
        t = _line_time(line)
        if t is not None:
            inside = start <= t <= end
        if inside and not NOISE_RE.search(line):
            out.append(line.rstrip()[:400])
    return out[-MAX_LINES:]


def tool_logs(game_process: str, date: str, start: str, end: str) -> list[dict]:
    game = paths.GAMES.get(game_process)
    if not game:
        return []
    result = []
    for spec in game["logs"]:
        f = _log_file(spec, date)
        if f is None:
            continue
        try:
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        result.append({"file": str(f), "lines": _window(lines, start, end or "23:59:59")})
    return result


def screenshots(game_process: str, date: str, start: str, end: str) -> list[dict]:
    game = paths.GAMES.get(game_process)
    folder = Path(game["screenshots"]) if game and game.get("screenshots") else None
    if not folder or not folder.exists():
        return []
    day = dt.date.fromisoformat(date)
    t0 = dt.datetime.combine(day, dt.time.fromisoformat(start))
    t1 = dt.datetime.combine(day, dt.time.fromisoformat(end or "23:59:59"))
    shots = []
    for p in folder.glob("*.png"):
        mtime = dt.datetime.fromtimestamp(p.stat().st_mtime)
        if t0 <= mtime <= t1:
            shots.append({"path": str(p), "name": p.name, "time": mtime.strftime("%H:%M:%S")})
    return sorted(shots, key=lambda s: s["time"])


def maintenance_entries(date: str) -> list[dict]:
    """开跑前清理和自动更新的记录（chain_cleanup.log）中某天的内容。"""
    try:
        lines = paths.MAINTENANCE_LOG.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        if line.startswith(date):
            out.append({"time": line[11:19], "text": line[20:].strip()})
    return out


def is_allowed_file(path: str) -> bool:
    try:
        p = Path(path).resolve()
    except OSError:
        return False
    return p.suffix.lower() in (".png", ".jpg") and any(
        d.resolve() in p.parents for d in paths.ALLOWED_FILE_DIRS
    )
