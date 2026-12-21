#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
LaTeX 数学 → Typst 数学 转换器。

为什么需要：
  Typst 的数学语法不是 LaTeX 子集，它不认反斜杠命令：
      $\\alpha$ -> error: unknown variable: lpha
      $A \\cup B$ -> error: unknown variable: up
  正确写法是 alpha、A union B、frac(a, b)。MinerU 吐的是 LaTeX，所以必须转换。
  （重排路线（reflow）由 pandoc 负责这层转换，保真路线逐块排版，得自己转。）

策略：
  1. 能确定的构造就地改写：frac/sqrt/上下标/字体/重音/矩阵。
  2. 常用符号查表：cup→union、cap→sect、cdot→dot.op、infty→infinity …
  3. 实在不认识的命令：记一条 warning，替换成 upright("cmd") 保命；
     调用方（build_preserve）看到 warning 且该公式有裁切图时，会改用图，保证和原书一致。
"""
from __future__ import annotations

import re

# ---- 符号表：LaTeX 名 → Unicode 字符 ----
# 刻意用 Unicode 而不是 Typst 的符号名（union / sect / infinity …）：
# 本机这套 Typst 的符号名集合和官方文档对不上（union 行、sect 不行），
# 直接写字符最稳，也更好读。
SYMBOLS = {
    # 希腊字母
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε",
    "varepsilon": "ε", "zeta": "ζ", "eta": "η", "theta": "θ", "vartheta": "ϑ",
    "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ",
    "pi": "π", "varpi": "ϖ", "rho": "ρ", "varrho": "ϱ", "sigma": "σ",
    "varsigma": "ς", "tau": "τ", "upsilon": "υ", "phi": "φ", "varphi": "ϕ",
    "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ",
    "Pi": "Π", "Sigma": "Σ", "Upsilon": "Υ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    # 集合与逻辑
    "cup": "∪", "cap": "∩", "setminus": "∖", "emptyset": "∅", "varnothing": "∅",
    "subset": "⊂", "subseteq": "⊆", "subsetneq": "⊊", "supset": "⊃",
    "supseteq": "⊇", "in": "∈", "notin": "∉", "ni": "∋",
    "forall": "∀", "exists": "∃", "nexists": "∄", "neg": "¬", "lnot": "¬",
    "land": "∧", "lor": "∨", "wedge": "∧", "vee": "∨",
    "therefore": "∴", "because": "∵",
    # 运算
    "cdot": "⋅", "cdotp": "⋅", "times": "×", "div": "÷", "pm": "±", "mp": "∓",
    "ast": "∗", "star": "⋆", "oplus": "⊕", "otimes": "⊗", "ominus": "⊖",
    "circ": "∘", "bullet": "•",
    # 大运算符
    "sum": "∑", "prod": "∏", "coprod": "∐", "int": "∫", "iint": "∬",
    "iiint": "∭", "oint": "∮", "bigcup": "⋃", "bigcap": "⋂",
    "bigoplus": "⨁", "bigotimes": "⨂",
    # 关系
    "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "ne": "≠", "neq": "≠",
    "approx": "≈", "equiv": "≡", "sim": "∼", "simeq": "≃", "cong": "≅",
    "propto": "∝", "ll": "≪", "gg": "≫", "prec": "≺", "succ": "≻",
    # 箭头
    "to": "→", "rightarrow": "→", "leftarrow": "←", "gets": "←",
    "Rightarrow": "⇒", "Leftarrow": "⇐", "leftrightarrow": "↔",
    "Leftrightarrow": "⇔", "iff": "⇔", "implies": "⟹", "mapsto": "↦",
    "uparrow": "↑", "downarrow": "↓",
    # 杂项
    "infty": "∞", "partial": "∂", "nabla": "∇", "angle": "∠", "perp": "⊥",
    "parallel": "∥", "ldots": "…", "dots": "…", "cdots": "⋯", "vdots": "⋮",
    "ddots": "⋱", "prime": "′", "degree": "°", "langle": "⟨", "rangle": "⟩",
    "vert": "|", "Vert": "‖", "mid": "|", "colon": ":",
    "quad": " ", "qquad": " ", " ": " ", ",": " ", ";": " ", ":": " ",
    "!": "", "%": "%", "&": "&", "#": "#", "$": "$", "_": "_",
    # 单字符命令：\{ \} \. \| 等（\left\{ … \right. 里的定界符）
    "{": "{", "}": "}", ".": "", "|": "‖", "/": "/", "-": "-", "'": "′",
    # 函数名（Typst 里直接写名字就是正体函数）
    **{f: f for f in ("log ln lg exp sin cos tan cot sec csc arcsin arccos arctan "
                      "sinh cosh tanh max min sup inf lim det dim ker deg gcd "
                      "arg hom Pr").split()},
    "mod": 'upright("mod")', "bmod": 'upright("mod")',
}

# 渐进式构造：命令 → (参数个数, typst 函数名)
FUNCS = {
    "frac": (2, "frac"), "dfrac": (2, "frac"), "tfrac": (2, "frac"),
    "binom": (2, "binom"), "dbinom": (2, "binom"),
    "overline": (1, "overline"), "underline": (1, "underline"),
    "hat": (1, "hat"), "widehat": (1, "hat"), "bar": (1, "macron"),
    "vec": (1, "arrow"), "tilde": (1, "tilde"), "widetilde": (1, "tilde"),
    "dot": (1, "dot"), "ddot": (1, "dot.double"),
    "mathbf": (1, "bold"), "textbf": (1, "bold"), "boldsymbol": (1, "bold"),
    "mathrm": (1, "upright"), "mathit": (1, "italic"), "mathcal": (1, "cal"),
    "mathbb": (1, "bb"), "mathfrak": (1, "frak"), "operatorname": (1, "upright"),
}

DROP = {"left", "right", "big", "Big", "bigg", "Bigg", "bigl", "bigr",
        "Bigl", "Bigr", "displaystyle", "textstyle", "limits", "nolimits", "middle"}

MATRIX_ENVS = {"matrix": None, "pmatrix": '"("', "bmatrix": '"["', "Bmatrix": '"{"',
               "vmatrix": '"|"', "Vmatrix": '"||"', "array": None, "cases": "cases",
               "aligned": None, "gathered": None}

CMD = re.compile(r"\\([a-zA-Z]+|.)", re.S)

KEEP_WORDS = {"frac", "sqrt", "root", "binom", "overline", "underline", "hat",
              "macron", "arrow", "tilde", "dot", "bold", "upright", "italic",
              "cal", "bb", "frak", "mat", "cases", "delim", "log", "ln", "lg",
              "exp", "sin", "cos", "tan", "cot", "sec", "csc",
              "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh",
              "max", "min", "sup", "inf", "lim", "det", "dim", "ker", "deg",
              "gcd", "arg", "hom", "mod", "bmod"}

WORD = re.compile(r"[A-Za-z]{2,}")


def _split_words(text: str) -> str:
    """Typst 数学里连续两个以上字母会被当成一个未定义变量（PC -> unknown variable: PC），
    拆成单字母；函数名与关键字不动，引号内的内容也不动。"""
    parts = text.split('"')
    for i in range(0, len(parts), 2):          # 偶数位在引号外
        parts[i] = WORD.sub(lambda m: m.group(0) if m.group(0) in KEEP_WORDS
                            else " ".join(m.group(0)), parts[i])
        # Typst 里 M1/B6 这类字母数字连写同样会被当成变量名，拆开
        parts[i] = re.sub(r"(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])", " ", parts[i])
    return '"'.join(parts)


def _group(s: str, i: int) -> tuple[str, int]:
    """从 s[i] 开始读一个 {...} 分组，返回 (内容, 结束位置)。"""
    while i < len(s) and s[i] == " ":
        i += 1
    if i >= len(s) or s[i] != "{":
        return (s[i] if i < len(s) else ""), i + 1
    depth, j = 0, i
    while j < len(s):
        if s[j] == "{":
            depth += 1
        elif s[j] == "}":
            depth -= 1
            if depth == 0:
                return s[i + 1:j], j + 1
        j += 1
    return s[i + 1:], len(s)


def _split_top(s: str, sep: str) -> list[str]:
    """按分隔符切分，忽略嵌套层级。"""
    out, depth, buf = [], 0, []
    i = 0
    while i < len(s):
        if depth == 0 and sep and s.startswith(sep, i):   # 先判分隔符，否则 \\ 会被当成转义吃掉
            out.append("".join(buf)); buf = []; i += len(sep); continue
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            buf.append(s[i:i + 2]); i += 2; continue
        if c in "{([":
            depth += 1
        elif c in "})]":
            depth -= 1
        buf.append(c); i += 1
    out.append("".join(buf))
    return out


def convert(latex: str) -> tuple[str, list[str]]:
    """返回 (Typst 数学源码, 无法转换的命令列表)。"""
    warns: list[str] = []
    out: list[str] = []
    i = 0
    s = latex

    # 方程组常见写法：\left\{ \begin{array}{rl} … \end{array} \right.
    # 直接交给 Typst 的带左括号 mat，比"花括号 + 矩阵"并排好看得多
    if re.search(r"\\left\s*\\\{", s) and re.search(r"\\right\s*\.", s):
        s = re.sub(r"\\left\s*\\\{\s*", "", s)
        s = re.sub(r"\\right\s*\.", "", s)
        s = re.sub(r"\\begin\{array\}(\{[^{}]*\})?", r"\\begin{cases}", s)
        s = s.replace("\\end{array}", "\\end{cases}")

    while i < len(s):
        c = s[i]
        if c != "\\":
            # 上下标的花括号改成圆括号（Typst 不接受 x^{2}）
            if c == "^" or c == "_":
                j = i + 1
                if j < len(s) and s[j] == "{":
                    body, nxt = _group(s, j)
                    sub, w = convert(body)
                    warns += w
                    out.append(f"{c}({sub})")
                    i = nxt
                    continue
                out.append(c)
                i += 1
                continue
            if c in "{}":
                # 裸花括号（集合写法）→ Typst 的 \{ \}
                out.append("\\" + c)
                i += 1
                continue
            if c == "&":
                out.append(" comma ")      # 表格对齐符，矩阵里再处理
                i += 1
                continue
            out.append(c)
            i += 1
            continue

        m = CMD.match(s, i)
        if not m:
            out.append(c); i += 1; continue
        name = m.group(1)
        i = m.end()

        # \begin{env} ... \end{env}
        if name == "begin":
            env, i = _group(s, i)
            env = env.strip()
            if env == "array":                 # array 后面还跟一个列格式 {r l}
                j = i
                while j < len(s) and s[j] == " ":
                    j += 1
                if j < len(s) and s[j] == "{":
                    _, i = _group(s, j)
            end_tok = f"\\end{{{env}}}"
            k = s.find(end_tok, i)
            body = s[i:k] if k >= 0 else s[i:]
            i = (k + len(end_tok)) if k >= 0 else len(s)
            rows = _split_top(body, "\\\\")
            cells = [", ".join(convert(cell)[0] for cell in _split_top(r, "&")) for r in rows]
            inner = "; ".join(cells)
            if env == "cases":                 # 方程组：带左花括号的单列矩阵
                out.append(f'mat(delim: "{{", {inner})')
            else:
                delim = MATRIX_ENVS.get(env)
                if delim:
                    out.append(f"mat(delim: {delim}, {inner})")
                else:
                    out.append(f"mat({inner})")
            continue

        if name == "end":
            _, i = _group(s, i)
            continue

        # \sqrt[n]{x}
        if name == "sqrt":
            j = i
            while j < len(s) and s[j] == " ":
                j += 1
            if j < len(s) and s[j] == "[":
                close = s.find("]", j)
                n = s[j + 1:close] if close > 0 else ""
                i = close + 1
                body, i = _group(s, i)
                sub, w = convert(body); warns += w
                idx, w2 = convert(n); warns += w2
                out.append(f"root({idx}, {sub})")
            else:
                body, i = _group(s, i)
                sub, w = convert(body); warns += w
                out.append(f"sqrt({sub})")
            continue

        # \text{...} 原样进引号
        if name in ("text", "mbox", "hbox", "textrm"):
            body, i = _group(s, i)
            out.append('"' + body.replace('"', '\\"') + '"')
            continue

        # 带参数的函数式构造
        if name in FUNCS:
            nargs, target = FUNCS[name]
            args = []
            for _ in range(nargs):
                body, i = _group(s, i)
                sub, w = convert(body); warns += w
                args.append(sub)
            out.append(f"{target}({', '.join(args)})")
            continue

        if name in DROP:
            continue

        if name in SYMBOLS:
            out.append(SYMBOLS[name])
            continue

        # 分式简写 \frac12 / \frac ab
        if name in ("frac",):
            continue

        # 未识别：保命替换（引号里的内容要清理，否则会打断字符串）
        warns.append(name)
        safe = name.replace('"', "").replace("\\", "")
        out.append(f'upright("{safe}")')

    text = "".join(out)
    text = re.sub(r"\s+", " ", text).strip()
    # cos\theta 之类会连成 cosθ 被当成一个标识符，西文字母和希腊字母之间补空格
    text = re.sub(r"([A-Za-z])([^\x00-\x7f])", r"\1 \2", text)
    text = re.sub(r"([^\x00-\x7f])([A-Za-z])", r"\1 \2", text)
    # 数学环境里的中文（多重集、单位、说明文字）必须变成字符串，否则被当变量
    # 已经由 \text{...} 放进引号里的内容不要重复加引号（否则会出现 ""中文""）
    parts = text.split('"')
    for k in range(0, len(parts), 2):
        parts[k] = re.sub(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]+",
                          lambda m: '"' + m.group(0) + '"', parts[k])
    text = '"'.join(parts)
    text = _split_words(text)
    return text, warns


def convert_inline(text: str) -> str:
    """只用于行内公式：转换失败的命令直接降级成可读文字，不抛 warning。"""
    typ, _ = convert(text)
    return typ


if __name__ == "__main__":
    import sys

    for arg in sys.argv[1:] or ["\\frac{a}{b} + \\alpha \\cup \\beta^{2}"]:
        t, w = convert(arg)
        print(f"{arg}\n  → {t}" + (f"   （未识别: {w}）" if w else ""))
