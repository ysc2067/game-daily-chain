"""某个步骤的详情：对应工具日志在该时间段内的内容、失败截图。

日志行的时间有两种：带完整日期（`2026-12-02 05:01:12`，包装器日志、ok-script、mab 等）和
只有时分秒（`[05:01:30.068]`，BetterGI、绝区零一条龙等）。带日期的行按完整日期时间过滤，
只有时分秒的行用日志文件对应的日期补齐（文件名里的日期，或当前日志的最后修改日期），
时间倒退较多时视为跨过了午夜。这样不同天同一钟点的内容不会混进同一场运行的详情。
"""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

from . import paths

DATETIME_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})")
TIME_RE = re.compile(r"(\d{2}):(\d{2}):(\d{2})")
NOISE_RE = re.compile(
    r"read_from_json|find_one_feature|_should_show_by_resource|_get_display_name|"
    r"i18n_service|_translate_interface|registry\.py|pyappify|UpdateCard|^\s*$"
)
MAX_LINES = 120
STAMP_SCAN = 40  # 只在行首这么多字符里找时间，免得把正文里的时间当成行时间
ROLLOVER_GAP = dt.timedelta(hours=1)  # 只有时分秒的行比上一行早这么多以上，视为过了午夜
SHOT_SUFFIXES = (".png", ".jpg")


# ---------------------------------------------------------------- 时间窗
def step_window(date: str, start: str, end: str, run_start: str | None = None) -> tuple[dt.datetime, dt.datetime]:
    """某个步骤的完整起止时间。date 为所在运行开始的日期；步骤开始早于运行开始说明已过午夜，
    结束早于开始说明步骤跨过了午夜。"""
    day = dt.date.fromisoformat(date)
    t_start = dt.time.fromisoformat(start)
    if run_start and t_start < dt.time.fromisoformat(run_start):
        day += dt.timedelta(days=1)
    t0 = dt.datetime.combine(day, t_start)
    t1 = dt.datetime.combine(day, dt.time.fromisoformat(end or "23:59:59"))
    if t1 < t0:
        t1 += dt.timedelta(days=1)
    return t0, t1


def _days(t0: dt.datetime, t1: dt.datetime) -> list[dt.date]:
    out, d = [], t0.date()
    while d <= t1.date():
        out.append(d)
        d += dt.timedelta(days=1)
    return out


# ---------------------------------------------------------------- 日志
def _fmt(pattern: str, day: dt.date) -> Path:
    return Path(pattern.format(date=day.isoformat(), ymd=day.strftime("%Y%m%d")))


def _has_date_token(pattern: str) -> bool:
    return "{date}" in pattern or "{ymd}" in pattern


def _log_files(spec: dict, t0: dt.datetime, t1: dt.datetime) -> list[tuple[Path, dt.date | None]]:
    """时间窗涉及的日志文件，按时间先后。第二项为文件内容开始那天的日期；
    None 表示不带日期的当前日志，时分秒按文件最后修改日期往回补。"""
    files: list[tuple[Path, dt.date | None]] = []
    for day in _days(t0, t1):
        if _has_date_token(spec["current"]):
            files.append((_fmt(spec["current"], day), day))
        elif spec.get("rotated"):
            files.append((_fmt(spec["rotated"], day), day))
    if not _has_date_token(spec["current"]):
        files.append((Path(spec["current"]), None))
    seen, out = set(), []
    for p, day in files:
        key = str(p).lower()
        if key in seen or not p.exists():
            continue
        seen.add(key)
        out.append((p, day))
    return out


