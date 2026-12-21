# -*- coding: utf-8 -*-
"""AI-01 方案 AI 顾问（docs/13 §4.1）。

规则方案存在不确定时，把体检摘要 + 抽样页文本交给模型，给出 layout / tier / ocr_mode / cleanup 的第二意见。
只写 output/<slug>/plan.ai.json，不改 plan.json；由用户在界面点「采纳 AI 建议」才写回。
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from .. import config
from . import client, store
from .store import AiCanceled, AiError

PROMPT_VERSION = "plan-v1"
LAYOUTS = ("preserve", "reflow")
TIERS = ("flash", "basic", "standard", "advanced")
OCR_MODES = ("auto", "txt", "ocr")
CLEANUP_KEYS = ("drop_running_heads", "split_options", "keep_page_numbers")

SYSTEM_PROMPT = """你是资深图书数字化排版顾问，为一套「PDF → 结构化解析(MinerU) → PDF 重排(Typst)」流水线复核自动生成的方案。

两种排版路线：
- preserve（保真版式）：按原书坐标逐块还原版面、字号、位置，适合教材、公式多、图表多、目录/版式有意义的书；页数与原书基本一致。
- reflow（重排流式）：单栏重新排版、加封面与目录页，适合纯文字小说/读物，阅读更舒适但页数与原书不同、版面不保真。
解析精度 tier：flash（最快最低精度，仅纯文字）、basic、standard（默认）、advanced（最高精度最慢）。
OCR 模式 ocr_mode：txt（文字层可信，直接抽取）、ocr（扫描件强制 OCR）、auto（按页自动）。
cleanup 清理项：drop_running_heads 是否去掉跨页重复的页眉页脚（若页眉页脚像广告/水印可 true）；split_options 是否拆分「A. 选项 B. 选项」到多行；keep_page_numbers 是否保留原书页码文字。

判断原则：
1. 纯文字、无公式、无插图的长篇读物可考虑 reflow；含公式/图表/表格/多栏/大量插图，或用户明显需要“像原书”的，优先 preserve。
2. 有数学符号/公式线索时，不要选 flash 档。
3. 扫描件 ocr_mode 用 ocr 或 auto；文字层可信用 txt。
4. 抽样页里若每页都有类似广告、加群、网址的页脚/水印行，drop_running_heads 可为 true。
5. 不确定时宁可保留现有方案，并在 reasons 中说明。

