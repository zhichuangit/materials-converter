#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
31 方案决策：把 book-profile.json（+ 可选的真实抽样指标）翻译成一份可执行的 plan.json。

设计原则（和 docs/10 一致）：
  1. 输出默认"保真"——按原书页面尺寸、原文块坐标重排，页数、页眉页码、插图位置都跟着原书走；
     只有明确要"电子书重排"时才用 reflow。
  2. 解析档位按"公式密度"和"文字层可信度"两条线选，不按书的页数选。
  3. 大书一律分段，保证随时能停、能续。

决策表：
  ┌ 类型 ───────────┬ 判据 ────────────────────────┬ tier ──┬ ocr_mode ┬ layout ─┐
  │ native_text      │ 字符/页 ≥400 且乱码率 <2%     │ standard│ txt      │ reflow   │
  │ scanned_with_ocr │ 有文字层但乱码/字符过少       │ standard│ ocr      │ reflow   │
  │ scanned_image    │ 字符/页 <50                   │ standard│ ocr      │ reflow   │
  └──────────────────┴──────────────────────────────┴─────────┴──────────┴──────────┘
  公式：probe 出 equations_per_page ≥ 3 → 保留 LaTeX 公式（不要 flash）；≥ 15 → 记一笔"考虑 LaTeX 引擎"
  习题册：option_density 高 → 打开选项断行清洗
  大书：pages > 500 → chunk_pages = 100（可续跑）

用法：
    python scripts/31-plan.py --profile output\\某书\\book-profile.json -o output\\某书\\plan.json
    python scripts/31-plan.py --profile ... --metrics probe-metrics.json
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def decide(profile: dict, metrics: dict | None) -> dict:
    kind = profile["kind"]
    pages = profile["pages"]
    notes: list[str] = []
    reasons: list[str] = []

    # ---- 解析档位与 OCR 模式 ----
    if kind == "native_text":
        tier, ocr_mode = "standard", "txt"
        reasons.append("文字层可信（字符/页 ≥400、乱码率低），走 txt 模式省掉 OCR")
    else:
        tier, ocr_mode = "standard", "ocr"
        if kind == "scanned_image":
            reasons.append("无文字层，必须整页 OCR + VLM")
        else:
            reasons.append("文字层是出版社的劣质 OCR，不可信，强制重跑 OCR")

    # ---- 公式密度：决定能不能降级、要不要 LaTeX ----
    eq_per_page = None
    if metrics:
        eq_per_page = metrics.get("equations_per_page")
    if eq_per_page is None:
        hint = profile.get("formula_hint")
        if hint == "dense":
            eq_per_page = 10
            reasons.append("文字层数学符号密集，按公式书处理")
        elif hint == "some":
            eq_per_page = 3
        else:
            eq_per_page = 0

    engine = "typst"
    if eq_per_page >= 15:
        reasons.append(f"公式约 {eq_per_page:.0f} 个/页，公式极密；Typst 已能承载，"
                       "若排版出现断裂再切 LaTeX（需装 MiKTeX）")
    if eq_per_page >= 3:
        notes.append("公式书：禁止用 flash 档（公式会退化成图片）")

    tier_final = tier
    if eq_per_page == 0 and profile["avg_images_per_page"] < 0.2 and pages > 300:
        notes.append("纯文字且无插图，可考虑 flash 档把时间砍到 1/4（结构会略差）")

    # ---- 分段 ----
    chunk = 100 if pages > 500 else (200 if pages > 150 else 0)
    if chunk:
        reasons.append(f"{pages} 页较大，按 {chunk} 页一段解析，中断可续")

    # ---- 清洗开关 ----
    option_density = (metrics or {}).get("option_density")
    split_options = True
    if option_density is not None:
        split_options = option_density >= 0.3
        if split_options:
            reasons.append("检测到大量 a) b) c) d) 选项，打开选项断行")
    else:
        split_options = profile.get("digit_ratio", 0) >= 0.06
        if split_options:
            reasons.append("数字/编号密度高，疑似习题册，打开选项断行")

    tall_image_cap = profile["page_pt"][1] / max(1.0, profile["page_pt"][0]) > 1.3
    if tall_image_cap:
        notes.append("页面偏狭长，细高图（跨页括号等）需限宽")

    plan = {
        "book_class": kind,
        "pages": pages,
        "page_pt": profile["page_pt"],
        "tier": tier_final,
        "ocr_mode": ocr_mode,
        "layout": "reflow",            # 默认重排流式；要还原原书版面改成 preserve
        "engine": engine,
        "chunk_pages": chunk,
        "cleanup": {
            "split_options": split_options,
            "drop_running_heads": False,      # 保真模式下页眉页码要留着
            "keep_page_numbers": True,
            "tall_image_max_ratio": 1.4,
            "tall_image_width": "38%",
        },
        "metrics": metrics or {},
        "reasons": reasons,
        "notes": notes,
    }
    return plan


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", required=True)
    ap.add_argument("--metrics", help="抽样解析得到的真实指标（可选）")
    ap.add_argument("-o", "--out", required=True)
    a = ap.parse_args()

    profile = json.loads(Path(a.profile).read_text(encoding="utf-8"))
    metrics = json.loads(Path(a.metrics).read_text(encoding="utf-8")) if a.metrics else None
    plan = decide(profile, metrics)

    Path(a.out).write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"方案：{plan['book_class']}｜{plan['tier']} / ocr-mode={plan['ocr_mode']} / "
          f"layout={plan['layout']} / engine={plan['engine']}")
    if plan["chunk_pages"]:
        print(f"  分段：每 {plan['chunk_pages']} 页一段")
    for r in plan["reasons"]:
        print("  ·", r)
    for n in plan["notes"]:
        print("  !", n)
    print(f"  已写入 {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
