# -*- coding: utf-8 -*-
"""版式外观配置（重排流式 reflow 用）：页眉 / 页脚 / 水印 / 主题色 / 封面 / 目录 / 尾页。

所有字段都存在 plan.json 里，均为可选；不在 plan 里时使用下面的默认值。
"""
from __future__ import annotations

import re
from pathlib import Path

THEMES: dict[str, dict[str, str]] = {
    "blue": {"name": "天蓝", "accent": "#0369A1", "soft": "#E0F2FE", "dark": "#0C4A6E", "mid": "#0EA5E9", "bright": "#38BDF8", "pale": "#7DD3FC", "pale_text": "#BAE6FD"},
    "green": {"name": "墨绿", "accent": "#047857", "soft": "#D1FAE5", "dark": "#064E3B", "mid": "#10B981", "bright": "#34D399", "pale": "#6EE7B7", "pale_text": "#A7F3D0"},
    "red": {"name": "暗红", "accent": "#B91C1C", "soft": "#FEE2E2", "dark": "#7F1D1D", "mid": "#DC2626", "bright": "#F87171", "pale": "#FCA5A5", "pale_text": "#FECACA"},
    "mono": {"name": "黑白", "accent": "#334155", "soft": "#E2E8F0", "dark": "#0F172A", "mid": "#475569", "bright": "#64748B", "pale": "#94A3B8", "pale_text": "#CBD5E1"},
}

DEFAULT_HEADER = {"enabled": False, "left": "", "right": "BOOKFORGE · 数字重建版"}
DEFAULT_FOOTER = {"enabled": True, "left": "", "center": "— {page} —", "right": ""}
DEFAULT_WATERMARK = {"enabled": False, "text": "", "style": "diag", "strength": "light"}
DEFAULT_COVER = {
    "enabled": True, "style": "color", "title": "", "subtitle": "", "author": "", "publisher": "",
    "badge": "BOOKFORGE · 数字重建版",
    "note": "本版按原书内容重新排版，文字可检索、可复制，公式为可编辑的数学排版，插图已独立裁切成图；\n版面、分页与页码均与原书不同，原书影像请以原件为准。",
}
DEFAULT_TOC = {"enabled": True, "title": "目　录", "depth": 3}
DEFAULT_BACK = {"kind": "none", "title": "", "text": ""}

WM_STRENGTH = {"light": 0.06, "medium": 0.12, "strong": 0.20}
WM_STYLES = ("diag", "center")
BACK_KINDS = ("none", "blank", "card", "end")
COVER_STYLES = ("color", "image")


def _s(v, n: int) -> str:
    return str(v if v is not None else "")[:n]


def _b(v, default: bool) -> bool:
    return default if v is None else bool(v)


def normalize_key(k: str, v) -> dict | str:
    """校验并规范化单个版式配置项；不合法抛 ValueError（中文原因）。"""
    if k == "header":
        if not isinstance(v, dict):
            raise ValueError("header 必须是对象")
        return {"enabled": _b(v.get("enabled"), DEFAULT_HEADER["enabled"]), "left": _s(v.get("left"), 80),
                "right": _s(v.get("right") if v.get("right") is not None else DEFAULT_HEADER["right"], 80)}
    if k == "footer":
        if not isinstance(v, dict):
            raise ValueError("footer 必须是对象")
        return {"enabled": _b(v.get("enabled"), True), "left": _s(v.get("left"), 80),
                "center": _s(v.get("center") if v.get("center") is not None else DEFAULT_FOOTER["center"], 80),
                "right": _s(v.get("right"), 80)}
    if k == "watermark":
        if not isinstance(v, dict):
            raise ValueError("watermark 必须是对象")
        st = str(v.get("style") or "diag")
        sg = str(v.get("strength") or "light")
        return {"enabled": bool(v.get("enabled", False)), "text": _s(v.get("text"), 40),
                "style": st if st in WM_STYLES else "diag", "strength": sg if sg in WM_STRENGTH else "light"}
    if k == "theme":
        return v if v in THEMES else "blue"
    if k == "cover":
        if not isinstance(v, dict):
            raise ValueError("cover 必须是对象")
        st = str(v.get("style") or "color")
        out = {"enabled": _b(v.get("enabled"), True), "style": st if st in COVER_STYLES else "color"}
        out["title"] = _s(v.get("title"), 60)
        out["subtitle"] = _s(v.get("subtitle"), 80)
        out["author"] = _s(v.get("author"), 60)
        out["publisher"] = _s(v.get("publisher"), 60)
        out["badge"] = _s(v.get("badge") if v.get("badge") is not None else DEFAULT_COVER["badge"], 60)
        out["note"] = _s(v.get("note") if v.get("note") is not None else DEFAULT_COVER["note"], 400)
        return out
    if k == "toc":
        if not isinstance(v, dict):
            raise ValueError("toc 必须是对象")
        try:
            depth = int(v.get("depth") if v.get("depth") is not None else 3)
        except Exception:
            depth = 3
        return {"enabled": _b(v.get("enabled"), True), "title": _s(v.get("title") if v.get("title") is not None else DEFAULT_TOC["title"], 30),
                "depth": max(1, min(3, depth))}
    if k == "back":
        if not isinstance(v, dict):
            raise ValueError("back 必须是对象")
        kind = str(v.get("kind") or "none")
        return {"kind": kind if kind in BACK_KINDS else "none", "title": _s(v.get("title"), 40), "text": _s(v.get("text"), 400)}
    raise ValueError(f"未知版式配置项：{k}")


