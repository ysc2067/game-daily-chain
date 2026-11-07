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

    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    shutil.copy2(path, backup_dir / f"{path.stem}-{stamp}.yml")

    tmp = path.with_suffix(".yml.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        yaml.safe_dump({"script_list": new_items}, f, allow_unicode=True, sort_keys=False)
    os.replace(tmp, path)
    return list_steps(path)
