# -*- coding: utf-8 -*-
"""AI-03 可疑行清洗：只对规则标记的可疑行调用模型，逐行裁决 keep / replace / drop，产出 ai-clean.patch.json。

补丁不自动生效：用户确认后以 build 参数 ai_patch=1 重排时才应用（仅重排 reflow 路线）。
"""
from __future__ import annotations

import json
import math
import re
import threading
from pathlib import Path
from typing import Any

from .. import textrules
from . import client, common, store
from .store import AiCanceled, AiError

PROMPT_VERSION = "clean-v1"
MAX_LINES = 80
BATCH = 12
CONF_MIN = 0.7

_AD_KW = re.compile(r"微信号|加微信|加群|公众号|扫码|二维码|朋友圈|每日更新|免费领取|复制打开|点击链接|https?://|www\.|QQ群|微信[:：]?\s*[A-Za-z0-9]|添加导师|导师微信|关注公众号|下载APP|淘宝店铺|拼多多|抖音号|小红书号", re.I)
_MIXED = re.compile(r"[A-Za-z]{1,3}\d{3,}|\d{3,}[A-Za-z]{1,3}|[a-z]{1,2}\s?[:：]\s?[a-z0-9]{1,3}(?![A-Za-z0-9])|(?<![A-Za-z])[A-Za-z]:\S|[:：][a-z]{1,3}[\u4e00-\u9fff]|(?<!\d)\d{1,2} \d{3}(?!\d)")
_WEIRD = re.compile(r'''[^\w\u4e00-\u9fff\s，。！？、；：""''（）《》〈〉…—\-.,!?;:()\[\]【】“”‘’·]''')
_ASCII_ALNUM = re.compile(r"[A-Za-z0-9]")
_CJK = re.compile(r"[\u4e00-\u9fff]")
_ISOLATED = re.compile(r"^[0-9]{1,3}$|^[^\w\u4e00-\u9fff]{1,3}$")
_SKIP_LINE = re.compile(r"^\s*(#|>|\||!\[|```|<!--|\$\$|\$\s|\-\s|\*\s|\d+\.\s)")

SYSTEM_PROMPT = """你是中文图书数字化清洗助手。给你若干「可疑行」（来自 OCR/解析后的 Markdown，每行带行号 line_no 与原文 text）。
逐行判断它是否是噪声/水印/广告/乱码，并给出动作：
- keep：正常正文或有意保留的内容（页码、标题、书名等），不改。
- replace：行内夹带少量噪声，去掉噪声后用 replace 输出清理后的整行 new_text（只允许删除噪声或把明显 OCR 粘连还原为通顺文字，不能扩写、润色、改写正文意思）。
- drop：整行都是广告/水印/乱码/无意义残片，删除整行（new_text 为空串）。
规则：
1. 只处理给出的行，line_no 与 original 必须与输入完全一致（original 必须原样抄回）。
2. 不确定时选 keep；confidence 是你对该判断的把握（0–1），低于 0.7 的不要给出。
3. 正文里正常的数字、英文术语、人名、公式不要误删。
只输出 JSON：
{"items":[{"line_no":12,"action":"keep|replace|drop","original":"原行文本","new_text":"替换后的整行（keep 时等于原文，drop 时为空串）","reason":"不超过40字的中文理由","confidence":0.92}]}"""


def _rule_hit(text: str, rules: list[dict]) -> bool:
    for r in rules:
        if not r.get("enabled", True):
            continue
        mode, find = r.get("mode"), r.get("find") or ""
        if not find:
            continue
        if mode == "regex":
            try:
                if re.search(find, text):
                    return True
            except re.error:
                continue
        elif find in text:
            return True
    return False


def suspect_lines(lines: list[str], rules: list[dict] | None = None, limit: int = MAX_LINES) -> list[dict]:
    """规则标记可疑行：广告关键词 / CJK 与拉丁数字异常混排 / 高乱码符号占比 / 孤立数字或符号。"""
    rules = rules or []
    scored: list[tuple[int, dict]] = []
    for i, raw in enumerate(lines, start=1):
        text = raw.strip()
        if len(text) < 2 or len(text) > 400:
            continue
        if _SKIP_LINE.match(text):
            continue
        reasons: list[str] = []
        if _AD_KW.search(text):
            reasons.append("含广告/联系类关键词")
        visible = re.sub(r"\s+", "", text)
        if _CJK.search(text) and _MIXED.search(text) and len(visible) >= 6:
            reasons.append("中文与拉丁/数字异常混排")
        weird = len(_WEIRD.findall(text))
        if len(visible) >= 8 and weird / max(1, len(visible)) > 0.25:
            reasons.append("乱码符号占比高")
        if _ISOLATED.match(text):
            reasons.append("孤立数字/符号")
        if not reasons:
            continue
        if _rule_hit(text, rules):
            continue  # 已有的文本规则会处理它
        # 优先级：广告/联系关键词 > 乱码符号 > 异常混排 > 孤立数字（截断时优先送审噪声特征更强的行）
        prio = 0 if "含广告/联系类关键词" in reasons else (1 if "乱码符号占比高" in reasons else (2 if "中文与拉丁/数字异常混排" in reasons else 3))
        scored.append((prio, {"line_no": i, "text": raw.rstrip("\r\n"), "reasons": reasons}))
    scored.sort(key=lambda x: (x[0], x[1]["line_no"]))
    out = [x[1] for x in scored[:limit]]
    out.sort(key=lambda x: x["line_no"])
    return out