def effective(plan: dict | None) -> dict:
    """合并默认值，得到实际渲染用配置。"""
    plan = plan or {}
    out: dict = {}
    for k, default in (("header", DEFAULT_HEADER), ("footer", DEFAULT_FOOTER), ("watermark", DEFAULT_WATERMARK),
                       ("cover", DEFAULT_COVER), ("toc", DEFAULT_TOC), ("back", DEFAULT_BACK)):
        raw = plan.get(k)
        if not isinstance(raw, dict):
            out[k] = dict(default)
            continue
        try:
            out[k] = normalize_key(k, raw)
        except ValueError:
            out[k] = dict(default)
    out["theme"] = normalize_key("theme", plan.get("theme") or "blue")
    return out

# ============================================================================
#  Typst 渲染
# ============================================================================
def _esc(s: str) -> str:
    return re.sub(r"([\\_*#$@\[\]<>])", r"\\\1", str(s or ""))


def _footer_field(text: str) -> str:
    # 页脚文本 -> Typst 标记：{page} 当前页，{total} 总页数（正文页码）
    text = str(text or "")
    if not text:
        return ""
    parts = re.split(r"(\{page\}|\{total\})", text)
    out = []
    for part in parts:
        if part == "{page}":
            out.append("#context counter(page).display()")
        elif part == "{total}":
            out.append("#context str(counter(page).final().first())")
        else:
            out.append(_esc(part))
    return "".join(out)


def _lines_typst(text: str) -> str:
    lines = [ln for ln in str(text or "").replace("\r", "").split("\n")]
    return "#linebreak()".join(_esc(ln) for ln in lines)


