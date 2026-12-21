#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
从 middle_json.json 重建 Markdown（结构感知版）。

为什么不用 MinerU 自带的 markdown.md：
  - 它把页眉(header)、页码(page_number)、页脚一并当正文写进去，
    正文里就出现 "嵌入式计算 5 常高效"、"68 当讨论程序调用时…" 这类噪声；
  - 它把章标题、节标题、示例框全压成同一个 ##，层级信息丢失，
    重建出的 PDF 自然分不清大标题小标题。

middle_json 里这些信息是分好的：doc_title / paragraph_title / image(+caption) /
table(+html) / equation / code / header / page_number / page_footnote。

层级规则：
    doc_title（+ 章节号）  -> 1 级：第 N 章 章名
    X.Y                    -> 2 级
    X.Y.Z                  -> 3 级
    示例/本章要点/问题/…   -> 4 级（特殊框）

用法：
    python scripts/md_from_json.py <middle_json.json> -o <out.md> [--images-dir images]
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from clean_md import table_to_md
from normalize_math import normalize_latex

DROP_TYPES = {"header", "footer", "page_number", "aside_text", "index"}

SPECIAL_TITLE = re.compile(
    r"^(设计示例|应用示例|编程示例|示例|案例|本章要点|小结|本章小结|我们学到了什么|"
    r"扩展阅读|进一步阅读|问题|习题|上机练习|练习|总结|要点)"
)
SEC_NUM = re.compile(r"^(\d+)((?:\.\d+)+)\s*")   # 必须有小数点：X.Y 起算，避免把 "2018 年" 当标题


FOOTNOTE_MARK = re.compile(r"^\s*\^?\s*\{?\s*(?:\\(?:ominus|oplus|ast|dagger)|[①②③④⑤⑥⑦⑧⑨⑩])\s*\}?\s*$")


def block_text(b: dict) -> str:
    raw = b.get("content")
    if isinstance(raw, str):          # equation 等块的 content 直接就是字符串
        return normalize_latex(raw.strip()) if b.get("type") == "equation" else raw.strip()
    out = []
    for c in raw or []:
        if not isinstance(c, dict):
            continue
        t = c.get("content")
        ct = c.get("type", "")
        if isinstance(t, list):
            t = " ".join(x.get("content", "") for x in t if isinstance(x, dict))
        if not isinstance(t, str) or not t.strip():
            continue
        if "equation_inline" in ct:
            if FOOTNOTE_MARK.match(t):
                continue          # 纯脚注标记，不进正文
            out.append(f"${normalize_latex(t.strip())}$")     # 行内公式必须带上 $，否则 \mu 会当普通字符印出来
        else:
            out.append(t.strip())
    return " ".join(x for x in out if x)


def heading_level(title: str) -> int:
    t = title.strip()
    m = SEC_NUM.match(t)
    if m:
        return 2 + min(m.group(2).count("."), 2) - 1   # X.Y -> 2，X.Y.Z -> 3
    if SPECIAL_TITLE.match(t):
        return 4
    return 2


RE_CHAPTER_HDR = re.compile(r"^第\s*(\d+)\s*章")
# 书里"全书概览""目录"处常有 "第3章:CPU"、"第 3 章 CPU" 这样的权威写法
RE_CHAPTER_NAMED = re.compile(r"第\s*(\d+)\s*章\s*[:：]\s*([^\s，。、；：）)]{1,20})")


