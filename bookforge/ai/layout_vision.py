# -*- coding: utf-8 -*-
"""AI-05 版面异常视觉审查：原书页与成品页渲染成图成对送视觉模型，输出 quality.ai-vision.json。

需要单独配置 ai_vision_model（文本模型不支持图像）；未配置时抛可读中文错误。
"""
from __future__ import annotations

import base64
import io
import json
import threading
from pathlib import Path

from .. import config
from . import client, common, store
from .store import AiCanceled, AiError

PROMPT_VERSION = "vision-v1"
ISSUE_TYPES = ("overflow", "truncate", "image_misplaced", "table_broken", "blank_page", "title_orphan", "overlap", "other")
_SEV = ("high", "medium", "low")
CONF_MIN = 0.6

SYSTEM_PROMPT = """你是图书排版视觉质检员。每一组给你两张图：第一张是原书对应的页面（参考），第二张是数字化成品的渲染页。
请只从「成品」页里找明显的版面异常：
- overflow（文字或图片超出页边/被裁切）、truncate（内容明显被截断）、image_misplaced（插图位置错乱/缺失/变形）、table_broken（表格错乱）、blank_page（异常空白页）、title_orphan（标题孤行在页底）、overlap（文字重叠）、other。
- 注意：成品是重排版（reflow）时页数和版式本来就和原书不同，不要因为「排版变化/字号不同/分页不同」报问题；只在成品本身有视觉缺陷时报告。
- 宁少勿滥：低把握不要报；没有异常就返回空 issues。confidence 是整页判断把握 0–1，低于 0.6 的不要输出问题。
只输出 JSON：
{"pages":[{"src_page":1,"out_page":1,"confidence":0.9,"issues":[{"type":"overflow","severity":"high","detail":"不超过60字说明"}]}]}"""


def _render_jpeg(pdf_path: Path, page_no: int, max_w: int = 900, quality: int = 70) -> bytes | None:
    try:
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(str(pdf_path))
        try:
            if page_no < 1 or page_no > len(pdf):
                return None
            page = pdf[page_no - 1]
            w = float(page.get_width())
            scale = min(2.2, max_w / max(1.0, w))
            bmp = page.render(scale=scale)
            im = bmp.to_pil().convert("RGB")
            page.close()
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=quality)
            return buf.getvalue()
        finally:
            pdf.close()
    except Exception:
        return None


def _data_url(jpg: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(jpg).decode("ascii")


def _validate(raw: dict, pairs: list[dict]) -> tuple[list[dict], int]:
    allowed = {(p["src_page"], p["out_page"]) for p in pairs}
    pages: list[dict] = []
    n_issues = 0
    for pg in common.as_list(raw, "pages", "results", "items"):
        if not isinstance(pg, dict):
            continue
        try:
            sp, op = int(pg.get("src_page")), int(pg.get("out_page"))
        except Exception:
            continue
        if (sp, op) not in allowed:
            continue
        conf = common.as_float(pg.get("confidence"), 1.0)
        issues = []
        if conf >= CONF_MIN:
            for it in pg.get("issues") or []:
                if not isinstance(it, dict):
                    continue
                typ = str(it.get("type") or "other").strip().lower()
                if typ not in ISSUE_TYPES:
                    typ = "other"
                sev = str(it.get("severity") or "low").strip().lower()
                if sev not in _SEV:
                    sev = "low"
                detail = common.clip(it.get("detail"), 160).strip()
                if not detail:
                    continue
                issues.append({"type": typ, "severity": sev, "detail": detail})
        n_issues += len(issues)
        pages.append({"src_page": sp, "out_page": op, "confidence": round(conf, 2), "issues": issues})
    pages.sort(key=lambda x: (x["src_page"], x["out_page"]))
    return pages, n_issues


def run(book: dict, book_dir: Path, log_path: Path | None = None, cancel: threading.Event | None = None,
        job_id: str | None = None, pairs_n: int = 8, progress=None) -> dict:
    cfg = store.get_config()
    vmodel = str(cfg.get("ai_vision_model") or "").strip()
    if not vmodel:
        raise AiError("尚未配置视觉模型：请到 系统设置 → AI 辅助 → 视觉模型 填写支持图片输入的模型名（如 deepseek-flash）后重试")
    src_pdf = config.ROOT / book["source_path"]
    out_pdf = book_dir / f"{book['slug']}.pdf"
    if not out_pdf.exists():
        raise AiError("还没有成品 PDF，请先完成排版后再做版面视觉审查")
    try:
        import pypdf

        sp_n = len(pypdf.PdfReader(str(src_pdf)).pages)
        op_n = len(pypdf.PdfReader(str(out_pdf)).pages)
    except Exception as e:  # noqa: BLE001
        raise AiError(f"无法读取 PDF 页数：{e}")
    want = max(2, min(int(pairs_n or 8), 16))
    # 按比例映射：原书第 p 页 → 成品第 round(p/sp_n*op_n) 页
    raw_pages = sorted({max(1, min(sp_n, round(1 + i * (sp_n - 1) / (want - 1)))) for i in range(want)}) if want > 1 else [1]
    pairs = []
    for p in raw_pages:
        op = max(1, min(op_n, round(p / max(1, sp_n) * op_n)))
        if any(x["out_page"] == op for x in pairs):
            continue
        pairs.append({"src_page": p, "out_page": op})
    pairs = pairs[:want]
    common.log(log_path, f"[ai] 版面视觉审查：模型 {vmodel}，成对渲染 {len(pairs)} 组："
                         + "；".join(f"原 p{x['src_page']} → 成 p{x['out_page']}" for x in pairs))
    content: list[dict] = [{"type": "text", "text": "以下是成对页面（原书页在前、成品页在后），请按约定 JSON 输出 {" + "\"pages\":[...]}："}]
    usable: list[dict] = []
    for idx, pr in enumerate(pairs, start=1):
        if cancel is not None and cancel.is_set():
            raise AiCanceled()
        a = _render_jpeg(src_pdf, pr["src_page"])
        b = _render_jpeg(out_pdf, pr["out_page"])
        if not b:
            continue
        usable.append(pr)
        content.append({"type": "text", "text": f"第 {idx} 组：原书第 {pr['src_page']} 页（参考） / 成品第 {pr['out_page']} 页（待审查）"})
        if a:
            content.append({"type": "image_url", "image_url": {"url": _data_url(a)}})
        content.append({"type": "image_url", "image_url": {"url": _data_url(b)}})
    if not usable:
        raise AiError("成品 PDF 页面渲染失败，无法进行视觉审查")
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": content}]
    r = client.chat_json(messages, task="vision", prompt_version=PROMPT_VERSION, book_id=book.get("id"), job_id=job_id,
                         cancel=cancel, model=vmodel, json_mode=True, use_cache=True)
    if cancel is not None and cancel.is_set():
        raise AiCanceled()
    pages_out, n_issues = _validate(r["data"], usable)
    out = {
        "generated_at": store.now_iso(), "model": r["model"], "vision_model": vmodel, "cached": r["cached"],
        "latency_ms": r["latency_ms"], "prompt_tokens": r["prompt_tokens"], "completion_tokens": r["completion_tokens"],
        "src_pages": sp_n, "out_pages": op_n, "pairs": usable, "pages": pages_out, "issue_count": n_issues,
        "note": "成品为 reflow 重排时页数与原书不同，已按页数比例映射对应页；AI 生成，仅供参考。",
    }
    common.write_json(book_dir / "quality.ai-vision.json", out)
    common.log(log_path, f"[ai] 版面视觉审查完成：审查 {len(usable)} 组，发现异常 {n_issues} 条")
    return out