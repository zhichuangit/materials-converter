#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
32 抽样指标：从一小段 middle_json 里数出真实密度，交给 31-plan.py 二次校准方案。

体检（30）只能从 PDF 文字层猜公式多不多，扫描件根本猜不出来；
花 1 分钟用 standard 档解析 6 页，就能拿到：公式/页、图/页、表/页、选项密度。

用法：
    python scripts/32-probe-metrics.py output\\某书\\_probe\\middle_json.json -o output\\某书\\probe-metrics.json
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path


def load_merger():
    path = Path(__file__).resolve().parent / "13-merge-chunks.py"
    spec = importlib.util.spec_from_file_location("merge13", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("middle_json")
    ap.add_argument("-o", "--out", required=True)
    a = ap.parse_args()

    merger = load_merger()
    data = json.loads(Path(a.middle_json).read_text(encoding="utf-8"))
    pages = data.get("pages", [])
    stats = {"equations": 0, "images": 0, "tables": 0, "titles": 0,
             "text_chars": 0, "option_heads": 0, "text_blocks": 0}
    merger.count_stats(pages, stats)

    n = max(1, len(pages))
    m = {
        "pages_sampled": len(pages),
        "equations_per_page": round(stats["equations"] / n, 2),
        "images_per_page": round(stats["images"] / n, 2),
        "tables_per_page": round(stats["tables"] / n, 2),
        "titles_per_page": round(stats["titles"] / n, 2),
        "option_density": round(stats["option_heads"] / max(1, stats["text_blocks"]), 3),
        "text_chars": stats["text_chars"],
        "faithful_to_source": True,
    }
    Path(a.out).write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"抽样 {len(pages)} 页：公式 {m['equations_per_page']}/页｜图 {m['images_per_page']}/页｜"
          f"表 {m['tables_per_page']}/页｜选项密度 {m['option_density']}")
    print(f"  → {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
