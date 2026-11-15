"""控制台自己的选项，存 data/settings.json（本机设置，不进仓库）。

链里的脚本（pc_prepare.py）直接读这个文件，键名两边要一致。
"""
import json

from . import paths

SETTINGS_FILE = paths.DATA_DIR / "settings.json"
DEFAULTS = {
    "hdr_off_during_run": False,  # 开跑时关闭 Windows HDR，跑完再打开
}


def load() -> dict:
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {**DEFAULTS, **{k: v for k, v in data.items() if k in DEFAULTS}}


def set_value(key: str, value) -> None:
    if key not in DEFAULTS:
        raise KeyError(key)
    data = load()
    data[key] = value
    paths.DATA_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