必须只输出一个 JSON 对象，不要任何多余文字。格式：
{"suggestion":{"layout":"preserve|reflow","tier":"flash|basic|standard|advanced","ocr_mode":"auto|txt|ocr"},
 "cleanup":{"drop_running_heads":true,"split_options":false,"keep_page_numbers":true},
 "confidence":0.0到1.0的小数,
 "reasons":["中文理由，最多5条"],
 "risks":["采用该建议可能的风险，可为空数组"],
 "evidence_pages":[抽样页的页码整数]}"""


def needs_advice(profile: dict, plan: dict) -> list[str]:
    """判断规则方案是否存在不确定性；返回触发原因列表（空 = 规则很有把握，不必自动调用 AI）。"""
    if not isinstance(profile, dict) or not isinstance(plan, dict):
        return []
    reasons: list[str] = []
    kind = profile.get("kind")
    fh = profile.get("formula_hint")
    try:
        math_pp = float(profile.get("math_symbol_per_page") or 0)
        greek_pp = float(profile.get("greek_per_page") or 0)
        garbage = float(profile.get("garbage_ratio") or 0)
        chars = float(profile.get("avg_chars_per_page") or 0)
        imgs = float(profile.get("avg_images_per_page") or 0)
    except Exception:
        return []
    if (fh not in (None, "", "none", 0)) or math_pp >= 0.15 or greek_pp >= 0.5:
        reasons.append(f"存在公式/数学符号线索（formula_hint={fh}，每页数学符号 {math_pp}）")
    if 0.02 <= garbage <= 0.25:
        reasons.append(f"乱码率 {garbage} 处于临界区间")
    if 200 <= chars <= 600:
        reasons.append(f"页均字符数 {chars} 偏低，可能是图文混排")
    if imgs >= 0.3:
        reasons.append(f"抽样页平均每页 {imgs} 张图，版式可能重要")
    if kind == "scanned_image" and chars > 20:
        reasons.append("扫描件但可能带文字层，ocr_mode 需确认")
    return reasons


def _sample_pages(src_pdf: Path, pages: int, plan: dict, max_pages: int = 5, max_chars: int = 1200) -> list[dict]:
    """从源 PDF 均匀抽几页取文字层；扫描件取不到文字就只给页码占位。"""
    out: list[dict] = []
    if not src_pdf.exists() or pages <= 0:
        return out
    try:
        import pypdf

        r = pypdf.PdfReader(str(src_pdf))
        n = len(r.pages)
        step = max(1, n // max_pages)
        idxs = list(range(0, n, step))[:max_pages]
        for i in idxs:
            try:
                t = (r.pages[i].extract_text() or "").strip()
            except Exception:
                t = ""
            t = "".join(ch if (ch == "\n" or ch >= " ") else " " for ch in t)
            if len(t) > max_chars:
                t = t[:max_chars] + "…（截断）"
            out.append({"page": i + 1, "text": t or "（该页无文字层）"})
    except Exception:
        return out
    return out


def _as_bool(v: Any, default: bool) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        return v.strip().lower() in ("true", "1", "yes", "on")
    if isinstance(v, (int, float)):
        return bool(v)
    return default


def validate(raw: dict, plan: dict, pages: int) -> dict:
    sug = raw.get("suggestion") if isinstance(raw.get("suggestion"), dict) else {}
    errs: list[str] = []
    layout = str(sug.get("layout") or "").strip()
    tier = str(sug.get("tier") or "").strip()
    ocr = str(sug.get("ocr_mode") or "").strip()
    if layout not in LAYOUTS:
        errs.append(f"layout 非法：{layout!r}")
    if tier not in TIERS:
        errs.append(f"tier 非法：{tier!r}")
    if ocr not in OCR_MODES:
        errs.append(f"ocr_mode 非法：{ocr!r}")
    if errs:
        raise AiError("AI 方案建议格式不合法（" + "；".join(errs) + "），已丢弃")
    cur_cleanup = plan.get("cleanup") if isinstance(plan.get("cleanup"), dict) else {}
    rc = raw.get("cleanup") if isinstance(raw.get("cleanup"), dict) else {}
    cleanup = {k: _as_bool(rc.get(k), bool(cur_cleanup.get(k, k in ("split_options", "keep_page_numbers")))) for k in CLEANUP_KEYS}
    try:
        conf = float(raw.get("confidence", 0.5))
    except Exception:
        conf = 0.5
    conf = round(max(0.0, min(1.0, conf)), 2)

    def _strs(v: Any, limit: int) -> list[str]:
        if not isinstance(v, list):
            return []
        return [str(x).strip()[:300] for x in v if str(x).strip()][:limit]

    ev: list[int] = []
    if isinstance(raw.get("evidence_pages"), list):
        for x in raw["evidence_pages"]:
            try:
                iv = int(x)
                if 1 <= iv <= max(pages, 1):
                    ev.append(iv)
            except Exception:
                continue
    suggestion = {"layout": layout, "tier": tier, "ocr_mode": ocr}
    changed = [k for k, v in suggestion.items() if plan.get(k) != v]
    for k in CLEANUP_KEYS:
        if k in cur_cleanup and bool(cur_cleanup.get(k)) != cleanup[k]:
            changed.append(f"cleanup.{k}")
    return {
        "suggestion": suggestion,
        "cleanup": cleanup,
        "changed_fields": changed,
        "confidence": conf,
        "reasons": _strs(raw.get("reasons"), 5),
        "risks": _strs(raw.get("risks"), 5),
        "evidence_pages": sorted(set(ev)),
    }


def run(book: dict, book_dir: Path, log_path: Path | None = None, cancel: threading.Event | None = None,
        job_id: str | None = None) -> dict:
    """执行方案顾问。返回写入 plan.ai.json 的完整对象；失败抛 AiError / AiCanceled。"""
    prof = json.loads((book_dir / "book-profile.json").read_text(encoding="utf-8")) if (book_dir / "book-profile.json").exists() else {}
    plan = json.loads((book_dir / "plan.json").read_text(encoding="utf-8")) if (book_dir / "plan.json").exists() else {}
    if not plan:
        raise AiError("还没有方案，请先生成方案后再让 AI 复核")
    triggers = needs_advice(prof, plan)
    pages = int(prof.get("pages") or plan.get("pages") or book.get("pages") or 0)
    src_pdf = config.ROOT / book["source_path"]
    samples = _sample_pages(src_pdf, pages, plan)
    prof_brief = {k: prof.get(k) for k in ("pages", "page_pt", "avg_chars_per_page", "cjk_ratio", "garbage_ratio",
                                            "avg_images_per_page", "empty_text_pages_in_sample", "math_symbol_per_page",
                                            "greek_per_page", "digit_ratio", "kind", "formula_hint", "notes") if k in prof}
    plan_brief = {k: plan.get(k) for k in ("book_class", "pages", "tier", "ocr_mode", "layout", "chunk_pages", "cleanup", "reasons", "notes") if k in plan}
    user_payload = {
        "book": {"title": book.get("title"), "filename": book.get("filename")},
        "rule_based_triggers": triggers,
        "profile": prof_brief,
        "current_plan": plan_brief,
        "sample_pages": samples,
    }
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "请复核下面这本文档的自动方案，按约定 JSON 输出：\n" + json.dumps(user_payload, ensure_ascii=False, indent=1)},
    ]
    if log_path is not None:
        with open(log_path, "a", encoding="utf-8") as lf:
            lf.write(f"[ai] 方案顾问：调用模型 {store.get_config().get('ai_model')}，触发原因：{'；'.join(triggers) or '用户手动复核'}；抽样 {len(samples)} 页\n")
    r = client.chat_json(messages, task="plan", prompt_version=PROMPT_VERSION, book_id=book.get("id"), job_id=job_id, cancel=cancel)
    if cancel is not None and cancel.is_set():
        raise AiCanceled()
    checked = validate(r["data"], plan, pages)
    out = {
        "generated_at": store.now_iso(),
        "model": r["model"],
        "cached": r["cached"],
        "latency_ms": r["latency_ms"],
        "prompt_tokens": r["prompt_tokens"],
        "completion_tokens": r["completion_tokens"],
        "triggers": triggers,
        "sample_pages": [s["page"] for s in samples],
        "base_plan": {k: plan.get(k) for k in ("layout", "tier", "ocr_mode", "cleanup")},
        **checked,
    }
    (book_dir / "plan.ai.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    if log_path is not None:
        s = out["suggestion"]
        with open(log_path, "a", encoding="utf-8") as lf:
            lf.write(f"[ai] 方案顾问建议：layout={s['layout']} tier={s['tier']} ocr_mode={s['ocr_mode']} 置信度 {out['confidence']}"
                     f"{'（与当前方案相同）' if not out['changed_fields'] else '（差异：' + ','.join(out['changed_fields']) + '）'}"
                     f" 理由：{'；'.join(out['reasons'][:2])}\n")
    return out