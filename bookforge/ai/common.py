# -*- coding: utf-8 -*-
"""AI 任务公共小工具。"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


def log(log_path: Path | None, msg: str) -> None:
    if log_path is None:
        return
    try:
        with open(log_path, "a", encoding="utf-8", errors="replace") as f:
            f.write(msg.rstrip("\n") + "\n")
    except Exception:
        pass


def read_json(p: Path, default: Any = None) -> Any:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(p: Path, obj: Any) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def clip(s: Any, n: int) -> str:
    t = str(s or "")
    return t if len(t) <= n else t[:n] + "…"


def as_list(raw: dict, *keys: str) -> list:
    for k in keys:
        v = raw.get(k)
        if isinstance(v, list):
            return v
    return []


def as_strs(v: Any, max_n: int = 8, max_len: int = 300) -> list[str]:
    out: list[str] = []
    if isinstance(v, list):
        for x in v:
            if x is None:
                continue
            s = clip(x, max_len).strip()
            if s:
                out.append(s)
            if len(out) >= max_n:
                break
    return out


def as_float(v: Any, default: float = 0.0) -> float:
    try:
        f = float(v)
        if f != f:  # NaN
            return default
        return max(0.0, min(1.0, f))
    except Exception:
        return default


def find_markdown(book_dir: Path, slug: str) -> Path | None:
    """与 rules_suggest.find_markdown 相同：优先合并 Markdown，其次书名顶层 md。"""
    cands = [book_dir / "merged" / "markdown-合并.md", book_dir / f"{slug}.md"]
    for p in cands:
        if p.exists() and p.stat().st_size > 0:
            return p
    top = [m for m in sorted(book_dir.glob("*.md"))
           if not m.name.startswith("quality-report") and not m.name.startswith("ai-")]
    return top[0] if top else None


_SAN_PATH = re.compile(r"[A-Za-z]:\\[^\s\"'<>|]+|/(?:home|Users|root)/[^\s\"'<>|]+")


def sanitize_paths(text: str, root: Path | None = None) -> str:
    t = text or ""
    if root is not None:
        try:
            t = t.replace(str(root), "<ROOT>").replace(str(root).replace("\\", "/"), "<ROOT>")
        except Exception:
            pass
    return _SAN_PATH.sub("<本地路径>", t)