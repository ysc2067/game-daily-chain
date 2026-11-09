"""Run an OK app's main.py without inheriting polluted Python state."""
from __future__ import annotations
import json
import os
import runpy
import sys
from pathlib import Path

INSTALL_ROOT = Path(__file__).resolve().parent.parent
APP_ROOT = INSTALL_ROOT / "data" / "apps" / INSTALL_ROOT.name
WORKING = APP_ROOT / "working"
MAIN = WORKING / "main.py"
APP_JSON = APP_ROOT / "app.json"

# These variables can redirect an app to another interpreter/site-packages.
for _name in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "PYTHONUSERBASE",
              "PYTHONSTARTUP", "PYTHONEXECUTABLE", "PYTHONWARNINGS"):
    os.environ.pop(_name, None)
os.environ["PYTHONNOUSERSITE"] = "1"

try:
    _meta = json.loads(APP_JSON.read_text(encoding="utf-8"))
except (OSError, ValueError):
    _meta = {}
if _meta.get("current_version") is not None:
    os.environ["PYAPPIFY_APP_VERSION"] = str(_meta["current_version"])
if _meta.get("current_profile") is not None:
    os.environ["PYAPPIFY_APP_PROFILE"] = str(_meta["current_profile"])
# Keep pyappify's metadata useful while explicitly avoiding its updater fields.
for _key in ("PYAPPIFY_APP_NAME", "PYAPPIFY_APP_ID", "PYAPPIFY_CHANNEL"):
    if _meta.get(_key.lower()) is not None:
        os.environ[_key] = str(_meta[_key.lower()])
os.environ["PYAPPIFY_APP_JSON_PATH"] = str(APP_JSON)
os.environ["PYAPPIFY_APP_STARTING_VERSION"] = os.environ.get("PYAPPIFY_APP_VERSION", "")
os.environ["PYAPPIFY_LOCALE"] = "zh-CN"
os.environ["PYAPPIFY_EXECUTABLE"] = str(INSTALL_ROOT / "automation" / "disabled-launcher.exe")
os.environ["PYAPPIFY_UPGRADEABLE"] = "0"
os.environ.pop("PYAPPIFY_PID", None)

os.chdir(WORKING)
sys.path.insert(0, str(WORKING))
sys.argv = [str(MAIN), *sys.argv[1:]]
runpy.run_path(str(MAIN), run_name="__main__")
