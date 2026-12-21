# -*- coding: utf-8 -*-
"""AI-07 元数据与章节目录树：扉页/版权页 + 正文标题 → toc.ai.json（书名/作者/出版信息/章节目录）。"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from .. import config
from . import client, common, store
from .store import AiCanceled, AiError

PROMPT_VERSION = "meta-v1"

SYSTEM_PROMPT = """你是图书编目助手。给你一本文档的前几页文字（扉页/版权页/目录页）以及从正文提取的标题候选（Markdown 的 # 级标题，带层级与所在行号）。
请抽取并规范化：
- meta：title（书名，去掉书名号《》和扫描噪声）、author（作者，多位用「、」分隔；没有就给空串）、publisher（出版社）、edition（版次）、year（出版年份）、isbn（ISBN）、toc_pages（目录页码文本，如「1-12」）。
- toc：章节目录树，只列正文中真实出现的章节标题（不要把「目录」「前言」之外的分点广告/页码当成章节）。level 1–3 不跳跃（一级章、二级节、三级小节）；page 能确定才给整数（目录页里写了该章起始页码时），否则 null。最多 60 条。
- 不要编造：文字里没有的信息填空串或 null。title 必须给出，优先用扉页最显眼的书名。
只输出 JSON：
{"meta":{"title":"…","author":"…","publisher":"…","edition":"…","year":"…","isbn":"…","toc_pages":"…"},"toc":[{"level":1,"title":"第一章 …","page":1}],"confidence":0.85,"notes":["…"]}"""


def _first_pages_text(pdf: Path, n: int = 4, max_chars: int = 1600) -> list[dict]:
    out: list[dict] = []
    try:
        import pypdf

        r = pypdf.PdfReader(str(pdf))
        for i in range(min(n, len(r.pages))):
            try:
                t = r.pages[i].extract_text() or ""
            except Exception:
                t = ""
            t = re.sub(r"\n{3,}", "\n\n", t).strip()
            if t:
                out.append({"page": i + 1, "text": common.clip(t, max_chars)})
    except Exception:
        pass
    return out


def collect_headings(md_text: str, limit: int = 90) -> list[dict]:
    out: list[dict] = []
    for i, ln in enumerate(md_text.splitlines(), start=1):
        m = re.match(r"^(#{1,4})\s+(.+?)\s*#*\s*$", ln)
        if not m:
            continue
        title = re.sub(r"[*_`]", "", m.group(2)).strip()
        if len(title) < 2 or len(title) > 80:
            continue
        out.append({"line_no": i, "level": len(m.group(1)), "title": title})
        if len(out) >= limit:
            break
    return out


def validate(raw: dict) -> dict:
    meta_in = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
    meta = {}
    for k in ("title", "author", "publisher", "edition", "year", "isbn", "toc_pages"):
        meta[k] = common.clip(meta_in.get(k), 120).strip() if meta_in.get(k) is not None else ""
    meta["title"] = meta["title"].strip("《》 ")
    if not meta["title"]:
        raise AiError("AI 没有识别出书名，请稍后重试或手动修改书名")
    toc: list[dict] = []
    last_level = 0
    for it in common.as_list(raw, "toc", "chapters"):
        if not isinstance(it, dict):
            continue
        title = common.clip(it.get("title"), 100).strip()
        if not title:
            continue
        try:
            lv = int(it.get("level") or 1)
        except Exception:
            lv = 1
        lv = max(1, min(3, lv))
        # 层级不跳跃：不允许一次下降超过 1 级
        if last_level and lv > last_level + 1:
            lv = last_level + 1
        last_level = lv
        page = it.get("page")
        try:
            page = int(page) if page not in (None, "", 0) else None
        except Exception:
            page = None
        toc.append({"level": lv, "title": title, "page": page})
        if len(toc) >= 80:
            break
    return {"meta": meta, "toc": toc, "confidence": round(common.as_float(raw.get("confidence"), 0.5), 2),
            "notes": common.as_strs(raw.get("notes"), 5, 160)}


def run(book: dict, book_dir: Path, log_path: Path | None = None, cancel: threading.Event | None = None,
        job_id: str | None = None) -> dict:
    md = common.find_markdown(book_dir, book["slug"])
    if md is None:
        raise AiError("还没有可用的 Markdown 产物，请先完成解析 / 合并")
    md_text = md.read_text(encoding="utf-8", errors="replace")
    src_pdf = config.ROOT / book["source_path"]
    pages = _first_pages_text(src_pdf, 4)
    headings = collect_headings(md_text)
    payload = {"filename": book.get("filename"), "current_title": book.get("title"),
               "front_pages": pages, "headings": headings}
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "请抽取元数据与章节目录树，按约定 JSON 输出：\n" + json.dumps(payload, ensure_ascii=False)},
    ]
    common.log(log_path, f"[ai] 元数据与目录：前 {len(pages)} 页 + 标题候选 {len(headings)} 条，调用模型 {store.get_config().get('ai_model')}")
    r = client.chat_json(messages, task="meta", prompt_version=PROMPT_VERSION, book_id=book.get("id"), job_id=job_id, cancel=cancel)
    if cancel is not None and cancel.is_set():
        raise AiCanceled()
    checked = validate(r["data"])
    out = {"generated_at": store.now_iso(), "model": r["model"], "cached": r["cached"], "latency_ms": r["latency_ms"],
           "prompt_tokens": r["prompt_tokens"], "completion_tokens": r["completion_tokens"],
           "base_title": book.get("title"), **checked}
    common.write_json(book_dir / "toc.ai.json", out)
    common.log(log_path, f"[ai] 元数据与目录完成：书名《{out['meta']['title']}》 作者「{out['meta']['author'] or '未知'}」 目录 {len(out['toc'])} 条")
    return out