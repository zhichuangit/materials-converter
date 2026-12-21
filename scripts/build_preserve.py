#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
保真排版：从 middle_json.json 直接生成"跟原书一样"的 Typst 文档。

和 md_from_json.py（重排，reflow）的区别：
  reflow    —— 重新设计版式：章另起页、标题分级、页眉页码丢掉，读起来比原书舒服，但页数、位置都变了。
  preserve  —— 按原书页面尺寸建页，每个内容块按它在原书里的归一化坐标落位；
               文字仍是可搜索的文字，公式仍是 LaTeX，图/表用裁切图；
               页眉、页码、脚注、留白全部保留 —— 视觉上接近原件，但文字可选可搜。

字体大小由块的 bbox 高度和文字长度反推（单行 → 直接取高度；多行 → 高度/行数），
中文按 1.0 字宽、西文按 0.5 字宽估算，迭代两次收敛。

用法：
    python scripts/build_preserve.py output\\某书\\middle_json.json \
        --page-pt 489.54,736.0 -o output\\某书\\_layout\\book.typ --images-dir images
然后：
    typst compile book.typ 某书.pdf
"""
from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

from md_from_json import block_text   # 复用同一套"块 → 文本/公式"提取规则
from latex2typst import convert, convert_inline
from normalize_math import normalize_latex, normalize_markdown

CJK = re.compile(r"[\u4e00-\u9fff]")
MATH_SPLIT = re.compile(r"((?<!\\)\$[^$]*?(?<!\\)\$)")

# Typst 内容块里的特殊字符
NEED_ESC = str.maketrans({c: "\\" + c for c in "\\_*#$@[]<>"})


def esc(text: str) -> str:
    return text.translate(NEED_ESC)


def rich(text: str) -> str:
    """把既含中文又含 $公式$ 的文本转成 Typst 内容；公式段走 LaTeX→Typst 转换，不转义。"""
    parts = MATH_SPLIT.split(text)
    out = []
    for i, p in enumerate(parts):
        if i % 2 == 1:            # 公式段：$...$ → 转成 Typst 数学
            out.append("$" + convert_inline(normalize_latex(p[1:-1])) + "$")
        else:
            out.append(esc(p))
    return "".join(out)


def cjk_ratio(text: str) -> float:
    letters = [c for c in text if c.strip()]
    if not letters:
        return 1.0
    return len(CJK.findall(text)) / len(letters)


def visual_len(text: str) -> float:
    """估算文本"宽度字数"：中文按 1 个字宽、西文按 0.5，公式按去掉命令后的 0.6。
    直接数 len() 会把 \\cdots、m_{i} 这种源码长度算进去，字号会被压得过小。"""
    total = 0.0
    parts = MATH_SPLIT.split(text)
    for i, p in enumerate(parts):
        if i % 2 == 1:                       # 公式
            body = re.sub(r"\\[a-zA-Z]+", "x", p[1:-1])
            body = re.sub(r"[{}_^]", "", body)
            total += 0.6 * len(body)
        else:
            for ch in p:
                total += 1.0 if CJK.match(ch) else 0.5
    return max(1.0, total)


SNAP = 0.5           # 字号吸附网格（pt），避免肉眼可见的忽大忽小
BASE_LEAD = 0.70     # Typst 里 SimSun 字体自带行高 / 字号（实测 12.5pt → 8.7pt），par leading 是在此之上追加的行距


def _ceil_lines(vw: float, w_pt: float, fs: float) -> int:
    per = max(1.0, w_pt / fs)
    return max(1, int(math.ceil(vw / per - 1e-6)))


def estimate_layout(pages: list, W: float, H: float) -> dict:
    """统计全书的排版模型：基准正文字号 base、单行块高 line_h、行距 pitch、typst leading(em)。

    旧做法逐块迭代反推字号会在「字号↔行数」之间振荡（同一页 6.5pt 与 19pt 并存）。
    这里先从整本书统计出统一模型，再逐块只做小范围钳制：
      - line_h：所有 text 块高度的 20 分位（≈ 单行块的行框高）；
      - pitch：把多行块高视作 line_h + (n-1)*pitch，用高度差聚类估计行距（兼容 1.25 倍紧排与 2.5 倍疏排）；
      - base：单行完整短句的 块宽/视觉字数 中位数（+0.15pt 补偿 bbox 留白），吸附到 0.25pt；
      - leading = pitch/base - BASE_LEAD，让 Typst 实际行距和原书一致。
    """
    rows: list[tuple[float, float, str]] = []
    for pg in pages:
        for b in pg.get("blocks", []):
            if b.get("type") != "text":
                continue
            bb = bbox_of(b)
            t = block_text(b)
            if not bb or not t:
                continue
            x1, y1, x2, y2 = bb
            w, h = (x2 - x1) * W, (y2 - y1) * H
            if w < 20 or h < 5:
                continue
            rows.append((w, h, t))
    if not rows:
        return {"base": 12.0, "line_h": 15.0, "pitch": 15.6, "leading": 0.55}
    hs = sorted(h for _, h, _ in rows)
    line_h = hs[int(len(hs) * 0.20)]
    diffs = sorted(h - line_h for _, h, _ in rows if h - line_h > line_h * 0.8)
    pitch = 0.0
    if diffs:
        p0 = diffs[int(len(diffs) * 0.10)]   # 最小的一档高度差 ≈ 1 个行距（多数块是 2~3 行，diffs 多是行距的整数倍）
        if p0 > 0:
            ratios = sorted(d / max(1, round(d / p0)) for d in diffs)
            pitch = ratios[len(ratios) // 2] if ratios else p0
    if pitch <= 0:
        pitch = line_h * 0.35
    pitch = max(line_h * 0.9, min(line_h * 3.2, pitch))
    rates: list[float] = []
    for w, h, t in rows:
        if h > line_h * 1.35 or len(t) > 26:
            continue
        vw = visual_len(t)
        if vw < 4 or not t.rstrip().endswith(("。", "！", "？", "”", "’", "…", ".", "!", "?")):
            continue
        r = w / vw
        if 5.0 <= r <= 30.0:
            rates.append(r)
    if not rates:
        rates = [w / visual_len(t) for w, h, t in rows
                 if h <= line_h * 1.35 and visual_len(t) >= 4 and 5.0 <= w / visual_len(t) <= 30.0]
    # 取 25 分位（行越短 bbox 左右留白占比越大、块宽/字数越偏大）；-0.25pt 再补偿留白
    fs = (sorted(rates)[len(rates) // 4] - 0.25) if rates else line_h / 1.3
    fs = round(max(7.0, min(18.0, fs)) * 4) / 4
    leading = max(0.15, min(2.2, pitch / fs - BASE_LEAD))
    return {"base": fs, "line_h": line_h, "pitch": pitch, "leading": round(leading, 3)}


def fit_font_size(text: str, w_pt: float, h_pt: float, model: dict | None = None, kind: str = "text") -> float:
    """按全书排版模型 + 块宽高闭式求字号（不再逐块迭代振荡）。

      - 正文：以基准字号 base 为默认值；按块高 h 与行距 pitch 反推原书占几行 n，
              若 base 排不下 n 行（或超高），就收到刚好 n 行能容纳的字号；单行块不超宽；
              最终钳在 [0.80, 1.05]×base；
      - 标题：min(块宽/视觉字数, 1.6×base)，钳在 [0.95, 1.8]×base（保持加粗醒目）；
      - 页眉/页脚/页码等：min(块宽/视觉字数, 块高)，钳在 [0.55, 1.05]×base；
      - 向下吸附到 0.5pt 网格，消除块与块之间的字号抖动。
    """
    model = model or {"base": 12.0, "line_h": 15.0, "pitch": 15.6}
    base, line_h, pitch = model["base"], model["line_h"], model["pitch"]
    if w_pt <= 1 or h_pt <= 1:
        return base
    vw = visual_len(text)
    fs_w = w_pt / vw
    n = 1 + max(0, int(round((h_pt - line_h) / pitch)))
    if kind == "meta":
        fs = min(fs_w, max(h_pt, 4.0))
        lo, hi = base * 0.55, base * 1.05
    elif kind == "title":
        fs = min(n * fs_w, base * 1.6)
        lo, hi = base * 0.95, base * 1.8
    else:
        fs = base
        if _ceil_lines(vw, w_pt, fs) > n or (n - 1) * pitch + line_h > h_pt + pitch * 0.25:
            fs = min(fs, n * w_pt / vw)
        if n == 1:
            fs = min(fs, max(fs_w, base * 0.92) * 1.03)   # 单行不超宽（多行块整块宽度/总字数≠字号，不能套用）
        # 下限 0.92×base：宁可个别长段多折 1 行，也不让正文里冒出 10pt 的异类字号
        lo, hi = base * 0.92, base * 1.05
    fs = max(lo, min(hi, fs))
    fs = max(4.0, min(32.0, fs))
    fs = math.floor(fs / SNAP + 1e-9) * SNAP           # 向下吸附，宁小勿爆框
    return round(fs, 2)


def fit_eq_size(typ: str, w_pt: float, h_pt: float) -> float:
    """公式按宽度反推字号：公式通常横向铺满，看宽比看高准。"""
    vw = max(3.0, 0.62 * len(re.sub(r"\\[a-zA-Z]+", "x", typ)))
    fs = w_pt / vw * 1.15
    return round(max(5.0, min(13.0, fs)), 2)


def pt(v: float) -> str:
    return f"{round(v, 2)}pt"


def bbox_of(b: dict) -> tuple[float, float, float, float] | None:
    bb = b.get("bbox")
    if not bb or len(bb) != 4:
        return None
    x1, y1, x2, y2 = bb
    if x2 <= x1 or y2 <= y1:
        return None
    return float(x1), float(y1), float(x2), float(y2)


def img_ref(path: str, images_dir: str) -> str:
    """统一转成 png 引用：22-build 会把插图全部转成同名 png。"""
    return f"{images_dir}/{Path(path).stem}.png"


TEXT_RULE_TYPES = ("header", "footer", "page_number", "aside_text", "index", "page_footnote",
                   "doc_title", "paragraph_title", "text", "ref_text", "code")


def _rule_drop_hit(find: str, text: str) -> bool:
    try:
        return re.search(find, text) is not None
    except re.error:
        return find in text


def apply_text_rules(b: dict, rules: list[dict]) -> tuple[dict, str]:
    """对单个块应用预配置的文本替换/删除规则。

    返回 (处理后的块, 动作)：动作 = "" 未命中 / "replace" 有替换 / "drop" 整块删除（调用方跳过该块）。
    只作用于文字块（text / 标题 / 页眉页脚 / code），图片、表格、公式块不动。
    规则按配置顺序依次执行：
      replace：普通子串替换（replace 为空 = 删除这段文字）
      regex  ：正则替换（Python re.sub）
      drop   ：整块删除——块内文字命中即整块不输出（用于水印、页脚广告行等）
    """
    if not rules:
        return b, ""
    ty = b.get("type")
    if ty not in TEXT_RULE_TYPES:
        return b, ""
    raw_text = block_text(b)
    if not raw_text:
        return b, ""
    cur = raw_text
    hit = ""
    for r in rules:
        find, repl, mode = r.get("find", ""), r.get("replace", ""), r.get("mode", "replace")
        if not find:
            continue
        if mode == "drop":
            if _rule_drop_hit(find, cur):
                return b, "drop"
        elif mode == "regex":
            new = re.sub(find, repl, cur)
            if new != cur:
                cur, hit = new, "replace"
        else:
            if find in cur:
                cur, hit = cur.replace(find, repl), "replace"
    if hit != "replace":
        return b, ""
    cur = cur.strip()
    if not cur:
        return b, "drop"
    b2 = dict(b)
    # 替换后的整块文字作为唯一文本内容（block_text 对单文本内容直接返回它，rich() 仍会识别其中的 $公式$）
    b2["content"] = [{"type": "text", "content": cur}]
    return b2, "replace"


def emit_block(b: dict, W: float, H: float, images_dir: str, model: dict | None = None) -> str | None:
    bb = bbox_of(b)
    if bb is None:
        return None
    x1, y1, x2, y2 = bb
    dx, dy = x1 * W, y1 * H
    w, h = (x2 - x1) * W, (y2 - y1) * H
    if w < 1 or h < 1:
        return None

    ty = b.get("type")
    inner = None

    if ty in ("header", "footer", "page_number", "aside_text", "index", "page_footnote"):
        t = block_text(b)
        if not t:
            return None
        fs = fit_font_size(t, w, h, model, "meta")
        inner = f"#text(size: {pt(fs)}, fill: rgb(\"#555555\"))[{rich(t)}]"

    elif ty in ("doc_title", "paragraph_title"):
        t = block_text(b)
        if not t:
            return None
        fs = fit_font_size(t, w, h, model, "title")
        inner = f"#text(size: {pt(fs)}, weight: \"bold\")[{rich(t)}]"

    elif ty == "equation":
        latex = normalize_latex(block_text(b).strip())
        ip = b.get("image_path")
        if latex:
            typ, warns = convert(latex)
            if warns and ip:
                # 有认不出的命令就用原书裁图，宁可不可搜索也不能印错公式
                inner = f'#image("{img_ref(ip, images_dir)}", width: {pt(w)})'
            else:
                fs = fit_eq_size(typ, w, h)
                inner = f"#text(size: {pt(fs)})[${typ}$]"
        elif ip:
            inner = f'#image("{img_ref(ip, images_dir)}", width: {pt(w)})'
        else:
            return None

    elif ty in ("image", "chart"):
        path = None
        for c in b.get("content", []) or []:
            if isinstance(c, dict) and str(c.get("type", "")).endswith("_body"):
                path = c.get("image_path") or path
        path = path or b.get("image_path")
        if not path:
            return None
        inner = f'#image("{img_ref(path, images_dir)}", width: {pt(w)})'

    elif ty == "table":
        path = None
        for c in b.get("content", []) or []:
            if isinstance(c, dict) and c.get("type") == "table_body":
                path = c.get("image_path") or path
        if path:
            inner = f'#image("{img_ref(path, images_dir)}", width: {pt(w)})'
        else:
            # 没有裁图时退回文字，保住内容
            t = block_text(b)
            if not t:
                return None
            fs = fit_font_size(t, w, h, model, "text")
            inner = f"#text(size: {pt(fs)}, font: (\"Cascadia Mono\", \"SimSun\"))[{esc(t)}]"

    elif ty == "code":
        body = block_text(b)
        if not body:
            return None
        fs = fit_font_size(body, w, h, model, "text")
        lang = "c" if re.search(r"(for|if|while|return)\s*[\(\s]", body) else "asm"
        safe = body.replace("\\", "\\\\").replace('"', '\\"')
        inner = f'#raw("{safe}", block: true, lang: "{lang}", align: left)'
        inner = f'#text(size: {pt(max(4.5, fs * 0.92))})[{inner}]'

    else:  # text / ref_text / 其它
        t = normalize_markdown(block_text(b))[0]
        if not t:
            return None
        fs = fit_font_size(t, w, h, model, "text")
        inner = f"#text(size: {pt(fs)})[{rich(t)}]"

    return (f"#place(top + left, dx: {pt(dx)}, dy: {pt(dy)}, "
            f"block(width: {pt(w)}, height: {pt(h)})[{inner}])")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("json_path")
    ap.add_argument("--page-pt", required=True, help="原书页面宽,高（pt），例如 489.54,736.0")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--images-dir", default="images")
    ap.add_argument("--title", default="")
    ap.add_argument("--rules", default="", help="文本替换/删除规则 JSON 文件路径（可选）")
    a = ap.parse_args()

    rules: list[dict] = []
    if a.rules:
        try:
            raw_rules = json.loads(Path(a.rules).read_text(encoding="utf-8"))
            rules = [r for r in (raw_rules if isinstance(raw_rules, list) else []) if isinstance(r, dict) and r.get("enabled", True)]
        except Exception as e:
            print(f"文本规则文件读取失败，已忽略：{e}")
            rules = []

    W, H = [float(x) for x in a.page_pt.split(",")]
    data = json.loads(Path(a.json_path).read_text(encoding="utf-8"))
    pages = data["pages"]
    model = estimate_layout(pages, W, H)
    base = model["base"]

    L: list[str] = []
    L.append(f"// 保真排版：页面 {W}×{H}pt，块坐标来自 middle_json；全书基准字号 {base}pt，行距 {round(model['pitch'], 2)}pt，leading {model['leading']}em")
    L.append(f"#set page(width: {pt(W)}, height: {pt(H)}, margin: 0pt, numbering: none)")
    L.append('#set text(size: 9pt, font: ("Times New Roman", "SimSun"), lang: "zh")')
    # Typst 中 SimSun 自带行高约 0.70em，leading 是在此之上追加的行距；
    # 用全书统计出的行距反算 leading，让实际行距和原书一致；正文两端对齐
    L.append(f"#set par(leading: {model['leading']}em, first-line-indent: 0em, justify: true)")
    L.append("#set math.equation(numbering: none)")
    L.append("")

    skipped = 0
    rule_replaced = 0
    rule_dropped = 0
    for pg in pages:
        L.append(f"// ---- 原书第 {pg.get('page_idx', 0) + 1} 页 ----")
        L.append("#page([")
        for b in pg.get("blocks", []):
            if rules:
                b, act = apply_text_rules(b, rules)
                if act == "drop":
                    rule_dropped += 1
                    continue
                if act == "replace":
                    rule_replaced += 1
            code = emit_block(b, W, H, a.images_dir, model)
            if code:
                L.append("  " + code)
            else:
                skipped += 1
        L.append("])")
        L.append("")

    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text("\n".join(L), encoding="utf-8")

    total = sum(len(p.get("blocks", [])) for p in pages)
    print(f"保真排版完成：{len(pages)} 页 / {total - skipped} 块落位（{skipped} 块无坐标跳过）")
    print(f"  全书模型：基准字号 {base}pt　行距 {round(model['pitch'], 2)}pt　leading {model['leading']}em")
    if rules:
        print(f"  文本规则：{len(rules)} 条　替换 {rule_replaced} 块　整块删除 {rule_dropped} 块")
    print(f"  页面 {W}×{H}pt　→ {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
