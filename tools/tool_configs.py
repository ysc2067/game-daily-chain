"""备份 / 恢复各第三方工具的"任务设置"（做哪些任务、编队、战斗策略、通知开关等）。

    .venv\\Scripts\\python.exe tools\\tool_configs.py            # 本机 -> 仓库 tool_configs/
    .venv\\Scripts\\python.exe tools\\tool_configs.py --restore  # 仓库 -> 本机（新电脑装好工具后用）
        --force  覆盖已存在的配置文件（默认跳过；工具首次运行生成了默认配置时需要加）

安全规则：
- 账号文件整份不收（EXCLUDE）；
- 键名像密码 / token / cookie / webhook / UID / 邮箱 / 手机号的值清空（JSON 和 YAML 都是），
  清掉了哪些写在 tool_configs/REDACTED.md，新电脑上需要时在工具界面里重新填；
- 本机路径换成 machine.json 占位符（同 sync_chain.py），恢复时按新电脑的 machine.json 填回；
- 下载来的脚本仓库内容、缓存、运行记录不收。
"""
from __future__ import annotations

import fnmatch
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sync_chain import MACHINE, render, templatize  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "tool_configs"

# 工具名: (machine.json 键, 相对目录, 收录的 glob 列表)
TOOLS = {
    "BetterGI": ("BGI", "User", [
        "config.json", "avatar_macro.json", "OneDragon/*.json", "ScriptGroup/*.json",
        "AutoFight/*", "Subscriptions/*"]),
    "ZZZ-OD": ("ZZZ_OD", "config", [
        "env.yml", "custom.yml", "one_dragon.yml", "project.yml", "model.yml", "pip.yml",
        "01/*.yml", "01/one_dragon/*.yml", "01/*/*.yml"]),
    "March7th": ("M7", "userdata", ["config.yaml"]),
    "mab": ("MAB", "config", ["config.json", "maa_option.json", "multi_config.json", "configs/*", "configs/*/*"]),
    "ok-ww": ("OK_WW", r"data\apps\ok-ww\working\configs", ["*.json", "custom_chars/*"]),
    "ok-nte": ("OK_NTE", r"data\apps\ok-nte\working\configs", ["*.json"]),
}
EXCLUDE = [
    "game_account.yml", "*account*.yml", "*account*.json",      # 账号
    "telemetry.yml",                                            # 设备标识
    "app_run_record/*", "*/app_run_record/*", "*records*",      # 运行记录
    "devices.json", "schedule_tasks_cache.json", "main_window.json", "log_window.json",
    "ui_config.json", "_con_full_size.json", "*.bak", "*cache*",
]
# 按单词判断（键名按 _ 和驼峰拆词），避免 "molding" 里的 "ding" 这类误伤
SECRET_WORDS = {"password", "passwd", "pwd", "token", "secret", "cookie", "cookies", "sckey", "sendkey",
                "sctkey", "cipherkey", "apikey", "appkey", "accesskey", "corpsecret", "corpid",
                "openid", "userid", "uid", "phone", "mobile", "email"}
# 通知推送相关的键：最后一个词是地址/账号/密钥类才清空（级别、分组、开关等选项不动）
NOTIFY_WORDS = {"notify", "notification", "smtp", "bark", "telegram", "dingtalk", "lark", "discord",
                "pushplus", "pushdeer", "serverchan", "serverchan3", "serverchanturbo", "gotify", "kook",
                "matrix", "onebot", "qqbot", "wechatworkapp", "wechatworkbot", "gocqhttp", "webhook"}
NOTIFY_SECRET_LAST = {"url", "user", "username", "to", "from", "host", "id", "userid", "openid", "corpid",
                      "appid", "key", "sendkey", "sctkey", "cipherkey", "token", "secret", "corpsecret",
                      "password", "webhook", "sign", "headers", "body", "proxies"}
# 名字像敏感字段、其实是游戏选项的键
ALLOW_KEYS = {"fight_allow_memory_token"}
redacted: dict[str, list[str]] = {}


def _words(key: str) -> list[str]:
    return [w.lower() for w in re.split(r"[_\W]+|(?<=[a-z0-9])(?=[A-Z])", key) if w]


