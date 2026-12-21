# -*- coding: utf-8 -*-
"""AI 辅助配置、缓存、审计与用量统计（BookForge docs/13 §3.3–3.4）。

配置存放在 settings 表（键名 ai_*），API Key 只在服务端保存，对外只返回打码值。
缓存 / 审计 / 用量都在 data/ai/ 目录下，可整体删除重置。
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import config, db

AI_DIR = config.DATA_DIR / "ai"
CACHE_DIR = AI_DIR / "cache"
AUDIT_DIR = AI_DIR / "audit"

AI_DEFAULTS: dict[str, Any] = {
    "ai_enabled": False,
    "ai_base_url": "https://api.deepseek.com",
    "ai_api_key": "",
    "ai_model": "deepseek-flash",
    "ai_vision_model": "deepseek-flash",   # deepseek-flash 已支持图片输入；留空 = 停用 AI-05
    "ai_timeout_s": 120,
    "ai_max_tokens": 8192,
    "ai_temperature": 0.0,
    "ai_monthly_budget": 0.0,     # 0 = 不限；单位：人民币元（按下面单价估算）
    "ai_price_in": 2.0,           # 元 / 百万输入 token
    "ai_price_out": 8.0,          # 元 / 百万输出 token
    "ai_features": {},            # 各能力开关：{功能键: auto|manual|off}，见 features.py
}

_INT_KEYS = {"ai_timeout_s": (5, 600), "ai_max_tokens": (64, 32768)}
_FLOAT_KEYS = {
    "ai_temperature": (0.0, 2.0),
    "ai_monthly_budget": (0.0, 100000.0),
    "ai_price_in": (0.0, 1000.0),
    "ai_price_out": (0.0, 1000.0),
}


def normalize_base_url(url: str) -> str:
    """用户可能贴完整 endpoint（…/chat/completions）或只到主机/v1；统一存成不带 /chat/completions 的基础地址。"""
    u = (url or "").strip().rstrip("/")
    u = re.sub(r"/chat/completions$", "", u)
    return u.rstrip("/")


def chat_endpoint(base_url: str) -> str:
    b = normalize_base_url(base_url)
    if not b:
        return ""
    return f"{b}/chat/completions"


def get_config() -> dict:
    from . import features as _features

    out: dict[str, Any] = {}
    for k, dv in AI_DEFAULTS.items():
        v = db.get_setting(k, dv)
        if v is None:
            v = dv
        if isinstance(dv, dict):
            out[k] = _features.normalize(v)
            continue
        if isinstance(dv, bool):
            v = bool(v) if not isinstance(v, str) else v.strip().lower() in ("1", "true", "yes", "on")
        elif isinstance(dv, int):
            try:
                v = int(v)
            except Exception:
                v = dv
        elif isinstance(dv, float):
            try:
                v = float(v)
            except Exception:
                v = dv
        else:
            v = str(v)
        out[k] = v
    out["ai_base_url"] = normalize_base_url(out.get("ai_base_url") or "")
    return out


def mask_key(key: str) -> str:
    k = (key or "").strip()
    if not k:
        return ""
    if len(k) <= 8:
        return k[:2] + "****"
    return f"{k[:5]}****{k[-4:]}"


def public_config() -> dict:
    c = get_config()
    c["ai_api_key"] = ""
    c["ai_key_mask"] = mask_key(get_config().get("ai_api_key") or "")
    c["ai_has_key"] = bool(get_config().get("ai_api_key"))
    c["ai_endpoint"] = chat_endpoint(c.get("ai_base_url") or "")
    from . import features as _features

    c["ai_features"] = _features.catalog()
    return c


def save_config(body: dict) -> tuple[dict, list[str]]:
    """校验并保存 AI 配置。api_key 留空 = 不改；clear_key = 清除。"""
    errs: list[str] = []
    updates: dict[str, Any] = {}
    if "ai_enabled" in body:
        updates["ai_enabled"] = bool(body["ai_enabled"])
    if "ai_base_url" in body:
        u = normalize_base_url(str(body.get("ai_base_url") or ""))
        if not re.match(r"^https?://[^\s/]+", u):
            errs.append("服务地址需以 http:// 或 https:// 开头")
        else:
            updates["ai_base_url"] = u
    if body.get("clear_key"):
        updates["ai_api_key"] = ""
    elif str(body.get("ai_api_key") or "").strip():
        updates["ai_api_key"] = str(body["ai_api_key"]).strip()
    for k in ("ai_model", "ai_vision_model"):
        if k in body:
            updates[k] = str(body.get(k) or "").strip()
    if "ai_model" in updates and not updates["ai_model"]:
        errs.append("模型名不能为空")
    for k, (lo, hi) in _INT_KEYS.items():
        if k in body:
            try:
                iv = int(body[k])
                if not (lo <= iv <= hi):
                    errs.append(f"{k} 需在 {lo}–{hi} 之间")
                else:
                    updates[k] = iv
            except Exception:
                errs.append(f"{k} 必须是整数")
    for k, (lo, hi) in _FLOAT_KEYS.items():
        if k in body:
            try:
                fv = float(body[k])
                if not (lo <= fv <= hi):
                    errs.append(f"{k} 需在 {lo}–{hi} 之间")
                else:
                    updates[k] = fv
            except Exception:
                errs.append(f"{k} 必须是数字")
    if "ai_features" in body and isinstance(body.get("ai_features"), dict):
        from . import features as _features

        cur = _features.get_features()
        for fk, fv in body["ai_features"].items():
            if fk not in _features.FEATURES:
                continue
            if fv not in _features.MODES:
                errs.append(f"功能 {fk} 的策略只能是 {' / '.join(_features.MODES)}")
                continue
            cur[fk] = fv
        updates["ai_features"] = cur
    elif "ai_features" in body:
        errs.append("ai_features 必须是对象")
    if errs:
        return {}, errs
    for k, v in updates.items():
        db.set_setting(k, v)
    return public_config(), []


# ---------------------------------------------------------------- 缓存

def cache_key(prompt_version: str, model: str, messages: list[dict]) -> str:
    raw = json.dumps({"v": prompt_version, "model": model, "messages": messages}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def cache_get(key: str) -> dict | None:
    p = CACHE_DIR / f"{key}.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def cache_put(key: str, payload: dict) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    (CACHE_DIR / f"{key}.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def clear_cache() -> int:
    n = 0
    if CACHE_DIR.exists():
        for p in CACHE_DIR.glob("*.json"):
            try:
                p.unlink()
                n += 1
            except OSError:
                pass
    return n


# ---------------------------------------------------------------- 审计与用量

def audit_call(rec: dict) -> None:
    try:
        book_id = rec.get("book_id") or "_global"
        d = AUDIT_DIR / re.sub(r"[^A-Za-z0-9_.-]", "_", str(book_id))
        d.mkdir(parents=True, exist_ok=True)
        with open(d / "calls.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def estimate_cost(prompt_tokens: int, completion_tokens: int, cfg: dict | None = None) -> float:
    c = cfg or get_config()
    return round(prompt_tokens / 1e6 * float(c.get("ai_price_in") or 0) + completion_tokens / 1e6 * float(c.get("ai_price_out") or 0), 6)


def iter_calls():
    if not AUDIT_DIR.exists():
        return
    for f in AUDIT_DIR.glob("*/calls.jsonl"):
        try:
            for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    yield json.loads(line)
                except Exception:
                    continue
        except Exception:
            continue


def usage_summary() -> dict:
    """今日 / 本月调用次数、token、估算费用（按任务类型分列）。"""
    today = datetime.now().strftime("%Y-%m-%d")
    month = today[:7]
    out: dict[str, Any] = {
        "today": {"calls": 0, "cached": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost": 0.0},
        "month": {"calls": 0, "cached": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost": 0.0},
        "by_task": {},
        "total_calls": 0, "total_cost": 0.0,
    }
    for r in iter_calls():
        day = str(r.get("day") or (r.get("ts") or "")[:10])
        mo = day[:7]
        cached = bool(r.get("cached"))
        pt = int(r.get("prompt_tokens") or 0)
        ct = int(r.get("completion_tokens") or 0)
        cost = float(r.get("cost") or 0.0)
        out["total_calls"] += 1
        out["total_cost"] = round(out["total_cost"] + cost, 6)
        for bucket, ok in (("today", day == today), ("month", mo == month)):
            if ok:
                b = out[bucket]
                if cached:
                    b["cached"] += 1
                else:
                    b["calls"] += 1
                    b["prompt_tokens"] += pt
                    b["completion_tokens"] += ct
                    b["cost"] = round(b["cost"] + cost, 6)
        if mo == month:
            tk = str(r.get("task") or "other")
            t = out["by_task"].setdefault(tk, {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost": 0.0})
            if not cached:
                t["calls"] += 1
                t["prompt_tokens"] += pt
                t["completion_tokens"] += ct
                t["cost"] = round(t["cost"] + cost, 6)
    return out


def month_cost() -> float:
    month = datetime.now().strftime("%Y-%m")
    total = 0.0
    for r in iter_calls():
        day = str(r.get("day") or (r.get("ts") or "")[:10])
        if day[:7] == month and not r.get("cached"):
            total += float(r.get("cost") or 0.0)
    return round(total, 6)


def check_budget(cfg: dict | None = None) -> None:
    c = cfg or get_config()
    budget = float(c.get("ai_monthly_budget") or 0)
    if budget > 0 and month_cost() >= budget:
        raise AiError(f"本月 AI 估算费用已达上限 ¥{budget:.2f}（系统设置 → AI 辅助 → 月预算），下月自动恢复或调高预算")


class AiError(Exception):
    """AI 调用相关错误（消息可直接展示给用户）。"""


class AiCanceled(Exception):
    """调用被任务取消。"""


def now_iso() -> str:
    return db.now()


def today() -> str:
    return time.strftime("%Y-%m-%d")