"""``python -m snowboard_studio`` 入口（无需安装即可运行：见 README 的 -m 用法）。"""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
