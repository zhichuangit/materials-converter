# -*- coding: utf-8 -*-
"""AI-02 文本规则建议（docs/13 §4.2）。

从合并后的 Markdown 均匀抽样若干段，让模型归纳候选的全局规则（replace / regex / drop），
服务端对每条候选在全文 Markdown 上回放统计真实命中行数，只保留命中 ≥ 2 且不过分宽泛的规则。
输出 output/<slug>/rules.suggested.json；不自动写入 settings.text_rules，由用户在界面勾选采纳。
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

from .. import textrules
from . import client, store
from .store import AiCanceled, AiError

PROMPT_VERSION = "rules-v1"

SYSTEM_PROMPT = """你是图书数字化流水线的文本清洗规则专家。输入是一本书解析出的 Markdown 的抽样行（带全局行号，前面标记 [L12]）。

目标：找出可以**全局**清理的噪声或 OCR 错误，归纳为以下三类规则（按执行顺序应用）：
- "drop"：整行/整块删除。用于页脚广告（如“朋友圈每日更新…微信…”）、固定水印行、重复的下载来源说明、页码式页脚广告等。
- "replace"：普通子串替换。用于 OCR 粘连/错字（如 生活7 kc5中 → 生活中）、把微信/网址片段替换为空字符串（replace 留空等于删除该片段）。
- "regex"：正则替换（Python re 语法）。用于有规律但字面不同的内容，例如 微信[:：]\\s*\\w+。

硬性要求：
1. find 必须是原文中**逐字出现**的片段（regex 除外），长度 2–60 个字符；不要自己改写原文或加省略号。
2. 不要提议会删改正文、章节标题、对话、公式的规则；只针对明显的广告、水印、来源声明、OCR 噪声。
3. 普通 replace / drop 的首选：出现频率高、跨越多页的相同/相似片段。
4. replace 模式下 replace 不能和 find 相同；drop 模式 replace 留空。
5. 最多 12 条，按价值从高到低；没把握就不要提。
6. 只输出一个 JSON 对象，不要任何多余文字。

