# -*- coding: utf-8 -*-
"""文本替换 / 删除规则：配置一次（系统设置 → settings.text_rules），每次排版（preserve / reflow）自动应用。

规则结构（JSON 数组，按顺序执行）：
  {
    "find":    "要查找的内容",           # replace / drop 模式为普通字符串；regex 模式为正则表达式
    "replace": "替换成（可为空 = 删除这段文字）",   # 仅 replace / regex 模式使用
    "mode":    "replace" | "regex" | "drop",
    "enabled": true
  }

  - replace：普通子串替换；replace 留空即删除这段文字；
  - regex  ：正则替换（Python re 语法），replace 留空即删除匹配段；
  - drop   ：整块 / 整行删除——保真版式下命中该规则的文字块整块不输出（比如斜向微信水印、
             页脚广告行）；重排版式下删除命中的整行。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

MODES = ("replace", "regex", "drop")


def normalize(rules) -> tuple[list[dict], list[str]]:
    """校验并规范化规则列表，返回 (clean_rules, errors)。"""
    errs: list[str] = []
    out: list[dict] = []
    if rules is None:
        return out, errs
    if not isinstance(rules, list):
        return out, ["text_rules 必须是规则数组"]
    for i, r in enumerate(rules, 1):
        if not isinstance(r, dict):
            errs.append(f"第 {i} 条规则格式不对")
            continue
        find = str(r.get("find") or "")
        repl = str(r.get("replace") or "")
        mode = str(r.get("mode") or "replace")
        enabled = bool(r.get("enabled", True))
        if mode not in MODES:
            errs.append(f"第 {i} 条规则：mode 只能是 replace / regex / drop")
            continue
        if not find:
            if enabled:
                errs.append(f"第 {i} 条规则：「查找」不能为空")
            continue
        if mode == "regex":
            try:
                re.compile(find)
            except re.error as e:
                errs.append(f"第 {i} 条规则：正则表达式无效（{e}）")
                continue
        out.append({"find": find, "replace": repl, "mode": mode, "enabled": enabled})
    return out, errs


def load_rules() -> list[dict]:
    """读取系统设置里保存的全局文本规则。"""
    try:
        from . import db
        raw = db.get_setting("text_rules", "[]")
        rules = json.loads(raw) if isinstance(raw, str) else (raw or [])
    except Exception:
        return []
    clean, _ = normalize(rules)
    return [r for r in clean if r.get("enabled", True)]


def _drop_hit(find: str, text: str) -> bool:
    try:
        return re.search(find, text) is not None
    except re.error:
        return find in text


def apply_to_text(text: str, rules: list[dict]) -> tuple[str | None, list[str]]:
    """对一段文字应用规则。返回 (新文字；None 表示整块删除, 命中的规则说明列表)。"""
    if not text or not rules:
        return text, []
    cur = text
    hits: list[str] = []
    for r in rules:
        find, repl, mode = r.get("find", ""), r.get("replace", ""), r.get("mode", "replace")
        if not find:
            continue
        if mode == "drop":
            if _drop_hit(find, cur):
                hits.append(f"drop:{find}")
                return None, hits
        elif mode == "regex":
            new = re.sub(find, repl, cur)
            if new != cur:
                hits.append(f"regex:{find}")
                cur = new
        else:  # replace
            if find in cur:
                cur = cur.replace(find, repl)
                hits.append(f"replace:{find}")
    cur = cur.strip()
    if not cur:
        return None, hits
    return cur, hits


def apply_to_markdown(md_path: Path, rules: list[dict], log_path: Path | None = None) -> tuple[int, int]:
    """重排版式：对 Markdown 按行应用规则（drop = 删除命中的整行）。返回 (改动行数, 删除行数)。"""
    if not rules or not md_path.exists():
        return 0, 0
    raw = md_path.read_text(encoding="utf-8")
    lines = raw.splitlines(keepends=False)
    out: list[str] = []
    changed = 0
    dropped = 0
    for ln in lines:
        cur = ln
        dead = False
        for r in rules:
            find, repl, mode = r.get("find", ""), r.get("replace", ""), r.get("mode", "replace")
            if not find:
                continue
            if mode == "drop":
                if _drop_hit(find, cur):
                    dead = True
                    break
            elif mode == "regex":
                cur = re.sub(find, repl, cur)
            else:
                cur = cur.replace(find, repl)
        if dead:
            dropped += 1
            continue
        if cur != ln:
            changed += 1
        out.append(cur)
    if changed or dropped:
        md_path.write_text("\n".join(out) + "\n", encoding="utf-8")
    if log_path is not None and (changed or dropped):
        with open(log_path, "a", encoding="utf-8") as lf:
            lf.write(f"[build] 文本规则：Markdown 改动 {changed} 行，整行删除 {dropped} 行\n")
    return changed, dropped