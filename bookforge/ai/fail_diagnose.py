# -*- coding: utf-8 -*-
"""AI-06 任务失败诊断：读取失败任务的错误与日志尾部 → 原因、建议、可执行动作，写入 jobs.ai_diag。"""
from __future__ import annotations

import json
import threading
from pathlib import Path

from .. import config, db
from . import client, common, store
from .store import AiCanceled, AiError

PROMPT_VERSION = "diag-v1"

SYSTEM_PROMPT = """你是 BookForge（本地 PDF 图书数字化工具：体检→方案→MinerU 解析→合并→排版(typst/pandoc)→质检）的任务失败诊断助手。
根据任务类型、参数、错误信息与日志尾部，判断最可能的根因并给可执行建议。常见情况：
- 成品 PDF 被 PDF 阅读器/浏览器预览占用（PermissionError / WinError 32 / 正被其他程序占用）→ 关闭占用程序后重试「仅排版」。
- 缺少方案 / 未解析 / 未合并 → 先完成前置步骤（生成方案 / 解析 / 合并）。
- 质检找不到 Markdown → 先解析或合并。
- MinerU 解析失败/退出码非 0/显存不足/模型缺失/网络下载失败 → 检查 GPU 显存、模型文件或降低精度档位后重试。
- 缺少 typst / pandoc 可执行文件 → 安装或检查工具目录。
- 缺少页面尺寸 book-profile.json → 重新体检。
- 磁盘空间不足、超时、被取消等。
输出 JSON：
{"summary":"一句话原因（≤40字）","cause":"根因归类（≤12字，如：文件被占用/缺少前置步骤/解析失败/环境缺失/未知）","suggestion":"可执行的建议（≤100字，指明界面上的按钮/设置）","actions":["retry"|"rebuild"|"rerun_parse"|"check_plan"|"close_file"|"check_log"|"manual_check"]}"""

_ACTIONS = ("retry", "rebuild", "rerun_parse", "check_plan", "close_file", "check_log", "manual_check")


def _tail(path: Path | None, n: int = 120, max_chars: int = 6000) -> str:
    if not path:
        return ""
    try:
        p = Path(path)
        if not p.exists():
            return ""
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        t = "\n".join(lines[-n:])
        return t[-max_chars:]
    except Exception:
        return ""


def validate(raw: dict) -> dict:
    actions = []
    for a in raw.get("actions") or []:
        s = str(a or "").strip().lower()
        if s in _ACTIONS and s not in actions:
            actions.append(s)
    summary = common.clip(raw.get("summary"), 120).strip()
    if not summary:
        raise AiError("模型没有给出有效的诊断摘要")
    return {
        "summary": summary,
        "cause": common.clip(raw.get("cause"), 30).strip() or "未知",
        "suggestion": common.clip(raw.get("suggestion"), 240).strip(),
        "actions": actions[:5],
    }


def run(book: dict | None, job: dict, log_path: Path | None = None, cancel: threading.Event | None = None,
        manual_job_id: str | None = None) -> dict:
    """对失败任务做诊断并把结果写入 jobs.ai_diag。"""
    if not job:
        raise AiError("找不到任务")
    try:
        params = json.loads(job.get("params_json") or "{}")
    except Exception:
        params = {}
    err_text = common.sanitize_paths(str(job.get("error") or ""), config.ROOT)[:1500]
    tail_raw = _tail(Path(job["log_path"]) if job.get("log_path") else None)
    tail = common.sanitize_paths(tail_raw, config.ROOT)
    payload = {
        "job": {"id": job.get("id"), "type": job.get("type"), "status": job.get("status"), "params": params,
                "started_at": job.get("started_at"), "finished_at": job.get("finished_at")},
        "book": {"title": (book or {}).get("title"), "pages": (book or {}).get("pages"), "kind": (book or {}).get("kind")},
        "error": err_text,
        "log_tail": tail,
    }
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "请诊断以下失败任务，按约定 JSON 输出：\n" + json.dumps(payload, ensure_ascii=False)},
    ]
    r = client.chat_json(messages, task="diagnose", prompt_version=PROMPT_VERSION,
                         book_id=(book or {}).get("id") or job.get("book_id"), job_id=manual_job_id or job.get("id"), cancel=cancel)
    if cancel is not None and cancel.is_set():
        raise AiCanceled()
    checked = validate(r["data"])
    out = {
        "generated_at": store.now_iso(), "model": r["model"], "cached": r["cached"], "latency_ms": r["latency_ms"],
        "prompt_tokens": r["prompt_tokens"], "completion_tokens": r["completion_tokens"],
        "job_id": job.get("id"), "job_type": job.get("type"), **checked,
    }
    try:
        db.run("Update jobs Set ai_diag=? Where id=?", (json.dumps(out, ensure_ascii=False), job.get("id")))
    except Exception:
        pass
    common.log(log_path, f"[ai] 失败诊断（{job.get('id')}）：{out['cause']} —— {out['summary']}；建议：{out['suggestion']}")
    return out


def auto_diagnose(book: dict | None, job_id: str) -> dict | None:
    """任务失败后自动诊断（仅当功能策略为 auto 且 AI 可用）；任何失败只记日志不抛出。"""
    try:
        j = db.row("Select * From jobs Where id=?", (job_id,))
        if not j or j.get("status") != "failed":
            return None
        # 已有的诊断（例如用户手动诊断过）不重复调用
        if j.get("ai_diag"):
            return json.loads(j["ai_diag"])
        client.ensure_ready()
        return run(book, j)
    except AiError as e:
        try:
            if job_id:
                p = config.LOG_DIR / f"{job_id}.log"
                with open(p, "a", encoding="utf-8", errors="replace") as f:
                    f.write(f"[ai] 失败诊断未完成（已跳过）：{str(e)[:200]}\n")
        except Exception:
            pass
        return None
    except Exception:  # noqa: BLE001
        return None