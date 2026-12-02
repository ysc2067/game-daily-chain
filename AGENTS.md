# 给 agent 的部署说明：在一台新电脑上把千机链搭起来

读者是帮用户部署的 AI agent。按顺序做，每步做完按"检查"确认再往下。
**所有面向用户的说明用简体中文。** 用户不会读英文。

## 0. 先问清楚、先让用户做的事（agent 做不了或不该做）

向用户确认并请他完成：

1. 各游戏已安装、已更新到最新、**每个游戏都手动登录过一次**（记住登录状态）。agent 不要代填账号密码。
2. 打算把各工具装在哪里（盘符/目录）。可以和 `machine.json` 里的默认值不同，但
   **ok-ww、ok-nte 的安装目录名必须分别叫 `ok-ww`、`ok-nte`**（包装脚本按目录名区分游戏）。
3. 如装了 MSI Afterburner：在它的设置里把 **PageDown 设为"隐藏 OSD"**（不是"切换"），否则监测浮层会干扰识图。
4. 显示设置与原机一致：BetterGI 的识别按游戏分辨率走（原机原神 3840x2160、DPI 缩放 150%），
   分辨率变了需在 BetterGI 里重新确认；其它工具多数要求 16:9。
5. 是否需要通知推送：备份里推送地址/密钥已清空（见 `tool_configs/REDACTED.md`），需要的话用户自己在工具界面重填。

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

## 坑（务必看）

- **在 Claude 桌面版（MSIX）里运行的 agent 写到 `%APPDATA%` / `%LOCALAPPDATA%` 的文件会被重定向到沙盒**，外部程序看不到。
  给外部程序用的文件放在仓库目录、D 盘或 `C:\Users\<用户>\.local`。
- 普通权限的终端建不了"最高权限"计划任务（报"拒绝访问"），要用管理员终端。
- 不要把 `tool_configs` 以外的工具配置、任何日志或截图提交进仓库（含账号、UID）。改了原位置的脚本或工具设置后：
  `tools\sync_chain.py`、`tools\tool_configs.py`，再 `git add -A; git commit; git push`。
- 各游戏每日刷新：原神/星铁/绝区零/崩3/鸣潮 04:00，异环 05:00。
- mab 每次启动的自动更新会覆盖"乐土商店滑动次数"补丁：第 ② 步先打一次并启动守护进程 `mab-watch.exe`，在 mab 加载资源前补回（见 `mab_patch.py`）。
