# 千机链：二游每日自动化（自用）

每天 05:01 由计划任务启动 OneDragon ScriptChainer（千机链），依次调用各游戏的自动化工具做日常，
另附一个桌面控制台（替代千机链原配置器）查看每天的运行结果、管理脚本链。

本仓库只包含**自己写的部分**：控制台源码、脚本链配置、包装/更新/准备脚本、计划任务定义。
第三方工具本体、它们的配置和日志、游戏截图与图标都不在仓库里（见文末）。

## 目录

| 路径 | 内容 |
|---|---|
| `console/`、`dashboard/`、`console_app.py` | 千机链控制台（PySide6 + PySide6-Fluent-Widgets），`build_exe.ps1` 打包为单文件 exe |
| `run_step_task.py` | 计划任务"千机链单独运行"的入口 |
| `chain/script_chain/01.yml` | 千机链脚本链配置（实际位置 `…\OneDragon-ScriptChainer-v1.3.0\config\script_chain\`） |
| `chain/script_chain/scripts/` | 链里的 Python 步骤与包装器（见下） |
| `chain/ok_automation/` | 鸣潮 / 异环的包装器（实际位置 `D:\ok-ww\automation`、`D:\ok-nte\automation`，两边同一份） |
| `chain/scheduled_tasks/` | 三个计划任务的导出 XML |
| `tools/sync_chain.py` | 原位置 ⇄ 仓库 同步工具 |
| `docs/design.md` | 控制台设计说明 |
| `tests/` | 日志解析与配置读写的单元测试 |

## 每天的流程

| 步骤 | 做什么 |
|---|---|
| ① 开跑前准备 `01_cleanup.py` | 清理残留的游戏/工具进程；系统静音；按 PageDown 隐藏 MSI Afterburner 监测（`pc_prepare.py`） |
| ② 检查并更新脚本 `02_update.py` | ok-ww / ok-nte 自动更新（`ok_auto_update.py`，失败自动回滚）；三月七更新；补回改名的 python 启动程序；mab 乐土商店补丁 |
| ③ 原神 | BetterGI，经 `bgi_retry.py`：6 分钟没进游戏就截屏、清理、重试 |
| ④ 绝区零 | ZZZ-OD（OneDragon-Launcher，代码自动更新） |
| ⑤ 星穹铁道 | 三月七 |
| ⑥ 鸣潮 | ok-ww，经 `daily_retry.py`：超时/失败重试，04:00 刷新前自动等待 |
| ⑦ 异环 | ok-nte，经 `daily_retry.py`：同上，**异环 05:00 刷新** |
| ⑧ 崩坏3 | mab（MaaBBB） |

计划任务：`启动`（每天 05:01，唤醒电脑，最高权限）、`千机链单独运行`、`千机链停止`。

## 常用操作

```powershell
# 改了原位置的脚本后，同步到仓库再提交
.venv\Scripts\python.exe tools\sync_chain.py
git add -A; git commit -m "..."

# 检查仓库副本与正在运行的脚本是否一致
.venv\Scripts\python.exe tools\sync_chain.py --check

# 测试 / 打包控制台
.venv\Scripts\python.exe -m unittest discover -s tests
.\build_exe.ps1
```

## 重装系统后恢复

1. 按原路径装好下面的第三方工具和游戏。
2. `uv venv` 建 `.venv` 并安装 `PySide6 PySide6-Fluent-Widgets psutil pyyaml pyinstaller`。
3. `.venv\Scripts\python.exe tools\sync_chain.py --restore` 把脚本放回原位置。
4. 导入计划任务：`schtasks /create /tn 启动 /xml chain\scheduled_tasks\启动.xml`（另两个同理）。
5. 复制改名的 python 启动程序（第 ② 步也会自动补）：在 `D:\ok-ww\data\apps\ok-ww\python` 下把
   `pythonw.exe` 复制为 `ok-ww-daily.exe` 和 `bgi-daily.exe`，ok-nte 同理复制为 `ok-nte-daily.exe`。
6. `setx VGAMEPAD_SKIP_VIGEMBUS_INSTALL true`（否则 ZZZ-OD 装 vgamepad 时会弹驱动安装向导卡住）。
7. `.\build_exe.ps1` 打包控制台。

## 用到的第三方工具（不在本仓库，各自遵循其许可证）

- [OneDragon ScriptChainer](https://github.com/OneDragon-Anything/OneDragon-ScriptChainer)：千机链调度器（仓库未声明许可证）
- [BetterGI](https://github.com/babalae/better-genshin-impact)：原神（GPL-3.0）
- [ZenlessZoneZero-OneDragon](https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon)：绝区零（GPL-3.0）
- [March7thAssistant](https://github.com/moesnow/March7thAssistant)：星穹铁道（GPL-3.0）
- [ok-wuthering-waves](https://github.com/ok-oldking/ok-wuthering-waves)：鸣潮（AGPL-3.0）
- [ok-nte](https://github.com/BnanZ0/ok-nte)：异环（GPL-3.0）
- [MAA_bbb](https://github.com/miaojiuqing/MAA_bbb)：崩坏3（MIT；界面框架 MFW 为 GPL-3.0）

本仓库的脚本只以独立进程方式调用这些工具、读取它们的日志，未包含其代码。
`02_update.py` 中的 mab 补丁是运行时修改本机 mab 资源文件里的一个数值，仓库里没有 mab 的文件。

## 刻意不收录

- 第三方工具本体及其配置（含账号信息的 `game_account.yml`、含推送 token 的三月七 `config.yaml` 等）
- 各工具和千机链的日志、运行截图（含游戏 UID）
- 控制台运行数据 `data/`（历史记录、从游戏程序提取的图标缓存）、打包产物 `dist/`、`build/`