def _validate_items(raw: dict, by_no: dict[int, str]) -> tuple[list[dict], int, list[dict]]:
    items: list[dict] = []
    kept = 0
    rejected: list[dict] = []
    seen: set[int] = set()
    for it in common.as_list(raw, "items", "results", "lines"):
        if not isinstance(it, dict):
            continue
        try:
            no = int(it.get("line_no"))
        except Exception:
            rejected.append({"line_no": it.get("line_no"), "reason": "line_no 非法"})
            continue
        if no not in by_no or no in seen:
            rejected.append({"line_no": no, "reason": "不在送审行内或重复"})
            continue
        orig = by_no[no]
        model_orig = str(it.get("original") or "")
        if model_orig.strip() != orig.strip():
            rejected.append({"line_no": no, "reason": "original 与原文不一致（疑似改写）"})
            continue
        action = str(it.get("action") or "").strip().lower()
        if action not in ("keep", "replace", "drop"):
            rejected.append({"line_no": no, "reason": f"未知动作 {action}"})
            continue
        conf = common.as_float(it.get("confidence"))
        reason = common.clip(it.get("reason"), 120).strip()
        if conf < CONF_MIN:
            rejected.append({"line_no": no, "reason": f"置信度 {conf:.2f} 低于 {CONF_MIN}"})
            continue
        seen.add(no)
        if action == "keep":
            kept += 1
            continue
        new_text = str(it.get("new_text") or "")
        if action == "drop":
            new_text = ""
        else:
            new_text = new_text.strip("\r\n")
            if not new_text.strip():
                rejected.append({"line_no": no, "reason": "replace 的 new_text 为空（应使用 drop）"})
                continue
            if new_text == orig:
                rejected.append({"line_no": no, "reason": "replace 结果与原文相同"})
                continue
            if len(new_text) > max(len(orig) * 1.3 + 20, 40):
                rejected.append({"line_no": no, "reason": "new_text 明显变长（疑似改写扩写）"})
                continue
        items.append({"line_no": no, "action": action, "original": orig, "new_text": new_text,
                      "reason": reason, "confidence": round(conf, 2)})
    items.sort(key=lambda x: x["line_no"])
    return items, kept, rejected


