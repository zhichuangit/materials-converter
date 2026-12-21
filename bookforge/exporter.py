# -*- coding: utf-8 -*-
"""课程内容包导出器（只读）：把一本书的现有产物打包为 course-package.zip。

只读导出，不修改任何现有文件、数据库或流程。协议见
knowledge-platform/docs/04-内容包协议与导入管线.md。

用法（在 materials-converter 目录下）：
    python -m bookforge export-package <书名或书目录> [-o 输出.zip] [--source-pdf 原书.pdf] [--book-id b_xxx]
"""
from __future__ import annotations

import hashlib
import json
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "course-package/v1"

DROP_TYPES = {"header", "footer", "page_number", "aside_text", "index"}
SEC_NUM = re.compile(r"^(\d+)((?:\.\d+)+)\s*")  # 必须有小数点：X.Y 起算
SPECIAL_TITLE = re.compile(
    r"^(设计示例|应用示例|编程示例|示例|案例|本章要点|小结|本章小结|我们学到了什么|"
    r"扩展阅读|进一步阅读|问题|习题|上机练习|练习|总结|要点)"
)
FOOTNOTE_MARK = re.compile(
    r"^\s*\^?\s*\{?\s*(?:\\(?:ominus|oplus|ast|dagger)|[①②③④⑤⑥⑦⑧⑨⑩])\s*\}?\s*$"
)
TAG_RE = re.compile(r"<[^>]+>")
FIXED_ZIP_TIME = (2020, 1, 1, 0, 0, 0)


class ExportError(Exception):
    """导出失败（中文原因由 CLI 打印）。"""


# ---------------------------------------------------------------------
# middle_json 解析
# ---------------------------------------------------------------------

def _find_middle_json(book_dir: Path) -> Path | None:
    for rel in ("merged/middle_json.json", "middle_json.json"):
        p = book_dir / rel
        if p.is_file():
            return p
    return None


def _block_text(b: dict) -> str:
    """拼接块文本：行内公式还原为 $…$，丢弃纯脚注标记（与 scripts/md_from_json.py 同规则）。"""
    raw = b.get("content")
    if isinstance(raw, str):
        return raw.strip()
    out: list[str] = []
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
                continue
            out.append(f"${t.strip()}$")
        else:
            out.append(t.strip())
    return " ".join(x for x in out if x)


def _heading_level(title: str) -> int:
    m = SEC_NUM.match(title.strip())
    if m:
        return 2 + min(m.group(2).count("."), 2) - 1  # X.Y -> 2, X.Y.Z -> 3
    if SPECIAL_TITLE.match(title.strip()):
        return 4
    return 2


def _table_text_from_html(html: str) -> str:
    txt = TAG_RE.sub(" ", html or "")
    return re.sub(r"\s+", " ", txt).strip()


def _norm_bbox(b: dict):
    bb = b.get("bbox")
    if isinstance(bb, (list, tuple)) and len(bb) == 4:
        return [round(float(x), 4) for x in bb]
    return None


class _AssetStore:
    """把外部图片收进 assets/<sha12>.<ext>，同内容去重。"""

    def __init__(self, book_dir: Path):
        self.book_dir = book_dir
        self.by_name: dict[str, bytes] = {}
        self.path_map: dict[str, str] = {}

    def add(self, raw_path: str | None) -> str | None:
        if not raw_path:
            return None
        key = str(raw_path).replace("\\", "/")
        if key in self.path_map:
            return self.path_map[key]
        cands = [Path(raw_path), self.book_dir / raw_path, self.book_dir / "images" / Path(raw_path).name,
                 self.book_dir / "merged" / "images" / Path(raw_path).name]
        for c in cands:
            try:
                if c.is_file():
                    data = c.read_bytes()
                    ext = (c.suffix or ".png").lower()
                    name = f"assets/{hashlib.sha1(data).hexdigest()[:12]}{ext}"
                    self.by_name[name] = data
                    self.path_map[key] = name
                    return name
            except OSError:
                continue
        return None


