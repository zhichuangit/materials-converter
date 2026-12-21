# -*- coding: utf-8 -*-
"""AI-04 质检报告解读：质检统计 + 原书/成品抽样对照 → 只读评审报告 quality.ai-review.json / .md。"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from .. import config
from . import client, common, store
from .store import AiCanceled, AiError

PROMPT_VERSION = "review-v1"

SYSTEM_PROMPT = """你是严谨的中文图书数字化质检员。给你：自动质检报告的统计摘要、原书抽样页的文本（pypdf 抽取，可能有 OCR 噪声）、以及按页数比例估算的成品对应片段。
请对照评审成品的语义质量，只报告有证据的问题：
- 类型 type 只能是：omission（漏段/缺内容）、order（错序/串页）、garbled（乱码/OCR 残留）、header_footer（页眉页脚/广告/页码残留）、formula（公式疑似错位/损坏）、other。
- 严重度 severity 只能是：high / medium / low。
- 每条问题必须引用证据：原书页号 src_page、成品页 out_page（按比例估算，可写整数）、原文片段 quote（各 ≤80 字）。
- 宁少勿滥：原书本身是扫描件噪声、目录/版权页缺失、页码差异等正常情况不要当成问题；没有明显问题就给 verdict=pass 且 issues 为空数组。
- verdict：pass（未发现明显问题）/ review（有中低风险需人工复查）/ fail（有高严重度问题）。
- actions：给用户的可执行建议（对应界面动作，如「在 系统设置 → 文本规则 增加替换规则」「重新处理」「仅排版」「人工抽查第 N 页」）。
只输出 JSON：
{"verdict":"pass|review|fail","summary":"不超过80字的总体结论","issues":[{"type":"omission","severity":"medium","src_page":12,"out_page":11,"quote":"原文片段","detail":"问题说明","suggestion":"建议动作"}],"actions":["…"]}"""

_SEV_OK = ("high", "medium", "low")
_TYPE_OK = ("omission", "order", "garbled", "header_footer", "formula", "other")


def _sample_pages(n: int, want: int) -> list[int]:
    if n <= 0:
        return []
    want = max(2, min(want, n))
    if want == 1:
        return [1]
    return sorted({max(1, min(n, round(1 + i * (n - 1) / (want - 1)))) for i in range(want)})


def _pdf_texts(pdf: Path, pages: list[int], max_chars: int = 1200) -> dict[int, str]:
    out: dict[int, str] = {}
    try:
        import pypdf

        r = pypdf.PdfReader(str(pdf))
        for p in pages:
            if 1 <= p <= len(r.pages):
                try:
                    t = r.pages[p - 1].extract_text() or ""
                except Exception:
                    t = ""
                t = re.sub(r"\n{3,}", "\n\n", t).strip()
                out[p] = common.clip(t, max_chars)
    except Exception:
        pass
    return out


def _md_slice_for_page(lines: list[str], page: int, total_pages: int, max_chars: int = 1200) -> str:
    n = len(lines)
    if n == 0 or total_pages <= 0:
        return ""
    per = max(1, n / total_pages)
    center = int(round((page - 0.5) * per))
    lo = max(0, int(center - per / 2))
    hi = min(n, lo + int(per) + 2)
    return common.clip("\n".join(lines[lo:hi]).strip(), max_chars)


def validate(raw: dict) -> dict:
    verdict = str(raw.get("verdict") or "").strip().lower()
    if verdict not in ("pass", "review", "fail"):
        verdict = "review"
    issues: list[dict] = []
    for it in common.as_list(raw, "issues", "problems"):
        if not isinstance(it, dict):
            continue
        typ = str(it.get("type") or "other").strip().lower()
        if typ not in _TYPE_OK:
            typ = "other"
        sev = str(it.get("severity") or "low").strip().lower()
        if sev not in _SEV_OK:
            sev = "low"
        quote = common.clip(it.get("quote"), 120).strip()
        detail = common.clip(it.get("detail") or it.get("description"), 240).strip()
        if not detail and not quote:
            continue
        issues.append({
            "type": typ, "severity": sev,
            "src_page": _int_or_none(it.get("src_page")),
            "out_page": _int_or_none(it.get("out_page")),
            "quote": quote, "detail": detail,
            "suggestion": common.clip(it.get("suggestion"), 160).strip(),
        })
    order = {"high": 0, "medium": 1, "low": 2}
    issues.sort(key=lambda x: order.get(x["severity"], 3))
    if issues and any(i["severity"] == "high" for i in issues):
        verdict = "fail"
    elif issues and verdict == "pass":
        verdict = "review"
    return {"verdict": verdict, "summary": common.clip(raw.get("summary"), 200).strip(),
            "issues": issues[:20], "actions": common.as_strs(raw.get("actions"), 6, 120)}


def _int_or_none(v):
    try:
        return int(v)
    except Exception:
        return None


_VERDICT_CN = {"pass": "通过（未发现明显问题）", "review": "需复查", "fail": "不通过"}


def render_md(out: dict) -> str:
    lines = ["# AI 质检解读（只读报告）", "",
             f"- 生成时间：{out.get('generated_at')}　模型：{out.get('model')}　抽样页：{out.get('sample_pages')}",
             f"- 结论：**{_VERDICT_CN.get(out.get('verdict'), out.get('verdict'))}**", f"- 摘要：{out.get('summary') or '—'}", ""]
    issues = out.get("issues") or []
    if issues:
        lines += ["## 问题清单", "", "| # | 严重度 | 类型 | 原书页 | 成品页 | 说明 | 证据 | 建议 |", "|---|---|---|---|---|---|---|---|"]
        for i, it in enumerate(issues, 1):
            lines.append(f"| {i} | {it.get('severity')} | {it.get('type')} | {it.get('src_page') or '—'} | {it.get('out_page') or '—'} | "
                         f"{it.get('detail')} | {it.get('quote')} | {it.get('suggestion') or '—'} |")
        lines.append("")
    else:
        lines += ["## 问题清单", "", "未发现明显问题。", ""]
    if out.get("actions"):
        lines += ["## 建议动作", ""] + [f"- {a}" for a in out["actions"]] + [""]
    lines += ["> AI 生成，仅供参考；本报告为只读产物，不会修改任何成品。"]
    return "\n".join(lines) + "\n"


def run(book: dict, book_dir: Path, log_path: Path | None = None, cancel: threading.Event | None = None,
        job_id: str | None = None, pages: int = 12) -> dict:
    prof = common.read_json(book_dir / "book-profile.json", {}) or {}
    plan = common.read_json(book_dir / "plan.json", {}) or {}
    total_pages = int(prof.get("pages") or plan.get("pages") or book.get("pages") or 0)
    md = common.find_markdown(book_dir, book["slug"])
    if md is None:
        raise AiError("还没有可用的 Markdown 产物，请先完成解析 / 合并")
    qmd = book_dir / "quality-report.md"
    q_report = common.clip(qmd.read_text(encoding="utf-8", errors="replace") if qmd.exists() else "（尚无质检报告）", 3000)
    want = max(4, min(int(pages or 12), 20))
    sample = _sample_pages(total_pages, want)
    src_pdf = config.ROOT / book["source_path"]
    src_texts = _pdf_texts(src_pdf, sample)
    md_lines = md.read_text(encoding="utf-8", errors="replace").splitlines()
    pairs = []
    for p in sample:
        pairs.append({"src_page": p, "out_page": p,
                      "src_text": src_texts.get(p, "（该页无文字层或抽取为空）"),
                      "out_text": _md_slice_for_page(md_lines, p, total_pages)})
    user_payload = {
        "book": {"title": book.get("title"), "pages": total_pages, "kind": prof.get("kind"), "layout": plan.get("layout")},
        "quality_report": q_report,
        "note": "out_text 是按页数比例从成品 Markdown 估算的对应片段，页号为估算值；原书页为按比例均匀抽样。",
        "samples": pairs,
    }
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "请对照评审以下抽样页，按约定 JSON 输出：\n" + json.dumps(user_payload, ensure_ascii=False)},
    ]
    common.log(log_path, f"[ai] 质检解读：抽样 {len(sample)} 页（{','.join(map(str, sample))}），调用模型 {store.get_config().get('ai_model')}")
    r = client.chat_json(messages, task="review", prompt_version=PROMPT_VERSION, book_id=book.get("id"), job_id=job_id, cancel=cancel)
    if cancel is not None and cancel.is_set():
        raise AiCanceled()
    checked = validate(r["data"])
    out = {
        "generated_at": store.now_iso(), "model": r["model"], "cached": r["cached"], "latency_ms": r["latency_ms"],
        "prompt_tokens": r["prompt_tokens"], "completion_tokens": r["completion_tokens"],
        "sample_pages": sample, "total_pages": total_pages, **checked,
    }
    common.write_json(book_dir / "quality.ai-review.json", out)
    (book_dir / "quality.ai-review.md").write_text(render_md(out), encoding="utf-8")
    common.log(log_path, f"[ai] 质检解读完成：结论 {out['verdict']}，问题 {len(out['issues'])} 条（high {sum(1 for i in out['issues'] if i['severity']=='high')}）")
    return out