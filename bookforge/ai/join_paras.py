# -*- coding: utf-8 -*-
"""AI-08 跨页断段合并：找出「上一行没说完、下一行接着写」的候选行对，交模型判断是否合并。

只做原文拼接（line + next_line，不插入内容、不改写），产出 ai-join.patch.json；应用需 build 参数 ai_patch=1。
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from . import client, common, store
from .store import AiCanceled, AiError

PROMPT_VERSION = "join-v1"
MAX_CANDIDATES = 60
BATCH = 30
CONF_MIN = 0.7

_END_OK = re.compile(r'''[。！？.!?…；;”"』」）)】\]]$''')
_SKIP = re.compile(r"^\s*(#|>|\||!\[|```|<!--|\$\$|\-\s|\*\s|\d+[.)、]\s|[（(][一二三四五六七八九十\d]+[）)])")
_START_OK = re.compile(r'''^[\u4e00-\u9fff“"『「（(]''')


def find_candidates(lines: list[str], limit: int = MAX_CANDIDATES) -> list[dict]:
    out: list[dict] = []
    n = len(lines)
    for i in range(n - 1):
        a = lines[i].rstrip()
        b = lines[i + 1].lstrip()
        sa, sb = a.strip(), b.strip()
        if len(sa) < 10 or len(sb) < 4:
            continue
        if _SKIP.match(sa) or _SKIP.match(sb):
            continue
        if _END_OK.search(sa):
            continue
        if not re.search(r"[\u4e00-\u9fff，,、·]$", sa):
            continue
        if not _START_OK.match(sb):
            continue
        if sb.startswith(("图", "表", "注", "例")) and len(sb) < 12:
            continue
        out.append({"line_no": i + 1, "next_line_no": i + 2, "text": sa, "next_text": sb})
        if len(out) >= limit:
            break
    return out


SYSTEM_PROMPT = """你是中文图书排版助手，专门判断「跨页断段」：上一行末尾没有句末标点，下一行开头直接接着写，原本是一段话被分页或分块拆成了两行。
给你若干候选行对（line_no / text / next_text），判断是否应该合并成同一段：
- join：确实是同一句话被拆开（上一行句子没结束，下一行是它的自然延续，且不是新段落、新标题、新条目、图注、表格、注释）。
  - 注意：合并时只能是 text 直接拼接 next_text，不允许增加、删除或改写任何文字。
