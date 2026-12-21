# -*- coding: utf-8 -*-
"""AI-09 书内语义问答 / AI-10 跨书库语义搜索。

向量化完全本地完成（字符二元组 + 英文词的特征哈希向量，维度 512，无需联网、零成本），
索引存 SQLite 表 ai_vectors；只有「书内问答」的生成步骤会调用对话模型。
"""
from __future__ import annotations

import array
import hashlib
import json
import math
import re
import threading
from pathlib import Path

import numpy as np

from .. import db
from . import client, common, store
from .store import AiCanceled, AiError

DIM = 512
TARGET_CHARS = 480
OVERLAP_CHARS = 60
_EMBED_MODEL = "local-hash-bigram-512"
_WS = re.compile(r"\s+")
_MARK = re.compile(r"<!--\s*=+\s*chunk\s*\d+\s*[:：]\s*第?\s*(\d+)\s*(?:[-–~到至]\s*(\d+))?\s*页?\s*=+\s*-->")
_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
_WORD = re.compile(r"[a-z0-9]{2,}")


def _tokens(text: str) -> list[tuple[str, float]]:
    t = text.lower()
    out: list[tuple[str, float]] = []
    for run in _CJK_RUN.findall(t):
        for i in range(len(run)):
            out.append((run[i], 0.35))
            if i + 1 < len(run):
                out.append((run[i:i + 2], 1.0))
    for w in _WORD.findall(t):
        out.append((w, 1.1))
    return out


def embed(text: str) -> bytes:
    v = [0.0] * DIM
    for tok, w in _tokens(text):
        h = int.from_bytes(hashlib.md5(tok.encode("utf-8")).digest()[:8], "big")
        idx = h % DIM
        sign = 1.0 if (h >> 20) & 1 else -1.0
        v[idx] += sign * w
    norm = math.sqrt(sum(x * x for x in v))
    if norm > 0:
        v = [x / norm for x in v]
    return array.array("f", v).tobytes()


def _vec(b: bytes) -> np.ndarray:
    return np.frombuffer(b, dtype=np.float32)


def split_markdown(md_text: str, total_pages: int) -> list[dict]:
    """把 Markdown 切成 ≈480 字的小块并估算页码：按 `<!-- ===== chunk N: 第 A-B 页 ===== -->` 线性插值。"""
    lines = md_text.splitlines()
    # 先扫描标记，得到每个区段的 (start_line, end_line, page_a, page_b)
    marks: list[tuple[int, int, int]] = []  # (line_idx, page_a, page_b)
    for i, ln in enumerate(lines):
        m = _MARK.search(ln)
        if m:
            a = int(m.group(1))
            b = int(m.group(2)) if m.group(2) else a
            marks.append((i, a, b))
    if not marks:
        marks = [(0, 1, max(1, total_pages or 1))]

    def page_of_line(i: int) -> int:
        cur = marks[0]
        for mk in marks:
            if mk[0] <= i:
                cur = mk
            else:
                break
        start_i, pa, pb = cur
        # 找到该区段结束行
        nxt = next((m[0] for m in marks if m[0] > start_i), len(lines))
        span_lines = max(1, nxt - start_i)
        frac = max(0.0, min(1.0, (i - start_i) / span_lines))
        return int(round(pa + (pb - pa) * frac))

    chunks: list[dict] = []
    buf: list[str] = []
    buf_len = 0
    buf_page = 1
    for i, ln in enumerate(lines):
        if _MARK.search(ln):
            continue
        s = ln.strip()
        if not s:
            continue
        if len(s) > 400:
            s = s[:400]
        if not buf:
            buf_page = page_of_line(i)
        buf.append(s)
        buf_len += len(s)
        if buf_len >= TARGET_CHARS:
            chunks.append({"idx": len(chunks), "page": buf_page, "text": "\n".join(buf)})
            tail = "\n".join(buf)[-OVERLAP_CHARS:]
            buf = [tail] if tail else []
            buf_len = len(tail)
            buf_page = page_of_line(i)
    if buf and buf_len > 40:
        chunks.append({"idx": len(chunks), "page": buf_page, "text": "\n".join(buf)})
    return chunks