def run(book: dict, book_dir: Path, log_path: Path | None = None, cancel: threading.Event | None = None,
        job_id: str | None = None, max_lines: int | None = None, progress=None) -> dict:
    md = common.find_markdown(book_dir, book["slug"])
    if md is None:
        raise AiError("还没有可用的 Markdown 产物，请先完成解析 / 合并")
    lines = md.read_text(encoding="utf-8", errors="replace").splitlines()
    limit = max(10, min(int(max_lines or MAX_LINES), 200))
    rules = textrules.load_rules()
    suspects = suspect_lines(lines, rules, limit=limit)
    by_no = {s["line_no"]: s["text"] for s in suspects}
    if not suspects:
        out = {"generated_at": store.now_iso(), "model": store.get_config().get("ai_model"), "cached": False,
               "latency_ms": 0, "prompt_tokens": 0, "completion_tokens": 0, "source_md": str(md.relative_to(book_dir)),
               "total_lines": len(lines), "suspect_count": 0, "sent_lines": 0, "batches": 0,
               "items": [], "kept": 0, "rejected": [], "stats": {"drop": 0, "replace": 0, "kept": 0}}
        common.write_json(book_dir / "ai-clean.patch.json", out)
        common.log(log_path, "[ai] 可疑行清洗：未发现可疑行，无需调用模型")
        return out
    batches = [suspects[i:i + BATCH] for i in range(0, len(suspects), BATCH)]
    common.log(log_path, f"[ai] 可疑行清洗：扫描 {len(lines)} 行，标记可疑行 {len(suspects)} 行，分 {len(batches)} 批送审（每批 ≤{BATCH} 行）")
    all_items: list[dict] = []
    rejected: list[dict] = []
    kept = 0
    meta = {"model": "", "cached": True, "prompt_tokens": 0, "completion_tokens": 0, "latency_ms": 0}
    done_units = 0
    total_units = len(batches)

    def call_batch(batch: list[dict], tag: str, depth: int = 0) -> None:
        """调用模型裁决一批；输出过大导致 JSON 不合法时自动二分重试；仍失败则只跳过该批，不让整个任务失败。"""
        nonlocal kept, done_units, total_units
        if cancel is not None and cancel.is_set():
            raise AiCanceled()
        payload = {"lines": [{"line_no": x["line_no"], "text": x["text"], "rule_reasons": x["reasons"]} for x in batch]}
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": "请逐行裁决以下可疑行，按约定 JSON 输出：\n" + json.dumps(payload, ensure_ascii=False)},
        ]
        try:
            r = client.chat_json(messages, task="clean", prompt_version=PROMPT_VERSION, book_id=book.get("id"),
                                 job_id=job_id, cancel=cancel)
        except AiCanceled:
            raise
        except AiError as e:
            msg = str(e)
            if "JSON" in msg and len(batch) > 4 and depth < 3:
                mid = len(batch) // 2
                common.log(log_path, f"[ai] 可疑行清洗 {tag} 返回内容被截断/非 JSON（{len(batch)} 行），自动拆成 {mid}+{len(batch) - mid} 行重试")
                total_units += 1
                call_batch(batch[:mid], tag + "a", depth + 1)
                call_batch(batch[mid:], tag + "b", depth + 1)
                return
            for x in batch:
                rejected.append({"line_no": x["line_no"], "reason": "本批模型调用失败：" + common.clip(msg, 80)})
            common.log(log_path, f"[ai] 可疑行清洗 {tag} 失败，跳过 {len(batch)} 行：{common.clip(msg, 120)}")
            done_units += 1
            if progress is not None:
                try:
                    progress(min(1.0, done_units / max(1, total_units)))
                except Exception:
                    pass
            return
        meta["model"] = r["model"]
        meta["cached"] = meta["cached"] and bool(r["cached"])
        meta["prompt_tokens"] += int(r["prompt_tokens"])
        meta["completion_tokens"] += int(r["completion_tokens"])
        meta["latency_ms"] += int(r["latency_ms"])
        sub_no = {x["line_no"]: x["text"] for x in batch}
        items, k, rej = _validate_items(r["data"], sub_no)
        all_items.extend(items)
        kept += k
        rejected.extend(rej)
        done_units += 1
        common.log(log_path, f"[ai] 可疑行清洗 {tag}：送审 {len(batch)} 行，采纳 drop/replace {len(items)} 条，keep {k} 行，丢弃 {len(rej)} 条")
        if progress is not None:
            try:
                progress(min(1.0, done_units / max(1, total_units)))
            except Exception:
                pass

    for bi, batch in enumerate(batches, start=1):
        call_batch(batch, f"第 {bi}/{len(batches)} 批")
    all_items.sort(key=lambda x: x["line_no"])
    out = {
        "generated_at": store.now_iso(), "model": meta["model"], "cached": meta["cached"],
        "latency_ms": meta["latency_ms"], "prompt_tokens": meta["prompt_tokens"], "completion_tokens": meta["completion_tokens"],
        "source_md": str(md.relative_to(book_dir)), "total_lines": len(lines),
        "suspect_count": len(suspects), "sent_lines": len(suspects), "batches": total_units,
        "items": all_items, "kept": kept, "rejected": rejected,
        "stats": {"drop": sum(1 for x in all_items if x["action"] == "drop"),
                  "replace": sum(1 for x in all_items if x["action"] == "replace"), "kept": kept},
    }
    common.write_json(book_dir / "ai-clean.patch.json", out)
    common.log(log_path, f"[ai] 可疑行清洗完成：补丁 {len(all_items)} 条（drop {out['stats']['drop']} / replace {out['stats']['replace']}），keep {kept}；"
                         f"写入 ai-clean.patch.json（不自动生效）")
    return out


def apply_to_lines(lines: list[str], patch: dict) -> tuple[list[str], int, int]:
    """把补丁应用到 markdown 行列表；返回 (新行列表, 应用数, 跳过数)。仅在 original 与当前行一致时应用。"""
    items = (patch or {}).get("items") or []
    drop_idx: set[int] = set()
    repl: dict[int, str] = {}
    applied = skipped = 0
    for it in items:
        try:
            no = int(it.get("line_no"))
        except Exception:
            continue
        if no < 1 or no > len(lines):
            skipped += 1
            continue
        cur = lines[no - 1]
        if cur.strip() != str(it.get("original") or "").strip():
            skipped += 1
            continue
        if it.get("action") == "drop":
            drop_idx.add(no - 1)
            applied += 1
        elif it.get("action") == "replace":
            repl[no - 1] = str(it.get("new_text") or "")
            applied += 1
    out: list[str] = []
    for i, ln in enumerate(lines):
        if i in drop_idx:
            continue
        out.append(repl.get(i, ln))
    return out, applied, skipped
