# 千机链控制台 设计

日期：2026-11-07　状态：已实现（第二版：桌面 exe，替代第一版的本地网页看板）

## 目标

替代千机链（OneDragon ScriptChainer v1.3.0）原配置器窗口，做一个本地桌面控制台：
既能管理脚本链（原配置器的功能），又能看每天跑得怎么样（原配置器没有）。

- 今天：每个游戏的状态（成功 / 部分失败 / 失败 / 超时 / 中断 / 运行中 / 等待）、耗时、原因，开跑前检查与自动更新结果，下次运行时间。
- 历史：最近 14 天格子，点某天看当天全部运行与更新记录。
- 详情：某次步骤的经过、失败截图、工具日志，可单独运行。
- 脚本链：开关、上下移动、单独运行、编辑、新增、删除（字段与千机链一致，按千机链规则校验）。
- 运行全部 / 停止。

用户不需要手机访问，所以第一版的网页 + 后台服务已删除（服务、计划任务"千机链看板"、桌面网址）。

## 结构

| 位置 | 职责 |
|---|---|
| `dashboard/paths.py` | 所有外部路径；打包后数据仍放 `D:\script-chain-dashboard\data` |
| `dashboard/log_parser.py` | 调度器日志 → 运行/步骤/事件（纯函数，有测试） |
| `dashboard/history.py` | 历史持久化 `data/history.json`（调度器日志只留几天） |
| `dashboard/state.py` | 汇总成界面数据：今天、历史矩阵、某天、某步骤详情 |
| `dashboard/details.py` | 工具日志时间窗口、截图、开跑前检查记录 |
| `dashboard/chain_config.py` | 读写 `01.yml`，保存前备份（保留 30 份），校验规则同千机链 |
| `dashboard/control.py` | 运行全部 / 单独运行 / 停止 / 下次运行时间 |
| `console/` | 界面（PySide6-Fluent-Widgets）：`main_window` 左侧导航 + 云母；`pages` 今天/历史/脚本链；`dialogs` 蒙层对话框；`widgets` 游戏图标/卡片；`theme` 配色 |
| `console_app.py` | 入口；`--selftest 图片路径` 用于打包自检 |
| `run_step_task.py` | 计划任务"千机链单独运行"的入口 |
| `build_exe.ps1` | 打包为 `dist\千机链控制台.exe`（单文件） |

## 权限与解耦

控制台以普通权限运行（与原配置器一样 asInvoker）。需要管理员的动作都交给计划任务（以最高权限运行）：

- 运行全部：触发原有任务"启动"（与每天 04:01 完全一致）。
- 单独运行：写 `data/run_step_request.json`，触发"千机链单独运行"。运行进程不是控制台的子进程，关掉控制台不影响正在跑的游戏。
- 停止：普通权限结束不了管理员进程，触发"千机链停止"（`taskkill /T /F` 调度器进程树）。

## 状态判定

见 `log_parser._finalize_step`：超时 > 启动失败 > 包装脚本结束失败 > 一条龙执行失败 > mab 任务失败（部分失败）>
包装脚本统计"失败 N 项"（部分失败）> 正常关闭（成功）> 其它（中断）。
同一天同一游戏取最后一次有明确结果的记录；被中途停止/跳过的记录不覆盖已有结果。

## 测试

- `tests/test_log_parser.py`、`tests/test_chain_config.py`（unittest）。
- `tests/snapshot_ui.py`：源码运行界面，把各页面与对话框截图到 `data/ui_snapshots/`。
- 打包后：`千机链控制台.exe --selftest 图片` 验证 exe 能读到真实数据。

## 视觉（2026-11-08 第三版）

参考本机绝区零一条龙、三月七、MFW（同为 PySide6-Fluent-Widgets），采用 Windows 11 Fluent 设计：
深色 + 云母材质、商店式左侧导航、四张统计卡片、带游戏官方图标（从游戏 exe 提取并缓存到 `data/icons`）的卡片、
窗口内蒙层对话框、右上角通知条。注意：云母由系统合成，`widget.grab()` 截不到，自检截图需截屏幕区域；
Fluent `SpinBox` 在深色蒙层对话框里不显示数字，超时输入改用带整数校验的 `LineEdit`。