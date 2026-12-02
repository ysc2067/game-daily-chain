# Game Daily Chain（千机链控制台与自动化工作流）

基于 Windows 计划任务与 [OneDragon ScriptChainer](https://github.com/OneDragon-Anything/OneDragon-ScriptChainer) 构建的多款游戏每日自动化调度套件与桌面控制台，覆盖 **原神、绝区零、崩坏：星穹铁道、鸣潮、异环、崩坏3** 六款游戏的无人值守执行、环境守护、异常容错与可视化管理。

本仓库仅包含调度包装脚本、环境准备与异常恢复模块、模板化配置同步工具以及桌面控制台源码；不包含任何第三方工具本体、游戏账号凭证、运行日志或截图。

## 核心特性

- **无人值守环境守护（`pc_prepare.py`）**：纯标准库 `ctypes` 封装 Win32 / COM / WinRT 接口，运行前自动清理残留进程、系统静音、隐藏 MSI Afterburner OSD、校验桌面与游戏分辨率；可选运行期自动关闭多屏 HDR 与蓝牙（避免手柄连接干扰识图），显示器关闭或处于无头状态时自动拉起 SudoVDA 虚拟显示器，结束后按原始状态恢复。
- **容错包装与维护早停**：
  - **原神（`bgi_retry.py`）**：每轮启动前强制校验分辨率，识别登录门卡死及自动秘境 / 地脉花“假成功”，自动截屏清理并重试。
  - **鸣潮 / 异环（`daily_retry.py`）**：自动对齐每日刷新时间、超时重试，并在游戏窗口位于前台时定时通过本地 OCR 检测「停服维护中」提前结束，避免空耗与误回滚。
  - **崩坏3（`mab_patch.py`）**：后台守护进程在热更新覆盖资源时即时补回乐土商店滑动参数，并在持续检测到停服维护时提前终止。
  - **统一更新与回滚（`02_update.py` / `ok_auto_update.py`）**：开跑前集中更新工具，支持冒烟测试与更新后首跑失败自动回滚并拉黑异常版本。
- **Fluent 桌面控制台（`console/` + `dashboard/`）**：基于 PySide6 与 PySide6-Fluent-Widgets（Windows 11 云母效果），提供「今天」运行状态卡片、「历史」14 天矩阵、「脚本链」编排与单步日志/截图查看；主体以普通权限运行，通过 Windows 计划任务与跨进程互斥锁安全解耦管理员级启停操作。
- **模板化部署与配置脱敏（`tools/`）**：脚本、计划任务与各工具设置均以 `{{KEY}}` 占位符形式保存，配合 `machine.json` 快速迁移；配置备份工具自动按词法规则剥离账号、Token、Webhook、设备/遥测 ID 等敏感字段。

## 每日执行流程

计划任务 `启动` 每天 05:01 唤醒系统并按以下顺序执行：

| 步骤 | 模块 / 游戏 | 说明 |
|---|---|---|
| ① | 开跑前准备 `01_cleanup.py` | 清理残留进程、校验分辨率、系统静音、隐藏 OSD，按配置关闭 HDR / 蓝牙或在无头环境下启用虚拟显示器 |
| ② | 检查并更新脚本 `02_update.py` | 集中更新 ok-ww、ok-nte、三月七，补齐改名启动器副本并启动崩坏3 补丁/维护守护进程 |
| ③ | 原神 | BetterGI，经 `bgi_retry.py` 包装（分辨率确认、卡登录截屏重试、秘境/地脉花假成功检测） |
| ④ | 绝区零 | ZZZ-OD（OneDragon-Launcher，启动时自动更新代码） |
| ⑤ | 崩坏：星穹铁道 | March7thAssistant（三月七） |
| ⑥ | 鸣潮 | ok-ww，经 `daily_retry.py` 包装（刷新等待、超时重试、OCR 维护早停） |
| ⑦ | 异环 | ok-nte，经 `daily_retry.py` 包装（05:00 刷新对齐、超时重试、OCR 维护早停） |
| ⑧ | 崩坏3 | MAA_bbb（mab，配合 `mab_patch.py` 守护进程） |
| ⑨ | 收尾恢复 `99_finish.py` | 恢复运行前关闭的 HDR、蓝牙、Afterburner OSD，若启用了虚拟显示器则自动卸载 |

## 目录结构

| 路径 | 内容 |
|---|---|
| `console/`、`dashboard/`、`console_app.py` | Fluent 桌面控制台源码（PySide6 + PySide6-Fluent-Widgets），经 `build_exe.ps1` 打包为单文件 exe |
| `run_step_task.py` | 计划任务 `千机链单独运行` 的执行入口，含原子请求读取与跨进程互斥锁 |
| `machine.example.json` | 本机各工具与游戏安装路径模板（首次部署复制为 `machine.json`，已列入 `.gitignore`） |
| `chain/script_chain/01.yml` | 千机链脚本链配置模板 |
| `chain/script_chain/scripts/` | 链内环境准备、自动更新、容错包装与收尾脚本模板 |
| `chain/ok_automation/` | 鸣潮 / 异环共用的重试与维护检测包装器模板 |
| `chain/scheduled_tasks/` | `启动`、`千机链单独运行`、`千机链停止` 三个 Windows 计划任务 XML 模板 |
| `tool_configs/` | 各第三方工具的任务配置备份（已自动脱敏，脱敏清单见 `tool_configs/REDACTED.md`） |
| `tools/sync_chain.py` | 双向同步脚本：运行位置 ⇄ 仓库模板（路径 ⇄ 占位符）及计划任务导出/渲染 |
| `tools/tool_configs.py` | 双向同步各工具任务设置，收集时自动剥离敏感字段 |
| `docs/design.md` | 控制台架构与状态判定设计说明 |
| `AGENTS.md` | 完整分步部署手册（兼顾人工与 AI Coding Agent） |
| `tests/` | 覆盖日志解析、配置校验、包装器判定、脱敏逻辑与并发安全的单元测试套件 |

## 快速开始

完整分步部署流程（含第三方工具安装检查、权限要求与常见注意事项）请参阅 [AGENTS.md](AGENTS.md)。

1. **配置本机路径**：将 [machine.example.json](machine.example.json) 复制为 `machine.json`，按本机实际安装目录和 Windows 用户名修改各项（键名保持不变）。
2. **创建 Python 环境并验证测试**（Python 3.13 + `uv`）：
   ```powershell
   uv venv --python 3.13 .venv
   uv pip install --python .venv\Scripts\python.exe -r requirements.txt
   .venv\Scripts\python.exe -m unittest discover -s tests
   ```
3. **恢复脚本模板与工具配置**：
   ```powershell
   .venv\Scripts\python.exe tools\sync_chain.py --restore
   .venv\Scripts\python.exe tools\tool_configs.py --restore
   ```
4. **导入计划任务**（管理员权限终端）：
   ```powershell
   schtasks /create /tn "启动" /xml "build\scheduled_tasks\启动.xml"
   schtasks /create /tn "千机链单独运行" /xml "build\scheduled_tasks\千机链单独运行.xml"
   schtasks /create /tn "千机链停止" /xml "build\scheduled_tasks\千机链停止.xml"
   ```
5. **打包桌面控制台**：
   ```powershell
   .\build_exe.ps1
   .\dist\千机链控制台.exe --selftest "$env:TEMP\selftest.png"
   ```

## 常用维护命令

```powershell
# 将本机调整后的脚本或工具设置同步回仓库模板
.venv\Scripts\python.exe tools\sync_chain.py
.venv\Scripts\python.exe tools\tool_configs.py

# 检查仓库模板与实际运行脚本是否一致
.venv\Scripts\python.exe tools\sync_chain.py --check

# 运行全部单元测试
.venv\Scripts\python.exe -m unittest discover -s tests
```

## 依赖的第三方工具

本仓库仅以独立进程方式调用下列外部工具并解析其日志，不包含任何第三方工具源代码，各工具遵循其各自许可证：

- [OneDragon ScriptChainer](https://github.com/OneDragon-Anything/OneDragon-ScriptChainer) — 脚本链调度器
- [BetterGI](https://github.com/babalae/better-genshin-impact) — 原神（GPL-3.0）
- [ZenlessZoneZero-OneDragon](https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon) — 绝区零（GPL-3.0）
- [March7thAssistant](https://github.com/moesnow/March7thAssistant) — 崩坏：星穹铁道（GPL-3.0）
- [ok-wuthering-waves](https://github.com/ok-oldking/ok-wuthering-waves) — 鸣潮（AGPL-3.0）
- [ok-nte](https://github.com/BnanZ0/ok-nte) — 异环（GPL-3.0）
- [MAA_bbb](https://github.com/miaojiuqing/MAA_bbb) — 崩坏3（MIT；MFW 界面框架为 GPL-3.0）

## 隐私与排除说明

为防止敏感信息与本地运行状态进入版本库，以下内容默认排除或自动脱敏：

- 本机路径配置 `machine.json`
- 第三方工具本体及其账号/密钥文件（如 `game_account.yml`、推送 Token、设备/遥测 ID 等，详见 [tool_configs/REDACTED.md](tool_configs/REDACTED.md)）
- 调度器与各工具的运行日志、错误截图（可能包含游戏 UID）
- 控制台本地数据 `data/`、配置备份 `config_backups/` 及打包产物 `build/`、`dist/`