def build_index(book: dict, book_dir: Path, log_path: Path | None = None, cancel: threading.Event | None = None,
                job_id: str | None = None, progress=None) -> dict:
    md = common.find_markdown(book_dir, book["slug"])
    if md is None:
        raise AiError("还没有可用的 Markdown 产物，请先完成解析 / 合并后再建索引")
    plan = common.read_json(book_dir / "plan.json", {}) or {}
    total_pages = int(plan.get("pages") or book.get("pages") or 0)
    chunks = split_markdown(md.read_text(encoding="utf-8", errors="replace"), total_pages)
    if not chunks:
        raise AiError("Markdown 内容为空，无法建立索引")
    now = store.now_iso()
    # 先在事务外算好全部向量（期间可响应取消、可上报进度），再一次性短事务写入，避免长时间占用写锁
    rows: list[tuple] = []
    for i, c in enumerate(chunks):
        if cancel is not None and cancel.is_set():
            raise AiCanceled()
        rows.append((book["id"], c["idx"], c["page"], c["text"], DIM, embed(c["text"]), _EMBED_MODEL, now))
        if progress is not None and i % 20 == 0:
            try:
                progress(i / len(chunks))
            except Exception:
                pass
    with db.connect() as con:
        con.execute("Delete From ai_vectors Where book_id=?", (book["id"],))
        con.executemany(
            "Insert Into ai_vectors(book_id, idx, page, text, dim, vec, model, created_at) Values(?,?,?,?,?,?,?,?)", rows
        )
    info = {"generated_at": now, "chunks": len(chunks), "dim": DIM, "model": _EMBED_MODEL, "source_md": md.name, "total_pages": total_pages}
    common.write_json(book_dir / "ai-index.json", info)
    common.log(log_path, f"[ai] 向量索引完成：{len(chunks)} 个片段（本地特征哈希向量 {DIM} 维，零调用费用）")
    return info


def index_info(book_id: str) -> dict:
    r = db.row("Select Count(*) As n, Coalesce(Max(created_at), '') As at From ai_vectors Where book_id=?", (book_id,))
    return {"indexed": bool(r and r["n"]), "chunks": int(r["n"] if r else 0), "at": (r or {}).get("at") or None}


def _book_vectors(book_id: str) -> list[dict]:
    return db.rows("Select idx, page, text, vec From ai_vectors Where book_id=? Order By idx", (book_id,))


def retrieve(book_id: str, query: str, top_k: int = 6) -> list[dict]:
    rows = _book_vectors(book_id)
    if not rows:
        return []
    q = _vec(embed(query))
    scored = []
    for r in rows:
        v = _vec(r["vec"])
        s = float(np.dot(q, v))
        scored.append((s, r))
    scored.sort(key=lambda x: x[0], reverse=True)
    out = []
    for s, r in scored[:top_k]:
        out.append({"idx": r["idx"], "page": r["page"], "score": round(s, 4), "text": r["text"]})
    return out


QA_PROMPT_VERSION = "qa-v1"
QA_SYSTEM = """你是图书阅读助手。只能依据下面给出的「书中片段」回答问题，每个片段前标注了 [页码 p]。
要求：
1. 如果片段里没有足够信息回答，就回答「书中没有找到与这个问题直接相关的内容」，found=false，citations 为空，不要编造。
2. 回答用简体中文，简洁准确，可分点；关键结论后可用（p.页码）标注。
3. citations：列出你实际依据的片段，page 必须是给出的页码之一，quote 必须是从该片段原文中逐字摘录的一句（≤60 字，不可改写）。
只输出 JSON：
{"found":true,"answer":"…","citations":[{"page":12,"quote":"原文摘录…"}]}"""


