# -*- coding: utf-8 -*-
"""BookForge 全局路径与运行时配置。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
UPLOAD_TMP = DATA_DIR / "uploads"
THUMB_DIR = DATA_DIR / "thumbs"
RUNTIME_DIR = DATA_DIR / "runtime"
DB_PATH = DATA_DIR / "bookforge.db"
LOG_DIR = ROOT / "logs" / "jobs"
DEFAULT_INPUT_DIR = ROOT / "input"
DEFAULT_OUTPUT_DIR = ROOT / "output"
# 可在系统设置里改（存 settings 表的 input_dir / output_dir；空 = 用项目内默认目录）
INPUT_DIR = DEFAULT_INPUT_DIR
OUTPUT_DIR = DEFAULT_OUTPUT_DIR
TMP_DIR = ROOT / ".tmp"
SCRIPTS_DIR = ROOT / "scripts"
CONFIG_DIR = ROOT / "config"
MODELS_DIR = ROOT / "models" / "mineru"

VENV_PY = ROOT / ".venv" / "Scripts" / "python.exe"
PYTHON = str(VENV_PY) if VENV_PY.exists() else sys.executable

TYPST_CANDIDATES = [
    ROOT / "tools" / "typst" / "typst-x86_64-pc-windows-msvc" / "typst.exe",
]
MINERU_MODULE = "mineru.kit.main"
MINERU_CONFIG_PATH = RUNTIME_DIR / "mineru-config.yaml"

MAX_UPLOAD_BYTES = 1024 * 1024 * 1024  # 1 GB


def _setting_dir(key: str) -> str:
    """读 settings 表里的目录设置；库还没建好/读取失败时返回空串（走默认）。"""
    try:
        from . import db
        v = db.get_setting(key, "") or ""
        return str(v).strip()
    except Exception:
        return ""


def refresh_dirs() -> tuple[Path, Path]:
    """按 settings 里的 input_dir / output_dir 刷新 INPUT_DIR / OUTPUT_DIR（空 = 默认）。"""
    global INPUT_DIR, OUTPUT_DIR
    iv = _setting_dir("input_dir")
    ov = _setting_dir("output_dir")
    INPUT_DIR = Path(iv).expanduser() if iv else DEFAULT_INPUT_DIR
    OUTPUT_DIR = Path(ov).expanduser() if ov else DEFAULT_OUTPUT_DIR
    return INPUT_DIR, OUTPUT_DIR


def resolve_source(source_path: str | None) -> Path:
    """books.source_path → 绝对路径：绝对路径直接用；相对路径按项目根解析（兼容旧数据）。"""
    p = Path(str(source_path or ""))
    return p if p.is_absolute() else ROOT / p


def source_for_store(p: Path) -> str:
    """入库用：位于项目根内仍存相对路径（兼容旧数据与迁移），项目外存绝对路径。"""
    try:
        return p.resolve().relative_to(ROOT).as_posix()
    except Exception:
        return str(p)


def ensure_dirs() -> None:
    for d in (DATA_DIR, UPLOAD_TMP, THUMB_DIR, RUNTIME_DIR, LOG_DIR, INPUT_DIR, OUTPUT_DIR, TMP_DIR):
        d.mkdir(parents=True, exist_ok=True)


def find_typst() -> str | None:
    import shutil

    for p in TYPST_CANDIDATES:
        if p.exists():
            return str(p)
    return shutil.which("typst")


def find_soffice() -> str | None:
    """定位 LibreOffice（用于把 Word 文档转成 PDF）。可用环境变量 SOFFICE_PATH 覆盖。"""
    import shutil

    env = os.environ.get("SOFFICE_PATH", "").strip()
    cands = [Path(env)] if env else []
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
        cands.append(Path(base) / "LibreOffice" / "program" / "soffice.exe")
    for p in cands:
        if p.exists():
            return str(p)
    return shutil.which("soffice") or shutil.which("libreoffice")


def find_pandoc() -> str | None:
    import shutil

    env_p = os.environ.get("PANDOC_PATH", "").strip()
    if env_p and Path(env_p).exists():
        return env_p
    cands = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Pandoc" / "pandoc.exe",
        Path(r"C:\Program Files\Pandoc\pandoc.exe"),
    ]
    for p in cands:
        if p.exists():
            return str(p)
    return shutil.which("pandoc")


def write_mineru_config() -> Path:
    """生成服务专用的 MinerU 配置文件（不改用户主目录的 ~/.mineru/config.yaml）。"""
    ensure_dirs()
    content = (
        "model:\n"
        f"  base_dir: '{(MODELS_DIR).as_posix()}'\n"
        "  source: modelscope\n"
        "  small_backend: auto\n"
        "  onnx_device: auto\n"
        "  vlm:\n"
        "    engine: llama-cpp\n"
    )
    MINERU_CONFIG_PATH.write_text(content, encoding="utf-8")
    return MINERU_CONFIG_PATH


def base_env() -> dict[str, str]:
    """子进程共用环境：把缓存/模型/编码都指到项目内。"""
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PDF2BOOK_ROOT"] = str(ROOT)
    env["UV_CACHE_DIR"] = str(ROOT / ".cache" / "uv")
    env["PIP_CACHE_DIR"] = str(ROOT / ".cache" / "pip")
    env["HF_HOME"] = str(ROOT / "models" / "hf")
    env["HF_HUB_CACHE"] = str(ROOT / "models" / "hf" / "hub")
    env["MODELSCOPE_CACHE"] = str(ROOT / "models" / "modelscope")
    env["MINERU_MODEL_SOURCE"] = "modelscope"
    env["TEMP"] = str(TMP_DIR)
    env["TMP"] = str(TMP_DIR)
    if MINERU_CONFIG_PATH.exists():
        env["MINERU_CONFIG"] = str(MINERU_CONFIG_PATH)
    return env