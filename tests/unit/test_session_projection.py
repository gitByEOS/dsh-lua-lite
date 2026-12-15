"""会话投影按键恢复。"""

import os
from pathlib import Path
import shutil
import subprocess


def test_ac_ps_033():
    root = Path(__file__).resolve().parents[2]
    executable = os.environ.get("DSH_LUA54") or shutil.which("lua5.4")
    assert executable
    result = subprocess.run(
        [executable, str(root / "tests/unit/test_session_projection.lua")],
        cwd=root,
        env={**os.environ, "LUA_PATH": "./lua/?.lua;./lua/?/init.lua;;"},
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "投影单测通过" in result.stdout
