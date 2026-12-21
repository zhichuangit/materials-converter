# -*- coding: utf-8 -*-
"""BookForge FastAPI 应用：REST + SSE + 静态前端托管。"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import config, db, ingest, presentation, recipes, storage_migrate
from . import textrules
from .adapters import scripts as S
from .ai import client as ai_client
from .ai import features as ai_features
from .ai import fail_diagnose, index as ai_index, nlu as ai_nlu, plan_advisor, rules_suggest, summary as ai_summary, templates as ai_templates
from .ai import store as ai_store
from .ai.store import AiError
from .runner import manager

app = FastAPI(title="BookForge", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

TERMINAL = ("succeeded", "failed", "canceled", "interrupted")

ALLOWED_PLAN_KEYS = ("tier", "ocr_mode", "layout", "engine", "chunk_pages", "header", "footer", "watermark", "theme", "cover", "toc", "back")
STYLE_PLAN_KEYS = ("header", "footer", "watermark", "theme", "cover", "toc", "back")
TYPES_OK = ("flash", "basic", "standard", "advanced")
OCR_OK = ("auto", "txt", "ocr")
LAYOUT_OK = ("preserve", "reflow")


# ---------------------------------------------------------------- helpers

def read_json(p: Path) -> dict | None:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def parse_json_str(s: Any) -> Any:
    if not s:
        return None
    try:
        return json.loads(s)
    except Exception:
        return None


def slugify(name: str) -> str:
    stem = Path(name).stem
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", stem)
    s = re.sub(r"\s+", " ", s).strip(" ._")
    return (s[:40].strip(" ._") or "book")


def get_book_or_404(book_id: str) -> dict:
    b = db.row("Select * From books Where id=?", (book_id,))
    if not b:
        raise HTTPException(status_code=404, detail={"code": "BOOK_NOT_FOUND", "message": "找不到这本书"})
    return b


def get_job_or_404(job_id: str) -> dict:
    j = db.row("Select * From jobs Where id=?", (job_id,))
    if not j:
        raise HTTPException(status_code=404, detail={"code": "JOB_NOT_FOUND", "message": "找不到这个任务"})
    return j


def job_public(j: dict) -> dict:
    try:
        params = json.loads(j.get("params_json") or "{}")
    except Exception:
        params = {}
    out = {k: j.get(k) for k in ("id", "book_id", "type", "status", "stage", "progress", "eta_seconds",
                                  "error", "created_at", "started_at", "finished_at", "batch_id")}
    out["params"] = params
    out["ai_diag"] = parse_json_str(j.get("ai_diag"))
    lp = j.get("log_path")
    if lp:
        p = Path(lp)
        out["log_rel"] = _rel_display(p)
        out["log_abs"] = os.path.normpath(str(p))
    return out


_thumb_lock = threading.Lock()
_pdf_pages_cache: dict[str, Any] = {}


def pdf_pages(path: Path) -> tuple[int | None, list[float] | None]:
    if not path.exists():
        return None, None
    key = f"{path}:{path.stat().st_mtime_ns}"
    if key in _pdf_pages_cache:
        return _pdf_pages_cache[key]
    try:
        import pypdf

        r = pypdf.PdfReader(str(path))
        n = len(r.pages)
        box = r.pages[0].mediabox
        res = (n, [round(float(box.width), 2), round(float(box.height), 2)])
    except Exception:
        res = (None, None)
    _pdf_pages_cache[key] = res
    return res


def quality_info(book_dir: Path) -> dict:
    f = book_dir / "quality-report.md"
    if not f.exists():
        return {"available": False, "summary": {}, "issues": [], "markdown": ""}
    text = f.read_text(encoding="utf-8", errors="replace")
    issues = []
    cur_file = None
    for line in text.splitlines():
        if line.startswith("## "):
            cur_file = line[3:].strip()
        elif line.startswith("|") and not line.startswith("| 级别") and not line.startswith("|---"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) >= 3 and cells[0] in ("error", "warn", "info"):
                issues.append({"file": cur_file, "level": cells[0], "type": cells[1], "detail": cells[2]})
    summary = {lv: sum(1 for i in issues if i["level"] == lv) for lv in ("error", "warn", "info")}
    return {"available": True, "summary": summary, "issues": issues, "markdown": text}


def _rel_display(p: Path) -> str:
    """尽量转成相对项目根目录的展示路径（Windows 反斜杠），不在项目内则原样返回绝对路径。"""
    try:
        return str(p.resolve().relative_to(config.ROOT))
    except Exception:
        return str(p)


def _book_paths(b: dict) -> dict:
    """一本书相关文件/目录的具体位置（相对 + 绝对），供前端「查看文件位置/复制路径/打开所在文件夹」使用。"""
    bd = config.OUTPUT_DIR / b["slug"]
    src = config.resolve_source(b["source_path"])
    n = os.path.normpath
    return {
        "source_rel": _rel_display(src),
        "source_abs": n(str(src)),
        "output_rel": _rel_display(bd),
        "output_abs": n(str(bd)),
        "input_dir_abs": n(str(config.INPUT_DIR / b["slug"])),
        "root_abs": n(str(config.ROOT)),
        "origin_abs": b.get("origin_path") or None,
    }


def book_detail(b: dict) -> dict:
    bd = config.OUTPUT_DIR / b["slug"]
    profile = read_json(bd / "book-profile.json")
    plan = read_json(bd / "plan.json")
    rinfo = recipes.book_recipe_info(b)
    if plan and not rinfo["is_self"]:
        r = recipes.get_recipe(rinfo["id"]) if rinfo["id"] else None
        if r:
            plan = recipes.apply_plan_fields(plan, r["config"])
    if plan:
        if plan.get("tier") not in TYPES_OK:
            plan["tier"] = "standard"
        if plan.get("ocr_mode") not in OCR_OK:
            plan["ocr_mode"] = "auto"
        if plan.get("layout") not in LAYOUT_OK:
            plan["layout"] = "preserve"
        if plan.get("chunk_pages") in (None, ""):
            plan["chunk_pages"] = 0
    chunks = db.rows("Select * From chunks Where book_id=? Order By idx", (b["id"],))
    for c in chunks:
        zp = c.get("zip_path")
        c["zip_exists"] = bool(zp and Path(zp).exists())
        c.pop("zip_path", None)
    out_pdf = bd / f"{b['slug']}.pdf"
    merged = (bd / "merged" / "middle_json.json").exists()
    whole = (bd / "middle_json.json").exists()
    out_pages = None
    out_pt = None
    out_bytes = None
    out_mtime = None
    if out_pdf.exists():
        out_pages, out_pt = pdf_pages(out_pdf)
        st = out_pdf.stat()
        out_bytes = st.st_size
        out_mtime = st.st_mtime
    plan_m = (bd / "plan.json").stat().st_mtime if (bd / "plan.json").exists() else 0
    q = quality_info(bd)
    active = manager.active_job_for_book(b["id"])
    last_job = db.row("Select * From jobs Where book_id=? Order By created_at Desc Limit 1", (b["id"],))
    return {
        "id": b["id"], "slug": b["slug"], "title": b["title"], "filename": b["filename"],
        "pages": b["pages"], "size_bytes": b["size_bytes"], "page_pt": [b["page_w_pt"], b["page_h_pt"]] if b["page_w_pt"] else None,
        "kind": b["kind"], "created_at": b["created_at"], "updated_at": b["updated_at"],
        "paths": _book_paths(b),
        "origin_path": b.get("origin_path"),
        "writeback": parse_json_str(b.get("writeback_json")),
        "writeback_result": parse_json_str(b.get("writeback_result")),
        "profile": profile, "plan": plan, "chunks": chunks, "recipe": rinfo,
        "stage": {
            "profiled": profile is not None, "planned": plan is not None,
            "parsed": merged or whole, "merged": merged, "whole": whole,
            "built": out_pdf.exists(), "quality": q["available"],
            "chunk_total": len(chunks), "chunk_done": sum(1 for c in chunks if c["status"] == "done"),
        },
        "output_pdf": {"bytes": out_bytes, "pages": out_pages, "page_pt": out_pt,
                       "url": f"/api/books/{b['id']}/files/output_pdf"} if out_pdf.exists() else None,
        "stale_build": bool(out_pdf.exists() and plan_m and out_pdf.stat().st_mtime < plan_m),
        "quality_summary": q["summary"] if q["available"] else None,
        "active_job": job_public(active) if active else None,
        "last_job": job_public(last_job) if last_job else None,
        "md_available": (bd / f"{b['slug']}.md").exists() or (bd / "merged" / "markdown-合并.md").exists(),
        "checklist_available": (bd / "抽检清单.md").exists(),
        "plan_ai": read_json(bd / "plan.ai.json"),
        "rules_ai": read_json(bd / "rules.suggested.json"),
        "ai_disabled": bool(int(b.get("ai_disabled") or 0)),
        "ai_meta": ai_summary.parse_book_meta(b),
        "ai_artifacts": {
            "clean": bool((bd / "ai-clean.patch.json").exists()) and read_json(bd / "ai-clean.patch.json"),
            "join": bool((bd / "ai-join.patch.json").exists()) and read_json(bd / "ai-join.patch.json"),
            "review": read_json(bd / "quality.ai-review.json"),
            "vision": read_json(bd / "quality.ai-vision.json"),
            "toc": read_json(bd / "toc.ai.json"),
            "summary": read_json(bd / "ai-summary.json"),
            "formula": read_json(bd / "formula.ai.json"),
            "index": ai_index.index_info(b["id"]),
        },
    }


def upload_pdf_to_book(src: Path, filename: str, sha256: str, size: int,
                       origin_path: str | None = None, writeback: dict | None = None) -> tuple[dict, bool]:
    """把已落盘的临时 PDF 归位成 book（去重）。返回 (book_row, is_duplicate)。"""
    dup = db.row("Select * From books Where sha256=?", (sha256,))
    if dup:
        # 自愈：记录还在但源文件丢了（被误删/被移动）→ 用这次上传的文件补回 input 目录
        try:
            if not config.resolve_source(dup["source_path"]).exists():
                dest_dir = config.INPUT_DIR / dup["slug"]
                dest_dir.mkdir(parents=True, exist_ok=True)
                safe_name = re.sub(r'[\\/:*?"<>|]', "_", Path(filename).name) or f"{dup['slug']}.pdf"
                dest = dest_dir / safe_name
                shutil.copy2(src, dest)
                db.run("Update books Set source_path=?, filename=?, updated_at=? Where id=?",
                       (config.source_for_store(dest), safe_name, db.now(), dup["id"]))
                dup = db.row("Select * From books Where id=?", (dup["id"],))
        except Exception:
            pass
        return dup, True
    base = slugify(filename)
    slug = base
    n = 2
    while db.row("Select id From books Where slug=?", (slug,)):
        slug = f"{base}_{n}"
        n += 1
    dest_dir = config.INPUT_DIR / slug
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r'[\\/:*?"<>|]', "_", Path(filename).name) or f"{slug}.pdf"
    dest = dest_dir / safe_name
    shutil.copy2(src, dest)
    bid = "b_" + uuid.uuid4().hex[:10]
    now = db.now()
    db.run(
        "Insert Into books(id, slug, title, source_path, filename, size_bytes, sha256, origin_path, writeback_json, created_at, updated_at) "
        "Values(?,?,?,?,?,?,?,?,?,?,?)",
        (bid, slug, slug, config.source_for_store(dest), safe_name, size, sha256, origin_path,
         json.dumps(writeback, ensure_ascii=False) if writeback else None, now, now),
    )
    return db.row("Select * From books Where id=?", (bid,)), False  # type: ignore


# ---------------------------------------------------------------- system

_gpu_cache: dict[str, Any] = {"t": 0, "data": None}


def _run_cmd(cmd: list[str], timeout: int = 30) -> tuple[int, str]:
    import subprocess

    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, env=config.base_env(), creationflags=S.CREATE_NO_WINDOW)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as e:  # noqa: BLE001
        return -1, str(e)


def _gpu_info() -> dict:
    if _gpu_cache["data"] and time.time() - _gpu_cache["t"] < 120:
        return _gpu_cache["data"]
    code = (
        "import torch,json;"
        "ok=torch.cuda.is_available();"
        "print(json.dumps({'ok':ok,'name':(torch.cuda.get_device_name(0) if ok else ''),"
        "'total_gb':(round(torch.cuda.get_device_properties(0).total_memory/1e9,1) if ok else 0),"
        "'used_gb':(round(torch.cuda.memory_allocated(0)/1e9,1) if ok else 0)}))"
    )
    rc, out = _run_cmd([config.PYTHON, "-c", code], timeout=90)
    data = {"ok": False, "name": "", "total_gb": 0, "used_gb": 0, "error": out[-300:] if rc != 0 else ""}
    if rc == 0:
        try:
            data.update(json.loads(out.strip().splitlines()[-1]))
        except Exception:
            pass
    _gpu_cache.update({"t": time.time(), "data": data})
    return data


@app.get("/api/system/preflight")
def preflight():
    checks = []

    def add(cid: str, name: str, status: str, detail: str, fix_hint: str = ""):
        checks.append({"id": cid, "name": name, "status": status, "ok": status == "ok", "detail": detail, "fix_hint": fix_hint})

    # Python / venv
    if config.VENV_PY.exists():
        rc, out = _run_cmd([config.PYTHON, "-c", "import sys;print('%d.%d.%d'%sys.version_info[:3])"], 20)
        ver = out.strip().splitlines()[-1] if rc == 0 and out.strip() else "?"
        add("python", "Python 3.11（.venv）", "ok" if ver.startswith("3.11") else "fail", f"Python {ver}",
            "重建 .venv：scripts\\01-setup-venv.ps1")
    else:
        add("venv", "虚拟环境 .venv", "fail", f"未找到 {config.VENV_PY}", "运行 scripts\\01-setup-venv.ps1")

    # mineru
    rc, out = _run_cmd([config.PYTHON, "-c", "import importlib.metadata as m;print(m.version('mineru'))"], 60)
    if rc == 0 and out.strip():
        add("mineru", "MinerU 解析引擎", "ok", f"mineru {out.strip().splitlines()[-1]}（通过 python -m 调用）")
    else:
        add("mineru", "MinerU 解析引擎", "fail", (out.strip() or "导入失败")[-160:], "检查 .venv 是否完整")

    # models
    if config.MODELS_DIR.exists() and any(config.MODELS_DIR.iterdir()):
        names = [p.name for p in config.MODELS_DIR.iterdir() if p.is_dir()]
        gguf = [n for n in names if "GGUF" in n.upper()]
        add("models", "模型权重", "ok" if gguf else "warn",
            f"{config.MODELS_DIR} · {len(names)} 个仓库" + (f" · GGUF: {gguf[0]}" if gguf else " · 未发现 GGUF VLM 权重"))
    else:
        add("models", "模型权重", "fail", f"未找到 {config.MODELS_DIR}", "运行 scripts\\03-fetch-models.ps1")

    # typst / pandoc
    typst = config.find_typst()
    if typst:
        rc, out = _run_cmd([typst, "--version"], 15)
        add("typst", "Typst 编译引擎", "ok" if rc == 0 else "fail", out.strip().splitlines()[0] if out.strip() else typst)
    else:
        add("typst", "Typst 编译引擎", "fail", "未找到 typst.exe", "放到 tools\\typst\\ 下")
    pandoc = config.find_pandoc()
    if pandoc:
        rc, out = _run_cmd([pandoc, "--version"], 15)
        add("pandoc", "pandoc（reflow 路线）", "ok" if rc == 0 else "fail", out.strip().splitlines()[0] if out.strip() else pandoc)
    else:
        add("pandoc", "pandoc（reflow 路线）", "fail", "未找到 pandoc", "winget install JohnMacFarlane.Pandoc")

    # GPU
    g = _gpu_info()
    add("gpu", "NVIDIA GPU / CUDA", "ok" if g["ok"] else "fail",
        f"{g['name']} · {g['total_gb']} GB" if g["ok"] else ("CUDA 不可用 " + g.get("error", "")[:120]),
        "确认 torch 为 cu130 版本：scripts\\02b-fix-torch-cu130.ps1")

    # disk
    try:
        du = shutil.disk_usage(config.ROOT)
        free = du.free / 1e9
        add("disk", "磁盘空间", "ok" if free > 10 else "warn", f"{config.ROOT.drive} 盘剩余 {free:.0f} GB")
    except Exception as e:  # noqa: BLE001
        add("disk", "磁盘空间", "warn", str(e))

    # 主目录 mineru 配置（信息项，不影响服务：服务用自带配置覆盖）
    home_cfg = Path.home() / ".mineru" / "config.yaml"
    if home_cfg.exists():
        txt = home_cfg.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"base_dir:\s*(.+)", txt)
        bd_val = m.group(1).strip() if m else ""
        ok = config.MODELS_DIR.as_posix().lower() in bd_val.replace("\\", "/").lower()
        add("home_config", "主目录 MinerU 配置（可选）", "ok" if ok else "warn",
            f"~/.mineru/config.yaml base_dir = {bd_val}" + ("" if ok else "（旧路径；本服务已用 data\\runtime\\mineru-config.yaml 覆盖，不影响使用）"))
    return {"checks": checks, "ok": all(c["status"] != "fail" for c in checks)}


@app.get("/api/system/status")
def system_status():
    g = _gpu_info()
    q = db.row("Select Count(*) As n From jobs Where status='queued'") or {"n": 0}
    r = db.row("Select Count(*) As n From jobs Where status='running'") or {"n": 0}
    try:
        free_gb = round(shutil.disk_usage(config.ROOT).free / 1e9, 1)
    except Exception:
        free_gb = None
    cur = None
    if manager.current_job_id:
        j = db.row("Select * From jobs Where id=?", (manager.current_job_id,))
        if j:
            cur = job_public(j)
    return {"gpu": g, "queue": {"running": r["n"], "queued": q["n"], "paused": manager.is_paused()}, "disk_free_gb": free_gb,
            "current": cur, "version": app.version}


SETTING_DEFAULTS = {
    "default_layout": "preserve",  # 默认保真版式；要电子书重排才改成 reflow
    "default_tier": "",
    "default_ocr_mode": "",
    "default_chunk_pages": "",   # "" = 跟随推荐；否则 0–1000 整数
    "text_rules": "[]",          # 文本替换 / 删除规则（JSON 数组），每次排版自动应用
}


def _read_settings() -> dict:
    out = {}
    for k, dv in SETTING_DEFAULTS.items():
        v = db.get_setting(k, dv)
        out[k] = dv if v is None else v
    if out.get("default_layout") not in LAYOUT_OK:
        out["default_layout"] = "preserve"  # 旧数据里的空值 / 非法值一律按默认保真处理
    try:
        out["text_rules"] = json.loads(out.get("text_rules") or "[]")
    except Exception:
        out["text_rules"] = []
    out["queue_paused"] = manager.is_paused()
    return out


# ---------------------------------------------------------------- 存储位置（input / output 目录）

def _norm_path(p: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(p)))


def _is_relative_to(child: Path, parent: Path) -> bool:
    try:
        return _norm_path(child).startswith(_norm_path(parent).rstrip("\\/") + os.sep) or _norm_path(child) == _norm_path(parent)
    except Exception:
        return False


def _storage_public(extra: dict | None = None) -> dict:
    def info(p: Path, dflt: Path) -> dict:
        try:
            exists = p.exists()
        except Exception:
            exists = False
        return {"path": str(p), "default": str(dflt), "is_default": _norm_path(p) == _norm_path(dflt), "exists": exists}
    out = {
        "input": info(config.INPUT_DIR, config.DEFAULT_INPUT_DIR),
        "output": info(config.OUTPUT_DIR, config.DEFAULT_OUTPUT_DIR),
        "books": (db.row("Select Count(*) As n From books") or {}).get("n", 0),
        "busy": bool(db.row("Select id From jobs Where status IN ('queued','running') Limit 1")),
    }
    if extra:
        out.update(extra)
    return out


def _pick_storage_dir(raw, cur: Path, dflt: Path, label: str) -> Path:
    v = str(raw if raw is not None else "").strip()
    if not v or _norm_path(v) == _norm_path(dflt):
        return dflt
    p = Path(v).expanduser()
    if not p.is_absolute():
        raise HTTPException(status_code=400, detail={"code": "BAD_DIR", "message": f"{label}目录请填写绝对路径（例如 D:\\BookForge\\input）"})
    try:
        p = p.resolve()
    except Exception:
        pass
    if p.exists() and not p.is_dir():
        raise HTTPException(status_code=400, detail={"code": "NOT_DIR", "message": f"{label}目录不是文件夹：{p}"})
    # 安全护栏：不能指向项目根、项目重要目录、或项目根的上级
    if p == config.ROOT or _is_relative_to(config.ROOT, p):
        raise HTTPException(status_code=400, detail={"code": "BAD_DIR", "message": f"{label}目录不能是项目根目录或其上级目录"})
    protected = ("bookforge", "web", "data", "scripts", "config", "models", "tools", ".venv", ".git", "logs")
    for name in protected:
        if _is_relative_to(p, config.ROOT / name):
            raise HTTPException(status_code=400, detail={"code": "BAD_DIR", "message": f"{label}目录不能放在项目内的 {name} 目录中，请选一个独立文件夹"})
    return p


@app.get("/api/storage")
def get_storage():
    return _storage_public()


@app.post("/api/storage")
def set_storage(body: dict):
    """修改 input / output 目录。migrate=true 时把旧目录内容移动到新目录（含旧书 source_path 重写）。"""
    body = body or {}
    migrate = bool(body.get("migrate", True))
    if db.row("Select id From jobs Where status IN ('queued','running') Limit 1"):
        raise HTTPException(status_code=409, detail={"code": "BUSY", "message": "当前有任务排队或运行中，请等队列清空后再修改存储位置"})
    old_in, old_out = config.INPUT_DIR, config.OUTPUT_DIR
    new_in = _pick_storage_dir(body.get("input_dir"), old_in, config.DEFAULT_INPUT_DIR, "输入（input）") if "input_dir" in body else old_in
    new_out = _pick_storage_dir(body.get("output_dir"), old_out, config.DEFAULT_OUTPUT_DIR, "输出（output）") if "output_dir" in body else old_out
    if _norm_path(new_in) == _norm_path(new_out):
        raise HTTPException(status_code=400, detail={"code": "SAME_DIR", "message": "输入目录和输出目录不能是同一个文件夹"})
    if _is_relative_to(new_in, new_out) or _is_relative_to(new_out, new_in):
        raise HTTPException(status_code=400, detail={"code": "NESTED_DIR", "message": "输入目录和输出目录不能互相包含（不能是父子目录）"})

    in_changed = _norm_path(new_in) != _norm_path(old_in)
    out_changed = _norm_path(new_out) != _norm_path(old_out)
    warnings: list[str] = []
    try:
        migrated = storage_migrate.migrate_dirs(old_in, new_in, old_out, new_out, migrate, warnings)
    except storage_migrate.StorageMoveError as e:
        raise HTTPException(status_code=409 if e.code == "TARGET_NOT_EMPTY" else 500,
                            detail={"code": e.code, "message": e.message})

    # 落库设置并立即生效
    db.set_setting("input_dir", "" if _norm_path(new_in) == _norm_path(config.DEFAULT_INPUT_DIR) else str(new_in))
    db.set_setting("output_dir", "" if _norm_path(new_out) == _norm_path(config.DEFAULT_OUTPUT_DIR) else str(new_out))
    config.refresh_dirs()
    config.ensure_dirs()

    # 重写每本书的 source_path：迁移了 → 指向新位置；没迁移 → 统一改成绝对路径（旧位置文件仍可访问）
    rewritten = 0
    for b in db.rows("Select id, slug, source_path From books"):
        # 相对路径仍按 ROOT 解析（旧默认目录），旧的绝对路径保持不变
        cur_abs = config.resolve_source(b["source_path"])
        if in_changed and migrate:
            cand = new_in / b["slug"] / Path(str(b["source_path"])).name
            if cand.exists():
                db.run("Update books Set source_path=? Where id=?", (str(cand), b["id"]))
                rewritten += 1
                continue
        if cur_abs.exists():
            db.run("Update books Set source_path=? Where id=?", (str(cur_abs), b["id"]))

    return _storage_public({"migrated": migrated, "source_path_rewritten": rewritten, "warnings": warnings})


@app.get("/api/settings")
def get_settings():
    return _read_settings()


@app.put("/api/settings")
async def put_settings(body: dict):
    errs = []
    updates: dict[str, Any] = {}
    if "default_layout" in body:
        v = body["default_layout"] or ""
        if v not in ("", "preserve", "reflow"):
            errs.append("默认排版路线只能是 preserve（保真版式）/ reflow（重排流式）")
        else:
            updates["default_layout"] = v or "preserve"  # 留空按默认保真版式
    if "default_tier" in body:
        v = body["default_tier"] or ""
        if v not in ("",) + TYPES_OK:
            errs.append(f"默认解析精度只能是 跟随推荐 / {' / '.join(TYPES_OK)}")
        else:
            updates["default_tier"] = v
    if "default_ocr_mode" in body:
        v = body["default_ocr_mode"] or ""
        if v not in ("",) + OCR_OK:
            errs.append(f"默认 OCR 模式只能是 跟随推荐 / {' / '.join(OCR_OK)}")
        else:
            updates["default_ocr_mode"] = v
    if "default_chunk_pages" in body:
        v = body["default_chunk_pages"]
        if v in ("", None):
            updates["default_chunk_pages"] = ""
        else:
            try:
                iv = int(v)
                if iv < 0 or iv > 1000:
                    errs.append("默认每块页数需在 0–1000 之间")
                else:
                    updates["default_chunk_pages"] = iv
            except Exception:
                errs.append("默认每块页数必须是整数")
    if "text_rules" in body:
        clean, rerrs = textrules.normalize(body.get("text_rules"))
        if rerrs:
            errs.extend(rerrs)
        else:
            updates["text_rules"] = json.dumps(clean, ensure_ascii=False)
    if errs:
        raise HTTPException(status_code=400, detail={"code": "SETTINGS_INVALID", "message": "；".join(errs)})
    for k, v in updates.items():
        db.set_setting(k, v)
    return _read_settings()


# ---------------------------------------------------------------- upload / books

@app.post("/api/books/upload")
async def upload_book(
    file: UploadFile | None = File(None),
    files: list[UploadFile] | None = File(None),
    title: str = Form(""),
):
    """上传图书。支持四种素材，最终都归一成一个 PDF 再走体检/方案：

    - PDF：单个 .pdf 直接用；
    - Word：单个 .docx / .doc，用 LibreOffice 转成 PDF；
    - 图片：一张或多张，按文件名自然排序后合并成一个多页 PDF（一张图一页）；
    - Markdown：一个或多个 .md / .markdown，按文件名自然排序拼接成一个 Markdown，
      再经 pandoc → docx → LibreOffice 转成 PDF。
    图片和 Markdown 多文件时只生成「一本书 / 一个结果」，可用 title 指定合成后的书名。
    """
    ups = ([file] if file is not None else []) + list(files or [])
    if not ups:
        raise HTTPException(status_code=400, detail={"code": "NO_FILE", "message": "没有收到文件"})
    names = [u.filename or "book" for u in ups]
    kinds: list[str] = []
    for n in names:
        ext = Path(n).suffix.lower()
        if ext == ".pdf":
            kinds.append("pdf")
        elif ext in ingest.WORD_EXTS:
            kinds.append("word")
        elif ext in ingest.IMAGE_EXTS:
            kinds.append("image")
        elif ext in ingest.MD_EXTS:
            kinds.append("md")
        else:
            kinds.append("")
    for n, k in zip(names, kinds):
        if not k:
            raise HTTPException(status_code=400, detail={
                "code": "UNSUPPORTED_TYPE",
                "message": f"不支持的文件类型：{n}。只支持 PDF、{ingest.WORD_LABEL}、{ingest.MD_LABEL}、{ingest.IMAGE_LABEL}",
            })
    kind_set = set(kinds)
    if len(kind_set) > 1:
        raise HTTPException(status_code=400, detail={
            "code": "MIXED_TYPES",
            "message": "一次只能上传同一类素材（PDF / Word / Markdown / 图片请分开上传）；多张图片或多个 Markdown 可以一次选中，会合并成一本书",
        })
    kind = kinds[0]
    if kind == "pdf" and len(ups) > 1:
        raise HTTPException(status_code=400, detail={"code": "TOO_MANY_PDF", "message": "PDF 一次只能上传一个文件；批量导入请用「导入文件夹」"})
    if kind == "word" and len(ups) > 1:
        raise HTTPException(status_code=400, detail={"code": "TOO_MANY_WORD", "message": "Word 一次只能上传一个文档；多个 Markdown 或多张图片才可以一次上传并合并成一本书"})
    if kind == "image" and len(ups) > ingest.MAX_IMAGES:
        raise HTTPException(status_code=400, detail={"code": "TOO_MANY_IMAGES", "message": f"一次最多合并 {ingest.MAX_IMAGES} 张图片（本次选了 {len(ups)} 张）"})
    if kind == "md" and len(ups) > ingest.MAX_MD_FILES:
        raise HTTPException(status_code=400, detail={"code": "TOO_MANY_MD", "message": f"一次最多合并 {ingest.MAX_MD_FILES} 个 Markdown 文件（本次选了 {len(ups)} 个）"})

    config.ensure_dirs()
    job_dir = config.TMP_DIR / f"upload-{uuid.uuid4().hex[:12]}"
    job_dir.mkdir(parents=True, exist_ok=True)
    parts: list[Path] = []
    final_pdf: Path | None = None
    too_big = False
    total = 0
    try:
        # 1) 全部落盘并统计总大小（与原 PDF 上传一样限制 1 GB）
        for i, (u, name) in enumerate(zip(ups, names)):
            ext = Path(name).suffix.lower()
            part = job_dir / f"src-{i}{ext}"
            with open(part, "wb") as out:
                while True:
                    chunk = await u.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > config.MAX_UPLOAD_BYTES:
                        too_big = True
                        break
                    out.write(chunk)
                await u.close()
            if too_big:
                break
            if part.stat().st_size == 0:
                raise HTTPException(status_code=400, detail={"code": "EMPTY", "message": f"文件为空：{name}"})
            parts.append(part)
        if too_big:
            raise HTTPException(status_code=413, detail={"code": "TOO_LARGE", "message": f"文件总大小超过 1 GB 上限（{total / 1e9:.2f} GB）"})

        # 2) 归一成一个 PDF
        note = ""
        if kind == "pdf":
            head = parts[0].read_bytes()[:1024]
            if b"%PDF-" not in head:
                raise HTTPException(status_code=400, detail={"code": "NOT_PDF", "message": "文件内容不是 PDF（缺少 %PDF- 文件头）"})
            final_pdf = config.UPLOAD_TMP / f"{uuid.uuid4().hex}.pdf"
            shutil.copy2(parts[0], final_pdf)
            book_filename = Path(names[0]).name
        elif kind == "word":
            try:
                pdf_out = await asyncio.to_thread(ingest.docx_to_pdf, parts[0], job_dir)
            except ingest.IngestError as e:
                raise HTTPException(status_code=e.status, detail={"code": e.code, "message": e.message})
            final_pdf = config.UPLOAD_TMP / f"{uuid.uuid4().hex}.pdf"
            shutil.copy2(pdf_out, final_pdf)
            book_filename = (ingest.clean_title(Path(names[0]).stem) or "word") + ".pdf"
            note = f"由 Word 文档「{Path(names[0]).name}」转换"
        elif kind == "md":
            # 顺序以请求里的文件顺序为准（前端已按文件名自然排序，并允许用户手动上移/下移调整）
            ordered = list(zip(names, parts))
            try:
                merged_md = job_dir / "merged.md"
                await asyncio.to_thread(ingest.merge_markdown, [(n, p) for n, p in ordered], merged_md)
                pdf_out = await asyncio.to_thread(ingest.markdown_to_pdf, merged_md, job_dir)
            except ingest.IngestError as e:
                raise HTTPException(status_code=e.status, detail={"code": e.code, "message": e.message})
            final_pdf = config.UPLOAD_TMP / f"{uuid.uuid4().hex}.pdf"
            shutil.copy2(pdf_out, final_pdf)
            base_title = ingest.clean_title(title) or ingest.clean_title(Path(ordered[0][0]).stem) or "markdown"
            book_filename = base_title + ".pdf"
            if len(ordered) == 1:
                note = f"由 Markdown 文档「{Path(ordered[0][0]).name}」转换"
            else:
                note = f"由 {len(ordered)} 个 Markdown 文件合并转换成一本书"
        else:  # image(s)
            # 顺序以请求里的文件顺序为准（前端已按文件名自然排序，并允许用户手动调整）
            ordered = list(zip(names, parts))
            pdf_out = config.UPLOAD_TMP / f"{uuid.uuid4().hex}.pdf"
            try:
                await asyncio.to_thread(ingest.images_to_pdf, [(n, p) for n, p in ordered], pdf_out)
            except ingest.IngestError as e:
                pdf_out.unlink(missing_ok=True)
                raise HTTPException(status_code=e.status, detail={"code": e.code, "message": e.message})
            final_pdf = pdf_out
            base_title = ingest.clean_title(title) or ingest.clean_title(Path(ordered[0][0]).stem) or "图片合集"
            book_filename = base_title + ".pdf"
            if len(ordered) == 1:
                note = f"由图片「{ordered[0][0]}」生成（1 页）"
            else:
                note = f"由 {len(ordered)} 张图片合并成一本书（{len(ordered)} 页）"

        # 3) 入库 + 自动体检/出方案（与原 PDF 上传完全一致）
        book, is_dup = upload_pdf_to_book(final_pdf, book_filename, _sha256_file(final_pdf), final_pdf.stat().st_size)
    finally:
        if final_pdf is not None:
            final_pdf.unlink(missing_ok=True)
        shutil.rmtree(job_dir, ignore_errors=True)

    # 上传后自动体检（<5s）；已有 profile 的重复书跳过
    bd = config.OUTPUT_DIR / book["slug"]
    if not (bd / "book-profile.json").exists():
        try:
            prof = await asyncio.to_thread(manager._step_profile, book, config.LOG_DIR / f"upload-{book['id']}.log", None, book["id"])
            # Word / Markdown 是我们自己排版生成的可检索 PDF，文字层一定可信；
            # 短文档每页字数少，体检脚本会误判成「扫描件 + 劣质 OCR」，这里纠正为原生文字。
            if kind in ("word", "md") and isinstance(prof, dict) and prof.get("kind") != "native_text":
                per_page = prof.get("math_symbol_per_page") or 0
                prof["kind"] = "native_text"
                prof["formula_hint"] = "dense" if per_page >= 8 else ("some" if per_page >= 1 else "none")
                prof["notes"] = []
                (bd / "book-profile.json").write_text(json.dumps(prof, ensure_ascii=False, indent=2), encoding="utf-8")
                db.run("Update books Set kind=? Where id=?", ("native_text", book["id"]))
            book = db.row("Select * From books Where id=?", (book["id"],)) or book
            if not (bd / "plan.json").exists():
                await asyncio.to_thread(manager._step_plan, book, config.LOG_DIR / f"upload-{book['id']}.log", None)
        except Exception as e:  # noqa: BLE001
            detail = book_detail(book)
            detail["profile_error"] = str(e)[:500]
            detail["duplicate"] = is_dup
            detail["upload_kind"] = kind
            detail["upload_note"] = note
            return JSONResponse(status_code=200, content=detail)
    detail = book_detail(book)
    detail["duplicate"] = is_dup
    detail["upload_kind"] = kind
    detail["upload_note"] = note
    return detail


# ---------------------------------------------------------------- 文件夹批量导入

def _sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while True:
            b = f.read(1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _resolve_folder(path_str: str) -> Path:
    raw = (path_str or "").strip().strip('"').strip("'")
    if not raw:
        raise HTTPException(status_code=400, detail={"code": "EMPTY_PATH", "message": "请填写本机文件夹路径，例如 D:\\scans\\books"})
    p = Path(raw)
    if not p.is_absolute():
        p = config.ROOT / p
    try:
        p = p.resolve()
    except Exception:
        pass
    if not p.exists():
        raise HTTPException(status_code=400, detail={"code": "NOT_FOUND", "message": f"文件夹不存在：{p}"})
    if not p.is_dir():
        raise HTTPException(status_code=400, detail={"code": "NOT_DIR", "message": f"这不是一个文件夹：{p}"})
    return p


def _clean_suffix(s: Any) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", str(s or "").strip()) or "_数字化"


def _path_key(p: str) -> str:
    """用于比较“同一个本机路径”的归一化键（Windows 下大小写不敏感）。"""
    return os.path.normcase(os.path.normpath(str(p)))


def _known_origin_keys() -> set[str]:
    return {_path_key(r["origin_path"]) for r in db.rows("Select origin_path From books Where origin_path Is Not Null")}


def _iter_pdfs(folder: Path, recursive: bool):
    """遍历 PDF 文件；遇到无权限目录等错误直接跳过而不让整个扫描失败。"""
    if not recursive:
        try:
            for p in folder.iterdir():
                yield p
        except Exception:
            return
        return
    for dirpath, _dirnames, filenames in os.walk(folder, onerror=lambda e: None):
        for fn in filenames:
            yield Path(dirpath) / fn


def _scan_pdfs(folder: Path, recursive: bool = True, suffix: str = "_数字化") -> list[Path]:
    out_dir = config.OUTPUT_DIR.resolve()
    in_dir = config.INPUT_DIR.resolve()
    res: list[Path] = []
    for p in _iter_pdfs(folder, recursive):
        try:
            if not p.is_file() or p.suffix.lower() != ".pdf":
                continue
            if p.name.startswith("~$") or p.name.startswith("."):
                continue
            rp = p.resolve()
            # 不扫描本项目自己的输入/输出目录，避免把已处理产物再次当原书导入
            if out_dir == rp.parent or in_dir == rp.parent or out_dir in rp.parents or in_dir in rp.parents:
                continue
            # 跳过之前回写出来的「新文件」，避免重复导入
            if suffix and rp.stem.endswith(suffix):
                continue
            res.append(rp)
        except Exception:
            continue
    res.sort(key=lambda x: str(x).lower())
    return res


MAX_FOLDER_PDFS = 500


@app.post("/api/folders/scan")
def scan_folder(body: dict):
    """预览一个本机文件夹里会被导入的 PDF（只读）。"""
    folder = _resolve_folder(body.get("path") or "")
    recursive = bool(body.get("recursive", True))
    suffix = _clean_suffix(body.get("suffix"))
    files = _scan_pdfs(folder, recursive, suffix)
    if len(files) > MAX_FOLDER_PDFS:
        raise HTTPException(status_code=400, detail={"code": "TOO_MANY", "message": f"该文件夹下有 {len(files)} 个 PDF，超过单次上限 {MAX_FOLDER_PDFS} 个，请选择更小的子文件夹分批导入"})
    known_origin = _known_origin_keys()
    items = []
    total = 0
    for p in files:
        try:
            st = p.stat()
        except Exception:
            continue
        total += st.st_size
        rel = p.relative_to(folder).as_posix() if folder in p.parents else p.name
        items.append({"path": str(p), "relpath": rel, "name": p.name, "size": st.st_size, "already": _path_key(str(p)) in known_origin})
    return {"folder": str(folder), "recursive": recursive, "count": len(items),
            "new_count": sum(1 for i in items if not i["already"]), "total_bytes": total,
            "files": items[:200], "truncated": len(items) > 200}


@app.post("/api/folders/import")
def import_folder(body: dict):
    """把一个本机文件夹里的 PDF 批量导入书库；可选自动排队「一键流水线」；可选处理完成后自动回写到原文件夹。"""
    folder = _resolve_folder(body.get("path") or "")
    recursive = bool(body.get("recursive", True))
    auto_queue = bool(body.get("auto_queue", True))
    wb_in = body.get("writeback") or {}
    enabled = bool(wb_in.get("enabled"))
    mode = "replace" if wb_in.get("mode") == "replace" else "new"
    suffix = _clean_suffix(wb_in.get("suffix"))
    wb = {"enabled": enabled, "mode": mode, "suffix": suffix}
    files = _scan_pdfs(folder, recursive, suffix if enabled else "_数字化")
    if len(files) > MAX_FOLDER_PDFS:
        raise HTTPException(status_code=400, detail={"code": "TOO_MANY", "message": f"该文件夹下有 {len(files)} 个 PDF，超过单次上限 {MAX_FOLDER_PDFS} 个，请选择更小的子文件夹分批导入"})
    if not files:
        raise HTTPException(status_code=400, detail={"code": "NO_PDF", "message": "该文件夹里没有找到可导入的 PDF（会跳过隐藏文件、以「" + suffix + "」结尾的回写产物以及项目自己的 input/output 目录）"})
    config.ensure_dirs()
    known_origin = _known_origin_keys()
    imported, skipped = [], []
    for p in files:
        rel = p.relative_to(folder).as_posix() if folder in p.parents else p.name
        try:
            # 同一原路径已经导入过（例如“替换原文件”后文件内容变了，SHA-256 对不上，但原路径仍是同一本书）→ 跳过
            if _path_key(str(p)) in known_origin:
                skipped.append({"file": str(p), "relpath": rel, "reason": "该文件已在书库中（同一原路径已导入过）"})
                continue
            st = p.stat()
            sha = _sha256_file(p)
            book, dup = upload_pdf_to_book(p, p.name, sha, st.st_size, origin_path=str(p), writeback=wb if enabled else None)
            if dup:
                skipped.append({"file": str(p), "relpath": rel, "reason": f"内容与书库已有图书相同（《{book['title']}》）"})
                continue
            job_id = None
            if auto_queue:
                try:
                    job_id = manager.submit(book["id"], "pipeline", {})["id"]
                except Exception as e:  # noqa: BLE001
                    skipped.append({"file": str(p), "relpath": rel, "reason": f"已导入但入队失败：{e}"})
            imported.append({"id": book["id"], "title": book["title"], "file": str(p), "relpath": rel, "job_id": job_id})
        except Exception as e:  # noqa: BLE001
            skipped.append({"file": str(p), "relpath": rel, "reason": f"导入失败：{e}"})
    # 若全都不入队且没开自动排队，也返回导入结果
    return {"folder": str(folder), "imported": imported, "skipped": skipped,
            "queued": sum(1 for i in imported if i.get("job_id")),
            "writeback": wb if enabled else {"enabled": False}}


@app.get("/api/books")
def list_books(query: str = "", kind: str = "", stage: str = ""):
    bs = db.rows("Select * From books Order By created_at Desc")
    out = []
    for b in bs:
        if query and query.lower() not in (b["title"] or "").lower() and query.lower() not in (b["filename"] or "").lower():
            continue
        if kind and b["kind"] != kind:
            continue
        bd = config.OUTPUT_DIR / b["slug"]
        out_pdf = bd / f"{b['slug']}.pdf"
        active = manager.active_job_for_book(b["id"])
        st = {
            "profiled": (bd / "book-profile.json").exists(),
            "planned": (bd / "plan.json").exists(),
            "parsed": (bd / "middle_json.json").exists() or (bd / "merged" / "middle_json.json").exists(),
            "built": out_pdf.exists(),
            "quality": (bd / "quality-report.md").exists(),
        }
        chunks = db.rows("Select status From chunks Where book_id=?", (b["id"],))
        st["chunk_total"] = len(chunks)
        st["chunk_done"] = sum(1 for c in chunks if c["status"] == "done")
        # 派生阶段名
        if st["built"]:
            phase = "built"
        elif active:
            phase = "running"
        elif st["chunk_total"] and st["chunk_done"] < st["chunk_total"]:
            phase = "partial"
        elif st["parsed"]:
            phase = "parsed"
        elif st["planned"]:
            phase = "planned"
        elif st["profiled"]:
            phase = "profiled"
        else:
            phase = "uploaded"
        if stage and stage != phase:
            continue
        plan = read_json(bd / "plan.json") or {}
        out_pages = None
        out_bytes = None
        if out_pdf.exists():
            out_pages, _ = pdf_pages(out_pdf)
            out_bytes = out_pdf.stat().st_size
        last_job = db.row("Select * From jobs Where book_id=? Order By created_at Desc Limit 1", (b["id"],))
        out.append({
            "id": b["id"], "slug": b["slug"], "title": b["title"], "filename": b["filename"],
            "paths": _book_paths(b),
            "pages": b["pages"], "size_bytes": b["size_bytes"], "kind": b["kind"],
            "layout": plan.get("layout"), "phase": phase, "stage": st,
            "active_job": job_public(active) if active else None,
            "last_job": job_public(last_job) if last_job else None,
            "output_pdf": {"pages": out_pages, "bytes": out_bytes, "url": f"/api/books/{b['id']}/files/output_pdf"} if out_pdf.exists() else None,
            "ai_disabled": bool(int(b.get("ai_disabled") or 0)),
            "ai_meta": ai_summary.parse_book_meta(b),
            "created_at": b["created_at"], "updated_at": b["updated_at"],
        })
    return out


@app.get("/api/books/{book_id}")
def get_book(book_id: str):
    return book_detail(get_book_or_404(book_id))


@app.patch("/api/books/{book_id}")
async def patch_book(book_id: str, body: dict):
    b = get_book_or_404(book_id)
    title = str(body.get("title") or "").strip()
    if title:
        db.run("Update books Set title=?, updated_at=? Where id=?", (title[:120], db.now(), book_id))
    if "ai_disabled" in body:
        db.run("Update books Set ai_disabled=?, updated_at=? Where id=?", ("1" if body.get("ai_disabled") else "0", db.now(), book_id))
    # 允许对「文件夹导入」的书随时启用/停用自动回写、切换回写方式或后缀
    if isinstance(body.get("writeback"), dict) and b.get("origin_path"):
        cur = parse_json_str(b.get("writeback_json")) or {}
        w = body["writeback"]
        enabled = bool(w.get("enabled", cur.get("enabled", False)))
        mode = w.get("mode", cur.get("mode", "new"))
        mode = "replace" if mode == "replace" else "new"
        suffix = _clean_suffix(w.get("suffix", cur.get("suffix")))
        db.run("Update books Set writeback_json=?, updated_at=? Where id=?",
               (json.dumps({"enabled": enabled, "mode": mode, "suffix": suffix}, ensure_ascii=False), db.now(), book_id))
    return book_detail(get_book_or_404(book_id))


@app.delete("/api/books/{book_id}")
def delete_book(book_id: str):
    b = get_book_or_404(book_id)
    # 有运行/排队中的任务：先发取消，但本次不删（子进程还在写输出目录，等它退出后再删才干净）
    act = manager.active_job_for_book(book_id)
    if act:
        manager.cancel(act["id"])
        raise HTTPException(status_code=409, detail={"code": "BUSY", "message": "这本书还有任务在运行，已发送取消请求。请等任务结束（几秒内）后再删除。"})
    slug = b["slug"]
    # 回写备份（data/backups/<book_id>）不随删书清理，避免误覆盖后无法找回
    for d in (config.OUTPUT_DIR / slug, config.INPUT_DIR / slug, config.THUMB_DIR / book_id):
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
    db.run("Delete From jobs Where book_id=?", (book_id,))
    db.run("Delete From chunks Where book_id=?", (book_id,))
    db.run("Delete From ai_vectors Where book_id=?", (book_id,))
    db.run("Delete From books Where id=?", (book_id,))
    return {"ok": True}


@app.post("/api/books/{book_id}/profile")
async def profile_now(book_id: str):
    b = get_book_or_404(book_id)
    log_path = config.LOG_DIR / f"profile-{book_id}.log"
    try:
        await asyncio.to_thread(manager._step_profile, b, log_path, None, book_id)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=500, detail={"code": "PROFILE_FAILED", "message": str(e)[:800]})
    return book_detail(get_book_or_404(book_id))


@app.put("/api/books/{book_id}/plan")
def put_plan(book_id: str, body: dict):
    b = get_book_or_404(book_id)
    if manager.active_job_for_book(book_id):
        raise HTTPException(status_code=409, detail={"code": "BUSY", "message": "任务运行中，暂不能编辑方案"})
    bd = config.OUTPUT_DIR / b["slug"]
    plan = read_json(bd / "plan.json")
    if not plan:
        raise HTTPException(status_code=400, detail={"code": "NO_PLAN", "message": "还没有方案，请先完成体检与方案决策"})
    errs = []
    before = {k: plan.get(k) for k in ("tier", "ocr_mode", "chunk_pages")}
    for k in ALLOWED_PLAN_KEYS:
        if k not in body:
            continue
        v = body[k]
        # 留空 = 沿用方案推荐 / 不修改该项，不算错误
        if k in ("tier", "ocr_mode", "layout") and v in ("", None):
            continue
        if k == "chunk_pages" and v in ("", None):
            continue
        if k == "tier" and v not in TYPES_OK:
            errs.append(f"tier 只能是 {TYPES_OK}")
        if k == "ocr_mode" and v not in OCR_OK:
            errs.append(f"ocr_mode 只能是 {OCR_OK}")
        if k == "layout" and v not in LAYOUT_OK:
            errs.append(f"layout 只能是 {LAYOUT_OK}")
        if k == "engine" and v not in ("typst", "latex"):
            errs.append("engine 只能是 typst 或 latex")
        if k in STYLE_PLAN_KEYS:
            try:
                v = presentation.normalize_key(k, v)
            except ValueError as e:
                errs.append(str(e))
        if k == "chunk_pages":
            try:
                v = int(v)
                if v < 0 or v > 1000:
                    errs.append("chunk_pages 需在 0–1000 之间")
            except Exception:
                errs.append("chunk_pages 必须是整数")
        if not errs:
            plan[k] = v
    if errs:
        raise HTTPException(status_code=400, detail={"code": "PLAN_INVALID", "message": "；".join(errs)})
    bd.joinpath("plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    # 在详情页手动保存方案 = 这本书改为「自定义」，不再跟随配方
    db.run("Update books Set recipe_id=? Where id=?", (recipes.SELF, book_id))
    # 解析相关参数变了 → 旧 chunk 结果作废（不能当成已完成被跳过）
    changed_parse = (
        plan.get("tier") != before["tier"]
        or plan.get("ocr_mode") != before["ocr_mode"]
        or int(plan.get("chunk_pages") or 0) != int(before["chunk_pages"] or 0)
    )
    if changed_parse:
        db.run("Delete From chunks Where book_id=?", (book_id,))
        if int(plan.get("chunk_pages") or 0) > 0:
            manager._update_chunks_plan(book_id, int(plan.get("pages") or 0), int(plan.get("chunk_pages") or 0))
    db.run("Update books Set updated_at=? Where id=?", (db.now(), book_id))
    d = book_detail(get_book_or_404(book_id))
    d["parse_params_changed"] = changed_parse  # type: ignore[index]
    return d


# ---------------------------------------------------------------- AI 辅助（docs/13）

@app.get("/api/ai/config")
def ai_get_config():
    return ai_store.public_config()


@app.put("/api/ai/config")
def ai_put_config(body: dict):
    cfg, errs = ai_store.save_config(body or {})
    if errs:
        raise HTTPException(status_code=400, detail={"code": "AI_CONFIG_INVALID", "message": "；".join(errs)})
    return cfg


@app.post("/api/ai/test")
def ai_test(body: dict | None = None):
    return ai_client.test_connection(body or None)


@app.get("/api/ai/usage")
def ai_usage():
    return ai_store.usage_summary()


@app.delete("/api/ai/cache")
def ai_clear_cache():
    return {"ok": True, "removed": ai_store.clear_cache()}


_AI_TASK_ARTIFACT = {
    "plan": "plan.ai.json", "rules": "rules.suggested.json", "clean": "ai-clean.patch.json",
    "join": "ai-join.patch.json", "review": "quality.ai-review.json", "vision": "quality.ai-vision.json",
    "meta": "toc.ai.json", "summary": "ai-summary.json", "formula": "formula.ai.json",
}
# 提交任务时允许透传给 runner 的参数白名单（避免任意参数写入 params_json）
_AI_PARAM_KEYS = {
    "plan": {"pages"}, "rules": {"segments"}, "clean": {"max_lines"}, "join": {"max_candidates"},
    "review": {"pages"}, "vision": {"pages"}, "meta": set(), "summary": {"force"}, "index": set(), "formula": {"max_candidates"},
}


def _ai_require(feature: str, book: dict | None = None) -> None:
    try:
        ai_features.require(feature, book)
    except ai_features.PermError as e:
        raise HTTPException(status_code=403, detail={"code": "AI_FEATURE_OFF", "message": str(e)})


def _ai_ready_or_400() -> None:
    try:
        ai_client.ensure_ready()
    except AiError as e:
        raise HTTPException(status_code=400, detail={"code": "AI_NOT_READY", "message": str(e)})


@app.post("/api/books/{book_id}/ai/qa")
def ai_book_qa(book_id: str, body: dict):
    """AI-09 书内语义问答：本地检索 + 模型生成，回答附可跳转页码。"""
    b = get_book_or_404(book_id)
    _ai_require("qa", b)
    _ai_ready_or_400()
    q = str((body or {}).get("question") or "").strip()
    if len(q) < 2:
        raise HTTPException(status_code=400, detail={"code": "BAD_QUESTION", "message": "请输入问题（至少 2 个字）"})
    bd = config.OUTPUT_DIR / b["slug"]
    try:
        res = ai_index.qa(b, bd, q)
    except AiError as e:
        raise HTTPException(status_code=400, detail={"code": "AI_ERROR", "message": str(e)})
    res["question"] = q
    res["generated_at"] = db.now()
    return res


@app.post("/api/books/{book_id}/ai/{task}")
def ai_run_task(book_id: str, task: str, body: dict | None = None):
    """提交 AI 辅助任务（plan/rules/clean/join/review/vision/meta/summary/index/formula），排队执行，返回任务对象。"""
    b = get_book_or_404(book_id)
    if task not in ai_features.TASK_FEATURE or (task not in _AI_TASK_ARTIFACT and task != "index"):
        raise HTTPException(status_code=400, detail={"code": "BAD_AI_TASK", "message": f"未知 AI 任务：{task}"})
    _ai_require(ai_features.TASK_FEATURE[task], b)
    _ai_ready_or_400()
    bd = config.OUTPUT_DIR / b["slug"]
    if task == "plan" and not (bd / "plan.json").exists():
        raise HTTPException(status_code=400, detail={"code": "NO_PLAN", "message": "还没有方案，请先生成方案后再让 AI 复核"})
    if task in ("rules", "clean", "join", "meta", "summary", "review", "index", "formula") and rules_suggest.find_markdown(bd, b["slug"]) is None:
        raise HTTPException(status_code=400, detail={"code": "NO_MD", "message": "还没有可用的 Markdown 产物，请先完成解析 / 合并后再试"})
    if task == "vision":
        cfg = ai_store.get_config()
        if not str(cfg.get("ai_vision_model") or "").strip():
            raise HTTPException(status_code=400, detail={"code": "NO_VISION_MODEL", "message": "尚未配置视觉模型：请到 系统设置 → AI 辅助 → 视觉模型 填写支持看图的模型名（如 deepseek-flash）"})
        if not (bd / f"{b['slug']}.pdf").exists():
            raise HTTPException(status_code=400, detail={"code": "NO_OUTPUT", "message": "还没有成品 PDF，请先完成排版后再做版面视觉审查"})
    raw = body if isinstance(body, dict) else {}
    params = {k: v for k, v in raw.items() if k in _AI_PARAM_KEYS.get(task, set()) and v is not None}
    try:
        j = manager.submit(book_id, f"ai_{task}", params)
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail={"code": "BUSY", "message": str(e)})
    return job_public(j)


@app.get("/api/books/{book_id}/ai/{task}/latest")
def ai_latest(book_id: str, task: str):
    b = get_book_or_404(book_id)
    if task == "index":
        info = ai_index.index_info(book_id)
        return {"available": info["indexed"], "data": info}
    name = _AI_TASK_ARTIFACT.get(task)
    if not name:
        raise HTTPException(status_code=400, detail={"code": "BAD_AI_TASK", "message": f"未知 AI 任务：{task}"})
    d = read_json(config.OUTPUT_DIR / b["slug"] / name)
    return {"available": True, "data": d} if d else {"available": False, "data": None}


@app.post("/api/books/{book_id}/ai/plan/apply")
def ai_apply_plan(book_id: str, body: dict | None = None):
    """采纳 AI 方案建议：只允许写回 layout / tier / ocr_mode / cleanup 白名单字段。"""
    b = get_book_or_404(book_id)
    if manager.active_job_for_book(book_id):
        raise HTTPException(status_code=409, detail={"code": "BUSY", "message": "任务运行中，暂不能修改方案"})
    bd = config.OUTPUT_DIR / b["slug"]
    plan = read_json(bd / "plan.json")
    ai = read_json(bd / "plan.ai.json")
    if not plan:
        raise HTTPException(status_code=400, detail={"code": "NO_PLAN", "message": "还没有方案，请先完成体检与方案决策"})
    if not ai:
        raise HTTPException(status_code=400, detail={"code": "NO_AI_PLAN", "message": "还没有 AI 方案建议，请先运行「AI 复核方案」"})
    body = body or {}
    sug = body.get("suggestion") if isinstance(body.get("suggestion"), dict) else (ai.get("suggestion") or {})
    cleanup = body.get("cleanup") if isinstance(body.get("cleanup"), dict) else (ai.get("cleanup") or {})
    errs = []
    updates: dict[str, Any] = {}
    if "layout" in sug:
        if sug["layout"] in LAYOUT_OK:
            updates["layout"] = sug["layout"]
        else:
            errs.append(f"layout 只能是 {LAYOUT_OK}")
    if "tier" in sug:
        if sug["tier"] in TYPES_OK:
            updates["tier"] = sug["tier"]
        else:
            errs.append(f"tier 只能是 {TYPES_OK}")
    if "ocr_mode" in sug:
        if sug["ocr_mode"] in OCR_OK:
            updates["ocr_mode"] = sug["ocr_mode"]
        else:
            errs.append(f"ocr_mode 只能是 {OCR_OK}")
    if isinstance(cleanup, dict) and cleanup:
        cur_c = plan.get("cleanup") if isinstance(plan.get("cleanup"), dict) else {}
        nc = dict(cur_c)
        for k in ("drop_running_heads", "split_options", "keep_page_numbers"):
            if k in cleanup:
                nc[k] = bool(cleanup[k])
        updates["cleanup"] = nc
    if errs:
        raise HTTPException(status_code=400, detail={"code": "PLAN_INVALID", "message": "；".join(errs)})
    before = {k: plan.get(k) for k in ("tier", "ocr_mode", "chunk_pages")}
    plan.update(updates)
    bd.joinpath("plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    changed_parse = (
        plan.get("tier") != before["tier"]
        or plan.get("ocr_mode") != before["ocr_mode"]
        or int(plan.get("chunk_pages") or 0) != int(before["chunk_pages"] or 0)
    )
    if changed_parse:
        db.run("Delete From chunks Where book_id=?", (book_id,))
        if int(plan.get("chunk_pages") or 0) > 0:
            manager._update_chunks_plan(book_id, int(plan.get("pages") or 0), int(plan.get("chunk_pages") or 0))
    db.run("Update books Set updated_at=? Where id=?", (db.now(), book_id))
    d = book_detail(get_book_or_404(book_id))
    d["parse_params_changed"] = changed_parse  # type: ignore[index]
    return d


@app.post("/api/books/{book_id}/ai/rules/apply")
def ai_apply_rules(book_id: str, body: dict):
    """采纳 AI 规则建议：把勾选的规则合并进全局 settings.text_rules（按 mode+find 去重）。"""
    get_book_or_404(book_id)
    rules_in = body.get("rules") if isinstance(body, dict) else None
    if not isinstance(rules_in, list) or not rules_in:
        raise HTTPException(status_code=400, detail={"code": "NO_RULES", "message": "没有要采纳的规则"})
    cand = []
    for r in rules_in:
        if isinstance(r, dict):
            cand.append({"find": r.get("find"), "replace": r.get("replace") or "", "mode": r.get("mode"), "enabled": True})
    clean, errs = textrules.normalize(cand)
    if errs:
        raise HTTPException(status_code=400, detail={"code": "RULES_INVALID", "message": "；".join(errs)})
    cur = _read_settings().get("text_rules") or []
    have = {(r.get("mode"), r.get("find")) for r in cur}
    added = [r for r in clean if (r["mode"], r["find"]) not in have]
    merged = list(cur) + added
    db.set_setting("text_rules", json.dumps(merged, ensure_ascii=False))
    return {"text_rules": merged, "added": len(added), "skipped": len(clean) - len(added)}


@app.delete("/api/books/{book_id}/ai/patch/{kind}")
def ai_discard_patch(book_id: str, kind: str):
    """丢弃 AI 行级补丁（clean = 可疑行清洗补丁，join = 跨页断段合并补丁），之后重排不再应用。"""
    b = get_book_or_404(book_id)
    names = {"clean": "ai-clean.patch.json", "join": "ai-join.patch.json"}
    if kind not in names:
        raise HTTPException(status_code=400, detail={"code": "BAD_PATCH", "message": "补丁类型只能是 clean 或 join"})
    if manager.active_job_for_book(book_id):
        raise HTTPException(status_code=409, detail={"code": "BUSY", "message": "任务运行中，请稍后再丢弃补丁"})
    p = config.OUTPUT_DIR / b["slug"] / names[kind]
    removed = False
    if p.exists():
        p.unlink()
        removed = True
    return {"ok": True, "removed": removed, "book": book_detail(get_book_or_404(book_id))}


@app.post("/api/books/{book_id}/ai/meta/apply")
def ai_apply_meta(book_id: str, body: dict | None = None):
    """采纳 AI-07 抽取的元数据：把书名（可手工指定）写回 books.title。"""
    b = get_book_or_404(book_id)
    if manager.active_job_for_book(book_id):
        raise HTTPException(status_code=409, detail={"code": "BUSY", "message": "任务运行中，暂不能修改书籍信息"})
    body = body or {}
    toc = read_json(config.OUTPUT_DIR / b["slug"] / "toc.ai.json") or {}
    meta = toc.get("meta") or {}
    title = str(body.get("title") or meta.get("title") or "").strip().strip("《》 ")[:120]
    if not title:
        raise HTTPException(status_code=400, detail={"code": "NO_TITLE", "message": "没有可应用的书名，请先运行「AI 抽取元数据」"})
    db.run("Update books Set title=?, updated_at=? Where id=?", (title, db.now(), book_id))
    return book_detail(get_book_or_404(book_id))


@app.put("/api/books/{book_id}/ai/summary")
def ai_update_summary(book_id: str, body: dict):
    """手工修改 AI-11 生成的简介 / 标签。"""
    b = get_book_or_404(book_id)
    bd = config.OUTPUT_DIR / b["slug"]
    try:
        cur = ai_summary.update_meta(b, bd, body or {})
    except AiError as e:
        raise HTTPException(status_code=400, detail={"code": "SUMMARY_INVALID", "message": str(e)})
    return book_detail(get_book_or_404(book_id))


@app.get("/api/ai/search")
def ai_semantic_search(q: str = "", limit: int = 8):
    """AI-10 跨书库语义搜索（本地向量检索，不调用模型）。"""
    if ai_features.mode("search") == "off":
        raise HTTPException(status_code=403, detail={"code": "AI_FEATURE_OFF", "message": "AI 功能「AI-10 跨书库语义搜索」已关闭"})
    return {"query": q, "results": ai_index.search_books(q, limit=max(1, min(limit, 20)))}


@app.post("/api/ai/index/all")
def ai_index_all():
    """为所有已有 Markdown 产物的图书重建本地向量索引（零调用费用）。"""
    if ai_features.mode("qa") == "off" and ai_features.mode("search") == "off":
        raise HTTPException(status_code=403, detail={"code": "AI_FEATURE_OFF", "message": "AI-09 书内问答 与 AI-10 跨书库语义搜索 均已关闭"})
    done, failed = 0, []
    for b in db.rows("Select * From books Order By created_at Desc"):
        bd = config.OUTPUT_DIR / b["slug"]
        if rules_suggest.find_markdown(bd, b["slug"]) is None:
            continue
        try:
            ai_index.build_index(b, bd)
            done += 1
        except Exception as e:  # noqa: BLE001
            failed.append({"book_id": b["id"], "title": b["title"], "error": str(e)[:160]})
    return {"ok": True, "indexed": done, "failed": failed}


@app.post("/api/ai/nlu")
def ai_nlu_parse(body: dict):
    """AI-12 自然语言任务提交：只返回待确认的提案，绝不直接提交任务。"""
    if ai_features.mode("nlu") == "off":
        raise HTTPException(status_code=403, detail={"code": "AI_FEATURE_OFF", "message": "AI 功能「AI-12 自然语言任务提交」已关闭"})
    _ai_ready_or_400()
    books = db.rows("Select id, title, filename, pages From books Order By created_at Desc")
    try:
        return ai_nlu.parse(str((body or {}).get("text") or ""), books)
    except AiError as e:
        raise HTTPException(status_code=400, detail={"code": "AI_ERROR", "message": str(e)})


@app.get("/api/ai/templates")
def ai_list_templates():
    return {"templates": ai_templates.list_templates(), "enabled": ai_features.mode("templates") != "off"}


@app.post("/api/ai/templates")
def ai_save_template(body: dict):
    _ai_require("templates")
    body = body or {}
    if body.get("use_current_rules", True) and not body.get("rules"):
        rules = _read_settings().get("text_rules") or []
    else:
        rules = body.get("rules") or []
    layout = body.get("layout")
    tier = body.get("tier")
    ocr_mode = body.get("ocr_mode")
    cleanup = body.get("cleanup") if isinstance(body.get("cleanup"), dict) else {}
    src_book = None
    style = body.get("style") if isinstance(body.get("style"), dict) else None
    bid = body.get("book_id")
    if bid:
        b = get_book_or_404(bid)
        src_book = b.get("title")
        plan = read_json(config.OUTPUT_DIR / b["slug"] / "plan.json") or {}
        if not plan:
            raise HTTPException(status_code=400, detail={"code": "NO_PLAN", "message": "这本书还没有方案，无法沉淀版式模板"})
        rules = rules or _read_settings().get("text_rules") or []
        layout = plan.get("layout")
        tier = plan.get("tier")
        ocr_mode = plan.get("ocr_mode")
        cleanup = {k: bool((plan.get("cleanup") or {}).get(k)) for k in ("drop_running_heads", "split_options", "keep_page_numbers")}
        style = {k: plan.get(k) for k in STYLE_PLAN_KEYS if plan.get(k) is not None}
    try:
        d = ai_templates.save_template(str(body.get("name") or ""), str(body.get("description") or ""), rules, layout, tier, ocr_mode, cleanup, src_book, style=style)
    except AiError as e:
        raise HTTPException(status_code=400, detail={"code": "TEMPLATE_INVALID", "message": str(e)})
    return {"template": d, "templates": ai_templates.list_templates()}


@app.post("/api/ai/templates/suggest")
def ai_suggest_template(body: dict):
    """让 AI 根据当前规则（或传入规则）起模板名与说明。"""
    _ai_require("templates")
    _ai_ready_or_400()
    body = body or {}
    rules = body.get("rules") if isinstance(body.get("rules"), list) and body.get("rules") else (_read_settings().get("text_rules") or [])
    if not rules:
        raise HTTPException(status_code=400, detail={"code": "NO_RULES", "message": "当前还没有文本规则，先配置或采纳规则后再让 AI 起名"})
    try:
        return ai_templates.suggest_name(rules)
    except AiError as e:
        raise HTTPException(status_code=400, detail={"code": "AI_ERROR", "message": str(e)})


@app.post("/api/ai/templates/{name}/apply")
def ai_apply_template(name: str, body: dict):
    _ai_require("templates")
    body = body or {}
    bid = body.get("book_id")
    if not bid:
        raise HTTPException(status_code=400, detail={"code": "NO_BOOK", "message": "请选择要套用模板的图书"})
    b = get_book_or_404(bid)
    if manager.active_job_for_book(bid):
        raise HTTPException(status_code=409, detail={"code": "BUSY", "message": "这本书有任务在运行，请稍后再套用模板"})
    try:
        res = ai_templates.apply_template(name, b, config.OUTPUT_DIR / b["slug"])
    except AiError as e:
        raise HTTPException(status_code=400, detail={"code": "TEMPLATE_ERROR", "message": str(e)})
    res["settings"] = _read_settings()
    res["book"] = book_detail(get_book_or_404(bid))
    return res


@app.delete("/api/ai/templates/{name}")
def ai_delete_template(name: str):
    _ai_require("templates")
    ok = ai_templates.delete_template(name)
    return {"ok": ok, "templates": ai_templates.list_templates()}


@app.post("/api/jobs/{job_id}/ai/diagnose")
def ai_diagnose_job(job_id: str, body: dict | None = None):
    """AI-06 手动诊断失败任务（已诊断过则直接返回，force=true 强制重新诊断）。"""
    j = get_job_or_404(job_id)
    b = db.row("Select * From books Where id=?", (j["book_id"],))
    _ai_require("diagnose", b)
    _ai_ready_or_400()
    if j["status"] != "failed":
        raise HTTPException(status_code=400, detail={"code": "NOT_FAILED", "message": "只有失败的任务可以诊断"})
    if j.get("ai_diag") and not (body or {}).get("force"):
        return {"available": True, "data": parse_json_str(j["ai_diag"])}
    try:
        d = fail_diagnose.run(b, j)
    except AiError as e:
        raise HTTPException(status_code=400, detail={"code": "AI_ERROR", "message": str(e)})
    return {"available": True, "data": d}


# ---------------------------------------------------------------- jobs

@app.post("/api/books/{book_id}/jobs")
def create_job(book_id: str, body: dict):
    get_book_or_404(book_id)
    jtype = body.get("type") or "pipeline"
    params = body.get("params") or {}
    if jtype not in ("profile", "plan", "probe", "pipeline", "parse", "merge", "build", "quality"):
        raise HTTPException(status_code=400, detail={"code": "BAD_TYPE", "message": f"未知任务类型：{jtype}"})
    if jtype in ("parse", "merge", "build", "quality", "probe") and not (config.OUTPUT_DIR / get_book_or_404(book_id)["slug"] / "plan.json").exists():
        raise HTTPException(status_code=400, detail={"code": "NO_PLAN", "message": "还没有方案，请先完成体检与方案决策"})
    try:
        j = manager.submit(book_id, jtype, params)
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail={"code": "BUSY", "message": str(e)})
    return job_public(j)


@app.get("/api/jobs")
def list_jobs(book_id: str = "", status: str = "", limit: int = 50):
    sql = "Select * From jobs Where 1=1"
    args: list[Any] = []
    if book_id:
        sql += " And book_id=?"
        args.append(book_id)
    if status:
        sql += " And status=?"
        args.append(status)
    sql += " Order By created_at Desc Limit ?"
    args.append(max(1, min(limit, 200)))
    return [job_public(j) for j in db.rows(sql, args)]


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    j = get_job_or_404(job_id)
    out = job_public(j)
    book = db.row("Select * From books Where id=?", (j["book_id"],))
    out["book"] = {"id": book["id"], "title": book["title"], "slug": book["slug"]} if book else None
    out["chunks"] = db.rows("Select idx, page_from, page_to, status, duration_s, error From chunks Where book_id=? Order By idx", (j["book_id"],))
    return out


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    get_job_or_404(job_id)
    ok = manager.cancel(job_id)
    return {"ok": ok, "job": job_public(get_job_or_404(job_id))}


@app.post("/api/jobs/{job_id}/retry")
def retry_job(job_id: str):
    j = get_job_or_404(job_id)
    if j["status"] not in ("failed", "canceled", "interrupted"):
        raise HTTPException(status_code=400, detail={"code": "NOT_RETRYABLE", "message": "只有失败/取消/中断的任务可以重试"})
    try:
        nj = manager.submit(j["book_id"], j["type"], json.loads(j["params_json"] or "{}"), batch_id=j.get("batch_id"))
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail={"code": "BUSY", "message": str(e)})
    return job_public(nj)


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str, delete_log: bool = True):
    """删除一条已结束的任务记录（默认连同它的日志文件一起删）；运行/排队中的任务需先取消。"""
    j = get_job_or_404(job_id)
    if j["status"] in ("running", "queued"):
        hint = "请先取消该任务，等它结束后再删除" if j["status"] == "running" else "排队中的任务请先在队列里取消，再删除"
        raise HTTPException(status_code=409, detail={"code": "ACTIVE", "message": hint})
    lp = j.get("log_path")
    db.run("Delete From jobs Where id=?", (job_id,))
    log_deleted = False
    if delete_log and lp:
        try:
            p = Path(lp)
            if p.exists():
                p.unlink()
                log_deleted = True
        except OSError:
            pass
    return {"ok": True, "id": job_id, "log_deleted": log_deleted}


@app.post("/api/queue/history/clear")
def clear_job_history():
    """清空所有已结束（成功/失败/取消/中断）的任务记录及其日志文件；不影响书库、成品与解析产物。"""
    rows = db.rows("Select id, log_path From jobs Where status IN ('succeeded','failed','canceled','interrupted')")
    for r in rows:
        db.run("Delete From jobs Where id=?", (r["id"],))
        lp = r.get("log_path")
        if lp:
            try:
                p = Path(lp)
                if p.exists():
                    p.unlink()
            except OSError:
                pass
    return {"ok": True, "deleted": len(rows)}


# ---------------------------------------------------------------- 队列管理

def _job_with_book(j: dict, idx: int | None = None) -> dict:
    out = job_public(j)
    b = db.row("Select id, title, slug From books Where id=?", (j["book_id"],))
    out["book"] = {"id": b["id"], "title": b["title"], "slug": b["slug"]} if b else None
    if idx is not None:
        out["index"] = idx
    return out


@app.get("/api/queue")
def get_queue():
    run = db.row("Select * From jobs Where status='running' Order By started_at Desc Limit 1")
    queued = db.rows("Select * From jobs Where status='queued' Order By Coalesce(queue_order, 0) Asc, created_at Asc, rowid Asc")
    recent = db.rows("Select * From jobs Where status IN ('succeeded','failed','canceled','interrupted') Order By Coalesce(finished_at, created_at) Desc Limit 30")
    bs = db.rows("Select * From batches Order By created_at Desc Limit 8")
    return {
        "paused": manager.is_paused(),
        "concurrency": 1,
        "running": _job_with_book(run) if run else None,
        "queued": [_job_with_book(j, i + 1) for i, j in enumerate(queued)],
        "recent": [_job_with_book(j) for j in recent],
        "batches": [_batch_public(b) for b in bs],
    }


@app.post("/api/queue/pause")
def queue_pause(body: dict):
    return {"paused": manager.set_paused(bool(body.get("paused", True)))}


@app.post("/api/queue/clear")
def queue_clear():
    return {"ok": True, "cleared": manager.clear_queued()}


@app.post("/api/jobs/{job_id}/move")
def move_job(job_id: str, body: dict):
    direction = body.get("direction") or "up"
    if direction not in ("top", "up", "down", "bottom"):
        raise HTTPException(status_code=400, detail={"code": "BAD_DIRECTION", "message": "direction 只能是 top/up/down/bottom"})
    j = get_job_or_404(job_id)
    if j["status"] != "queued":
        raise HTTPException(status_code=409, detail={"code": "NOT_QUEUED", "message": "只有排队中的任务可以调整顺序"})
    if not manager.move(job_id, direction):
        raise HTTPException(status_code=409, detail={"code": "MOVE_FAILED", "message": "调整失败：任务可能已开始执行"})
    return get_queue()


@app.post("/api/queue/estimate")
def queue_estimate(body: dict):
    """批量入队前的粗略磁盘预估：未解析的书按源文件 1.25 倍 + 20MB（OCR/图片/中间产物），排版产物按 0.35 倍 + 5MB。"""
    ids = (body or {}).get("book_ids") or []
    try:
        free = shutil.disk_usage(config.ROOT).free
    except Exception:
        free = None
    items = []
    total = 0
    for bid in ids:
        b = db.row("Select * From books Where id=?", (bid,))
        if not b:
            continue
        size = int(b.get("size_bytes") or 0)
        out_dir = config.OUTPUT_DIR / b["slug"]
        parsed = (out_dir / "middle_json.json").exists() or (out_dir / "merged" / "middle_json.json").exists() or bool(
            db.row("Select 1 As x From chunks Where book_id=? And status='done' Limit 1", (bid,))
        )
        est = int(size * 0.35) + 5 * 1024 * 1024
        if not parsed:
            est += int(size * 1.25) + 20 * 1024 * 1024
        total += est
        items.append({"book_id": bid, "title": b["title"], "est_bytes": est, "need_parse": not parsed})
    return {"items": items, "total_bytes": total, "free_bytes": free, "ok": (free is None or total <= free * 0.9)}


@app.post("/api/queue/batch")
def queue_batch(body: dict):
    """批量把多本书提交进队列（默认：一键流水线）。

    recipe_id: 省略/空 = 各书按自身状态（跟随的配方或自定义）；
               '__default__' = 全部强制用默认配方；其他 = 指定配方。
    """
    ids = body.get("book_ids") or []
    if not isinstance(ids, list) or not ids:
        raise HTTPException(status_code=400, detail={"code": "NO_BOOKS", "message": "请至少选择一本书"})
    jtype = body.get("type") or "pipeline"
    params = dict(body.get("params") or {})
    if jtype not in ("pipeline", "parse", "merge", "build", "quality", "probe"):
        raise HTTPException(status_code=400, detail={"code": "BAD_TYPE", "message": f"批量任务不支持类型：{jtype}"})
    if params.get("config"):
        params.pop("config", None)
    override = body.get("recipe_id") or None
    if override in ("__self__", "__none__", ""):
        override = None
    forced_recipe = None
    if override == "__default__":
        forced_recipe = recipes.default_recipe()
        if not forced_recipe:
            raise HTTPException(status_code=400, detail={"code": "NO_RECIPE", "message": "还没有默认配方"})
    elif override:
        forced_recipe = recipes.get_recipe(override)
        if not forced_recipe:
            raise HTTPException(status_code=404, detail={"code": "RECIPE_NOT_FOUND", "message": "配方不存在"})
    submitted, skipped = [], []
    # 第一轮：筛掉不可入队的书，收集快照
    picks: list[dict] = []
    for bid in ids:
        b = db.row("Select * From books Where id=?", (bid,))
        if not b:
            skipped.append({"book_id": bid, "title": None, "reason": "图书不存在"})
            continue
        if manager.active_job_for_book(bid):
            skipped.append({"book_id": bid, "title": b["title"], "reason": "已有排队或运行中的任务"})
            continue
        if jtype != "pipeline" and not (config.OUTPUT_DIR / b["slug"] / "plan.json").exists():
            skipped.append({"book_id": bid, "title": b["title"], "reason": "还没有方案，需先完成体检/生成方案"})
            continue
        picks.append(b)
    if not picks:
        return {"batch": None, "submitted": submitted, "skipped": skipped, "ai_hint": ""}
    bid_batch = "bt_" + uuid.uuid4().hex[:10]
    first_cfg, first_info = recipes.resolve_for_book(picks[0], override)
    type_label = {"pipeline": "一键流水线", "parse": "仅解析", "merge": "仅合并", "build": "仅排版", "quality": "仅质检", "probe": "抽样体检"}.get(jtype, jtype)
    r_used = first_info if forced_recipe else {"id": None, "name": "各书自身方案", "version": None}
    batch_name = f"批量{type_label} · {len(picks)} 本"
    same_cfg = bool(forced_recipe) or all(recipes.recipe_for_book(b)[0] is not None for b in picks)
    now = db.now()
    for b in picks:
        cfg, rinfo = recipes.resolve_for_book(b, override)
        p2 = dict(params)
        p2["config"] = cfg
        p2["recipe"] = rinfo
        try:
            nj = manager.submit(b["id"], jtype, p2, batch_id=bid_batch)
            submitted.append({"book_id": b["id"], "title": b["title"], "job_id": nj["id"], "recipe": rinfo})
        except RuntimeError as e:
            skipped.append({"book_id": b["id"], "title": b["title"], "reason": str(e)})
    if submitted:
        db.run("Insert Into batches(id, name, type, recipe_id, recipe_name, recipe_version, config_json, created_at) Values(?,?,?,?,?,?,?,?)",
               (bid_batch, batch_name, jtype, r_used.get("id"), r_used.get("name"), r_used.get("version"),
                json.dumps(first_cfg if same_cfg else None, ensure_ascii=False), now))
    batch_row = db.row("Select * From batches Where id=?", (bid_batch,)) if submitted else None
    ai_hint = ""
    try:
        if jtype in ("pipeline", "build", "quality") and submitted:
            parts = []
            for k, label in (("summary", "AI 摘要"), ("qa", "向量索引")):
                if ai_features.is_auto(k, None):
                    parts.append(f"{label} ×{len(submitted)}")
            if parts:
                ai_hint = "本批成功后将自动触发：" + "、".join(parts)
    except Exception:
        pass
    return {"batch": _batch_public(batch_row) if batch_row else None, "submitted": submitted, "skipped": skipped, "ai_hint": ai_hint}


def _batch_public(b: dict) -> dict:
    jobs = db.rows("Select * From jobs Where batch_id=? Order By created_at Asc, rowid Asc", (b["id"],))
    counts: dict[str, int] = {}
    for j in jobs:
        counts[j["status"]] = counts.get(j["status"], 0) + 1
    return {
        "id": b["id"], "name": b.get("name") or "批量任务", "type": b.get("type"),
        "recipe_id": b.get("recipe_id"), "recipe_name": b.get("recipe_name"), "recipe_version": b.get("recipe_version"),
        "config": parse_json_str(b.get("config_json")), "created_at": b.get("created_at"),
        "total": len(jobs), "counts": counts, "jobs": [_job_with_book(j) for j in jobs],
    }


@app.get("/api/batches")
def list_batches(limit: int = 8):
    bs = db.rows("Select * From batches Order By created_at Desc Limit ?", (max(1, min(limit, 30)),))
    return {"batches": [_batch_public(b) for b in bs]}


@app.post("/api/batches/{batch_id}/cancel")
def batch_cancel(batch_id: str):
    b = db.row("Select * From batches Where id=?", (batch_id,))
    if not b:
        raise HTTPException(status_code=404, detail={"code": "BATCH_NOT_FOUND", "message": "批次不存在"})
    jobs = db.rows("Select id, status From jobs Where batch_id=? And status IN ('queued','running')", (batch_id,))
    n = 0
    for j in jobs:
        if manager.cancel(j["id"]):
            n += 1
    return {"ok": True, "canceled": n, "batch": _batch_public(b)}


@app.post("/api/batches/{batch_id}/retry-failed")
def batch_retry_failed(batch_id: str):
    b = db.row("Select * From batches Where id=?", (batch_id,))
    if not b:
        raise HTTPException(status_code=404, detail={"code": "BATCH_NOT_FOUND", "message": "批次不存在"})
    jobs = db.rows("Select * From jobs Where batch_id=? And status IN ('failed','canceled','interrupted') Order By created_at Asc, rowid Asc", (batch_id,))
    submitted, skipped = [], []
    for j in jobs:
        b2 = db.row("Select * From books Where id=?", (j["book_id"],))
        if not b2:
            skipped.append({"book_id": j["book_id"], "title": None, "reason": "图书不存在"})
            continue
        try:
            nj = manager.submit(j["book_id"], j["type"], json.loads(j["params_json"] or "{}"), batch_id=batch_id)
            submitted.append({"book_id": j["book_id"], "title": b2["title"], "job_id": nj["id"]})
        except RuntimeError as e:
            skipped.append({"book_id": j["book_id"], "title": b2["title"], "reason": str(e)})
    return {"batch": _batch_public(b), "submitted": submitted, "skipped": skipped}


@app.get("/api/jobs/{job_id}/log")
def job_log(job_id: str, offset: int = 0):
    j = get_job_or_404(job_id)
    p = Path(j["log_path"])
    if not p.exists():
        return {"offset": 0, "text": "", "status": j["status"]}
    with open(p, "rb") as f:
        f.seek(max(0, offset))
        data = f.read()
    return {"offset": offset + len(data), "text": data.decode("utf-8", "replace"), "status": j["status"]}


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: str):
    j0 = get_job_or_404(job_id)
    log_path = Path(j0["log_path"])

    async def gen():
        offset = 0
        last_ping = time.time()
        while True:
            j = db.row("Select * From jobs Where id=?", (job_id,))
            if not j:
                break
            # 日志增量（只发完整行）
            if log_path.exists():
                size = log_path.stat().st_size
                if size > offset:
                    with open(log_path, "rb") as f:
                        f.seek(offset)
                        data = f.read(size - offset)
                    cut = data.rfind(b"\n")
                    if cut >= 0:
                        chunk = data[: cut + 1]
                        offset += len(chunk)
                        lines = chunk.decode("utf-8", "replace").splitlines()
                        if lines:
                            yield _sse("log", {"lines": lines})
            yield _sse("progress", job_public(j))
            if j["status"] in TERMINAL:
                yield _sse("done", {"status": j["status"]})
                break
            if time.time() - last_ping > 15:
                yield ": ping\n\n"
                last_ping = time.time()
            await asyncio.sleep(0.5)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------- files / preview / quality / md

ARTIFACTS = {
    "original_pdf": ("source", None),
    "output_pdf": ("out", "{slug}.pdf"),
    "middle_json": ("merged_or_whole", "middle_json.json"),
    "md": ("md", None),
    "quality_md": ("file", "quality-report.md"),
    "checklist": ("file", "抽检清单.md"),
    "ai_review_md": ("file", "quality.ai-review.md"),
    "ai_formula_md": ("file", "_build/latex-warnings.ai.md"),
}


def _artifact_path(b: dict, artifact: str) -> tuple[Path | None, str | None]:
    bd = config.OUTPUT_DIR / b["slug"]
    if artifact == "original_pdf":
        return config.resolve_source(b["source_path"]), b["filename"]
    if artifact == "output_pdf":
        return bd / f"{b['slug']}.pdf", f"{b['slug']}.pdf"
    if artifact == "middle_json":
        p = bd / "merged" / "middle_json.json"
        if not p.exists():
            p = bd / "middle_json.json"
        return p, "middle_json.json"
    if artifact == "md":
        p = bd / f"{b['slug']}.md"
        if not p.exists():
            p = bd / "merged" / "markdown-合并.md"
        return p, "book.md"
    if artifact == "quality_md":
        return bd / "quality-report.md", "quality-report.md"
    if artifact == "checklist":
        return bd / "抽检清单.md", "抽检清单.md"
    if artifact in ARTIFACTS and ARTIFACTS[artifact][0] == "file":
        name = ARTIFACTS[artifact][1]
        return bd / name, Path(name).name
    return None, None


@app.get("/api/books/{book_id}/files")
def list_files(book_id: str):
    b = get_book_or_404(book_id)
    out = []
    for art in ARTIFACTS:
        p, name = _artifact_path(b, art)
        if p and p.exists():
            out.append({"artifact": art, "name": name, "bytes": p.stat().st_size,
                        "mtime": p.stat().st_mtime, "url": f"/api/books/{book_id}/files/{art}",
                        "path": _rel_display(p), "abs": os.path.normpath(str(p))})
    jobs = db.rows("Select id, type, status, log_path, created_at From jobs Where book_id=? Order By created_at Desc Limit 10", (book_id,))
    for j in jobs:
        lp = Path(j["log_path"])
        if lp.exists():
            out.append({"artifact": f"log:{j['id']}", "name": f"{j['type']}-{j['id']}.log",
                        "bytes": lp.stat().st_size, "mtime": lp.stat().st_mtime,
                        "url": f"/api/books/{book_id}/files/log:{j['id']}",
                        "path": _rel_display(lp), "abs": os.path.normpath(str(lp))})
    return out


def _reveal_in_os(p: Path) -> str | None:
    """在系统文件管理器里定位文件（Windows 资源管理器选中该文件；目录则直接打开）。返回错误信息或 None。"""
    try:
        if os.name == "nt":
            if p.is_dir():
                subprocess.Popen(f'explorer "{p}"')
            else:
                subprocess.Popen(f'explorer /select,"{p}"')
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(p)] if p.is_file() else ["open", str(p)])
        else:
            subprocess.Popen(["xdg-open", str(p.parent if p.is_file() else p)])
        return None
    except Exception as e:  # noqa: BLE001
        return str(e)


def _norm(p: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(p)))


@app.post("/api/books/{book_id}/reveal")
def reveal_book_path(book_id: str, body: dict):
    """在文件管理器中定位：target=source|output|origin，或传 path（必须是该书已知的文件/日志/目录之一）。"""
    b = get_book_or_404(book_id)
    bd = config.OUTPUT_DIR / b["slug"]
    target = str(body.get("target") or "").strip()
    raw_path = str(body.get("path") or "").strip()
    if not target and not raw_path:
        target = "source"
    chosen: Path | None = None
    if raw_path:
        allowed: dict[str, Path] = {_norm(bd): bd, _norm(config.resolve_source(b["source_path"])): config.resolve_source(b["source_path"]),
                                    _norm(config.INPUT_DIR / b["slug"]): config.INPUT_DIR / b["slug"]}
        if b.get("origin_path"):
            allowed[_norm(b["origin_path"])] = Path(b["origin_path"])
        for art in ARTIFACTS:
            p, _ = _artifact_path(b, art)
            if p:
                allowed[_norm(p)] = p
        for j in db.rows("Select log_path From jobs Where book_id=?", (book_id,)):
            if j.get("log_path"):
                allowed[_norm(j["log_path"])] = Path(j["log_path"])
        chosen = allowed.get(_norm(raw_path))
        if chosen is None:
            raise HTTPException(status_code=400, detail={"code": "BAD_PATH", "message": "该路径不属于当前图书的已知文件"})
    elif target == "source":
        chosen = config.resolve_source(b["source_path"])
    elif target == "output":
        chosen = bd
    elif target == "origin":
        if not b.get("origin_path"):
            raise HTTPException(status_code=404, detail={"code": "NO_ORIGIN", "message": "这本书不是从文件夹导入的，没有原文件位置"})
        chosen = Path(b["origin_path"])
    else:
        raise HTTPException(status_code=400, detail={"code": "BAD_TARGET", "message": "target 只能是 source / output / origin"})
    if not chosen.exists():
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": f"文件或目录不存在（可能尚未生成）：{chosen}"})
    err = _reveal_in_os(chosen)
    if err:
        raise HTTPException(status_code=500, detail={"code": "REVEAL_FAILED", "message": f"无法打开文件管理器：{err}"})
    return {"ok": True, "path": os.path.normpath(str(chosen))}


@app.get("/api/books/{book_id}/files/{artifact}")
def download_file(book_id: str, artifact: str):
    b = get_book_or_404(book_id)
    if artifact.startswith("log:"):
        jid = artifact[4:]
        j = db.row("Select * From jobs Where id=? And book_id=?", (jid, book_id))
        if not j or not Path(j["log_path"]).exists():
            raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "日志不存在"})
        return FileResponse(j["log_path"], filename=f"{j['type']}-{jid}.log", media_type="text/plain; charset=utf-8")
    p, name = _artifact_path(b, artifact)
    if not p or not p.exists():
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": f"产物不存在：{artifact}"})
    media = "application/pdf" if artifact == "original_pdf" or artifact == "output_pdf" else "application/octet-stream"
    if artifact == "md":
        media = "text/markdown; charset=utf-8"
    return FileResponse(p, filename=name or p.name, media_type=media)


@app.get("/api/books/{book_id}/preview/meta")
def preview_meta(book_id: str):
    b = get_book_or_404(book_id)
    bd = config.OUTPUT_DIR / b["slug"]
    src = config.resolve_source(b["source_path"])
    out = bd / f"{b['slug']}.pdf"
    sp, spt = pdf_pages(src)
    op, opt = pdf_pages(out)
    return {
        "source": {"available": src.exists(), "pages": sp or b["pages"], "page_pt": spt or ([b["page_w_pt"], b["page_h_pt"]] if b["page_w_pt"] else None)},
        "output": {"available": out.exists(), "pages": op, "page_pt": opt},
    }


@app.get("/api/books/{book_id}/preview/{which}/pages/{n}")
def preview_page(book_id: str, which: str, n: int, w: int = Query(420, ge=80, le=1600)):
    b = get_book_or_404(book_id)
    bd = config.OUTPUT_DIR / b["slug"]
    if which == "source":
        pdf = config.resolve_source(b["source_path"])
    elif which == "output":
        pdf = bd / f"{b['slug']}.pdf"
    else:
        raise HTTPException(status_code=400, detail={"code": "BAD_WHICH", "message": "which 只能是 source 或 output"})
    if not pdf.exists():
        raise HTTPException(status_code=404, detail={"code": "NO_PDF", "message": "PDF 不存在"})
    total, _ = pdf_pages(pdf)
    if not total or n < 1 or n > total:
        raise HTTPException(status_code=404, detail={"code": "PAGE_OUT_OF_RANGE", "message": f"页码超出范围（1–{total}）"})
    cache_dir = config.THUMB_DIR / book_id
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache = cache_dir / f"{which}-{w}-{n}-{pdf.stat().st_mtime_ns}.webp"
    if not cache.exists():
        with _thumb_lock:
            if not cache.exists():
                import pypdfium2 as pdfium

                doc = pdfium.PdfDocument(str(pdf))
                try:
                    page = doc[n - 1]
                    width, _h = page.get_size()
                    scale = max(0.05, min(8.0, w / max(width, 1)))
                    bitmap = page.render(scale=scale)
                    img = bitmap.to_pil().convert("RGB")
                    img.save(cache, "WEBP", quality=80, method=4)
                    bitmap.close()
                    page.close()
                finally:
                    doc.close()
                # 清理同页旧版本（PDF 重新生成后 mtime 变化，旧缓存不再可用，避免缩略图目录无限膨胀）
                for old in cache_dir.glob(f"{which}-{w}-{n}-*.webp"):
                    if old != cache:
                        old.unlink(missing_ok=True)
    return FileResponse(cache, media_type="image/webp", headers={"Cache-Control": "public, max-age=3600"})


@app.get("/api/books/{book_id}/quality")
def book_quality(book_id: str):
    b = get_book_or_404(book_id)
    q = quality_info(config.OUTPUT_DIR / b["slug"])
    q["checklist_available"] = (config.OUTPUT_DIR / b["slug"] / "抽检清单.md").exists()
    return q


@app.get("/api/books/{book_id}/md")
def book_md(book_id: str):
    b = get_book_or_404(book_id)
    p, _ = _artifact_path(b, "md")
    if not p or not p.exists():
        raise HTTPException(status_code=404, detail={"code": "NO_MD", "message": "还没有 Markdown 产物"})
    return {"name": p.name, "chars": p.stat().st_size, "text": p.read_text(encoding="utf-8", errors="replace")}


# ---------------------------------------------------------------- 配方（docs/14）

@app.get("/api/recipes")
def recipes_list():
    return recipes.list_recipes()


@app.post("/api/recipes")
def recipes_create(body: dict):
    body = body or {}
    name = str(body.get("name") or "").strip()
    try:
        if body.get("book_id"):
            b = get_book_or_404(str(body["book_id"]))
            pp = config.OUTPUT_DIR / b["slug"] / "plan.json"
            plan = read_json(pp) or {}
            if not plan:
                raise HTTPException(status_code=400, detail={"code": "NO_PLAN", "message": "这本书还没有方案，无法存为配方"})
            rinfo = recipes.book_recipe_info(b)
            if not rinfo["is_self"]:
                r = recipes.get_recipe(rinfo["id"]) if rinfo["id"] else None
                if r:
                    plan = recipes.apply_plan_fields(plan, r["config"])
            cfg = recipes.config_from_plan(plan, rules=None, ai_patch=bool((body.get("ai_patch")) or False))
            rid = body.get("id") or None
            d = recipes.save_recipe(name or f"{b['title']} 配方", str(body.get("description") or ""), cfg, rid=rid)
            return {"recipe": d, **recipes.list_recipes()}
        cfg = body.get("config") if isinstance(body.get("config"), dict) else {}
        d = recipes.save_recipe(name, str(body.get("description") or ""), cfg, rid=body.get("id") or None)
        return {"recipe": d, **recipes.list_recipes()}
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"code": "RECIPE_INVALID", "message": str(e)})


@app.put("/api/recipes/{recipe_id}")
def recipes_update(recipe_id: str, body: dict):
    if not recipes.get_recipe(recipe_id):
        raise HTTPException(status_code=404, detail={"code": "RECIPE_NOT_FOUND", "message": "配方不存在"})
    body = body or {}
    cur = recipes.get_recipe(recipe_id) or {}
    name = str(body.get("name") or cur["name"])
    desc = body.get("description") if "description" in body else cur.get("description")
    cfg = body.get("config") if isinstance(body.get("config"), dict) else cur["config"]
    try:
        d = recipes.save_recipe(name, str(desc or ""), cfg, rid=recipe_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"code": "RECIPE_INVALID", "message": str(e)})
    return {"recipe": d, **recipes.list_recipes()}


@app.delete("/api/recipes/{recipe_id}")
def recipes_delete(recipe_id: str):
    try:
        ok = recipes.delete_recipe(recipe_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"code": "RECIPE_DEFAULT", "message": str(e)})
    if not ok:
        raise HTTPException(status_code=404, detail={"code": "RECIPE_NOT_FOUND", "message": "配方不存在"})
    return {"ok": True, **recipes.list_recipes()}


@app.post("/api/recipes/{recipe_id}/default")
def recipes_set_default(recipe_id: str):
    try:
        return recipes.set_default(recipe_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"code": "RECIPE_INVALID", "message": str(e)})


@app.post("/api/recipes/{recipe_id}/apply")
def recipes_apply(recipe_id: str, body: dict):
    if not recipes.get_recipe(recipe_id):
        raise HTTPException(status_code=404, detail={"code": "RECIPE_NOT_FOUND", "message": "配方不存在"})
    ids = (body or {}).get("book_ids") or []
    r = recipes.get_recipe(recipe_id) or {}
    applied = []
    for bid in ids:
        b = db.row("Select * From books Where id=?", (bid,))
        if not b:
            continue
        if manager.active_job_for_book(bid):
            continue
        db.run("Update books Set recipe_id=?, updated_at=? Where id=?", (recipe_id, db.now(), bid))
        pp = config.OUTPUT_DIR / b["slug"] / "plan.json"
        if pp.exists():
            try:
                plan = json.loads(pp.read_text(encoding="utf-8"))
                plan = recipes.apply_plan_fields(plan, r.get("config") or {})
                pp.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                pass
        applied.append({"book_id": bid, "title": b["title"]})
    return {"ok": True, "applied": applied, "recipe": r}


@app.post("/api/books/{book_id}/follow-recipe")
def book_follow_recipe(book_id: str, body: dict):
    """recipe_id: null/空 = 跟随默认配方；其他 = 跟随指定配方。"""
    b = get_book_or_404(book_id)
    if manager.active_job_for_book(book_id):
        raise HTTPException(status_code=409, detail={"code": "BUSY", "message": "任务运行中，暂不能修改配置"})
    rid = (body or {}).get("recipe_id") or None
    if rid:
        r = recipes.get_recipe(str(rid))
        if not r:
            raise HTTPException(status_code=404, detail={"code": "RECIPE_NOT_FOUND", "message": "配方不存在"})
    else:
        r = recipes.default_recipe()
    db.run("Update books Set recipe_id=?, updated_at=? Where id=?", (str(rid) if rid else None, db.now(), book_id))
    pp = config.OUTPUT_DIR / b["slug"] / "plan.json"
    if r and pp.exists():
        try:
            plan = json.loads(pp.read_text(encoding="utf-8"))
            plan = recipes.apply_plan_fields(plan, r["config"])
            pp.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
    return book_detail(get_book_or_404(book_id))


# ---------------------------------------------------------------- static SPA

WEB_DIST = config.ROOT / "web" / "dist"
if WEB_DIST.exists():
    assets = WEB_DIST / "assets"
    if assets.exists():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

    @app.get("/{full_path:path}")
    def spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404)
        f = WEB_DIST / full_path
        if full_path and f.is_file():
            return FileResponse(f)
        # index.html 不缓存，保证前端更新后刷新即可拿到新的带哈希资源
        return FileResponse(WEB_DIST / "index.html", headers={"Cache-Control": "no-cache"})


@app.on_event("startup")
def _startup():
    config.ensure_dirs()
    db.init_db()
    try:
        config.refresh_dirs()   # 应用系统设置里的自定义 input / output 目录
        config.ensure_dirs()
    except Exception as e:  # noqa: BLE001
        print(f"[storage] refresh dirs failed: {e}")
    try:
        recipes.ensure_seed()
    except Exception as e:  # noqa: BLE001
        print(f"[recipes] seed failed: {e}")
    manager.start()