- skip：不是断段（例如下一行是新段落只是上一行确实没有标点、是诗歌/列表/对话/公式/目录、或语义不连贯）。
不确定时 skip；confidence 是把握程度 0–1。
只输出 JSON：
{"items":[{"line_no":5,"action":"join|skip","reason":"不超过40字的中文理由","confidence":0.9}]}"""


def _validate(raw: dict, cand_map: dict[int, dict]) -> tuple[list[dict], int, list[dict]]:
    items: list[dict] = []
    skipped = 0
    rejected: list[dict] = []
    seen: set[int] = set()
    for it in common.as_list(raw, "items", "results", "pairs"):
        if not isinstance(it, dict):
            continue
        try:
            no = int(it.get("line_no"))
        except Exception:
            continue
        if no not in cand_map or no in seen:
            rejected.append({"line_no": no, "reason": "不在候选行内或重复"})
            continue
        action = str(it.get("action") or "").strip().lower()
        conf = common.as_float(it.get("confidence"))
        if action == "skip":
            seen.add(no)
            skipped += 1
            continue
        if action != "join":
            rejected.append({"line_no": no, "reason": f"未知动作 {action}"})
            continue
        if conf < CONF_MIN:
            rejected.append({"line_no": no, "reason": f"置信度 {conf:.2f} 低于 {CONF_MIN}"})
            continue
        seen.add(no)
        c = cand_map[no]
        items.append({"line_no": c["line_no"], "next_line_no": c["next_line_no"], "original": c["text"],
                      "next_original": c["next_text"], "reason": common.clip(it.get("reason"), 120).strip(),
                      "confidence": round(conf, 2)})
    items.sort(key=lambda x: x["line_no"])
    return items, skipped, rejected


def run(book: dict, book_dir: Path, log_path: Path | None = None, cancel: threading.Event | None = None,
        job_id: str | None = None, max_candidates: int | None = None, progress=None) -> dict:
    md = common.find_markdown(book_dir, book["slug"])
    if md is None:
        raise AiError("还没有可用的 Markdown 产物，请先完成解析 / 合并")
    lines = md.read_text(encoding="utf-8", errors="replace").splitlines()
    limit = max(10, min(int(max_candidates or MAX_CANDIDATES), 120))
    cands = find_candidates(lines, limit=limit)
    if not cands:
        out = {"generated_at": store.now_iso(), "model": store.get_config().get("ai_model"), "cached": False,
               "latency_ms": 0, "prompt_tokens": 0, "completion_tokens": 0, "source_md": str(md.relative_to(book_dir)),
               "total_lines": len(lines), "candidate_count": 0, "items": [], "skipped": 0, "rejected": [],
               "stats": {"join": 0}}
        common.write_json(book_dir / "ai-join.patch.json", out)
        common.log(log_path, "[ai] 跨页断段合并：没有发现跨页断段候选")
        return out
    batches = [cands[i:i + BATCH] for i in range(0, len(cands), BATCH)]
    common.log(log_path, f"[ai] 跨页断段合并：候选 {len(cands)} 对，分 {len(batches)} 批送审")
    items: list[dict] = []
    rejected: list[dict] = []
    skipped = 0
    meta = {"model": "", "cached": True, "prompt_tokens": 0, "completion_tokens": 0, "latency_ms": 0}
    for bi, batch in enumerate(batches, start=1):
        if cancel is not None and cancel.is_set():
            raise AiCanceled()
        payload = {"pairs": [{"line_no": c["line_no"], "text": c["text"], "next_text": c["next_text"]} for c in batch]}
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": "请判断以下候选行对是否应合并为同一段，按约定 JSON 输出：\n" + json.dumps(payload, ensure_ascii=False)},
        ]
        r = client.chat_json(messages, task="join", prompt_version=PROMPT_VERSION, book_id=book.get("id"),
                             job_id=job_id, cancel=cancel)
        meta["model"] = r["model"]
        meta["cached"] = meta["cached"] and bool(r["cached"])
        meta["prompt_tokens"] += int(r["prompt_tokens"])
        meta["completion_tokens"] += int(r["completion_tokens"])
        meta["latency_ms"] += int(r["latency_ms"])
        sub_map = {c["line_no"]: c for c in batch}
        its, sk, rej = _validate(r["data"], sub_map)
        items.extend(its)
        skipped += sk
        rejected.extend(rej)
        common.log(log_path, f"[ai] 跨页断段合并 第 {bi}/{len(batches)} 批：候选 {len(batch)} 对，join {len(its)}，skip {sk}，丢弃 {len(rej)}")
        if progress is not None:
            try:
                progress(bi / len(batches))
            except Exception:
                pass
    items.sort(key=lambda x: x["line_no"])
    out = {
        "generated_at": store.now_iso(), "model": meta["model"], "cached": meta["cached"],
        "latency_ms": meta["latency_ms"], "prompt_tokens": meta["prompt_tokens"], "completion_tokens": meta["completion_tokens"],
        "source_md": str(md.relative_to(book_dir)), "total_lines": len(lines), "candidate_count": len(cands),
        "items": items, "skipped": skipped, "rejected": rejected, "stats": {"join": len(items)},
    }
    common.write_json(book_dir / "ai-join.patch.json", out)
    common.log(log_path, f"[ai] 跨页断段合并完成：确认合并 {len(items)} 处，写入 ai-join.patch.json（不自动生效）")
    return out


def apply_to_lines(lines: list[str], patch: dict) -> tuple[list[str], int, int]:
    """把确认合并的相邻两行拼成一行（不插入任何文字）。返回 (新行列表, 合并数, 跳过数)。"""
    items = (patch or {}).get("items") or []
    join_at: dict[int, str] = {}
    applied = skipped = 0
    for it in items:
        try:
            no = int(it.get("line_no"))
        except Exception:
            continue
        if no < 1 or no >= len(lines):
            skipped += 1
            continue
        a, b = lines[no - 1], lines[no]
        if a.strip() != str(it.get("original") or "").strip() or b.strip() != str(it.get("next_original") or "").strip():
            skipped += 1
            continue
        join_at[no - 1] = a.rstrip() + b.strip()
        applied += 1
    if not applied:
        return lines, 0, skipped
    out: list[str] = []
    i = 0
    consumed_next: set[int] = set()
    while i < len(lines):
        if i in join_at and (i + 1) not in consumed_next:
            out.append(join_at[i])
            consumed_next.add(i + 1)
            i += 2
            continue
        out.append(lines[i])
        i += 1
    return out, applied, skipped