def _cover_block(cfg: dict, theme: dict, title: str, build_dir, src_pdf, log) -> str:
    cv = cfg["cover"]
    if not cv["enabled"]:
        return ""
    if cv["style"] == "image":
        if src_pdf and Path(src_pdf).exists():
            try:
                import pypdfium2 as pdfium
                pdf = pdfium.PdfDocument(str(src_pdf))
                page = pdf[0]
                img = page.render(scale=2.0).to_pil().convert("RGB")
                img.save(build_dir / "cover.png", "PNG", optimize=True)
                try:
                    page.close()
                    pdf.close()
                except Exception:
                    pass
                with open(log, "a", encoding="utf-8") as lf:
                    lf.write("[build] 封面：原书第 1 页整页图\n")
                return ('#page(margin: 0pt, header: none, footer: none, numbering: none, background: none)[\n'
                        '  #image("cover.png", width: 100%, height: 100%, fit: "cover")\n]')
            except Exception as e:  # noqa: BLE001
                with open(log, "a", encoding="utf-8") as lf:
                    lf.write(f"[build] 封面图渲染失败（改用纯色版式）：{e}\n")
        else:
            with open(log, "a", encoding="utf-8") as lf:
                lf.write("[build] 找不到原书 PDF（封面改用纯色版式）\n")
    t_title = (cv.get("title") or "").strip() or title
    badge = (cv.get("badge") or "").strip()
    sub = (cv.get("subtitle") or "").strip()
    author = (cv.get("author") or "").strip()
    pub = (cv.get("publisher") or "").strip()
    note = (cv.get("note") or "").strip()
    head = []
    if badge:
        head.append(f'    #text(size: 8.5pt, fill: rgb("{theme["pale"]}"), tracking: 0.18em)[{_esc(badge)}]\n    #v(0.75cm)')
    else:
        head.append("    #v(0.2cm)")
    head.append(f'    #text(size: 25pt, weight: "bold", fill: white)[{_esc(t_title)}]')
    if sub:
        head.append(f'    #v(0.35cm)\n    #text(size: 13pt, fill: rgb("{theme["pale_text"]}"))[{_esc(sub)}]')
    head.append(f'    #v(0.75cm)\n    #line(length: 3.4cm, stroke: 2pt + rgb("{theme["bright"]}"))')
    if author:
        head.append(f'    #v(0.5cm)\n    #text(size: 11.5pt, fill: rgb("{theme["pale_text"]}"))[{_esc(author)}]')
    if pub:
        head.append(f'    #v(0.3cm)\n    #text(size: 9.5pt, fill: rgb("{theme["pale"]}"))[{_esc(pub)}]')
    note_t = ""
    if note:
        note_t = ('  #place(top + left, dx: 2.5cm, dy: 49%, box(width: 14.2cm)[\n'
                  '    #set text(font: font-head, size: 9.5pt, fill: c-muted)\n'
                  '    #line(length: 100%, stroke: 0.5pt + rgb("#E2E8F0"))\n'
                  '    #v(0.7em)\n'
                  f'    {_lines_typst(note)}\n  ])\n')
    return (
        '#page(margin: 0pt, header: none, footer: none, numbering: none, background: none)[\n'
        '  #set par(first-line-indent: 0em, justify: false, leading: 0.85em)\n'
        f'  #place(top + left, rect(width: 100%, height: 44%, fill: rgb("{theme["dark"]}"), stroke: none))\n'
        f'  #place(top + left, dx: 17.6cm, dy: -1.6cm, circle(radius: 2.3cm, fill: rgb("{theme["accent"]}"), stroke: none))\n'
        f'  #place(top + left, dx: 18.6cm, dy: 7.6cm, circle(radius: 1.5cm, fill: rgb("{theme["mid"]}"), stroke: none))\n'
        f'  #place(top + left, dx: 18.9cm, dy: 10.2cm, circle(radius: 0.45cm, fill: rgb("{theme["bright"]}"), stroke: none))\n'
        '  #place(top + left, dx: 2.5cm, dy: 3.6cm, box(width: 14.2cm)[\n'
        '    #set text(font: font-head)\n'
        + "\n".join(head) + '\n  ])\n'
        + note_t +
        f'  #place(bottom + left, rect(width: 100%, height: 0.6cm, fill: rgb("{theme["accent"]}"), stroke: none))\n'
        f'  #place(bottom + left, rect(width: 32%, height: 0.6cm, fill: rgb("{theme["bright"]}"), stroke: none))\n'
        ']'
    )


def _toc_block(cfg: dict) -> str:
    tc = cfg["toc"]
    if not tc["enabled"]:
        return ""
    t = (tc.get("title") or "").strip()
    head = ""
    if t:
        head = ('#v(0.6cm)\n#block(width: 100%)[\n  #set par(first-line-indent: 0em, justify: false)\n'
                f'  #text(size: 20pt, weight: "bold", fill: c-ink, font: font-head)[{_esc(t)}]\n'
                '  #v(0.45em)\n  #line(length: 100%, stroke: 1.1pt + c-accent)\n]\n#v(0.9cm)\n')
    return (
        '#pagebreak(weak: true)\n'
        '#set page(numbering: "i", header: if header-on { page-header } else { none })\n'
        '#counter(page).update(1)\n'
        + head +
        '#show outline.entry: set text(size: 10.5pt)\n'
        '#show outline.entry.where(level: 1): set text(size: 11pt, weight: "bold", fill: c-ink)\n'
        '#show outline.entry.where(level: 2): set text(fill: c-body)\n'
        '#show outline.entry.where(level: 3): set text(fill: c-muted)\n'
        '#set outline(indent: auto)\n'
        f'#outline(title: none, depth: {int(tc["depth"])})'
    )


