"""把侧栏静态资源写到指定目录后退出。"""

import argparse
from pathlib import Path

from dsh_lua.channels.sidebar.project import render_sidebar_assets


def main(argv=None):
    parser = argparse.ArgumentParser(prog="dsh_lua.channels.sidebar")
    parser.add_argument("--assets", type=Path, required=True)
    args = parser.parse_args(argv)
    render_sidebar_assets(args.assets)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
