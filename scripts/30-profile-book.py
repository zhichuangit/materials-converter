#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
30 书籍体检：只看 PDF 本身，不跑模型，秒级出结果。

产出 book-profile.json，供 31-plan.py 决定解析方案。

判断依据（都不需要 GPU）：
  - 页数、文件体积、页面尺寸（pt → 推断原始印刷开本）
  - 抽样页的文字层：字符数、中文占比、乱码率（U+FFFD / 生僻替换符）
  - 每页图片数（pypdf 资源字典），判断是不是整页扫描
  - 文字层里的数学符号密度（∑ ∫ √ ≤ ⊂ ∪ …），粗略估计公式密度
  - 行/段特征：数字编号密度（判断是不是习题册/讲义）

用法：
    python scripts/30-profile-book.py "G:\\某书.pdf" -o output\\某书\\book-profile.json
"""
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

MATH_SYMBOLS = "∑∫√≤≥≈≠≡∂∇∞⊂⊃∪∩∈∉∀∃±×÷⇒⇔←→↔∠⊥∥"
GREEK = "αβγδεζηθλμνξπρστυφχψωΑΒΓΔΘΛΞΠΣΦΨΩ"
CJK = re.compile(r"[\u4e00-\u9fff]")
REPLACEMENT = "\ufffd"


def page_text(page) -> str:
    try:
        return page.extract_text() or ""
    except Exception:
        return ""


def count_images(page) -> int:
    try:
        return len(list(page.images))
    except Exception:
        return 0


def budget(pages: int) -> list[int]:
    """抽样页：均匀取最多 24 页，跳过首 2 页（封面/版权页信息量低）。"""
    if pages <= 24:
        return list(range(pages))
    step = max(1, (pages - 2) // 22)
    idx = list(range(2, pages, step))[:24]
    return idx


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("-o", "--out", required=True)
    a = ap.parse_args()

    import pypdf

    p = Path(a.pdf)
    reader = pypdf.PdfReader(str(p))
    n = len(reader.pages)
    size_mb = round(p.stat().st_size / 1048576, 1)
    box = reader.pages[0].mediabox
    w_pt, h_pt = float(box.width), float(box.height)

    idxs = budget(n)
    chars, cjk, repl, imgs, math_sym, greek, digits = [], 0, 0, [], 0, 0, 0
    empty_pages = 0
    total_chars = 0

    for i in idxs:
        t = page_text(reader.pages[i])
        total_chars += len(t)
        chars.append(len(t))
        if len(t.strip()) < 20:
            empty_pages += 1
        cjk += len(CJK.findall(t))
        repl += t.count(REPLACEMENT)
        math_sym += sum(t.count(c) for c in MATH_SYMBOLS)
        greek += sum(t.count(c) for c in GREEK)
        digits += sum(c.isdigit() for c in t)
        imgs.append(count_images(reader.pages[i]))

    sampled = max(1, len(idxs))
    avg_chars = total_chars / sampled
    cjk_ratio = cjk / max(1, total_chars)
    # 乱码率：替换符 + 控制符 + 私用区字符占比
    weird = repl + sum(1 for ch in "".join(page_text(reader.pages[i]) for i in idxs[:6])
                       if unicodedata.category(ch) in ("Co", "Cn", "Cs"))
    garbage_ratio = weird / max(1, total_chars)
    avg_imgs = sum(imgs) / sampled
    page_area_cm2 = (w_pt / 72 * 2.54) * (h_pt / 72 * 2.54)

    # --- 分型 ---
    if avg_chars < 50:
        kind = "scanned_image"          # 纯图片，没有可用文字层
    elif avg_chars < 400:
        kind = "scanned_with_ocr"       # 扫描件 + 劣质 OCR 层（可能是出版方套的）
    else:
        kind = "native_text"            # 数字原生，文字层可信

    if kind != "native_text":
        formula_hint = "unknown"        # 没文字层，数学符号统计没意义
    else:
        per_page = math_sym / sampled
        formula_hint = "dense" if per_page >= 8 else ("some" if per_page >= 1 else "none")

    if kind == "native_text" and garbage_ratio > 0.02:
        kind = "scanned_with_ocr"       # 文字层有大量乱码，等同不可信

    profile = {
        "pdf": str(p),
        "pages": n,
        "size_mb": size_mb,
        "page_pt": [round(w_pt, 2), round(h_pt, 2)],
        "page_cm2": round(page_area_cm2, 1),
        "sampled_pages": idxs,
        "avg_chars_per_page": round(avg_chars, 1),
        "cjk_ratio": round(cjk_ratio, 3),
        "garbage_ratio": round(garbage_ratio, 4),
        "avg_images_per_page": round(avg_imgs, 2),
        "empty_text_pages_in_sample": empty_pages,
        "math_symbol_per_page": round(math_sym / sampled, 2),
        "greek_per_page": round(greek / sampled, 2),
        "digit_ratio": round(digits / max(1, total_chars), 3),
        "kind": kind,
        "formula_hint": formula_hint,
        "notes": [],
    }

    notes = profile["notes"]
    if kind == "scanned_image":
        notes.append("无文字层，必须 --ocr-mode ocr，VLM 全量识别")
    elif kind == "scanned_with_ocr":
        notes.append("有文字层但不可信（出版社 OCR 噪声），仍用 --ocr-mode ocr，不要信原生文字")
    else:
        notes.append("文字层可信，可用 --ocr-mode txt，省掉 OCR 环节")
    if avg_imgs >= 0.5 and kind != "scanned_image":
        notes.append(f"平均每页 {avg_imgs} 张图，图文混排，插图需独立裁切")
    elif kind == "scanned_image":
        notes.append("每页 1 张整页图是扫描件本身，不算插图；正文插图由 VLM 另行裁切")
    if n > 500:
        notes.append(f"{n} 页，建议分段解析（chunk）以便中断续跑")
    if page_area_cm2 < 400:
        notes.append(f"开本偏小（{page_area_cm2} cm²），字号会被缩得小，保真排版要按原尺寸走")

    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"体检完成：{n} 页 / {size_mb} MB / 页面 {w_pt:.0f}×{h_pt:.0f}pt")
    print(f"  类型 {kind}｜平均 {avg_chars:.0f} 字符/页｜图 {avg_imgs:.2f} 张/页｜"
          f"乱码率 {garbage_ratio:.3%}｜公式线索 {formula_hint}")
    for nt in notes:
        print("  ·", nt)
    print(f"  已写入 {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