def _convert_blocks(data: dict, book_dir: Path, assets: _AssetStore, warnings: list[str]):
    pages = data.get("pages")
    if not isinstance(pages, list):
        raise ExportError("middle_json 格式不对：缺少 pages 数组")
    pages = sorted(pages, key=lambda p: int(p.get("page_idx", 0) or 0))
    blocks: list[dict] = []
    heading_stack: list[tuple[int, str]] = []
    order = 0
    stats = {"figures": 0, "tables": 0, "formulas": 0}
    empty_pages: list[int] = []

    def push_heading(level: int, title: str):
        while heading_stack and heading_stack[-1][0] >= level:
            heading_stack.pop()
        heading_stack.append((level, title))

    def heading_path() -> str:
        return " / ".join(t for _, t in heading_stack)

    for pg in pages:
        page_no = int(pg.get("page_idx", 0) or 0) + 1
        pblocks = pg.get("blocks") or []
        produced = 0
        for i, b in enumerate(pblocks):
            ty = b.get("type")
            if ty in DROP_TYPES:
                continue
            local_id = f"p{page_no:03d}-b{i + 1:03d}"
            base = {
                "local_id": local_id,
                "order": order,
                "page_from": page_no,
                "page_to": page_no,
                "bbox": _norm_bbox(b),
            }
            if ty in ("doc_title", "paragraph_title"):
                txt = _block_text(b)
                if not txt:
                    continue
                level = 1 if ty == "doc_title" else _heading_level(txt)
                if level == 1 and not SEC_NUM.match(txt):
                    # doc_title 无章节号时也视为一级
                    level = 1
                push_heading(level, txt)
                base.update({"type": "heading", "heading_level": level, "heading_path": heading_path(),
                             "text": txt, "markdown": "#" * max(1, min(level, 4)) + " " + txt})
            elif ty in ("text", "ref_text", "list", "page_footnote"):
                txt = _block_text(b)
                if not txt:
                    continue
                base.update({"type": "list" if ty == "list" else "paragraph", "heading_path": heading_path(),
                             "text": txt, "markdown": txt})
                if ty == "page_footnote":
                    base["meta"] = {"footnote": True}
            elif ty == "equation":
                latex = _block_text(b)
                img = assets.add(b.get("image_path"))
                if not latex and not img:
                    continue
                base.update({"type": "formula", "heading_path": heading_path(), "text": latex,
                             "latex": latex or None,
                             "markdown": f"$$\n{latex}\n$$" if latex else f"![公式]({img})"})
                if img:
                    base["asset"] = img
                stats["formulas"] += 1
            elif ty == "code":
                body = _block_text(b).strip()
                if not body:
                    continue
                base.update({"type": "code", "heading_path": heading_path(), "text": body,
                             "markdown": f"```\n{body}\n```"})
            elif ty in ("image", "chart"):
                path = cap = None
                for c in b.get("content", []) or []:
                    if not isinstance(c, dict):
                        continue
                    if c.get("type") in ("image_body", "chart_body", "image"):
                        path = c.get("image_path") or path
                    elif c.get("type") in ("image_caption", "chart_caption"):
                        cap = _block_text(c) or cap
                asset = assets.add(path)
                if path and not asset:
                    warnings.append(f"第 {page_no} 页图片缺失：{path}")
                if not asset and not cap:
                    continue
                base.update({"type": "figure", "heading_path": heading_path(), "text": cap or "",
                             "markdown": (f"![{cap or '图'}]({asset})\n\n" if asset else "") + (cap or "")})
                if asset:
                    base["asset"] = asset
                if cap:
                    base["meta"] = {"caption": cap}
                stats["figures"] += 1
            elif ty == "table":
                html_txt = cap = None
                img = None
                for c in b.get("content", []) or []:
                    if not isinstance(c, dict):
                        continue
                    if c.get("type") == "table_body":
                        html_txt = c.get("content") or html_txt
                        img = c.get("image_path") or img
                    elif c.get("type") in ("table_caption", "table_footnote"):
                        cap = _block_text(c) or cap
                txt = _table_text_from_html(str(html_txt or ""))
                if not txt and not cap and not img:
                    continue
                full_text = " ".join(x for x in (cap or "", txt) if x).strip()
                md = ((cap + "\n\n") if cap else "") + (str(html_txt) if html_txt and "<t" in str(html_txt) else txt)
                base.update({"type": "table", "heading_path": heading_path(), "text": full_text,
                             "html": str(html_txt) if html_txt else None, "markdown": md})
                asset = assets.add(img)
                if asset:
                    base["asset"] = asset
                stats["tables"] += 1
            else:
                txt = _block_text(b)
                if not txt:
                    continue
                base.update({"type": "paragraph", "heading_path": heading_path(), "text": txt,
                             "markdown": txt, "meta": {"origin_type": ty}})
            # 清理 None 字段，保持行紧凑
            base = {k: v for k, v in base.items() if v is not None}
            blocks.append(base)
            order += 1
            produced += 1
        if produced == 0:
            empty_pages.append(page_no)

    return blocks, stats, empty_pages


