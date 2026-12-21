# -*- coding: utf-8 -*-
"""AI-14 公式转换异常检查：扫描 Markdown 中可疑的 $…$ / $$…$$ 公式片段，交模型给修复建议（只读报告）。"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from . import client, common, store
from .store import AiCanceled, AiError

PROMPT_VERSION = "formula-v1"
MAX_CANDIDATES = 40
BATCH = 20

_BLOCK = re.compile(r"\$\$([\s\S]*?)\$\$")
_INLINE = re.compile(r"(?<!\\)\$([^$\n]{1,200}?)\$")
_CJK = re.compile(r"[\u4e00-\u9fff]")
_BAD_CH = re.compile(r"[\ufffd\ue000-\uf8ff]")

SYSTEM_PROMPT = """你是数学公式排版（LaTeX/typst）检查助手。给你若干从 OCR 后的 Markdown 中截出的「可疑公式片段」（line_no 与 formula）。
判断每个公式是否存在明显的语法/识别异常，例如：中文混入公式、花括号不平衡、\\left/\\right 不配对、\\begin{…} 与 \\end{…} 不匹配、命令残缺（如 \\fra、\\sqr）、OCR 乱码字符、明显缺上下标/变量粘连。
- 只报告有明确依据的问题；正常公式不要报；不确定的不报。confidence 0–1，低于 0.7 的不要输出。
- suggestion 给修复建议（如建议的 LaTeX 写法或「人工核对第 N 行」），只建议不自动改。
只输出 JSON：
{"items":[{"line_no":5,"formula":"原公式片段","issue":"不超过40字问题描述","suggestion":"不超过60字修复建议","confidence":0.85}]}"""


def _balance(s: str, ch: str) -> bool:
    # 粗略判断（忽略转义 \{ \} 与 \left. / \right.）
    depth = 0
    i = 0
    while i < len(s):
        if s[i] == "\\":
            i += 2
            continue
        if s[i] == ch:
            depth += 1 if ch == "{" else -1
            if depth < 0:
                return False
        i += 1
    return depth == 0


def _suspicion(f: str) -> list[str]:
    reasons: list[str] = []
    if _BAD_CH.search(f) or "\ufffd" in f:
        reasons.append("含乱码/替换字符")
    if _CJK.search(f):
        reasons.append("公式里混入中文")
    if not _balance(f, "{") or not _balance(f, "}"):
        reasons.append("花括号不平衡")
    if len(re.findall(r"\\left\b", f)) != len(re.findall(r"\\right\b", f)):
        reasons.append("\\left / \\right 不配对")
    begs = re.findall(r"\\begin\{([^}]*)\}", f)
    ends = re.findall(r"\\end\{([^}]*)\}", f)
    if sorted(begs) != sorted(ends):
        reasons.append("\\begin / \\end 不匹配")
    if re.search(r"\\[A-Za-z]{1,2}$|\\[A-Za-z]{1,2}[^A-Za-z{]", f):
        reasons.append("疑似残缺命令")
    if f.rstrip().endswith("\\"):
        reasons.append("以反斜杠结尾")
    return reasons


_MATHISH = re.compile(r"[\\^_=+<>\[\]{}]|\d|[A-Za-z]")


def scan_formulas(md_text: str) -> tuple[list[dict], list[dict]]:
    """返回 (可疑公式候选, 全部公式)。line_no 为 1 起始行号。"""
    suspects: list[dict] = []
    allf: list[dict] = []
    seen: set[tuple[int, str]] = set()
    for m in _BLOCK.finditer(md_text):
        no = md_text.count("\n", 0, m.start()) + 1
        f = m.group(1).strip()
        if f and (no, f) not in seen:
            seen.add((no, f))
            allf.append({"line_no": no, "formula": common.clip(f, 240), "display": True})
    # 行内公式：先把 $$…$$ 块替换成等长空格占位，避免跨块误匹配
    masked = _BLOCK.sub(lambda m: " " * len(m.group(0)), md_text)
    for m in _INLINE.finditer(masked):
        no = masked.count("\n", 0, m.start()) + 1
        f = m.group(1).strip()
        if not f or not _MATHISH.search(f):
            continue
        key = (no, f)
        if key in seen:
            continue
        seen.add(key)
        allf.append({"line_no": no, "formula": common.clip(f, 240), "display": False})
    for it in allf:
        r = _suspicion(it["formula"])
        if r:
            suspects.append({**it, "reasons": r})
    return suspects, allf


def run(book: dict, book_dir: Path, log_path: Path | None = None, cancel: threading.Event | None = None,
        job_id: str | None = None, max_candidates: int | None = None) -> dict:
    md = common.find_markdown(book_dir, book["slug"])
    if md is None:
        raise AiError("还没有可用的 Markdown 产物，请先完成解析 / 合并")
    text = md.read_text(encoding="utf-8", errors="replace")
    suspects, allf = scan_formulas(text)
    limit = max(5, min(int(max_candidates or MAX_CANDIDATES), 100))
    cands = suspects[:limit]
    base = {"generated_at": store.now_iso(), "model": "", "cached": False, "latency_ms": 0, "prompt_tokens": 0,
            "completion_tokens": 0, "source_md": md.name, "total_formulas": len(allf), "suspect_count": len(suspects),
            "items": [], "note": ""}
    if not cands:
        base["model"] = store.get_config().get("ai_model")
        base["note"] = "未发现可疑公式"
        _write_report(book_dir, base)
        common.log(log_path, f"[ai] 公式异常检查：共 {len(allf)} 个公式，未发现可疑片段，无需调用模型")
        return base
    common.log(log_path, f"[ai] 公式异常检查：共 {len(allf)} 个公式，可疑 {len(suspects)} 个（送审 {len(cands)} 个）")
    items: list[dict] = []
    meta = {"model": "", "cached": True, "prompt_tokens": 0, "completion_tokens": 0, "latency_ms": 0}
    for bi in range(0, len(cands), BATCH):
        if cancel is not None and cancel.is_set():
            raise AiCanceled()
        batch = cands[bi:bi + BATCH]
        payload = {"formulas": [{"line_no": c["line_no"], "formula": c["formula"], "rule_reasons": c["reasons"]} for c in batch]}
        messages = [{"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": "请检查以下可疑公式片段，按约定 JSON 输出：\n" + json.dumps(payload, ensure_ascii=False)}]
        r = client.chat_json(messages, task="formula", prompt_version=PROMPT_VERSION, book_id=book.get("id"), job_id=job_id, cancel=cancel)
        meta["model"] = r["model"]
        meta["cached"] = meta["cached"] and bool(r["cached"])
        meta["prompt_tokens"] += int(r["prompt_tokens"])
        meta["completion_tokens"] += int(r["completion_tokens"])
        meta["latency_ms"] += int(r["latency_ms"])
        by_line = {c["line_no"]: c for c in batch}
        for it in common.as_list(r["data"], "items", "results"):
            if not isinstance(it, dict):
                continue
            try:
                no = int(it.get("line_no"))
            except Exception:
                continue
            if no not in by_line:
                continue
            conf = common.as_float(it.get("confidence"))
            if conf < 0.7:
                continue
            issue = common.clip(it.get("issue"), 160).strip()
            if not issue:
                continue
            c = by_line[no]
            items.append({"line_no": no, "formula": c["formula"], "rule_reasons": c["reasons"], "issue": issue,
                          "suggestion": common.clip(it.get("suggestion"), 200).strip(), "confidence": round(conf, 2)})
    items.sort(key=lambda x: x["line_no"])
    out = {**base, "model": meta["model"], "cached": meta["cached"], "prompt_tokens": meta["prompt_tokens"],
           "completion_tokens": meta["completion_tokens"], "latency_ms": meta["latency_ms"], "items": items,
           "note": "" if items else "规则标记的可疑公式经 AI 复核后未确认异常"}
    _write_report(book_dir, out)
    common.log(log_path, f"[ai] 公式异常检查完成：确认可疑 {len(items)} 条，写入 formula.ai.json 与 _build/latex-warnings.ai.md（只读报告）")
    return out


def _write_report(book_dir: Path, out: dict) -> None:
    common.write_json(book_dir / "formula.ai.json", out)
    lines = ["# AI 公式异常检查（只读报告）", "",
             f"- 生成时间：{out.get('generated_at')}　模型：{out.get('model') or '—'}　公式总数：{out.get('total_formulas')}　规则可疑：{out.get('suspect_count')}　确认异常：{len(out.get('items') or [])}", ""]
    if not out.get("items"):
        lines += ["未发现需要处理的公式异常。" + (f"（{out.get('note')}）" if out.get("note") else ""), ""]
    else:
        lines += ["| # | 行号 | 公式片段 | 问题 | 建议 | 置信度 |", "|---|---|---|---|---|---|"]
        for i, it in enumerate(out["items"], 1):
            f = str(it["formula"]).replace("|", "\\|").replace("\n", " ")
            lines.append(f"| {i} | {it['line_no']} | `{f}` | {it['issue']} | {it['suggestion'] or '—'} | {it['confidence']} |")
        lines.append("")
    lines += ["> 本报告只标出可疑公式并给修复建议，不会修改任何产物或影响编译。"]
    try:
        p = book_dir / "_build" / "latex-warnings.ai.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except Exception:
        pass