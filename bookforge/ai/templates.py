# -*- coding: utf-8 -*-
"""AI-13 版式模板沉淀：把「文本规则 + 方案清理项/版式」存成命名模板，新书可一键套用。

模板存 data/templates/layouts/<name>.json；可选让模型根据规则生成模板名称与说明。
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from .. import config, db, textrules
from . import client, common, store
from .store import AiError

DIR = config.DATA_DIR / "templates" / "layouts"
_STYLE_KEYS = ("header", "footer", "watermark", "theme", "cover", "toc", "back")


def _slug(name: str) -> str:
    s = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", (name or "").strip())[:40].strip("_")
    return s or "template"


def _path(name: str) -> Path:
    return DIR / f"{_slug(name)}.json"


def list_templates() -> list[dict]:
    if not DIR.exists():
        return []
    out = []
    for p in sorted(DIR.glob("*.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        out.append({
            "name": d.get("name") or p.stem, "file": p.name, "description": d.get("description") or "",
            "created_at": d.get("created_at"), "layout": d.get("layout"), "tier": d.get("tier"),
            "ocr_mode": d.get("ocr_mode"), "cleanup": d.get("cleanup") or {},
            "style": d.get("style") or {}, "style_count": len([k for k in (d.get("style") or {}) if k in _STYLE_KEYS]),
            "rules": d.get("rules") or [], "rules_count": len(d.get("rules") or []),
            "used_count": int(d.get("used_count") or 0),
        })
    out.sort(key=lambda x: x.get("created_at") or "", reverse=True)
    return out


def get_template(name: str) -> dict:
    p = _path(name)
    if not p.exists():
        raise AiError(f"模板不存在：{name}")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        raise AiError(f"模板文件损坏：{e}")


def save_template(name: str, description: str = "", rules: list | None = None, layout: str | None = None,
                  tier: str | None = None, ocr_mode: str | None = None, cleanup: dict | None = None,
                  source_book: str | None = None, style: dict | None = None) -> dict:
    nm = (name or "").strip()
    if not nm or len(nm) > 40:
        raise AiError("模板名称需为 1–40 个字符")
    clean_rules, errs = textrules.normalize(rules or [])
    if errs:
        raise AiError("规则不合法：" + "；".join(errs))
    DIR.mkdir(parents=True, exist_ok=True)
    d = {
        "name": nm, "description": (description or "").strip()[:200], "created_at": store.now_iso(),
        "layout": layout if layout in ("preserve", "reflow") else None,
        "tier": tier if tier in ("flash", "basic", "standard", "advanced") else None,
        "ocr_mode": ocr_mode if ocr_mode in ("auto", "txt", "ocr") else None,
        "cleanup": cleanup if isinstance(cleanup, dict) else {},
        "style": style if isinstance(style, dict) else {},
        "rules": clean_rules, "source_book": source_book, "used_count": 0,
    }
    p = _path(nm)
    if p.exists():  # 覆盖同名模板时保留使用次数
        try:
            old = json.loads(p.read_text(encoding="utf-8"))
            d["used_count"] = int(old.get("used_count") or 0)
            d["created_at"] = old.get("created_at") or d["created_at"]
            d["updated_at"] = store.now_iso()
        except Exception:
            pass
    p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    return d


def delete_template(name: str) -> bool:
    p = _path(name)
    if p.exists():
        p.unlink()
        return True
    return False


def apply_template(name: str, book: dict, book_dir: Path) -> dict:
    """把模板规则合并进全局 text_rules，并把版式/清理项写入该书 plan.json（若存在方案）。"""
    t = get_template(name)
    cur = db.get_setting("text_rules", [])
    if isinstance(cur, str):
        try:
            cur = json.loads(cur)
        except Exception:
            cur = []
    cur = cur or []
    have = {(r.get("mode"), r.get("find")) for r in cur}
    added = [r for r in (t.get("rules") or []) if (r.get("mode"), r.get("find")) not in have]
    merged = list(cur) + added
    clean, _ = textrules.normalize(merged)
    db.set_setting("text_rules", json.dumps(clean, ensure_ascii=False))
    plan_changed = False
    plan_path = book_dir / "plan.json"
    plan = common.read_json(plan_path)
    if plan:
        keys = ("layout", "tier", "ocr_mode", "cleanup") + _STYLE_KEYS
        before = json.dumps({k: plan.get(k) for k in keys}, sort_keys=True, ensure_ascii=False)
        for k in ("layout", "tier", "ocr_mode"):
            if t.get(k):
                plan[k] = t[k]
        if isinstance(t.get("style"), dict):
            from .. import presentation
            for sk in _STYLE_KEYS:
                if t["style"].get(sk) is not None:
                    try:
                        plan[sk] = presentation.normalize_key(sk, t["style"][sk])
                    except ValueError:
                        pass
        if isinstance(t.get("cleanup"), dict) and t["cleanup"]:
            nc = dict(plan.get("cleanup") or {})
            for ck in ("drop_running_heads", "split_options", "keep_page_numbers"):
                if ck in t["cleanup"]:
                    nc[ck] = bool(t["cleanup"][ck])
            plan["cleanup"] = nc
        after = json.dumps({k: plan.get(k) for k in keys}, sort_keys=True, ensure_ascii=False)
        if before != after:
            plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
            plan_changed = True
    # 使用次数 +1
    try:
        p = _path(name)
        d = json.loads(p.read_text(encoding="utf-8"))
        d["used_count"] = int(d.get("used_count") or 0) + 1
        d["last_used_at"] = store.now_iso()
        p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
    return {"template": t.get("name"), "rules_added": len(added), "rules_total": len(clean),
            "plan_changed": plan_changed, "text_rules": clean}


NLU_PROMPT_VERSION = "tplname-v1"


def suggest_name(rules: list[dict], cancel: threading.Event | None = None) -> dict:
    """让模型根据规则内容起一个模板名与说明（可选辅助）。"""
    brief = [{"mode": r.get("mode"), "find": common.clip(r.get("find"), 40), "replace": common.clip(r.get("replace"), 20)} for r in (rules or [])[:30]]
    messages = [
        {"role": "system", "content": "你是图书清洗规则库管理员。根据规则列表起一个中文模板名（4–14 字，体现适用版式/噪声类型，如「扫描书页脚广告清理」）和一句说明（≤50 字）。只输出 JSON：{\"name\":\"…\",\"description\":\"…\"}"},
        {"role": "user", "content": json.dumps({"rules": brief}, ensure_ascii=False)},
    ]
    r = client.chat_json(messages, task="templates", prompt_version=NLU_PROMPT_VERSION, cancel=cancel)
    return {"name": common.clip(r["data"].get("name"), 20).strip() or "我的模板",
            "description": common.clip(r["data"].get("description"), 80).strip()}