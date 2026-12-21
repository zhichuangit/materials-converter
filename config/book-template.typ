// ============================================================================
//  BookForge 重排流式模板（Typst 路线）
//  由 bookforge/adapters/scripts.py::build_reflow 调用：把“（书名）”替换为实际书名，
//  与 pandoc 生成的 content.typ（#include）一起编译。
//
//  层级约定（由 scripts/md_from_json.py 生成）：
//    = 第 N 章 章名        章：另起页、左侧色条 + 大字标题 + 强调短线
//    == 3.2 输入/输出编程   节：色块 + 中字
//    === 3.2.1 xxx         小节：加粗小字
//    ==== 示例 3.1 xxx      特殊框：浅底色卡片 + 左侧色条（不与正文抢视觉）
//    ===== / ======        更深标题：加粗 / 灰色斜体
// ============================================================================

#let book-title = [（书名）]
// 页眉（可在书详情「排版方案 → 页眉」自定义；header-on=false 则整条页眉不输出）
#let header-on = （页眉开关）
#let header-left = [（页眉左）]
#let header-right = [（页眉右）]

// ---- 设计变量 --------------------------------------------------------------
#let c-ink = rgb("#0F172A")        // 主文字
#let c-body = rgb("#1E293B")       // 正文
#let c-muted = rgb("#64748B")      // 次要文字
#let c-line = rgb("#CBD5E1")       // 分隔线
#let c-accent = rgb("（主题色）")     // 主题色（深天蓝）
#let c-accent-soft = rgb("（主题浅底）")
#let c-paper = rgb("#F8FAFC")
#let c-code-bg = rgb("#F6F8FA")

#let font-body = ("Times New Roman", "Noto Serif SC", "SimSun")
#let font-head = ("Noto Sans SC", "SimHei", "Microsoft YaHei")
#let font-mono = ("Cascadia Mono", "Consolas", "Noto Sans SC")

// ---- 页面（正文页：页眉书名 + 细线，页脚居中页码） ------------------------
#let page-header = context {
  set text(size: 8.5pt, fill: c-muted, font: font-head)
  grid(
    columns: (1fr, auto),
    column-gutter: 1em,
    align(left, header-left),
    align(right, text(tracking: 0.08em, header-right)),
  )
  v(-0.3em)
  line(length: 100%, stroke: 0.4pt + c-line)
}
#let footer-on = （页脚开关）
// 页脚左 / 中 / 右（支持 {page} {total} 页码占位符，留空则不显示）
#let page-footer = context {
  set text(size: 8.5pt, fill: c-muted, font: font-head)
  grid(
    columns: (1fr, auto, 1fr),
    column-gutter: 1em,
    align(left, [（页脚左）]),
    align(center, [（页脚中）]),
    align(right, [（页脚右）]),
  )
}

// 水印（斜向 / 居中横向，低透明度不挡正文）
#let wm-on = （水印开关）
#let wm-style = "（水印样式）"
#let wm-alpha = （水印透明度）
#let wm-color = rgb("#64748B").transparentize((1 - wm-alpha) * 100%)
#let watermark = context {
  if wm-on {
    if wm-style == "center" {
      place(center + horizon, text(size: 68pt, weight: "bold", fill: wm-color, font: font-head)[（水印文字）])
    } else {
      place(center + horizon, rotate(-30deg, text(size: 46pt, weight: "bold", fill: wm-color, font: font-head)[（水印文字）]))
    }
  }
}

#set page(
  paper: "a4",
  margin: (x: 2.3cm, top: 2.7cm, bottom: 2.5cm),
  numbering: "1",
  header-ascent: 1.05cm,
  footer-descent: 0.8cm,
  header: if header-on { page-header } else { none },
  footer: if footer-on { page-footer } else { none },
  background: if wm-on { watermark } else { none },
)

// ---- 正文排版 --------------------------------------------------------------
#set text(font: font-body, size: 10.5pt, fill: c-body, lang: "zh", region: "cn")
#set par(justify: true, leading: 0.95em, spacing: 1.05em, first-line-indent: (amount: 2em, all: true))
#set heading(numbering: none)

// 链接
#show link: set text(fill: c-accent)

// ---- 标题层级 --------------------------------------------------------------
// 一级：整章另起页。大字标题 + 主题色短线
#show heading.where(level: 1): it => {
  pagebreak(weak: true)
  block(above: 0.9cm, below: 1.25em, width: 100%, breakable: false)[
    #set par(first-line-indent: 0em, justify: false)
    #text(size: 23pt, weight: "bold", fill: c-ink, font: font-head, tracking: 0.01em)[#it.body]
    #v(0.55em)
    #rect(width: 3.2cm, height: 3.2pt, fill: c-accent, radius: 1.2pt, stroke: none)
    #v(0.2em)
    #line(length: 100%, stroke: 0.5pt + c-line)
  ]
}