def _build_chapter_tree(blocks: list[dict]) -> list[dict]:
    """由 heading 块（层级 1–3）构建嵌套章节树。"""
    roots: list[dict] = []
    stack: list[tuple[int, dict]] = []
    for b in blocks:
        if b["type"] != "heading":
            continue
        lvl = int(b.get("heading_level") or 1)
        if lvl > 3:
            continue
        node = {"title": b["text"], "level": lvl, "local_block_id": b["local_id"], "children": []}
        while stack and stack[-1][0] >= lvl:
            stack.pop()
        if stack:
            stack[-1][1]["children"].append(node)
        else:
            roots.append(node)
        stack.append((lvl, node))
    return roots


def _find_pdfs(book_dir: Path) -> list[Path]:
    out: list[Path] = []
    for p in sorted(book_dir.glob("*.pdf")):
        if p.is_file():
            out.append(p)
    return out


def _zip_write(zf: zipfile.ZipFile, name: str, data: bytes) -> None:
    zi = zipfile.ZipInfo(name, date_time=FIXED_ZIP_TIME)
    zi.compress_type = zipfile.ZIP_DEFLATED
    zi.external_attr = 0o600 << 16
    zf.writestr(zi, data)


def export_course_package(
    book_dir: Path | str,
    out_zip: Path | str | None = None,
    source_pdf: Path | str | None = None,
    book_id: str | None = None,
    book_slug: str | None = None,
) -> dict:
    """导出一本书为 course-package.zip，返回摘要字典。失败抛 ExportError。"""
    book_dir = Path(book_dir)
    if not book_dir.is_dir():
        # 允许传书名：在默认 output 目录下找
        try:
            from . import config as _cfg
            cand = _cfg.OUTPUT_DIR / str(book_dir)
            if cand.is_dir():
                book_dir = cand
        except Exception:
            pass
    if not book_dir.is_dir():
        raise ExportError(f"找不到书目录：{book_dir}")
    mid_path = _find_middle_json(book_dir)
    if not mid_path:
        raise ExportError(
            "找不到解析产物 middle_json.json（merged/middle_json.json 或 middle_json.json）。"
            "请先在 BookForge 里完成解析/合并，或重新上传源文件后跑一遍解析，再导出。"
        )
    try:
        data = json.loads(mid_path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        raise ExportError(f"读取 middle_json 失败：{e}") from e

    warnings: list[str] = []
    profile: dict = {}
    prof_path = book_dir / "book-profile.json"
    if prof_path.is_file():
        try:
            profile = json.loads(prof_path.read_text(encoding="utf-8"))
        except Exception:
            profile = {}
    else:
        warnings.append("缺少 book-profile.json（继续导出，元信息从目录名推断）")

    assets = _AssetStore(book_dir)
    blocks, stats, empty_pages = _convert_blocks(data, book_dir, assets, warnings)
    if not blocks:
        raise ExportError("middle_json 中没有可导出的正文块（全部被过滤或为空）")

    out_zip = Path(out_zip) if out_zip else (book_dir / "course-package.zip")
    out_zip.parent.mkdir(parents=True, exist_ok=True)

    title = str(profile.get("title") or profile.get("name") or book_dir.name).strip()
    page_count = int(profile.get("pages") or len(data.get("pages") or []))

    # 文档文件
    reflow_pdf = None
    pdfs = _find_pdfs(book_dir)
    if pdfs:
        reflow_pdf = max(pdfs, key=lambda p: p.stat().st_size)
    src_pdf = Path(source_pdf) if source_pdf else None
    if src_pdf and not src_pdf.is_file():
        warnings.append(f"指定的源 PDF 不存在：{src_pdf}")
        src_pdf = None
    if src_pdf is None:
        # 尝试 input/<书名>/ 下同名 PDF（仅当书目录名与书名一致时）
        try:
            from . import config as _cfg
            cand_dir = _cfg.INPUT_DIR / (book_slug or book_dir.name)
            if cand_dir.is_dir():
                cands = sorted(cand_dir.glob("*.pdf"))
                if cands:
                    src_pdf = cands[0]
        except Exception:
            pass

    blocks_bytes = "".join(json.dumps(b, ensure_ascii=False) + "\n" for b in blocks).encode("utf-8")
    # 文档文件清单（在 manifest 之前初始化）
    files_meta: list[dict] = []

    manifest: dict = {
        "schema": SCHEMA,
        "title": title,
        "author": str(profile.get("author") or ""),
        "publisher": str(profile.get("publisher") or ""),
        "page_count": page_count,
        "stats": {"blocks": len(blocks), **stats},
        "source": {
            "engine": "bookforge",
            "book_id": book_id or "",
            "book_slug": book_slug or book_dir.name,
            "exported_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "sha256": "",
        },
        "chapter_tree": _build_chapter_tree(blocks),
        "files": files_meta,
        "warnings": warnings,
    }

    # 先把文件列表定下来（manifest 里要引用），再算正文指纹
    ai_items: list[tuple[str, bytes]] = []
    ai_dirs = [book_dir / "ai"]
    if book_id:
        try:
            from . import config as _cfg
            ai_dirs.append(_cfg.DATA_DIR / "ai" / book_id)
        except Exception:
            pass
    for ad in ai_dirs:
        if ad.is_dir():
            for f in sorted(ad.rglob("*")):
                if f.is_file() and f.stat().st_size <= 5 * 1024 * 1024:
                    ai_items.append((f"ai/{f.relative_to(ad).as_posix()}", f.read_bytes()))
            if ai_items:
                break
    for fname in ("summary.json", "tags.json", "chapter_tree.json"):
        f = book_dir / fname
        if f.is_file() and not any(n.endswith(fname) for n, _ in ai_items):
            ai_items.append((f"ai/{fname}", f.read_bytes()))

    # 正文指纹：不含 sha256 自身与 exported_at
    sha_src = dict(manifest)
    sha_src["source"] = {k: v for k, v in manifest["source"].items() if k not in ("sha256", "exported_at")}
    h = hashlib.sha256()
    h.update(json.dumps(sha_src, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    h.update(blocks_bytes)
    manifest["source"]["sha256"] = h.hexdigest()

    # 写 zip
    file_blobs: list[tuple[str, bytes]] = []
    if reflow_pdf:
        files_meta.append({"kind": "pdf_reflow", "path": f"files/{reflow_pdf.name}"})
        file_blobs.append((f"files/{reflow_pdf.name}", reflow_pdf.read_bytes()))
    else:
        warnings.append("书目录下没有成品 PDF，仅导出结构化块")
    if src_pdf and (not reflow_pdf or src_pdf.resolve() != reflow_pdf.resolve()):
        files_meta.append({"kind": "pdf_original", "path": "files/original.pdf", "pages": page_count})
        file_blobs.append(("files/original.pdf", src_pdf.read_bytes()))
    manifest["files"] = files_meta

    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        _zip_write(zf, "manifest.json", manifest_bytes)
        _zip_write(zf, "blocks.jsonl", blocks_bytes)
        for name, blob in sorted(assets.by_name.items()):
            _zip_write(zf, name, blob)
        for name, blob in sorted(file_blobs, key=lambda x: x[0]):
            _zip_write(zf, name, blob)
        for name, blob in sorted(ai_items, key=lambda x: x[0]):
            _zip_write(zf, name, blob)

    return {
        "zip": str(out_zip),
        "title": title,
        "blocks": len(blocks),
        "assets": len(assets.by_name),
        "files": len(files_meta),
        "ai": len(ai_items),
        "empty_pages": empty_pages,
        "warnings": warnings,
        "sha256": manifest["source"]["sha256"],
        "size": out_zip.stat().st_size,
    }


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="bookforge export-package", description="导出课程内容包 course-package.zip（只读）")
    ap.add_argument("target", help="书目录（output/<书名>）或书名")
    ap.add_argument("-o", "--out", default=None, help="输出 zip 路径（默认 output/<书名>/course-package.zip）")
    ap.add_argument("--source-pdf", default=None, help="原书 PDF 路径（可选，作为 pdf_original）")
    ap.add_argument("--book-id", default=None, help="BookForge 书 id（可选，用于附带 data/ai/<id> 的 AI 产出）")
    ap.add_argument("--book-slug", default=None, help="书 slug（可选）")
    a = ap.parse_args(argv)
    try:
        r = export_course_package(a.target, a.out, a.source_pdf, a.book_id, a.book_slug)
    except ExportError as e:
        print(f"导出失败：{e}")
        return 1
    print("导出完成：" + r["zip"])
    print(f"  书名：{r['title']}  块：{r['blocks']}  资源：{r['assets']}  文档：{r['files']}  AI 产出：{r['ai']}")
    if r["empty_pages"]:
        print(f"  空页（{len(r['empty_pages'])} 页）：{r['empty_pages'][:20]}")
    for w in r["warnings"]:
        print("  [warn] " + w)
    print(f"  sha256：{r['sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())