def qa(book: dict, book_dir: Path, question: str, log_path: Path | None = None, job_id: str | None = None,
       cancel: threading.Event | None = None) -> dict:
    q = (question or "").strip()
    if len(q) < 2:
        raise AiError("请输入问题（至少 2 个字）")
    if not _book_vectors(book["id"]):
        build_index(book, book_dir, log_path=log_path, cancel=cancel, job_id=job_id)
    hits = retrieve(book["id"], q, top_k=6)
    if not hits:
        return {"found": False, "answer": "书中没有找到与这个问题直接相关的内容。", "citations": [], "model": "", "cached": False,
                "prompt_tokens": 0, "completion_tokens": 0, "latency_ms": 0}
    context = [{"page": h["page"], "text": common.clip(h["text"], 700)} for h in hits]
    messages = [
        {"role": "system", "content": QA_SYSTEM},
        {"role": "user", "content": f"书名：《{book.get('title')}》\n问题：{q}\n\n书中片段：\n" + json.dumps(context, ensure_ascii=False)},
    ]
    r = client.chat_json(messages, task="qa", prompt_version=QA_PROMPT_VERSION, book_id=book.get("id"), job_id=job_id, cancel=cancel)
    if cancel is not None and cancel.is_set():
        raise AiCanceled()
    data = r["data"]
    found = bool(data.get("found", True))
    answer = common.clip(data.get("answer"), 2000).strip() or "（模型没有返回回答）"
    pages_ok = {h["page"] for h in hits}
    texts_by_page: dict[int, str] = {}
    for h in hits:
        texts_by_page.setdefault(h["page"], "")
        texts_by_page[h["page"]] += _WS.sub("", h["text"])
    citations = []
    if found:
        for c in common.as_list(data, "citations"):
            if not isinstance(c, dict):
                continue
            try:
                pg = int(c.get("page"))
            except Exception:
                continue
            quote = common.clip(c.get("quote"), 80).strip()
            if pg not in pages_ok or not quote:
                continue
            if _WS.sub("", quote) not in texts_by_page.get(pg, ""):
                continue
            if any(x["page"] == pg and x["quote"] == quote for x in citations):
                continue
            citations.append({"page": pg, "quote": quote})
            if len(citations) >= 6:
                break
    else:
        citations = []
    return {"found": found, "answer": answer, "citations": citations, "model": r["model"], "cached": r["cached"],
            "prompt_tokens": r["prompt_tokens"], "completion_tokens": r["completion_tokens"], "latency_ms": r["latency_ms"],
            "retrieved_pages": sorted(pages_ok)}


def search_books(query: str, limit: int = 8) -> list[dict]:
    q = (query or "").strip()
    if len(q) < 1:
        return []
    rows = db.rows(
        "Select v.book_id, v.idx, v.page, v.text, v.vec, b.title, b.slug From ai_vectors v Join books b On b.id=v.book_id"
    )
    if not rows:
        return []
    qv = _vec(embed(q))
    best: dict[str, dict] = {}
    for r in rows:
        s = float(np.dot(qv, _vec(r["vec"])))
        b = best.get(r["book_id"])
        if b is None:
            best[r["book_id"]] = {"book_id": r["book_id"], "title": r["title"], "slug": r["slug"], "score": s,
                                  "hits": [{"page": r["page"], "score": round(s, 4), "snippet": common.clip(r["text"].replace("\n", " "), 140)}]}
        else:
            if s > b["score"]:
                b["score"] = s
            if len(b["hits"]) < 2:
                b["hits"].append({"page": r["page"], "score": round(s, 4), "snippet": common.clip(r["text"].replace("\n", " "), 140)})
    out = sorted(best.values(), key=lambda x: x["score"], reverse=True)
    for b in out:
        b["score"] = round(b["score"], 4)
        b["hits"].sort(key=lambda h: h["score"], reverse=True)
        b["hits"] = b["hits"][:2]
    return [b for b in out if b["score"] > 0.05][:limit]