def _back_block(cfg: dict, theme: dict) -> str:
    bk = cfg["back"]
    kind = bk.get("kind") or "none"
    if kind == "blank":
        return f'#page(margin: 0pt, header: none, footer: none, numbering: none, background: none, fill: rgb("{theme["dark"]}"))[]'
    if kind == "card":
        t = (bk.get("title") or "").strip()
        tx = (bk.get("text") or "").strip()
        inner = []
        if t:
            inner.append(f'      #text(size: 20pt, weight: "bold", fill: white)[{_esc(t)}]\n      #v(0.55cm)')
        inner.append(f'      #line(length: 30%, stroke: 1.5pt + rgb("{theme["bright"]}"))')
        if tx:
            inner.append(f'      #v(0.55cm)\n      #text(size: 10.5pt, fill: rgb("{theme["pale_text"]}"))[{_lines_typst(tx)}]')
        return (
            f'#page(header: none, footer: none, numbering: none, background: none, fill: rgb("{theme["dark"]}"))[\n'
            '  #place(center + horizon, box(width: 72%)[\n'
            '    #set par(first-line-indent: 0em, justify: false)\n'
            '    #set text(font: font-head)\n'
            '    #set align(center)\n'
            + "\n".join(inner) + '\n  ])\n]'
        )
    if kind == "end":
        return ('#page(header: none, footer: none, numbering: none, background: none)[\n'
                '  #place(center + horizon, text(size: 16pt, weight: "bold", font: font-head, fill: c-muted)[— 全书完 —])\n]')
    return ""


def render(tpl: str, title: str, cfg: dict, build_dir, src_pdf=None, log=None) -> str:
    # 把模板里的占位符替换为实际配置。cfg 来自 effective(plan)
    theme = THEMES.get(cfg.get("theme") or "blue", THEMES["blue"])
    hdr, ftr, wm = cfg["header"], cfg["footer"], cfg["watermark"]
    f_on = bool(ftr.get("enabled", True)) and any((ftr.get(k) or "").strip() for k in ("left", "center", "right"))
    wm_text = (wm.get("text") or "").strip()
    wm_on = bool(wm.get("enabled")) and bool(wm_text)
    cover = _cover_block(cfg, theme, title, build_dir, src_pdf, log)
    toc = _toc_block(cfg)
    back = _back_block(cfg, theme)
    body_break = "#pagebreak()" if (cover or toc) else ""
    out = (tpl.replace("（书名）", _esc(title))
              .replace("（页眉开关）", "true" if hdr.get("enabled") else "false")
              .replace("（页眉左）", _esc(hdr.get("left") or ""))
              .replace("（页眉右）", _esc(hdr.get("right") if hdr.get("right") is not None else DEFAULT_HEADER["right"]))
              .replace("（页脚开关）", "true" if f_on else "false")
              .replace("（页脚左）", _footer_field(ftr.get("left") or ""))
              .replace("（页脚中）", _footer_field(ftr.get("center") if f_on else ""))
              .replace("（页脚右）", _footer_field(ftr.get("right") or ""))
              .replace("（水印开关）", "true" if wm_on else "false")
              .replace("（水印文字）", _esc(wm_text))
              .replace("（水印样式）", wm.get("style") or "diag")
              .replace("（水印透明度）", str(WM_STRENGTH.get(wm.get("strength") or "light", 0.06)))
              .replace("（主题色）", theme["accent"])
              .replace("（主题浅底）", theme["soft"])
              .replace("（主题深色）", theme["dark"])
              .replace("（主题中色）", theme["mid"])
              .replace("（主题亮色）", theme["bright"])
              .replace("（主题淡色）", theme["pale"])
              .replace("（主题浅字）", theme["pale_text"]))
    # 块级占位符最后替换，避免其内容里含有其他占位符字样
    out = (out.replace("（封面块）", cover)
              .replace("（目录块）", toc)
              .replace("（正文分页）", body_break)
              .replace("（尾页块）", back))
    return out