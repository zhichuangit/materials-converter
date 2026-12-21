#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
生成一份"纯图片型 PDF"测试样张：模拟扫描书（无文字层），
含中文段落、行内公式、独立公式、一张插图，用于验收全链路。
输出：input\\测试样张\\测试样张.pdf
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(r"E:\ProjectsMonth202612")
OUT_DIR = ROOT / "input" / "测试样张"
OUT_DIR.mkdir(parents=True, exist_ok=True)

W, H = 1654, 2339          # A4 @ 200 DPI
MARGIN = 170

FONT_CANDIDATES = [
    (r"C:\Windows\Fonts\simsun.ttc", 0),
    (r"C:\Windows\Fonts\msyh.ttc", 0),
    (r"C:\Windows\Fonts\simhei.ttf", None),
]


def load_font(size: int):
    for path, idx in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size, index=idx) if idx is not None \
                else ImageFont.truetype(path, size)
        except Exception:  # noqa: BLE001
            continue
    return ImageFont.load_default()


def new_page():
    img = Image.new("RGB", (W, H), "white")
    return img, ImageDraw.Draw(img)


def draw_para(d, text, y, font, width=None, line_gap=18):
    width = width or (W - 2 * MARGIN)
    line, x = "", MARGIN
    for ch in text:
        if d.textlength(line + ch, font=font) > width:
            d.text((MARGIN, y), line, font=font, fill="black")
            y += font.size + line_gap
            line = ch
        else:
            line += ch
    if line:
        d.text((MARGIN, y), line, font=font, fill="black")
        y += font.size + line_gap
    return y


def page_one():
    img, d = new_page()
    f_title = load_font(56)
    f_h2 = load_font(38)
    f_body = load_font(30)
    f_formula = load_font(34)

    d.text((MARGIN, 200), "第一章  定积分与极限", font=f_title, fill="black")

    y = 340
    d.text((MARGIN, y), "1.1  定积分的定义", font=f_h2, fill="black")
    y += 80

    y = draw_para(d, "设函数 f(x) 在区间 [a, b] 上有界，将区间任意分割为 n 个小区间，"
                     "并在每个小区间上任取一点，作积分和。当分割越来越细时，若积分和趋于"
                     "同一个常数 A，则称 A 为 f(x) 在 [a, b] 上的定积分，记作：", y, f_body)

    y += 30
    d.text((MARGIN + 380, y), "∫ₐᵇ f(x) dx = A", font=f_formula, fill="black")
    y += 90

    y = draw_para(d, "该定义说明：定积分是积分和的极限，与分割方式和取点方式均无关。"
                     "这一性质是后续性质推导与计算方法的依据。", y, f_body)

    # 插图：柱状图
    y += 20
    box = (MARGIN, y, W - MARGIN, y + 520)
    d.rectangle(box, outline="black", width=2)
    base_y = box[3] - 60
    heights = [120, 220, 180, 300, 260, 340]
    bw = 120
    for i, hh in enumerate(heights):
        x0 = box[0] + 120 + i * 180
        d.rectangle((x0, base_y - hh, x0 + bw, base_y), fill="#cccccc", outline="black", width=2)
        d.text((x0 + 20, base_y + 8), f"x{i+1}", font=load_font(24), fill="black")
    d.line((box[0] + 60, base_y, box[2] - 40, base_y), fill="black", width=3)
    d.text((MARGIN, box[3] + 20), "图 1-1  积分和随分割加细的变化", font=load_font(26), fill="black")
    return img


def page_two():
    img, d = new_page()
    f_h2 = load_font(38)
    f_body = load_font(30)
    f_formula = load_font(34)

    d.text((MARGIN, 200), "1.2  牛顿-莱布尼茨公式", font=f_h2, fill="black")
    y = 320
    y = draw_para(d, "若函数 F(x) 是 f(x) 在 [a, b] 上的一个原函数，且 f(x) 在 [a, b] 上连续，"
                     "则定积分可由原函数在两端点的值之差求得：", y, f_body)
    y += 30
    d.text((MARGIN + 400, y), "∫ₐᵇ f(x) dx = F(b) − F(a)", font=f_formula, fill="black")
    y += 100
    y = draw_para(d, "这一公式把定积分的计算转化为求原函数，是微积分基本定理的核心结论，"
                     "在工程与物理中应用极广。", y, f_body)
    y += 20
    y = draw_para(d, "例 1  计算 ∫₀¹ x² dx。解：原函数为 x³/3，代入端点得 1/3 − 0 = 1/3。", y, f_body)
    y += 20
    d.text((MARGIN, y), "第 12 页", font=load_font(24), fill="#666666")
    return img


def main():
    pages = [page_one(), page_two()]
    pdf_path = OUT_DIR / "测试样张.pdf"
    pages[0].save(pdf_path, "PDF", resolution=200.0, save_all=True, append_images=pages[1:])
    for i, p in enumerate(pages, 1):
        p.save(OUT_DIR / f"page{i}.png")
    print(f"已生成：{pdf_path}（{len(pages)} 页，纯图片，无文字层）")


if __name__ == "__main__":
    main()