JSON 格式：
{"rules":[{"mode":"drop|replace|regex","find":"要查找的内容","replace":"替换为（drop 留空）","reason":"一句话中文理由","sample_lines":[命中行的行号整数]}]}"""


def find_markdown(book_dir: Path, slug: str) -> Path | None:
    for p in (book_dir / "merged" / "markdown-合并.md", book_dir / f"{slug}.md"):
        if p.exists() and p.stat().st_size > 0:
            return p
    return None


def sample_lines(lines: list[str], segments: int = 18, per_seg: int = 8, max_len: int = 180) -> list[dict]:
    """把全文按行号均匀切成 segments 段，每段取前面若干条非空行，带上全局行号。"""
    n = len(lines)
    if n == 0:
        return []
    segs = max(1, min(segments, n))
    size = (n + segs - 1) // segs
    out: list[dict] = []
    for s in range(segs):
        lo, hi = s * size, min(n, (s + 1) * size)
        got = 0
        for i in range(lo, hi):
            t = lines[i].strip()
            if not t or t.startswith("!["):
                continue
            if len(t) > max_len:
                t = t[:max_len] + "…"
            out.append({"line": i + 1, "text": t})
            got += 1
            if got >= per_seg:
                break
    return out


def _count_hits(lines: list[str], mode: str, find: str) -> int:
    hits = 0
    if mode == "regex":
        try:
            rx = re.compile(find)
        except re.error:
            return 0
        for ln in lines:
            if ln.strip() and rx.search(ln):
                hits += 1
        return hits
    if mode == "drop":
        for ln in lines:
            if ln.strip():
                try:
                    if re.search(find, ln):
                        hits += 1
                except re.error:
                    if find in ln:
                        hits += 1
        return hits
    # replace
    for ln in lines:
        if find and find in ln:
            hits += 1
    return hits


def validate_and_replay(raw: dict, md_text: str) -> tuple[list[dict], list[dict]]:
    """校验候选规则并在全文回放。返回 (accepted, rejected)。"""
    lines = md_text.splitlines()
    non_empty = sum(1 for ln in lines if ln.strip()) or 1
    cands = raw.get("rules") if isinstance(raw.get("rules"), list) else []
    accepted: list[dict] = []
    rejected: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def _rej(mode: Any, find: Any, why: str) -> None:
        rejected.append({"mode": str(mode or ""), "find": str(find or "")[:120], "reason": why})

    for c in cands[:20]:
        if not isinstance(c, dict):
            _rej("", "", "格式不对")
            continue
        mode = str(c.get("mode") or "").strip().lower()
        find = str(c.get("find") or "")
        repl = str(c.get("replace") or "")
        if mode == "drop":
            repl = ""
        if mode not in textrules.MODES:
            _rej(mode, find, "mode 只能是 replace / regex / drop")
            continue
        if not find.strip():
            _rej(mode, find, "find 为空")
            continue
        if mode in ("replace", "drop"):
            if len(find) < 2:
                _rej(mode, find, "find 太短（至少 2 个字符）")
                continue
            if len(find) > 120:
                _rej(mode, find, "find 太长（最多 120 个字符）")
                continue
            if find not in md_text:
                _rej(mode, find, "原文中找不到该片段（模型可能改写了原文）")
                continue
        if mode == "replace" and repl == find:
            _rej(mode, find, "替换结果与原文相同，无意义")
            continue
        clean, errs = textrules.normalize([{"find": find, "replace": repl, "mode": mode, "enabled": True}])
        if errs or not clean:
            _rej(mode, find, "；".join(errs) or "规则不合法")
            continue
        rule = clean[0]
        if rule["mode"] == "regex":
            try:
                if re.search(rule["find"], "") is not None:
                    _rej(mode, find, "正则可以匹配空字符串，过于宽泛")
                    continue
            except re.error:
                _rej(mode, find, "正则无效")
                continue
        key = (rule["mode"], rule["find"])
        if key in seen:
            continue
        hits = _count_hits(lines, rule["mode"], rule["find"])
        if hits < 2:
            _rej(mode, find, f"全文回放仅命中 {hits} 行（至少 2 行才值得做成全局规则）")
            continue
        if hits > max(10, int(non_empty * 0.30)):
            _rej(mode, find, f"全文命中 {hits} 行，占比过高（可能误伤正文）")
            continue
        seen.add(key)
        sl = c.get("sample_lines") if isinstance(c.get("sample_lines"), list) else []
        sample_ln: list[int] = []
        for x in sl[:5]:
            try:
                sample_ln.append(int(x))
            except Exception:
                continue
        accepted.append({
            "find": rule["find"], "replace": rule["replace"], "mode": rule["mode"], "enabled": True,
            "reason": str(c.get("reason") or "").strip()[:200],
            "hits": hits,
            "sample_lines": sample_ln,
        })
    accepted.sort(key=lambda r: -r["hits"])
    return accepted, rejected


def run(book: dict, book_dir: Path, log_path: Path | None = None, cancel: threading.Event | None = None,
        job_id: str | None = None, segments: int = 18) -> dict:
    md_path = find_markdown(book_dir, book["slug"])
    if md_path is None:
        raise AiError("还没有可用的 Markdown 产物（merged/markdown-合并.md 或 output 下的 .md），请先完成解析/合并后再让 AI 找规则")
    md_text = md_path.read_text(encoding="utf-8", errors="replace")
    lines = md_text.splitlines()
    if not lines:
        raise AiError("Markdown 产物为空，无法分析")
    try:
        segments = max(5, min(40, int(segments or 18)))
    except Exception:
        segments = 18
    samples = sample_lines(lines, segments=segments)
    user_payload = {
        "book": {"title": book.get("title"), "filename": book.get("filename")},
        "total_lines": len(lines),
        "note": "下面只是抽样行；规则会在全文逐行回放。字段 line 是全文行号（从 1 开始）。",
        "sampled_lines": samples,
    }
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "请分析下面的抽样行并给出候选清洗规则（JSON）：\n" + json.dumps(user_payload, ensure_ascii=False, indent=1)},
    ]
    if log_path is not None:
        with open(log_path, "a", encoding="utf-8") as lf:
            lf.write(f"[ai] 规则建议：调用模型 {store.get_config().get('ai_model')}，抽样 {len(samples)} 行（全文 {len(lines)} 行）\n")
    r = client.chat_json(messages, task="rules", prompt_version=PROMPT_VERSION, book_id=book.get("id"), job_id=job_id, cancel=cancel)
    if cancel is not None and cancel.is_set():
        raise AiCanceled()
    accepted, rejected = validate_and_replay(r["data"], md_text)
    try:
        rel = str(md_path.resolve().relative_to((book_dir.parent).resolve()))
    except Exception:
        rel = str(md_path.name)
    out = {
        "generated_at": store.now_iso(),
        "model": r["model"],
        "cached": r["cached"],
        "latency_ms": r["latency_ms"],
        "prompt_tokens": r["prompt_tokens"],
        "completion_tokens": r["completion_tokens"],
        "source_md": rel,
        "total_lines": len(lines),
        "sampled_lines": len(samples),
        "rules": accepted,
        "rejected": rejected,
    }
    (book_dir / "rules.suggested.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    if log_path is not None:
        with open(log_path, "a", encoding="utf-8") as lf:
            lf.write(f"[ai] 规则建议：模型给出 {len(accepted) + len(rejected)} 条，通过全文回放 {len(accepted)} 条，丢弃 {len(rejected)} 条\n")
            for rr in accepted:
                lf.write(f"[ai]   采纳候选 [{rr['mode']}] {rr['find'][:40]!r} → {rr['replace'][:30]!r} 命中 {rr['hits']} 行（{rr.get('reason', '')[:60]}）\n")
            for rr in rejected:
                lf.write(f"[ai]   丢弃候选 [{rr['mode']}] {rr['find'][:40]!r}：{rr['reason']}\n")
    return out