def scan(data: dict):
    """两遍扫描的前半：推出 章号 -> 章名。

    章名来源优先级：
      1) 正文/目录里明确的 "第N章:XXX"（最权威）
      2) doc_title
      3) 该页第一个非特殊、无编号的 paragraph_title（很多书章标题被识别成这种）
    章号来源：页眉里的"第N章" > 该页第一个 X.Y 节号
    """
    explicit: dict[int, str] = {}
    guess: dict[int, str] = {}

    for pg in data["pages"]:
        doc_title = None
        cand_title = None
        num = None
        for b in pg.get("blocks", []):
            ty = b.get("type")
            txt = block_text(b)
            if not txt:
                continue
            for m in RE_CHAPTER_NAMED.finditer(txt):
                name = re.sub(r"[.．·…\s]+\d*\s*$", "", m.group(2).strip())
                if name: explicit.setdefault(int(m.group(1)), name)
            if ty == "header" and num is None:
                m = RE_CHAPTER_HDR.match(txt)
                if m:
                    num = int(m.group(1))
            elif ty == "doc_title" and doc_title is None:
                doc_title = txt
            elif ty == "paragraph_title":
                m = SEC_NUM.match(txt)
                if m:
                    if num is None:
                        num = int(m.group(1))
                    break          # 遇到第一个正式节标题就停
                elif cand_title is None and txt and not SPECIAL_TITLE.match(txt):
                    cand_title = txt
        title = doc_title or cand_title
        if num and title:
            guess.setdefault(num, title)

    merged = dict(guess)
    merged.update(explicit)      # 明确写法覆盖猜测
    return merged


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("json_path")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--images-dir", default="images")
    a = ap.parse_args()

    data = json.loads(Path(a.json_path).read_text(encoding="utf-8"))
    chapter_titles = scan(data)

    lines: list[str] = []
    stats = {"drop": 0, "img": 0, "table": 0, "table_text": 0,
             "eq": 0, "eq_img": 0, "code": 0, "h": 0, "ch": 0}
    cur_ch = 0

    for pg in data["pages"]:
        for b in pg.get("blocks", []):
            ty = b.get("type")

            if ty in DROP_TYPES:
                stats["drop"] += 1
                continue

            if ty == "doc_title":
                # 章标题的插入点在第一个 X.Y 标题处（见下），这里不重复输出
                continue

            if ty == "paragraph_title":
                txt = block_text(b)
                if not txt:
                    continue
                m = SEC_NUM.match(txt)
                if m:
                    num = int(m.group(1))
                    if num != cur_ch:
                        cur_ch = num
                        title = chapter_titles.get(num, "")
                        head = f"第 {num} 章" + (f" {title}" if title else "")
                        lines.append("# " + head)
                        lines.append("")
                        stats["ch"] += 1
                elif txt == chapter_titles.get(cur_ch):
                    continue      # 章标题已作为一级标题输出过，别重复
                lines.append("#" * heading_level(txt) + " " + txt)
                lines.append("")
                stats["h"] += 1
                continue

            if ty in ("text", "ref_text"):
                txt = block_text(b)
                if txt:
                    lines += [txt, ""]
                continue

            if ty == "equation":
                latex = block_text(b).strip()
                img = b.get("image_path")
                if latex:
                    lines += ["$$", latex, "$$", ""]
                    stats["eq"] += 1
                elif img:
                    # flash 档只裁图不给 LaTeX，那就退化成插图，别把公式丢掉
                    lines += [f"![]({a.images_dir}/{Path(img).name})", ""]
                    stats["eq_img"] += 1
                continue

            if ty == "code":
                body = block_text(b).strip()
                if body:
                    lines += ["```", body, "```", ""]
                    stats["code"] += 1
                continue

            if ty in ("image", "chart"):
                path = cap = None
                for c in b.get("content", []) or []:
                    if not isinstance(c, dict):
                        continue
                    if c.get("type") in ("image_body", "chart_body", "image"):
                        path = c.get("image_path") or path
                    elif c.get("type") in ("image_caption", "chart_caption"):
                        cap = block_text(c) or cap
                if path:
                    lines += [f"![]({a.images_dir}/{Path(path).name})", ""]
                    stats["img"] += 1
                if cap:
                    lines += [cap, ""]
                continue

            if ty == "table":
                html = cap = None
                for c in b.get("content", []) or []:
                    if not isinstance(c, dict):
                        continue
                    if c.get("type") == "table_body":
                        html = c.get("content") or html
                    elif c.get("type") in ("table_caption", "table_footnote"):
                        cap = block_text(c) or cap
                if cap:
                    lines += [cap, ""]
                if html and "<t" in str(html):
                    lines += [table_to_md(html), ""]
                    stats["table"] += 1
                elif html:
                    # flash 档的表格是排版文本而非 HTML，用代码块保住对齐
                    lines += ["```", str(html).strip(), "```", ""]
                    stats["table_text"] += 1
                continue

            if ty == "page_footnote":
                txt = block_text(b)
                if txt:
                    lines += [f"> {txt}", ""]
                continue

    md = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip() + "\n"

    # 细高图（比如跨页大括号）按 100% 宽会撑满整页，给个宽度上限
    img_root = Path(a.out).parent / a.images_dir
    fixed = []
    for ln in md.splitlines():
        m = re.match(r"^!\[\]\(([^)]+)\)$", ln.strip())
        if m and img_root.exists():
            p = img_root / Path(m.group(1)).name
            try:
                from PIL import Image
                with Image.open(p) as im:
                    w, h = im.size
                if h / max(w, 1) > 1.4:
                    ln = f"![]({m.group(1)}){{width=38%}}"
            except Exception:
                pass
        fixed.append(ln)
    md = "\n".join(fixed) + "\n"

    Path(a.out).write_text(md, encoding="utf-8")

    print(f"重建完成：{a.out}")
    print(f"  章 {stats['ch']}｜标题 {stats['h']}｜图 {stats['img']}｜真表格 {stats['table']}｜"
          f"文本化表格 {stats['table_text']}｜公式 {stats['eq']}（图 {stats['eq_img']}）｜"
          f"代码 {stats['code']}｜丢弃页眉页码 {stats['drop']} 块")
    print(f"  字符 {len(md):,}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

