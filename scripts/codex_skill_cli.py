"""Run the bundled CLI from any working directory."""

import runpy
import sys
from pathlib import Path


if __name__ == "__main__":
    runtime = Path(__file__).resolve().parents[1] / "runtime"
    if not (runtime / "pantheon" / "__main__.py").is_file():
        raise SystemExit("AI Investment Pantheon Skill 安装不完整，请重新安装。")
    sys.path.insert(0, str(runtime))
    runpy.run_module("pantheon", run_name="__main__")
