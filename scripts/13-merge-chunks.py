#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
13 合并分段产物：_chunks\\chunk-*.zip → output\\<Book>\\merged\\

为什么要合并：
  分段解析时每段的 middle_json 里页码是从 0 开始的局部页码、插图名里也带着局部页码；
  build_preserve.py 需要一份"整本连续"的 middle_json 才能保证页序、页眉页码正确。
  本脚本负责：页码整体平移、插图按页重命名（page_12_→page_731_）、正文拼接。

顺带产出 metrics.json —— 用真实数据回填方案（公式/页、图/页、表/页、选项密度），
可以再喂给 31-plan.py 做二次校准。

用法：
    python scripts/13-merge-chunks.py --book "离散数学及其应用_第8版"
    python scripts/13-merge-chunks.py --chunks output\\某书\\_chunks -o output\\某书\\merged
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

IMG_PAGE = re.compile(r"page_(\d+)_")
OPTION_HEAD = re.compile(r"^\s*[\(\（]?([a-dA-D])[\)\）\.、．:：]")


def extract(zp: Path) -> Path:
    tmp = zp.with_suffix(".unzip")
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zp) as z:
        z.extractall(tmp)
    return tmp


def find_middle(tmp: Path) -> Path:
    for name in ("middle.json", "middle_json.json"):
        if (tmp / name).exists():
            return tmp / name
    cands = list(tmp.rglob("middle*.json"))
    if not cands:
        raise SystemExit(f"{tmp} 里找不到 middle_json.json")
    return cands[0]


def count_stats(pages: list[dict], stats: dict) -> None:
    for p in pages:
        for b in p.get("blocks", []):
            t = b.get("type")
            if t == "equation":
                stats["equations"] += 1
            elif t in ("image", "chart"):
                stats["images"] += 1
            elif t == "table":
                stats["tables"] += 1
            elif t in ("doc_title", "paragraph_title"):
                stats["titles"] += 1
            elif t in ("text", "ref_text"):
                stats["text_blocks"] += 1
                for c in b.get("content", []) or []:
                    s = c.get("content") if isinstance(c, dict) else None
                    if isinstance(s, str):
                        stats["text_chars"] += len(s)
                        if OPTION_HEAD.match(s):
                            stats["option_heads"] += 1


def merge(book_dir: Path, chunk_pages: int, out: Path) -> dict:
    chunks = sorted((book_dir / "_chunks").glob("chunk-*.zip"))
    if not chunks:
        raise SystemExit(f"{book_dir / '_chunks'} 里没有 chunk-*.zip")

    if out.exists():
        shutil.rmtree(out, ignore_errors=True)
    (out / "images").mkdir(parents=True)

    all_pages: list[dict] = []
    head: dict = {}
    md_parts: list[str] = []
    offset = 0
    stats = {"equations": 0, "images": 0, "tables": 0, "titles": 0,
             "text_chars": 0, "option_heads": 0, "text_blocks": 0}

    for k, zp in enumerate(chunks, 1):
        tmp = extract(zp)
        data = json.loads(find_middle(tmp).read_text(encoding="utf-8"))
        pages = data.get("pages", [])
        if not pages:
            print(f"  ! {zp.name} 里没有页，跳过", file=sys.stderr)
            shutil.rmtree(tmp, ignore_errors=True)
            continue

        if not head:
            head = {kk: vv for kk, vv in data.items() if kk != "pages"}

        # 判断本段页码是局部（0 起）还是全局
        local_max = max(int(p.get("page_idx", 0)) for p in pages)
        local = local_max < chunk_pages + 5
        shift = offset if local else 0

        # 插图按页重命名并拷进 merged\images
        img_src = next((tmp / d for d in ("images", "img") if (tmp / d).is_dir()), None)
        rename: dict[str, str] = {}
        if img_src:
            for f in sorted(img_src.iterdir()):
                if not f.is_file():
                    continue
                m = IMG_PAGE.match(f.name)
                new = f"page_{int(m.group(1)) + shift}_{f.name[m.end():]}" if m else f.name
                if new != f.name:
                    rename[f.name] = new
                shutil.copy2(f, out / "images" / new)

        blob = json.dumps(data, ensure_ascii=False)
        if rename:
            for old, new in rename.items():
                blob = blob.replace(old, new)
        data = json.loads(blob)

        for p in data.get("pages", []):
            p["page_idx"] = int(p.get("page_idx", 0)) + shift

        page_list = data.get("pages", [])
        all_pages.extend(page_list)
        count_stats(page_list, stats)

        md = None
        for name in ("markdown.md", "full.md"):
            if (tmp / name).exists():
                md = tmp / name
                break
        if md is None:
            cands = list(tmp.glob("*.md"))
            md = cands[0] if cands else None
        if md:
            md_parts.append(f"\n<!-- ===== chunk {k}: 第 {offset + 1}-{offset + len(pages)} 页 ===== -->\n")
            md_parts.append(md.read_text(encoding="utf-8", errors="ignore"))

        print(f"  [{k}/{len(chunks)}] {zp.name}: {len(pages)} 页  "
              f"（页码 {offset}–{offset + len(pages) - 1}{'，局部已平移' if local else ''}）")
        offset += len(pages)
        shutil.rmtree(tmp, ignore_errors=True)

    merged = dict(head)
    merged["pages"] = all_pages
    (out / "middle_json.json").write_text(json.dumps(merged, ensure_ascii=False), encoding="utf-8")
    if md_parts:
        (out / "markdown-合并.md").write_text("".join(md_parts), encoding="utf-8")

    n = max(1, len(all_pages))
    metrics = {
        "pages": len(all_pages),
        "equations_per_page": round(stats["equations"] / n, 2),
        "images_per_page": round(stats["images"] / n, 2),
        "tables_per_page": round(stats["tables"] / n, 2),
        "titles_per_page": round(stats["titles"] / n, 2),
        "option_density": round(stats["option_heads"] / max(1, stats["text_blocks"]), 3),
        "text_chars": stats["text_chars"],
        "image_files": len(list((out / "images").iterdir())),
    }
    (out / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    return metrics


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--book", help="output\\ 下的书名")
    ap.add_argument("--chunks", help="直接指定 _chunks 目录")
    ap.add_argument("-o", "--out", help="合并输出目录（默认 output\\<book>\\merged）")
    ap.add_argument("--chunk-pages", type=int, default=0)
    a = ap.parse_args()

    root = Path(__file__).resolve().parent.parent
    if a.chunks:
        book_dir = Path(a.chunks).resolve().parent
    elif a.book:
        book_dir = root / "output" / a.book
    else:
        raise SystemExit("需要 --book 或 --chunks")

    chunk_pages = a.chunk_pages
    plan = book_dir / "plan.json"
    if not chunk_pages and plan.exists():
        chunk_pages = json.loads(plan.read_text(encoding="utf-8")).get("chunk_pages") or 0
    if not chunk_pages:
        chunk_pages = 100

    out = Path(a.out) if a.out else book_dir / "merged"
    metrics = merge(book_dir, chunk_pages, out)

    print(f"\n合并完成 → {out}")
    print(f"  {metrics['pages']} 页｜公式 {metrics['equations_per_page']}/页｜"
          f"图 {metrics['images_per_page']}/页｜表 {metrics['tables_per_page']}/页｜"
          f"选项密度 {metrics['option_density']}")
    print(f"  插图 {metrics['image_files']} 个")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
