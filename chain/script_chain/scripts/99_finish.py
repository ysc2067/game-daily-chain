# 千机链收尾：开跑时为识图关掉的 HDR 重新打开（控制台"脚本链"页的"跑时关闭 HDR"选项）。
# 由千机链以 "Python 脚本" 类型在调度器进程内执行，放在链的最后一步。
# 开跑前 HDR 本来就是关的、或选项没开时什么都不做。不恢复声音（用户自己开）。
import runpy as _runpy
import time

_LOG = r"{{CHAINER}}\.log\chain_cleanup.log"


def say(msg):
    print(msg)
    try:
        with open(_LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


try:
    _pc = _runpy.run_path(r"{{CHAINER}}\config\script_chain\scripts\pc_prepare.py")
    _pc["hdr_restore_after_run"](say)
except Exception as _e:
    say(f"HDR：收尾出错：{_e!r}，可按 Win+Alt+B 手动打开")
