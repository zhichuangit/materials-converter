#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
标题层级归一化：MinerU 常把整本的章、节都输出成同一级（多为 ##），
直接重建会导致目录编号从 0.0.1 开始、层级全平。

本脚本按标题文本的编号形态推断真实层级：
    "第X章 …"        -> 1 级
    "1.1 …"/"一、"   -> 2 级
    "1.1.1 …"        -> 3 级
无编号的标题保持原级别，并把整体上提/下降到合理范围。

用法：python scripts/normalize_md.py <file.md> [--dry-run]
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

CN_NUM = "一二三四五六七八九十百零〇两"

RE_CHAPTER = re.compile(rf"^第[{CN_NUM}\d]+[章篇部]")
RE_APPENDIX = re.compile(rf"^附录\s*[{CN_NUM}A-Z\d]")
RE_NUMBERED = re.compile(r"^(\d+(?:\.\d+)*)[\s、.．]")
RE_CN_ORDER = re.compile(rf"^[{CN_NUM}]+[、.]\s*")
RE_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


def infer_level(text: str, current: int) -> int:
    t = text.strip()
    if RE_CHAPTER.match(t) or RE_APPENDIX.match(t):
        return 1
    m = RE_NUMBERED.match(t)
    if m:
        depth = len(m.group(1).split("."))
        return min(depth, 4)          # "1" -> 1 级；"1.1" -> 2 级；"1.1.1" -> 3 级
    if RE_CN_ORDER.match(t):
        return 2
    return current


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    p = Path(a.path)
    lines = p.read_text(encoding="utf-8").splitlines()
    out: list[str] = []
    changed = 0

    for ln in lines:
        m = RE_HEADING.match(ln)
        if not m:
            out.append(ln)
            continue
        cur = len(m.group(1))
        new = infer_level(m.group(2), cur)
        if new != cur:
            changed += 1
            out.append("#" * new + " " + m.group(2))
        else:
            out.append(ln)

    levels = [len(RE_HEADING.match(l).group(1)) for l in out if RE_HEADING.match(l)]
    if levels and min(levels) > 1:
        shift = min(levels) - 1
        out = [
            ("#" * max(1, len(RE_HEADING.match(l).group(1)) - shift) + " " + RE_HEADING.match(l).group(2))
            if RE_HEADING.match(l) else l
            for l in out
        ]
        changed += 1

    summary = f"标题调整 {changed} 处；层级分布：{sorted(set(levels)) if levels else '无'}"
    if a.dry_run:
        print(summary)
        return 0

    p.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
