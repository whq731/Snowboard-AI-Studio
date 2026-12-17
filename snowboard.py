#!/usr/bin/env python3
"""零安装入口：``python snowboard.py <子命令> ...``。

Windows 上克隆仓库后不执行 pip install 也能直接运行（把 src/ 加入 sys.path）。
安装后等价的命令是 ``snowboard-studio <子命令>`` 或 ``python -m snowboard_studio``。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from snowboard_studio.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
