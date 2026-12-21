#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
Markdown 清洗：把 MinerU 输出里不利于重建 PDF 的杂质处理掉。

处理项：
1. 去掉 <div class="docvortex-..."> 这类包装（LaTeX/Typst 都不认 HTML div，
   留着会在成品里变成一段乱码或直接被丢掉）
2. HTML <table> 转成 Markdown 管道表（pandoc 对 markdown 里的 raw HTML 表格
   在 typst/latex 输出时会丢弃，必须提前转成原生表）
3. 删掉正文里独立成行的页码（"66"、"第 12 页"）
4. 报告"代码块把正文吞进去"的可疑位置（不自动改，交人工确认）

用法：
    python scripts/clean_md.py <file.md> [--dry-run]
"""
from __future__ import annotations

import argparse
import re
from html.parser import HTMLParser
from pathlib import Path

from normalize_math import normalize_latex, normalize_markdown

RE_DIV_OPEN = re.compile(r"<div[^>]*docvortex[^>]*>", re.I)
RE_DIV_CLOSE = re.compile(r"</div>", re.I)
# 脚注等行内包装：<small>、<span ...> 在 typst/latex 里都是 raw_html，
# 会被整段丢掉（含里面的译者注正文），只剥标签、保留文字
RE_INLINE_TAG = re.compile(r"</?(?:small|span|sup|sub|font|u|mark)\b[^>]*>", re.I)
RE_ESCAPED_BULLET = re.compile(r"(?m)^\\-\s+")
RE_TABLE = re.compile(r"<table[^>]*>.*?</table>", re.I | re.S)
# VLM 偶尔把脚注上标输出成裸 ^{①}，Typst/LaTeX 都不认，直接去掉
RE_SUP_TOKEN = re.compile(r"\^\s*\{?\s*[①②③④⑤⑥⑦⑧⑨⑩]+\s*\}?")
RE_LOOSE_PAGENO = re.compile(r"(?m)^\s*(?:\d{1,4}|第\s*\d+\s*页|\d+\s*/\s*\d+)\s*$")
# 习题的选项 a) b) c) d) 常被 VLM 拼成一整段，按选项符断行
RE_OPT = re.compile(r"(?<![A-Za-z0-9])([a-d])\)\s*")


def strip_loose_pagenos(txt: str) -> str:
    """删掉独立成行的页码，但跳过 $$ 公式块和代码块。"""
    out: list[str] = []
    in_math = in_fence = False
    for ln in txt.splitlines():
        s = ln.strip()
        if s.startswith("```"):
            in_fence = not in_fence
            out.append(ln)
            continue
        if not in_fence and s == "$$":
            in_math = not in_math
            out.append(ln)
            continue
        if not in_fence and not in_math and RE_LOOSE_PAGENO.fullmatch(ln):
            continue
        out.append(ln)
    return "\n".join(out)


def split_options(text: str) -> str:
    """把被拼成一行的习题选项拆开。

    两种形态：
      1) 纯文本 "a) … b) …"
      2) 被 VLM 塞进公式里 "$\\mathbf{a}) A-B=…$ $\\mathbf{b}) …$"
         —— 这种要把 \\mathbf{a}) 从数学环境里拿出来当行首标签
    """
    out = []
    for ln in text.splitlines():
        # 形态 2：行内出现 \mathbf{x}) 选项符（哪怕只有一个，比如只有 e) 被包进公式）
        if len(ln) > 25 and re.search(r"\\mathbf\{[a-e]\}\)", ln):
            ln = re.sub(r"\$\s*\\mathbf\{([a-e])\}\)\s*", r"\n\1) $", ln)
            out.extend(x.strip() for x in ln.splitlines() if x.strip())
            continue

        if ln.lstrip().startswith(("-", "*", "|", "#", ">", "```", "$", "!")) or len(ln) < 20:
            out.append(ln)
            continue
        marks = list(RE_OPT.finditer(ln))
        if len(marks) >= 2:
            pieces, prev = [], 0
            for m in marks:
                if m.start() > prev:
                    pieces.append(ln[prev:m.start()].rstrip())
                prev = m.start()
            pieces.append(ln[prev:])
            out.extend(p for p in (x.strip() for x in pieces) if p)
        else:
            out.append(ln)
    return "\n".join(out)


class TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[tuple[str, int]]] = []
        self._row: list[tuple[str, int]] | None = None
        self._cell: list[str] | None = None
        self._span = 1
        self._eq_depth = 0
        self._eq_buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th"):
            self._cell = []
            self._span = int(a.get("colspan") or 1)
        elif tag == "eq":
            self._eq_depth += 1
            if self._eq_depth == 1:
                self._eq_buf = []
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")

    def handle_endtag(self, tag):
        if tag == "eq" and self._eq_depth:
            self._eq_depth -= 1
            if self._eq_depth == 0 and self._cell is not None:
                math = normalize_latex("".join(self._eq_buf).strip())
                if math:
                    # MinerU 用 <eq> 标记表格里的公式，丢掉标签会变成裸 b_{31}、丢了下标/符号
                    self._cell.append(f"${math}$")
                self._eq_buf = []
        elif tag in ("td", "th") and self._cell is not None and self._row is not None:
            text = re.sub(r"\s+", " ", "".join(self._cell)).strip()
            self._row.append((text, self._span))
            self._cell = None
            self._span = 1
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._eq_depth:
            self._eq_buf.append(data)
        elif self._cell is not None:
            self._cell.append(data)


def table_to_md(html: str) -> str:
    p = TableParser()
    p.feed(html)
    rows = p.rows
    if not rows:
        return ""
    width = max(sum(s for _, s in r) for r in rows)

    def expand(row):
        out: list[str] = []
        for text, span in row:
            out.append(text)
            out.extend([""] * (span - 1))
        return out + [""] * (width - len(out))

    grid = [expand(r) for r in rows]
    header = grid[0]
    body = grid[1:]

    def esc(s: str) -> str:
        return s.replace("|", "\\|")

    lines = ["| " + " | ".join(esc(c) for c in header) + " |",
             "| " + " | ".join("---" for _ in header) + " |"]
    lines += ["| " + " | ".join(esc(c) for c in row) + " |" for row in body]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    p = Path(a.path)
    txt = p.read_text(encoding="utf-8")
    orig = txt
    stats = {"div": 0, "table": 0, "pageno": 0, "inline": 0, "bullet": 0, "sup": 0, "opt": 0}

    # 1. docvortex div + 行内包装标签
    stats["div"] = len(RE_DIV_OPEN.findall(txt))
    txt = RE_DIV_OPEN.sub("", txt)
    txt = RE_DIV_CLOSE.sub("", txt)
    stats["inline"] = len(RE_INLINE_TAG.findall(txt))
    txt = RE_INLINE_TAG.sub("", txt)

    # 1b. MinerU 转义掉的列表符号 "\- " 还原成真列表
    stats["bullet"] = len(RE_ESCAPED_BULLET.findall(txt))
    txt = RE_ESCAPED_BULLET.sub("- ", txt)

    # 2. HTML 表格
    def repl(m):
        md = table_to_md(m.group(0))
        if not md:
            return ""
        stats["table"] += 1
        return "\n" + md + "\n"

    txt = RE_TABLE.sub(repl, txt)

    # 3. 独立页码（跳过公式块和代码块，避免把公式里的 "10" 当页码删掉）
    before = txt
    txt = strip_loose_pagenos(txt)
    stats["pageno"] = len(before.splitlines()) - len(txt.splitlines())

    # 3b. 裸上标 ^{①}
    stats["sup"] = len(RE_SUP_TOKEN.findall(txt))
    txt = RE_SUP_TOKEN.sub("", txt)

    # 3c. 习题选项 a) b) c) d) 断行
    before_lines = len(txt.splitlines())
    txt = split_options(txt)
    stats["opt"] = len(txt.splitlines()) - before_lines

    # 3d. 公式 / 特殊符号规范化（OCR 畸形 LaTeX、寄存器 $、断开的行内公式）
    txt, math_stats = normalize_markdown(txt)
    stats["math"] = math_stats["math"]

    # 4. 代码块可疑位置（只报告）
    suspicious = []
    lines = txt.splitlines()
    in_fence = False
    fence_start = 0
    for i, ln in enumerate(lines, 1):
        if ln.strip().startswith("```"):
            if not in_fence:
                in_fence, fence_start = True, i
            else:
                in_fence = False
                block = "\n".join(lines[fence_start:i - 1])
                # 代码块里出现中文句号/完整句子，往往是正文被吞进来
                if "。" in block and not block.strip().startswith(("{", "/*", "//")):
                    suspicious.append(f"{fence_start}-{i}")
    if in_fence:
        suspicious.append(f"{fence_start}-EOF(未闭合)")

    # 压缩连续空行
    txt = re.sub(r"\n{3,}", "\n\n", txt)

    print(f"清理：docvortex div {stats['div']} 处，行内包装标签 {stats['inline']} 个，"
          f"转义列表符 {stats['bullet']} 处，HTML 表格 {stats['table']} 个，裸上标 {stats['sup']} 处，"
          f"独立页码 {max(stats['pageno'], 0)} 行，公式规范化 {stats['math']} 处")
    if suspicious:
        print(f"需人工确认的代码块 {len(suspicious)} 处（行号）：{', '.join(suspicious[:15])}"
              + (" …" if len(suspicious) > 15 else ""))

    if a.dry_run:
        return 0
    if txt != orig:
        p.write_text(txt, encoding="utf-8")
        print("已写回", p.name)
    else:
        print("无需修改")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())



