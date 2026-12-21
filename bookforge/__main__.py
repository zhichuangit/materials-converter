# -*- coding: utf-8 -*-
"""python -m bookforge serve [--host 127.0.0.1] [--port 8765]"""
from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(
            "用法:\n"
            "  python -m bookforge serve [--host 127.0.0.1] [--port 8765] [--reload]\n"
            "  python -m bookforge export-package <书目录或书名> [-o 输出.zip] [--source-pdf 原书.pdf] [--book-id b_xxx]"
        )
        return 0
    if argv[0] == "export-package":
        from .exporter import main as export_main
        return export_main(argv[1:])
    if argv[0] != "serve":
        print(f"未知子命令：{argv[0]}")
        return 2
    ap = argparse.ArgumentParser(prog="bookforge serve")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--reload", action="store_true")
    a = ap.parse_args(argv[1:])
    import uvicorn

    uvicorn.run("bookforge.app:app", host=a.host, port=a.port, reload=a.reload, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())