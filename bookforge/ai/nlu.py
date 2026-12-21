# -*- coding: utf-8 -*-
"""AI-12 自然语言任务提交：一句话 → 白名单内的任务类型与参数（需用户确认后才提交，绝不自动执行）。"""
from __future__ import annotations

import json
import re

from .. import db
from . import client, common
from .store import AiError

PROMPT_VERSION = "nlu-v1"

JOB_TYPES = ("profile", "plan", "probe", "pipeline", "parse", "merge", "build", "quality")
JOB_LABEL = {"profile": "体检", "plan": "生成方案", "probe": "抽样指标探测", "pipeline": "一键流水线",
             "parse": "仅解析", "merge": "仅合并", "build": "仅排版", "quality": "仅质检"}
TIERS = ("flash", "basic", "standard", "advanced")
OCR = ("auto", "txt", "ocr")
LAYOUTS = ("preserve", "reflow")

_SYSTEM = """你是 BookForge（本地 PDF 图书数字化工具）的任务解析助手。用户会用一句中文描述想对某本书做什么。
你只能映射到以下白名单任务类型：
- profile（体检）、plan（生成方案，可带 plan_only）、probe（抽样指标探测）、pipeline（一键流水线）、parse（仅解析）、merge（仅合并）、build（仅排版）、quality（仅质检）
允许的参数（只能使用与任务匹配的）：
- layout: "preserve"(保真版式) | "reflow"(重排流式)  —— 仅 build / pipeline
- tier: "flash" | "basic" | "standard" | "advanced"  —— 仅 parse / pipeline
- ocr_mode: "auto" | "txt" | "ocr"  —— 仅 parse / pipeline
- force: true|false（忽略已有分块从头重跑，即「重新处理」）—— 仅 parse / pipeline
- skip_parse: true|false（跳过解析）—— 仅 pipeline
- plan_only: true|false（只生成方案）—— 仅 pipeline
- chunk_pages: 0–1000 整数 —— 仅 parse / pipeline
- ai_patch: true|false（应用 AI 清洗补丁重排）—— 仅 build / pipeline
- probe: true|false（先抽样探测指标）—— 仅 pipeline
规则：
1. 从用户描述里判断是哪本书（匹配给出的书名/文件名/序号关键词）；匹配不到就给 intent="clarify" 并列出候选书，绝不乱猜。
2. 用户没说清楚要做什么（例如只说「处理一下」而没指明全流程还是某一步）就给 intent="clarify"，在 question 里问清楚。
3. 没有提到的参数不要填默认值之外的猜测；params 只放用户明确表达的。
4. 用户说「删除页脚广告/替换文字」等属于文本规则，不是任务参数：intent="clarify"，说明需到 系统设置 → 文本替换/删除规则（或先让 AI 找规则）配置。
只输出 JSON：
{"intent":"job|clarify","book_id":"或 null","book_title":"或 null","job_type":"pipeline 或 null","params":{},"title":"不超过20字的任务标题","explanation":"一句话说明将执行什么（不超过60字）","question":"clarify 时要问用户的问题（job 时为空串）"}"""


def _sanitize_params(job_type: str, raw: dict) -> dict:
    out: dict = {}
    if not isinstance(raw, dict):
        return out
    if job_type in ("build", "pipeline"):
        if raw.get("layout") in LAYOUTS:
            out["layout"] = raw["layout"]
    if job_type in ("parse", "pipeline"):
        if raw.get("tier") in TIERS:
            out["tier"] = raw["tier"]
        if raw.get("ocr_mode") in OCR:
            out["ocr_mode"] = raw["ocr_mode"]
        if "chunk_pages" in raw:
            try:
                cp = int(raw["chunk_pages"])
                if 0 <= cp <= 1000:
                    out["chunk_pages"] = cp
            except Exception:
                pass
        if raw.get("force") is True:
            out["force"] = True
    if job_type == "pipeline":
        for k in ("skip_parse", "plan_only", "probe"):
            if raw.get(k) is True:
                out[k] = True
    if job_type in ("build", "pipeline") and raw.get("ai_patch") is True:
        out["ai_patch"] = True
    return out


def parse(text: str, books: list[dict]) -> dict:
    t = (text or "").strip()
    if len(t) < 2:
        raise AiError("请输入一句话描述，例如：把《爱情催眠术》按保真版式重新排版")
    brief = [{"id": b["id"], "title": b.get("title"), "filename": b.get("filename"), "pages": b.get("pages")} for b in books[:60]]
    messages = [
        {"role": "system", "content": _SYSTEM},
        {"role": "user", "content": json.dumps({"request": t, "books": brief}, ensure_ascii=False)},
    ]
    r = client.chat_json(messages, task="nlu", prompt_version=PROMPT_VERSION)
    d = r["data"]
    intent = "job" if str(d.get("intent") or "").lower() == "job" else "clarify"
    explanation = common.clip(d.get("explanation"), 120).strip()
    question = common.clip(d.get("question"), 160).strip()
    # 解析书籍
    by_id = {b["id"]: b for b in books}
    book = by_id.get(str(d.get("book_id") or ""))
    if book is None:
        key = str(d.get("book_title") or "").strip().strip("《》")
        if key:
            hits = [b for b in books if key and (key in (b.get("title") or "") or key in (b.get("filename") or ""))]
            if len(hits) == 1:
                book = hits[0]
    base = {"model": r["model"], "cached": r["cached"], "latency_ms": r["latency_ms"],
            "prompt_tokens": r["prompt_tokens"], "completion_tokens": r["completion_tokens"]}
    if intent == "clarify" or book is None:
        return {**base, "intent": "clarify", "needs_confirm": False,
                "question": question or ("没有找到匹配的书，请从书库选择或写出准确书名" if book is None else "请补充说明要执行哪个步骤"),
                "explanation": explanation}
    jt = str(d.get("job_type") or "").strip().lower()
    if jt not in JOB_TYPES:
        return {**base, "intent": "clarify", "needs_confirm": False,
                "question": f"没能确定要执行的任务类型。目前支持：{'、'.join(JOB_LABEL[k] for k in JOB_TYPES)}。", "explanation": explanation}
    params = _sanitize_params(jt, d.get("params") or {})
    title = common.clip(d.get("title"), 40).strip() or JOB_LABEL[jt]
    return {
        **base, "intent": "job", "needs_confirm": True, "title": title, "explanation": explanation,
        "question": "",
        "proposal": {"book_id": book["id"], "book_title": book.get("title"), "job_type": jt, "job_label": JOB_LABEL[jt],
                     "params": params},
    }