def _sensitive(key: str) -> bool:
    if key in ALLOW_KEYS:
        return False
    w = _words(key)
    if not w:
        return False
    if set(w) & NOTIFY_WORDS:
        return w[-1] in NOTIFY_SECRET_LAST
    return bool(set(w) & SECRET_WORDS)


def _redact_json(obj, path: str, hits: list[str]):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if _sensitive(str(k)) and isinstance(v, str) and v.strip():
                obj[k] = ""
                hits.append(f"{path}{k}")
            elif {"device", "id"} <= set(_words(str(k))) and v:  # 设备标识（硬件指纹）
                obj[k] = [] if isinstance(v, list) else ""
                hits.append(f"{path}{k}")
            else:
                _redact_json(v, f"{path}{k}.", hits)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _redact_json(v, f"{path}{i}.", hits)
    return obj


YAML_LINE = re.compile(r"^(\s*-?\s*)([^:#\s][^:#]*?)(\s*:\s*)(.+?)\s*$")


def _redact_yaml(text: str, hits: list[str]) -> str:
    out = []
    for line in text.splitlines(keepends=True):
        m = YAML_LINE.match(line.rstrip("\r\n"))
        if m and _sensitive(m.group(2).strip()):
            val = re.split(r"\s+#", m.group(4), maxsplit=1)[0].strip()
            if val not in ("", "''", '""', "null", "~", "{}", "[]") and not val.startswith(("#", "|", ">")) \
                    and not re.fullmatch(r"(true|false|yes|no|on|off|-?\d+(\.\d+)?)", val, re.I):
                hits.append(m.group(2).strip())
                line = f"{m.group(1)}{m.group(2)}{m.group(3)}''" + ("\n" if line.endswith("\n") else "")
        out.append(line)
    return "".join(out)


def _excluded(rel: str) -> bool:
    name = rel.split("/")[-1]
    return any(fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(name, p) for p in EXCLUDE)


def collect() -> None:
    redacted.clear()
    count = 0
    for tool, (key, sub, globs) in TOOLS.items():
        base = Path(MACHINE[key]) / sub
        if not base.exists():
            print(f"[{tool}] 未找到 {base}，跳过")
            continue
        seen = set()
        for g in globs:
            for f in base.glob(g):
                if not f.is_file() or f in seen:
                    continue
                seen.add(f)
                rel = f.relative_to(base).as_posix()
                if _excluded(rel) or f.stat().st_size > 512 * 1024:
                    continue
                raw = f.read_bytes()
                try:
                    text = raw.decode("utf-8-sig")
                except UnicodeDecodeError:
                    continue  # 非文本，不收
                hits: list[str] = []
                if f.suffix.lower() == ".json":
                    try:
                        text = json.dumps(_redact_json(json.loads(text), "", hits), ensure_ascii=False, indent=2) + "\n"
                    except ValueError:
                        pass
                elif f.suffix.lower() in (".yml", ".yaml"):
                    text = _redact_yaml(text, hits)
                if hits:
                    redacted[f"{tool}/{rel}"] = hits
                dst = OUT / tool / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(templatize(text), encoding="utf-8")
                count += 1
    lines = ["# 备份时清空的敏感字段", "", "新电脑上如需这些功能（多为通知推送），在对应工具界面里重新填写。", ""]
    lines += [f"- `{f}`：{', '.join(sorted(set(h)))}" for f, h in sorted(redacted.items())] or ["（无）"]
    lines += ["", "整份未收录的账号文件：ZZZ-OD `config/01/game_account.yml`。", ""]
    (OUT / "REDACTED.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"已收集 {count} 个配置文件，清空敏感字段的文件 {len(redacted)} 个（见 tool_configs/REDACTED.md）")


def restore(force: bool) -> None:
    for tool, (key, sub, _g) in TOOLS.items():
        src_root = OUT / tool
        if not src_root.exists():
            continue
        base = Path(MACHINE[key]) / sub
        for f in src_root.rglob("*"):
            if not f.is_file():
                continue
            dst = base / f.relative_to(src_root)
            if dst.exists() and not force:
                print(f"跳过（已存在，加 --force 覆盖）：{dst}")
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(render(f.read_text(encoding="utf-8")), encoding="utf-8")
            print(f"已恢复 {dst}")


if __name__ == "__main__":
    if "--restore" in sys.argv:
        restore("--force" in sys.argv)
    else:
        collect()