// 二级：节。左侧色块 + 加粗中字
#show heading.where(level: 2): it => block(above: 1.45em, below: 0.6em, width: 100%, breakable: false)[
  #set par(first-line-indent: 0em, justify: false)
  #grid(
    columns: (auto, 1fr),
    column-gutter: 0.5em,
    align(horizon, rect(width: 4pt, height: 0.92em, fill: c-accent, radius: 0.8pt, stroke: none)),
    text(size: 14.5pt, weight: "bold", fill: c-ink, font: font-head)[#it.body],
  )
]

// 三级：小节。加粗，字号略大于正文
#show heading.where(level: 3): it => block(above: 1.1em, below: 0.45em, width: 100%, breakable: false)[
  #set par(first-line-indent: 0em, justify: false)
  #text(size: 11.8pt, weight: "bold", fill: c-ink, font: font-head)[#it.body]
]

// 四级：示例 / 要点 / 习题等特殊块：浅色卡片 + 左侧色条
#show heading.where(level: 4): it => block(
  above: 1.15em, below: 0.65em, width: 100%, breakable: false,
  fill: c-paper, stroke: (left: 3pt + c-accent), radius: 2pt,
  inset: (left: 0.85em, right: 0.85em, top: 0.45em, bottom: 0.45em),
)[
  #set par(first-line-indent: 0em, justify: false)
  #text(size: 10.4pt, weight: "bold", fill: c-ink, font: font-head)[#it.body]
]

// 五级 / 六级
#show heading.where(level: 5): it => block(above: 0.95em, below: 0.35em, breakable: false)[
  #set par(first-line-indent: 0em, justify: false)
  #text(size: 10.4pt, weight: "bold", fill: c-ink, font: font-head)[#it.body]
]
#show heading.where(level: 6): it => block(above: 0.9em, below: 0.35em, breakable: false)[
  #set par(first-line-indent: 0em, justify: false)
  #text(size: 10pt, weight: "bold", style: "italic", fill: c-muted, font: font-head)[#it.body]
]

// ---- 引用块 ----------------------------------------------------------------
#show quote.where(block: true): it => block(
  width: 100%, above: 1em, below: 1em,
  fill: c-paper, stroke: (left: 2.5pt + rgb("#94A3B8")), radius: 2pt,
  inset: (left: 0.95em, right: 0.8em, top: 0.6em, bottom: 0.6em),
)[
  #set par(first-line-indent: 0em, justify: true)
  #text(fill: rgb("#475569"))[#it.body]
]

// ---- 代码 ------------------------------------------------------------------
#show raw.where(block: true): it => {
  set text(font: font-mono, size: 8.8pt, fill: rgb("#0F172A"))
  block(
    width: 100%, above: 1em, below: 1em, breakable: true,
    fill: c-code-bg, stroke: (left: 2.5pt + rgb("（主题中色）")), radius: 2pt,
    inset: (left: 0.9em, right: 0.8em, top: 0.65em, bottom: 0.65em),
    it,
  )
}
#show raw.where(block: false): it => {
  box(
    fill: rgb("#EEF2F6"), radius: 2pt, outset: (y: 1.5pt), inset: (x: 2.5pt),
    text(font: font-mono, size: 0.9em, fill: rgb("#0F172A"), it),
  )
}

// ---- 图表与公式 ------------------------------------------------------------
#show image: it => align(center, it)
#set image(width: 100%)
#show figure.caption: set text(size: 9pt, fill: c-muted, font: font-head)
#set math.equation(numbering: none, supplement: none)
#show math.equation.where(block: true): it => block(above: 1.1em, below: 1.1em, width: 100%, it)

// 表格：三线表风格（表头浅底色加粗，行间细线）
#show table: set table(
  stroke: (x, y) => (bottom: if y == 0 { 1.1pt + c-ink } else { 0.5pt + rgb("#D8E0EA") }),
  inset: (x: 8pt, y: 7pt),
)
#show table: set par(justify: false, first-line-indent: 0em)
#show table.cell.where(y: 0): set table.cell(fill: rgb("#F1F5F9"))
#show table.cell.where(y: 0): set text(weight: "bold", fill: c-ink, font: font-head, size: 9.8pt)
#show table.cell: set text(size: 9.8pt)

// ---- 列表 ------------------------------------------------------------------
#set list(indent: 0.5em, body-indent: 0.5em, spacing: 0.8em)
#set enum(indent: 0.5em, body-indent: 0.5em, spacing: 0.8em)

// ============================================================================
//  封面 / 目录 / 正文 / 尾页（由 build_reflow 按「版式与外观」配置生成）
// ============================================================================
（封面块）

（目录块）

// ---- 正文 ----------------------------------------------------------------
（正文分页）
#set page(numbering: "1", header: if header-on { page-header } else { none }, footer: if footer-on { page-footer } else { none })
#counter(page).update(1)
#include "content.typ"

（尾页块）
