"""读写千机链脚本链配置（01.yml）：只改 enabled / 顺序 / 超时，其余字段原样保留。"""
from __future__ import annotations

import datetime
import os
import shutil
from pathlib import Path, PureWindowsPath

import yaml

from . import paths


def step_key(script_path: str) -> str:
    """一个步骤的稳定标识：脚本路径（规范化）。"""
    return os.path.normcase(str(PureWindowsPath(script_path or "")))


def step_label(item: dict) -> str:
    game = paths.GAMES.get(item.get("game_process_name") or "")
    if item.get("display_name"):
        name = item["display_name"]
        # 千机链界面会把 "鸣潮" 显示为 "Client-Win64-Shipping.exe - 鸣潮"，这里只要中文名
        return name.split(" - ")[-1]
    if game:
        return game["label"]
    return PureWindowsPath(item.get("script_path") or "").name or "(未命名)"


def describe(item: dict, index: int) -> dict:
    game_proc = item.get("game_process_name") or ""
    game = paths.GAMES.get(game_proc)
    return {
        "index": index,
        "key": step_key(item.get("script_path", "")),
        "label": step_label(item),
        "kind": "python" if item.get("script_type") == "python" else "game",
        "tool": game["tool"] if game else "",
        "game_process": game_proc,
        "script_path": item.get("script_path", ""),
        "script_name": PureWindowsPath(item.get("script_path") or "").name,
        "display_name": item.get("display_name") or "",
        "enabled": bool(item.get("enabled", True)),
        "timeout_minutes": round(int(item.get("run_timeout_seconds") or 0) / 60),
    }


def load(path: Path = paths.CHAIN_CONFIG) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return list(data.get("script_list") or [])


def list_steps(path: Path = paths.CHAIN_CONFIG) -> list[dict]:
    return [describe(item, i) for i, item in enumerate(load(path))]


def save_changes(changes: list[dict], path: Path = paths.CHAIN_CONFIG,
                 backup_dir: Path = paths.CONFIG_BACKUP_DIR) -> list[dict]:
    """changes 是新的完整顺序：[{key, enabled, timeout_minutes}, ...]，必须恰好覆盖现有全部步骤。"""
    items = load(path)
    by_key = {step_key(it.get("script_path", "")): it for it in items}
    keys = [c.get("key") for c in changes]
    if sorted(keys) != sorted(by_key) or len(set(keys)) != len(keys):
        raise ValueError("步骤列表和当前配置对不上，请刷新页面后再保存")

    new_items = []
    for c in changes:
        it = dict(by_key[c["key"]])
        it["enabled"] = bool(c.get("enabled", it.get("enabled", True)))
        minutes = c.get("timeout_minutes")
        if minutes is not None:
            minutes = int(minutes)
            if not 1 <= minutes <= 24 * 60:
                raise ValueError("超时时间需要在 1 到 1440 分钟之间")
            it["run_timeout_seconds"] = minutes * 60
        new_items.append(it)

    save_items(new_items, path, backup_dir)
    return list_steps(path)


# ---------------- 完整编辑（控制台的脚本链页） ----------------
CHECK_DONE = {
    "game_or_script_closed": "游戏或脚本被关闭",
    "game_closed": "游戏被关闭",
    "script_closed": "脚本被关闭",
}
KNOWN_GAMES = [(k, v["label"]) for k, v in paths.GAMES.items()]
MAX_BACKUPS = 30

DEFAULT_ITEM = {
    "display_name": "", "script_type": "external", "script_path": "", "script_process_name": "",
    "game_process_name": "", "run_timeout_seconds": 3600, "check_done": "game_or_script_closed",
    "kill_script_after_done": True, "kill_game_after_done": True, "script_arguments": "",
    "notify_start": False, "notify_done": False, "notify_log_interval": 0, "enabled": True,
    "attach_direction": "",
}


def save_items(items: list[dict], path: Path = paths.CHAIN_CONFIG,
               backup_dir: Path = paths.CONFIG_BACKUP_DIR) -> None:
    """备份后整体写回（先写临时文件再替换），备份只保留最近 MAX_BACKUPS 份。"""
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    shutil.copy2(path, backup_dir / f"{path.stem}-{stamp}.yml")
    for old in sorted(backup_dir.glob(f"{path.stem}-*.yml"))[:-MAX_BACKUPS]:
        old.unlink(missing_ok=True)
    tmp = path.with_suffix(".yml.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        yaml.safe_dump({"script_list": items}, f, allow_unicode=True, sort_keys=False)
    os.replace(tmp, path)


def invalid_message(item: dict) -> str | None:
    """与千机链 v1.3.0 的 ScriptConfig.invalid_message 规则一致，不合法时千机链会跳过该项。"""
    p = item.get("script_path") or ""
    if item.get("script_type") == "python":
        if not p:
            return "Python 脚本路径为空"
        if not Path(p).exists():
            return f"Python 脚本不存在：{p}"
        return None
    if not p:
        return "脚本路径为空"
    if not Path(p).exists():
        return f"脚本路径不存在：{p}"
    cd = item.get("check_done") or ""
    if cd not in CHECK_DONE:
        return "请选择完成判断方式"
    if (cd in ("game_or_script_closed", "game_closed") or item.get("kill_game_after_done")) \
            and not item.get("game_process_name"):
        return "游戏进程名称为空"
    if (cd in ("game_or_script_closed", "script_closed") or item.get("kill_script_after_done")) \
            and not item.get("script_process_name"):
        return "脚本进程名称为空"
    if int(item.get("run_timeout_seconds") or 0) <= 0:
        return "运行超时时间必须大于 0"
    return None
