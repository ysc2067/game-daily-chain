# 部署指南（Agent / 人工通用）

本文档说明如何在一台新的 Windows 环境中完整部署千机链自动化工作流与桌面控制台。请按顺序执行，每一步完成后对照“检查”项确认再继续。
**面向用户的说明统一使用简体中文。**

## 0. 前置确认（需人工完成）

开始前请确认以下准备事项：

1. 目标游戏均已安装、更新至最新版本，且**每个游戏均已手动登录过一次**（记住登录态）。切勿由自动化脚本或 Agent 代填账号密码。
2. 确认各第三方工具的安装路径（可与 `machine.example.json` 中的默认路径不同，但
   **ok-ww、ok-nte 的安装目录名必须分别保持为 `ok-ww`、`ok-nte`**，包装脚本按目录名区分游戏）。
3. 如安装了 MSI Afterburner：在设置中将 **PageDown 设为“隐藏 OSD”**、**PageUp 设为“显示 OSD”**（不要设为切换键），避免监控浮层干扰识图。
4. 显示设置：BetterGI 识图依赖游戏分辨率（默认按 3840×2160、150% 缩放配置），若目标环境分辨率不同需在 BetterGI 中重新核对；其余工具通常要求 16:9。
5. 通知推送：配置备份中的推送地址与密钥已清空（见 `tool_configs/REDACTED.md`），如需推送请在对应工具界面重新填写。

## 1. 安装第三方工具（链接见 README）

千机链 OneDragon ScriptChainer v1.3.0、BetterGI、ZenlessZoneZero-OneDragon、三月七、ok-wuthering-waves、ok-nte、MAA_bbb(mab)。
装到用户确认的位置。**先不要运行它们**（首次运行会生成默认配置，之后恢复设置就得加 --force）。

检查：每个目录里能看到主程序（`OneDragon ScriptChainer Runner.exe`、`BetterGI.exe`、`OneDragon-Launcher.exe`、
`March7th Launcher.exe`、`mab.exe`、`data\apps\ok-ww\python\pythonw.exe`、`data\apps\ok-nte\python\pythonw.exe`）。

## 2. 创建并修改 machine.json

将仓库根目录的 `machine.example.json` 复制为 `machine.json`（已列入 `.gitignore`，不提交进仓库），按实际位置修改每一项（`USERNAME` 是 Windows 登录用户名；`REPO` 是本仓库所在目录）。
键名不要改。路径用反斜杠，JSON 里写成 `\\`。

检查：`python -c "import json;[print(k,v) for k,v in json.load(open('machine.json',encoding='utf-8')).items()]"` 逐项核对目录存在。

## 3. 控制台的 Python 环境

```powershell
uv venv --python 3.13 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
.venv\Scripts\python.exe -m unittest discover -s tests
```

检查：测试全部 OK。

## 4. 放回自写脚本、恢复各工具设置

```powershell
.venv\Scripts\python.exe tools\sync_chain.py --restore      # 脚本链配置、包装/更新脚本，并生成计划任务 XML 到 build\scheduled_tasks
.venv\Scripts\python.exe tools\tool_configs.py --restore    # 各工具的任务设置
```

- 两个命令默认不覆盖已存在且内容不同的文件，会提示"跳过"。如果工具已经运行过、生成了默认配置，
  **先问用户**再加 `--force` 覆盖。
- 仓库里的文件是模板，`{{OK_WW}}` 这类占位符会按 machine.json 填成实际路径。

检查：`tools\sync_chain.py --check` 输出"全部一致"。

## 5. 补齐运行环境

1. 改名的 python 启动程序（链里按进程名区分各步骤；以后每天第 ② 步也会自动补）：
   - `<OK_WW>\data\apps\ok-ww\python\pythonw.exe` 复制为同目录的 `ok-ww-daily.exe`、`bgi-daily.exe` 和 `mab-watch.exe`
   - `<OK_NTE>\data\apps\ok-nte\python\pythonw.exe` 复制为同目录的 `ok-nte-daily.exe`
2. `setx VGAMEPAD_SKIP_VIGEMBUS_INSTALL true`：绝区零一条龙安装 vgamepad 时若认为没装手柄驱动会弹安装向导，
   凌晨无人点击会卡死 90 分钟。如果这台电脑确实没装 ViGEmBus，先让用户手动装一次驱动再设这个变量。

## 6. 计划任务（需要管理员权限的终端）

```powershell
schtasks /create /tn "启动" /xml "build\scheduled_tasks\启动.xml"
schtasks /create /tn "千机链单独运行" /xml "build\scheduled_tasks\千机链单独运行.xml"
schtasks /create /tn "千机链停止" /xml "build\scheduled_tasks\千机链停止.xml"
```

"启动"每天 05:01 运行并唤醒电脑（**不能早于 05:00**：异环 05:00 才刷新）。
检查：`Get-ScheduledTask -TaskName 启动,千机链单独运行,千机链停止` 三个都是 Ready、RunLevel=Highest。

## 7. 打包控制台

```powershell
.\build_exe.ps1                                           # 生成 dist\千机链控制台.exe
.\dist\千机链控制台.exe --selftest "$env:TEMP\selftest.png" # 能打开并截图即正常
```

再在桌面建一个指向 `dist\千机链控制台.exe` 的快捷方式。

## 8. 首次验证（会占用屏幕，先征得用户同意）

在控制台"脚本链"页逐个点"单独运行"，每个游戏跑一遍（或运行全部），然后看"今天"页每张卡片是否为"成功"。
失败时点卡片看"经过 / 工具日志 / 截图"。原神卡住时 `<BGI>\automation\` 下有截图。

## 注意事项

- **MSIX 沙盒重定向**：在 MSIX 打包环境（如部分桌面端应用）中运行的 Agent 写入 `%APPDATA%` / `%LOCALAPPDATA%` 的文件会被系统重定向到应用沙盒，外部程序不可见。供外部程序读取的文件应放在仓库目录、非系统盘或 `C:\Users\<用户>\.local`。
- 创建最高权限（`RunLevel=Highest`）计划任务需要管理员权限终端。
- 不要将 `tool_configs` 以外的工具配置、日志或截图提交进版本库（可能包含账号或 UID）。修改本机脚本或工具设置后，依次运行 `tools\sync_chain.py`、`tools\tool_configs.py` 再提交。
- 各游戏每日刷新时间：原神 / 星铁 / 绝区零 / 崩坏3 / 鸣潮为 04:00，异环为 05:00。
- mab 启动时的自动更新会覆盖“乐土商店滑动次数”补丁：第 ② 步先打补丁并启动守护进程 `mab-watch.exe`，在 mab 加载资源前实时补回（详见 `mab_patch.py`）。