def stamp_lines(lines: list[str], start_day: dt.date | None, end_day: dt.date | None = None) -> list[dt.datetime | None]:
    """给每行补上完整时间（没有时间的行为 None）。

    带完整日期的行直接用；只有时分秒的行沿用最近一次出现的日期，时间倒退超过 ROLLOVER_GAP 视为过了午夜。
    start_day 为文件开头那天；为 None 时按 end_day（文件最后修改那天）把最后一个只有时分秒的行对齐后整体往回推。
    """
    raw: list[tuple[str, object] | None] = []
    for line in lines:
        head = line[:STAMP_SCAN]
        m = DATETIME_RE.search(head)
        if m:
            y, mo, d, hh, mi, ss = map(int, m.groups())
            try:
                raw.append(("full", dt.datetime(y, mo, d, hh, mi, ss)))
                continue
            except ValueError:
                pass
        m = TIME_RE.search(head)
        if m:
            hh, mi, ss = map(int, m.groups())
            if hh < 24 and mi < 60 and ss < 60:
                raw.append(("time", dt.time(hh, mi, ss)))
                continue
        raw.append(None)

    # 先以第 0 天为基准排出相对日期
    base = start_day or dt.date(2000, 1, 1)
    out: list[dt.datetime | None] = []
    cur_day, prev = base, None
    first_full: dt.datetime | None = None
    unanchored: list[int] = []  # 第一条带日期的行之前、只有时分秒的行
    for i, r in enumerate(raw):
        if r is None:
            out.append(None)
            continue
        kind, val = r
        if kind == "full":
            cur_day, prev = val.date(), val
            first_full = first_full or val
            out.append(val)
            continue
        stamp = dt.datetime.combine(cur_day, val)
        if prev is not None and stamp < prev - ROLLOVER_GAP:
            cur_day += dt.timedelta(days=1)
            stamp += dt.timedelta(days=1)
        prev = stamp
        out.append(stamp)
        if first_full is None:
            unanchored.append(i)

    if start_day is None and unanchored:
        # 不带日期的当前日志：开头只有时分秒的行没有锚点。后面有带日期的行就排在它之前，
        # 否则以文件最后修改那天对齐最后一行
        last = out[unanchored[-1]]
        if first_full is not None:
            target = first_full.date()
            if dt.datetime.combine(target, last.time()) > first_full + ROLLOVER_GAP:
                target -= dt.timedelta(days=1)
        else:
            target = end_day
        if target is not None:
            shift = target - last.date()
            for i in unanchored:
                out[i] = out[i] + shift
    return out


def window_lines(lines: list[str], stamps: list[dt.datetime | None], t0: dt.datetime, t1: dt.datetime) -> list[str]:
    """时间窗内的行（没有时间的续行跟随上一条有时间的行）。"""
    out, inside = [], False
    for line, s in zip(lines, stamps):
        if s is not None:
            inside = t0 <= s <= t1
        if inside and not NOISE_RE.search(line):
            out.append(line.rstrip()[:400])
    return out


def _read_lines(p: Path) -> list[str] | None:
    try:
        return p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None


def _mtime_day(p: Path) -> dt.date | None:
    try:
        return dt.date.fromtimestamp(p.stat().st_mtime)
    except OSError:
        return None


def tool_logs(game_process: str, date: str, start: str, end: str, run_start: str | None = None) -> list[dict]:
    game = paths.GAMES.get(game_process)
    if not game:
        return []
    t0, t1 = step_window(date, start, end, run_start)
    result = []
    for spec in game["logs"]:
        picked, primary = [], None
        for f, day in _log_files(spec, t0, t1):
            lines = _read_lines(f)
            if lines is None:
                continue
            stamps = stamp_lines(lines, day, None if day else _mtime_day(f))
            got = window_lines(lines, stamps, t0, t1)
            primary = primary or f
            if got:
                picked.append((f, got))
        if primary is None:
            continue
        merged = [line for _, got in picked for line in got][-MAX_LINES:]
        result.append({"file": str(picked[-1][0] if picked else primary),
                       "files": [str(f) for f, _ in picked],
                       "lines": merged})
    return result


# ---------------------------------------------------------------- 截图
def _shot_sources(game: dict) -> list[tuple[Path, str]]:
    return [(Path(s["dir"]), s["glob"]) for s in game.get("shots", [])]


def screenshots(game_process: str, date: str, start: str, end: str, run_start: str | None = None) -> list[dict]:
    """步骤时间窗内保存的截图：工具自己的截图、包装器的维护/卡住截图。只返回白名单目录下的图片。"""
    game = paths.GAMES.get(game_process)
    if not game:
        return []
    t0, t1 = step_window(date, start, end, run_start)
    shots, seen = [], set()
    for folder, pattern in _shot_sources(game):
        if not folder.is_dir():
            continue
        for p in folder.glob(pattern):
            key = str(p).lower()
            if key in seen or not p.is_file() or not is_allowed_file(str(p)):
                continue
            try:
                mtime = dt.datetime.fromtimestamp(p.stat().st_mtime)
            except OSError:
                continue
            if t0 <= mtime <= t1:
                seen.add(key)
                shots.append({"path": str(p), "name": p.name, "time": mtime.strftime("%H:%M:%S"),
                              "stamp": mtime.isoformat(timespec="seconds")})
    return sorted(shots, key=lambda s: (s["stamp"], s["name"]))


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
    """只允许打开白名单目录（直接或子目录）里的 .png / .jpg。"""
    try:
        p = Path(path).resolve()
    except (OSError, ValueError):
        return False
    if p.suffix.lower() not in SHOT_SUFFIXES:
        return False
    for d in paths.ALLOWED_FILE_DIRS:
        try:
            root = Path(d).resolve()
        except (OSError, ValueError):
            continue
        if root in p.parents:
            return True
    return False
