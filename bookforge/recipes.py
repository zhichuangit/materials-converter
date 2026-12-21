# -*- coding: utf-8 -*-
"""配方（Recipe）：一套命名的「处理配置包」= 解析/排版基参数 + 版式外观 + 清洗规则 + AI 补丁开关。

书默认跟随默认配方；进详情页保存修改的书变为自定义（books.recipe_id = '__self__'）。
入队时由本模块解析出最终生效配置（config 快照）写进 job.params_json.config。
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from . import config, db, presentation, textrules

TYPES_OK = ("flash", "basic", "standard", "advanced")
OCR_OK = ("auto", "txt", "ocr")
LAYOUT_OK = ("preserve", "reflow")
STYLE_KEYS = ("header", "footer", "watermark", "theme", "cover", "toc", "back")
BASE_KEYS = ("layout", "tier", "ocr_mode", "chunk_pages")
SELF = "__self__"
DEFAULT_RECIPE_ID = "rc_default"
DEFAULT_RECIPE_NAME = "默认配方"


def _now() -> str:
    return db.now()


def normalize_config(cfg: dict | None) -> dict:
    cfg = cfg if isinstance(cfg, dict) else {}
    # 基参数留空/缺失 = 沿用方案推荐（31-plan.py 的结果）
    layout = cfg.get("layout") if cfg.get("layout") in LAYOUT_OK else ""
    tier = cfg.get("tier") if cfg.get("tier") in TYPES_OK else ""
    ocr = cfg.get("ocr_mode") if cfg.get("ocr_mode") in OCR_OK else ""
    cp = None
    if cfg.get("chunk_pages") not in (None, "") and not isinstance(cfg.get("chunk_pages"), bool):
        try:
            cp = max(0, min(1000, int(cfg.get("chunk_pages"))))
        except Exception:
            cp = None
    out: dict[str, Any] = {
        "layout": layout, "tier": tier, "ocr_mode": ocr, "chunk_pages": cp,
        "ai_patch": bool(cfg.get("ai_patch", False)),
    }
    for k in STYLE_KEYS:
        raw = cfg.get(k)
        if k in ("header", "footer", "watermark", "cover", "toc", "back"):
            v = raw if isinstance(raw, dict) else {}
            try:
                out[k] = presentation.normalize_key(k, v)
            except ValueError:
                out[k] = presentation.normalize_key(k, {})
        else:
            out[k] = presentation.normalize_key(k, raw or "blue")
    rules = cfg.get("rules")
    if isinstance(rules, list):
        clean, _errs = textrules.normalize(rules)
        out["rules"] = clean
    else:
        out["rules"] = None  # 沿用全局 text_rules
    return out


def builtin_config() -> dict:
    """用当前系统默认设置 + 全局规则 + 内置外观默认值合成默认配方配置。"""
    def s(k, ok):
        v = db.get_setting(k, "") or ""
        return v if v in ok else ""
    cfg: dict[str, Any] = {
        "layout": s("default_layout", LAYOUT_OK) or "preserve",  # 默认保真版式
        "tier": s("default_tier", TYPES_OK),
        "ocr_mode": s("default_ocr_mode", OCR_OK),
        "chunk_pages": None,
        "ai_patch": False,
    }
    cp = db.get_setting("default_chunk_pages", "")
    try:
        if cp not in ("", None):
            cfg["chunk_pages"] = max(0, min(1000, int(cp)))
    except Exception:
        pass
    for k in STYLE_KEYS:
        cfg[k] = json.loads(json.dumps(presentation.effective({})[k]))
    rules = db.get_setting("text_rules", [])
    if isinstance(rules, str):
        try:
            rules = json.loads(rules)
        except Exception:
            rules = []
    cfg["rules"] = textrules.normalize(rules or [])[0] if rules else []
    return normalize_config(cfg)


def _row_out(r: dict) -> dict:
    try:
        cfg = json.loads(r.get("config_json") or "{}")
    except Exception:
        cfg = {}
    cfg = normalize_config(cfg)
    return {
        "id": r["id"], "name": r["name"], "description": r.get("description") or "",
        "config": cfg, "version": int(r.get("version") or 1),
        "created_at": r.get("created_at"), "updated_at": r.get("updated_at"),
        "summaries": summarize(cfg),
        "rules_count": len(cfg.get("rules") or []) if cfg.get("rules") is not None else None,
    }


def summarize(cfg: dict) -> list[str]:
    cfg = normalize_config(cfg)
    out = [{"reflow": "重排流式", "preserve": "保真版式"}.get(cfg["layout"], "版式自动"), cfg["tier"] or "精度自动",
           cfg["ocr_mode"] or "OCR自动"]
    th = presentation.THEMES.get(cfg.get("theme") or "blue", presentation.THEMES["blue"])
    out.append(th["name"])
    if cfg["header"].get("enabled"):
        out.append("页眉")
    if cfg["footer"].get("enabled"):
        out.append("页脚")
    if cfg["watermark"].get("enabled") and str(cfg["watermark"].get("text") or "").strip():
        out.append("水印")
    cv = cfg["cover"]
    if not cv.get("enabled"):
        out.append("无封面")
    elif cv.get("style") == "image":
        out.append("图片封面")
    if not cfg["toc"].get("enabled"):
        out.append("无目录")
    if cfg["back"].get("kind") and cfg["back"]["kind"] != "none":
        out.append({"blank": "纯色封底", "card": "说明尾页", "end": "全书完尾页"}.get(cfg["back"]["kind"], "尾页"))
    if cfg.get("ai_patch"):
        out.append("AI补丁")
    return out


def list_recipes() -> dict:
    rows = db.rows("Select * From recipes Order By created_at Asc")
    items = [_row_out(r) for r in rows]
    did = default_id()
    for it in items:
        it["is_default"] = it["id"] == did
    return {"items": items, "default_id": did}


def get_recipe(rid: str) -> dict | None:
    r = db.row("Select * From recipes Where id=?", (rid,))
    if not r:
        return None
    out = _row_out(r)
    out["is_default"] = out["id"] == default_id()
    return out


def default_id() -> str:
    did = db.get_setting("default_recipe_id", "") or ""
    if did and db.row("Select id From recipes Where id=?", (did,)):
        return did
    r = db.row("Select id From recipes Order By created_at Asc Limit 1")
    return r["id"] if r else DEFAULT_RECIPE_ID


def default_recipe() -> dict | None:
    return get_recipe(default_id())


def save_recipe(name: str, description: str = "", cfg: dict | None = None, rid: str | None = None) -> dict:
    nm = (name or "").strip()[:40]
    if not nm:
        raise ValueError("配方名称不能为空")
    clean = normalize_config(cfg if cfg is not None else {})
    now = _now()
    if rid and db.row("Select id From recipes Where id=?", (rid,)):
        old = db.row("Select * From recipes Where id=?", (rid,))
        ver = int(old.get("version") or 1) + 1
        db.run("Update recipes Set name=?, description=?, config_json=?, version=?, updated_at=? Where id=?",
               (nm, (description or "")[:300], json.dumps(clean, ensure_ascii=False), ver, now, rid))
        return get_recipe(rid)  # type: ignore
    nid = "rc_" + uuid.uuid4().hex[:10]
    db.run("Insert Into recipes(id, name, description, config_json, version, created_at, updated_at) Values(?,?,?,?,1,?,?)",
           (nid, nm, (description or "")[:300], json.dumps(clean, ensure_ascii=False), now, now))
    return get_recipe(nid)  # type: ignore


def delete_recipe(rid: str) -> bool:
    if rid == default_id():
        raise ValueError("默认配方不能删除，请先把其他配方设为默认")
    r = db.row("Select id From recipes Where id=?", (rid,))
    if not r:
        return False
    db.run("Update books Set recipe_id=NULL Where recipe_id=?", (rid,))
    db.run("Delete From recipes Where id=?", (rid,))
    return True


def set_default(rid: str) -> dict:
    if not db.row("Select id From recipes Where id=?", (rid,)):
        raise ValueError("配方不存在")
    db.set_setting("default_recipe_id", rid)
    return list_recipes()


def ensure_seed() -> None:
    """首次启动：建内置默认配方；保护既有手工方案（与默认配方不同 → 标为自定义）。"""
    rows = db.rows("Select id From recipes Limit 1")
    if not rows:
        cfg = builtin_config()
        now = _now()
        db.run("Insert Into recipes(id, name, description, config_json, version, created_at, updated_at) Values(?,?,?,?,1,?,?)",
               (DEFAULT_RECIPE_ID, DEFAULT_RECIPE_NAME, "系统内置默认配方，由原「新书默认方案」与当前全局清洗规则升级而来",
                json.dumps(cfg, ensure_ascii=False), now, now))
        db.set_setting("default_recipe_id", DEFAULT_RECIPE_ID)
        for b in db.rows("Select * From books"):
            pp = config.OUTPUT_DIR / b["slug"] / "plan.json"
            if not pp.exists():
                continue
            try:
                plan = json.loads(pp.read_text(encoding="utf-8"))
            except Exception:
                continue
            # 旧 plan 里的 base 参数只是 31-plan 的推荐值（默认配方基参数留空=跟随推荐），不算自定义；
            # 只有写过外观配置或开了 AI 补丁的才算手工自定义。
            diff = any(plan.get(k) not in (None, "") for k in STYLE_KEYS) or bool(plan.get("ai_patch"))
            if diff:
                db.run("Update books Set recipe_id=? Where id=?", (SELF, b["id"]))
    # 兜底：默认 id 有效
    did = db.get_setting("default_recipe_id", "") or ""
    if not did or not db.row("Select id From recipes Where id=?", (did,)):
        r = db.row("Select id From recipes Order By created_at Asc Limit 1")
        if r:
            db.set_setting("default_recipe_id", r["id"])


def config_from_plan(plan: dict | None, rules: list | None = None, ai_patch: bool = False) -> dict:
    plan = plan or {}
    cfg: dict[str, Any] = {k: plan.get(k) for k in BASE_KEYS if plan.get(k) not in (None, "")}
    for k in STYLE_KEYS:
        if plan.get(k) is not None:
            cfg[k] = plan.get(k)
    if rules is not None:
        cfg["rules"] = rules
    else:
        cur = db.get_setting("text_rules", [])
        if isinstance(cur, str):
            try:
                cur = json.loads(cur)
            except Exception:
                cur = []
        cfg["rules"] = cur or []
    cfg["ai_patch"] = bool(ai_patch)
    return normalize_config(cfg)


def recipe_for_book(book: dict, override: str | None = None) -> tuple[dict | None, str]:
    """返回 (配方行, 模式)。模式：'default' / 'recipe' / 'custom'。override 可为 '__default__' 或配方 id。"""
    rid = override if override else book.get("recipe_id")
    if rid == "__default__":
        rid = None
    if rid == SELF:
        return None, "custom"
    if rid:
        r = get_recipe(rid)
        if r:
            return r, ("default" if r["id"] == default_id() else "recipe")
    r = default_recipe()
    return r, "default"


def resolve_for_book(book: dict, override: str | None = None, plan: dict | None = None) -> tuple[dict, dict]:
    """入队快照用：返回 (config, recipe_info)。"""
    r, mode = recipe_for_book(book, override)
    if r:
        cfg = normalize_config(r["config"])
        if cfg.get("rules") is None:  # 配方未固定规则 = 沿用全局，入队时快照当前全局规则
            cur = db.get_setting("text_rules", [])
            if isinstance(cur, str):
                try:
                    cur = json.loads(cur)
                except Exception:
                    cur = []
            cfg["rules"] = textrules.normalize(cur or [])[0] if cur else []
        return cfg, {"id": r["id"], "name": r["name"], "mode": mode, "version": r["version"]}
    if plan is None:
        pp = config.OUTPUT_DIR / book["slug"] / "plan.json"
        try:
            plan = json.loads(pp.read_text(encoding="utf-8"))
        except Exception:
            plan = {}
    cfg = config_from_plan(plan, rules=None, ai_patch=False)
    return cfg, {"id": None, "name": "各书自身方案", "mode": "custom", "version": None}


def book_recipe_info(book: dict) -> dict:
    r, mode = recipe_for_book(book)
    return {
        "mode": mode,
        "id": r["id"] if r else None,
        "name": (r["name"] if r else "自定义"),
        "is_self": mode == "custom",
    }


def apply_plan_fields(plan: dict, cfg: dict) -> dict:
    """把配方配置合并进 plan 字典（用于详情页「恢复跟随」时落盘展示）。

    基参数（layout/tier/ocr_mode/chunk_pages）配方里留空 = 沿用方案推荐：此时保留 plan 原有值，不能用空值覆盖。
    """
    plan = dict(plan or {})
    for k in BASE_KEYS:
        if k in cfg and cfg[k] not in (None, ""):
            plan[k] = cfg[k]
    for k in STYLE_KEYS:
        if k in cfg:
            plan[k] = cfg[k]
    return plan