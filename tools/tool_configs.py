"""备份 / 恢复各第三方工具的"任务设置"（做哪些任务、编队、战斗策略、通知开关等）。

    .venv\\Scripts\\python.exe tools\\tool_configs.py            # 本机 -> 仓库 tool_configs/
    .venv\\Scripts\\python.exe tools\\tool_configs.py --restore  # 仓库 -> 本机（新电脑装好工具后用）
        --force  覆盖已存在的配置文件（默认跳过；工具首次运行生成了默认配置时需要加）

安全规则：
- 账号文件整份不收（EXCLUDE）；
- 键名像密码 / token / cookie / webhook / UID / 邮箱 / 手机号的值清空（JSON 和 YAML 都是，含数字和
  多行值；通知对象里的 url 等也算），解析不了的 JSON / YAML 不收并返回非零退出码；清掉了哪些写在 tool_configs/REDACTED.md，新电脑上需要时在工具界面里重新填；
- 本机路径换成 machine.json 占位符（同 sync_chain.py），恢复时按新电脑的 machine.json 填回；
- 下载来的脚本仓库内容、缓存、运行记录不收。
"""
from __future__ import annotations

import fnmatch
import json
import re
import sys
from pathlib import Path

import yaml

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
ALLOW_KEYS = {"fight_allow_memory_token", "SecretTreasureObjects"}
ALLOW_PATHS = {"applications.email"}  # 绝区零推送设置里的"邮件"任务，不是邮箱地址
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


def _hit(path: str, key: str, notify: bool) -> bool:
    """这个键的值要不要清空。notify：它在通知推送的对象（或文件）里面，url、key 这类普通名字也算。"""
    if key in ALLOW_KEYS or path + key in ALLOW_PATHS:
        return False
    words = _words(key)
    return (_sensitive(key) or {"device", "id"} <= set(words) or {"telemetry", "id"} <= set(words)  # 设备/遥测标识
            or (notify and bool(words) and words[-1] in NOTIFY_SECRET_LAST))


def _in_notify(key: str, notify: bool) -> bool:
    return notify or bool(set(_words(key)) & NOTIFY_WORDS)


def _redact_json(obj, path: str, hits: list[str], notify=False, inside=False):
    """inside：在敏感键的对象里面，里面的值不管叫什么都清空，但开关和结构保留。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = str(k)
            if isinstance(v, dict):
                _redact_json(v, f"{path}{key}.", hits, _in_notify(key, notify), inside or _hit(path, key, notify))
            elif inside or _hit(path, key, notify):
                if v and not isinstance(v, bool):  # 空值、0 和开关不动；清空后类型不变，免得恢复后工具读不了
                    obj[k] = type(v)()
                    hits.append(f"{path}{key}")
            else:
                _redact_json(v, f"{path}{key}.", hits, _in_notify(key, notify))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _redact_json(v, f"{path}{i}.", hits, notify)
    return obj


TRAILING_COMMENT = re.compile(r"[ \t]+#[^\r\n]*")


def _yaml_blank(node: yaml.Node) -> str | None:
    """敏感值清空后写什么；本来就是空值、0 或开关的返回 None。"""
    if isinstance(node, yaml.SequenceNode):
        return "[]" if node.value else None
    kind = node.tag.rsplit(":", 1)[-1]
    if kind in ("null", "bool") or not node.value.strip():
        return None
    if kind in ("int", "float"):
        return None if node.value == "0" else "0"
    return "''"


def _yaml_spans(text: str, notify: bool) -> dict[tuple[int, int], tuple[str, str]]:
    """找出要清空的片段：{(键之后, 值结尾): (替换文字, 键路径)}。"""
    spans = {}

    def walk(node, path, notify, inside=False):  # 规则和 _redact_json 一致
        if isinstance(node, yaml.SequenceNode):
            for i, v in enumerate(node.value):
                walk(v, f"{path}{i}.", notify)
        elif isinstance(node, yaml.MappingNode):
            for k, v in node.value:
                key = k.value if isinstance(k, yaml.ScalarNode) else ""
                hit = inside or _hit(path, key, notify)
                if isinstance(v, yaml.MappingNode):
                    walk(v, f"{path}{key}.", _in_notify(key, notify), hit)
                elif not hit:
                    walk(v, f"{path}{key}.", _in_notify(key, notify))
                elif (blank := _yaml_blank(v)) is not None:
                    start, end = k.end_mark.index, v.end_mark.index
                    if v.start_mark.index < start:  # 值是别名（*x），原文在别处，没法就地清空
                        raise ValueError(f"敏感字段 {path}{key} 用了 YAML 别名")
                    end = start + len(text[start:end].rstrip())  # 块值的结尾会算到下一项开头，退回来
                    if m := TRAILING_COMMENT.match(text, end):  # 行尾注释可能也写着原值
                        end = m.end()
                    spans[start, end] = (f": {blank}", path + key)

    for root in yaml.compose_all(text, Loader=yaml.SafeLoader):
        walk(root, "", notify)
    return spans


def _redact_yaml(text: str, hits: list[str], notify=False) -> str:
    """只替换敏感值那一段原文。不能解析后整份重写：注释会丢，4:00 会变成 240，on 会变成 true。"""
    spans = _yaml_spans(text, notify)
    for (start, end), (blank, _) in sorted(spans.items(), reverse=True):
        text = text[:start] + blank + text[end:]
    if spans and _yaml_spans(text, notify):
        raise ValueError("敏感字段没有清干净")
    hits += [key for _, key in spans.values()]
    return text


def _excluded(rel: str) -> bool:
    name = rel.split("/")[-1]
    return any(fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(name, p) for p in EXCLUDE)


def collect() -> int:
    redacted.clear()
    count = errors = 0
    OUT.mkdir(parents=True, exist_ok=True)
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
                suffix = f.suffix.lower()
                hits: list[str] = []
                notify = bool(set(_words(f.stem)) & NOTIFY_WORDS)
                try:
                    # 先统一成 \n：写文件时 Windows 会再转成 \r\n，不统一会写出 \r\r\n，恢复后多出空行
                    text = f.read_bytes().decode("utf-8-sig").replace("\r\n", "\n")
                    if suffix == ".json":
                        obj = _redact_json(json.loads(text), "", hits, notify)
                        text = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
                    elif suffix in (".yml", ".yaml"):
                        text = _redact_yaml(text, hits, notify)
                except (ValueError, yaml.YAMLError, RecursionError):  # 解析不了就没法脱敏，绝不能写原文
                    if suffix in (".json", ".yaml", ".yml"):
                        errors += 1
                        print(f"[{tool}] 配置解析失败，跳过：{rel}", file=sys.stderr)
                    continue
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
    return int(errors != 0)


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
        sys.exit(collect())
