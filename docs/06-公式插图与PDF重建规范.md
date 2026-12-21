# 06 公式、插图与 PDF 重建规范

## 1. 公式：从识别到可用

### 1.1 识别形态
MinerU 输出 LaTeX，不是图片：

```markdown
行内：设 $f(x)$ 在 $[a,b]$ 上连续，则

$$
\int_a^b f(x)\,\mathrm{d}x = F(b) - F(a)
$$
```

### 1.2 必须人工校对的六类公式

| 类型 | 典型错误 | 校对要点 |
|---|---|---|
| 多行对齐 / 分段函数 | 换行丢失，`cases` 变一行 | 检查 `\begin{aligned}` / `\begin{cases}` |
| 矩阵与行列式 | 括号类型错，`\begin{pmatrix}` 变 `\begin{matrix}` | 看括号是否还在 |
| 上下标嵌套（$x_{i_j}^{(k)}$） | 少一层花括号 | 渲染后逐字符比对 |
| 希腊字母与相似字符 | `\nu` 与 `v`，`\rho` 与 `p`，`\ell` 与 `l` | 教学书高频错误 |
| 手写批注 / 彩色标注 | 直接丢失或识别成噪声 | 原书有批注的页必须人看 |
| 行列式的竖线、绝对值 | `|` 被吃成 `\mid` 或丢失 | 看渲染结果 |

### 1.3 公式可信度自检规则（脚本可自动跑）
1. **配对检查**：`$` 出现次数为偶数；`$$` 成对；`\left` 与 `\right` 数量相等。
2. **非法命令检查**：`\foobar` 这类不存在的命令 → 说明模型编造。
3. **空公式检查**：`$$ $$` 为空 → 说明该处识别失败，需人工。
4. **超长单行**：单行公式超过 300 字符 → 极可能行合并错误。

---

## 2. 插图：三条硬规则

### 规则 1：图必须与图注成对
MinerU 按版面框裁图，但图注可能被判成正文。质检时检查：
`images\` 中文件数 == Markdown 中 `![](...)` 引用数 == 原书图号数量（人工数一遍章节图号）。

### 规则 2：受版权保护的插图不重绘
书里的示意图、照片、曲线图一律**原样裁切复用**，不做 AI 重绘。
重绘会改变图意（坐标刻度、曲线形状），在教材里是严重错误。

### 规则 3：分辨率不低于原书
裁切图默认保持原像素，重建 PDF 时按版心宽度缩放，**不要二次压缩成低质量 JPEG**。
`images\` 里的 JPG 建议重建时转成 PNG 或高质量 JPEG（q≥90）。

### 特殊情况
- **跨页大图**：会被切成两张。需人工合并，或用图像工具拼接。
- **彩色图转灰度书**：若目标是黑白打印版，重建时统一灰度化，但保留一份彩色原图。
- **公式以图片形式出现在原书**（很老的排版）：会被当图片裁切。这类需要单独用公式识别
  工具再转 LaTeX，属于人工修补项。

---

## 3. PDF 重建：两条路线

### 路线 A：LaTeX（公式密集首选）

**适用**：教材、数学/物理论文、公式占比 > 5% 的书。

**为什么选它**：LaTeX 是公式排版的黄金标准，`xelatex + ctex` 对中文支持成熟，
MinerU 输出的 `$...$` 可直接用，几乎不用改。

骨架模板（`config\book-template.tex`）：

```latex
\documentclass[11pt,openany]{book}
\usepackage{ctex}
\usepackage{amsmath,amssymb,amsthm}
\usepackage{graphicx}
\usepackage{geometry}
\geometry{a4paper, margin=2.5cm}
\usepackage{hyperref}

\title{《书名》}
\author{}
\date{}

\begin{document}
\maketitle
\tableofcontents
\input{content.tex}
\end{document}
```

转换流程：
```powershell
# 1. Markdown → LaTeX（图片路径、公式基本能直通）
pandoc content.md -o content.tex --listings

# 2. 编译
xelatex book-template.tex
xelatex book-template.tex   # 第二遍生成目录与交叉引用
```

**已知要做的手工修补**：
- Pandoc 对复杂表格转 LaTeX 会失败 → 改用手写 `tabular` 或 `longtable`
- 图片宽度需统一加 `width=\linewidth` 或 `0.8\linewidth`
- 中文字体名要确认本机存在（默认 ctex 会用系统字体）

环境准备：MiKTeX 或 TeX Live（`winget install MiKTeX.MiKTeX`），首次编译会自动拉宏包。

---

### 路线 B：Typst（快速、中文简单）

**适用**：文字为主、公式不多的书；或者要反复迭代排版时。

```typst
#set page(paper: "a4", margin: 2.5cm)
#set text(font: ("Times New Roman", "SimSun"), size: 11pt)
#set heading(numbering: "1.1")

#align(center)[
  #text(size: 24pt, weight: "bold")[书名]
]
#outline()

#include "content.typ"
```

```powershell
winget install Typst.Typst
pandoc content.md -o content.typ
typst compile book.typ 书名.pdf
```

**优势**：编译 1–3 秒（LaTeX 要 20–60 秒），报错信息可读。
**劣势**：极复杂数学（多行巨矩阵、定理环境）不如 LaTeX 成熟。

---

### 路线选择判据

| 情况 | 选择 |
|---|---|
| 教材 / 论文 / 公式多 | **LaTeX** |
| 小说 / 传记 / 报告 / 图多字少 | **Typst** |
| 要交付印刷厂（需 PDF/X） | LaTeX（配 `pdfx` 宏包） |
| 要反复调版式 20 次以上 | Typst |

---

## 4. 重建后的 PDF 质量清单

- [ ] 目录页码与实际页码一致（LaTeX 需编译两遍）
- [ ] 所有公式渲染无红字、无 `??`
- [ ] 图片不超版心、不变形、图注在下方且编号连续
- [ ] 中文字体嵌入（`pdffonts` 可查）
- [ ] 章节起始页符合原书习惯（奇数页起 / 接排）
- [ ] 全文可复制、可搜索（LaTeX/Typst 天然满足）
- [ ] 页眉页脚无残留原书的"第 X 页 共 Y 页"

---

## 5. 副轨：需要"原版式 + 可搜索"时

```powershell
ocrmypdf -l chi_sim+eng --deskew --rotate-pages --optimize 2 `
         -j 8 --output-type pdfa "input\书.pdf" "output\书_可搜索.pdf"
```

- 保留原页面像素，底下叠透明文字层
- 公式在这种 PDF 里**不可编辑**，只能看
- 适合：古籍影印、合同存档、只想搜关键词的场合
- 不适合：需要改公式、改排版、做电子书

**与主轨的关系**：两者可对同一本书都跑，产出两个不同用途的文件，
但**不要试图把两者合并**。
