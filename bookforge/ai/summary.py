# -*- coding: utf-8 -*-
"""AI-11 自动摘要 / 标签：生成一句话简介、3–6 个主题标签与按章摘要，写入 books.ai_meta 与 ai-summary.json。"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from .. import db
from . import client, common, store
from .store import AiCanceled, AiError

PROMPT_VERSION = "summary-v1"

SYSTEM_PROMPT = """你是图书内容运营助手。根据书名、标题大纲与正文节选（开头/中间/结尾），生成：
- summary：一句话简介。中文，40–90 字，说明这本书讲什么、面向什么问题、主要特点；不要夸张营销词，不要编造书中没有的内容。
- tags：3–6 个主题标签，每个 2–8 个汉字，名词短语（如「人际沟通」「心理学」「恋爱心理」），不要带 # 号。
- chapter_summaries：按主要章节（最多 12 个，优先一级章标题）给出每个章节 1 句话摘要（≤60 字）；没有章节标题就返回空数组。
只输出 JSON：
{"summary":"…","tags":["…"],"chapter_summaries":[{"title":"…","summary":"…"}]}"""


def _excerpt(md_text: str, max_head: int = 2200, max_mid: int = 1000, max_tail: int = 800) -> dict:
    n = len(md_text)
    if n <= max_head + max_mid + max_tail:
        return {"head": md_text, "mid": "", "tail": ""}
    mid_start = max(0, n // 2 - max_mid // 2)
    return {"head": md_text[:max_head], "mid": md_text[mid_start:mid_start + max_mid], "tail": md_text[-max_tail:]}


def _outline(md_text: str, limit: int = 40) -> list[str]:
    out: list[str] = []
    for ln in md_text.splitlines():
        m = re.match(r"^(#{1,3})\s+(.+?)\s*#*\s*$", ln)
        if m:
            t = re.sub(r"[*_`]", "", m.group(2)).strip()
            if 2 <= len(t) <= 60:
                out.append(("#" * len(m.group(1))) + " " + t)
                if len(out) >= limit:
                    break
    return out


def sanitize_tags(tags, max_n: int = 6) -> list[str]:
    out: list[str] = []
    for t in tags or []:
        s = str(t or "").strip().lstrip("#").strip()
        s = re.sub(r"\s+", " ", s)[:8]
        if s and s not in out:
            out.append(s)
        if len(out) >= max_n:
            break
    return out


def validate(raw: dict) -> dict:
    summary = common.clip(raw.get("summary"), 200).strip().strip("“”\"")
    if len(summary) < 8:
        raise AiError("模型返回的简介过短或为空，请重试")
    tags = sanitize_tags(raw.get("tags"))
    if len(tags) < 2:
        raise AiError("模型返回的标签不足 2 个，请重试")
    chs: list[dict] = []
    for it in common.as_list(raw, "chapter_summaries", "chapters"):
        if not isinstance(it, dict):
            continue
        t = common.clip(it.get("title"), 80).strip()
        s = common.clip(it.get("summary"), 120).strip()
        if t and s:
            chs.append({"title": t, "summary": s})
        if len(chs) >= 12:
            break
    return {"summary": summary, "tags": tags, "chapter_summaries": chs}


def run(book: dict, book_dir: Path, log_path: Path | None = None, cancel: threading.Event | None = None,
        job_id: str | None = None, force: bool = False) -> dict:
    if not force:
        cur = common.read_json(book_dir / "ai-summary.json")
        if cur and cur.get("summary") and cur.get("tags"):
            common.log(log_path, "[ai] 自动摘要：已有摘要产物，跳过（如需重算请手动触发）")
            return cur
    md = common.find_markdown(book_dir, book["slug"])
    if md is None:
        raise AiError("还没有可用的 Markdown 产物，请先完成解析 / 合并")
    md_text = md.read_text(encoding="utf-8", errors="replace")
    payload = {"title": book.get("title"), "outline": _outline(md_text), "excerpt": _excerpt(md_text)}
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "请为这本书生成简介、标签与章节摘要，按约定 JSON 输出：\n" + json.dumps(payload, ensure_ascii=False)},
    ]
    common.log(log_path, f"[ai] 自动摘要：生成简介与标签，调用模型 {store.get_config().get('ai_model')}")
    r = client.chat_json(messages, task="summary", prompt_version=PROMPT_VERSION, book_id=book.get("id"), job_id=job_id, cancel=cancel)
    if cancel is not None and cancel.is_set():
        raise AiCanceled()
    checked = validate(r["data"])
    out = {"generated_at": store.now_iso(), "model": r["model"], "cached": r["cached"], "latency_ms": r["latency_ms"],
           "prompt_tokens": r["prompt_tokens"], "completion_tokens": r["completion_tokens"], "edited": False, **checked}
    common.write_json(book_dir / "ai-summary.json", out)
    save_book_meta(book["id"], out)
    common.log(log_path, f"[ai] 自动摘要完成：标签 {', '.join(out['tags'])}；{out['summary'][:50]}…")
    return out


def save_book_meta(book_id: str, data: dict) -> None:
    meta = {k: data.get(k) for k in ("summary", "tags", "chapter_summaries", "model", "generated_at", "edited")}
    db.run("Update books Set ai_meta=?, updated_at=? Where id=?", (json.dumps(meta, ensure_ascii=False), db.now(), book_id))


def update_meta(book: dict, book_dir: Path, body: dict) -> dict:
    """手工修改简介/标签：更新 books.ai_meta 与 ai-summary.json。"""
    cur = common.read_json(book_dir / "ai-summary.json") or (common.read_json(Path(book_dir / "ai-summary.json")) or {})
    meta = parse_book_meta(book) or {}
    summary = common.clip(body.get("summary") if body.get("summary") is not None else (cur.get("summary") or meta.get("summary")), 200).strip()
    if "tags" in body:
        tags = sanitize_tags(body.get("tags"))
    else:
        tags = cur.get("tags") or meta.get("tags") or []
    if "summary" in body and not summary:
        raise AiError("简介不能为空")
    if "tags" in body and not tags:
        raise AiError("至少保留 1 个标签")
    cur.update({"summary": summary, "tags": tags, "edited": True, "edited_at": store.now_iso()})
    cur.setdefault("chapter_summaries", meta.get("chapter_summaries") or [])
    common.write_json(book_dir / "ai-summary.json", cur)
    save_book_meta(book["id"], {**cur, "edited": True})
    return cur


def parse_book_meta(book: dict) -> dict | None:
    raw = book.get("ai_meta")
    if not raw:
        return None
    try:
        d = json.loads(raw) if isinstance(raw, str) else raw
        return d if isinstance(d, dict) else None
    except Exception:
        return None