#!/usr/bin/env python3
"""Windows / macOS 通用环境检查脚本（无需 pip install 即可运行）。

用法（在仓库根目录）::

    python scripts/check_env.py
    python scripts/check_env.py --json > env_report.json

等价于 ``python -m snowboard_studio env-check``，区别是本脚本会把 ``src/`` 加到
sys.path，因此克隆完仓库不安装也能直接跑。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from snowboard_studio import envcheck  # noqa: E402


def main() -> int:
    as_json = "--json" in sys.argv[1:]
    report = envcheck.collect_environment(root=ROOT / "data" / "heygo")
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(envcheck.render_text(report))
        print()
        print("提示：把以上输出贴进 docs/M0_REPORT.md 的「Windows 实测」小节即可。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
