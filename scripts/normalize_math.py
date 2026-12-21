#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
数学公式 / 特殊符号规范化（修复 MinerU VLM 常见的 OCR 级 LaTeX 畸形）。

MinerU 的公式识别（尤其 VLM 档）经常把公式写成"能看出意图但不合法/不精确"的
LaTeX，直接交给 pandoc/typst 就会出现 {cases}、&、\\backslash、^{-}、10^∧6
之类印在纸面上的垃圾。这里做一层保守的、可逆的语法整形：

  1. 命令与花括号之间的空格：\\text {原} → \\text{原}
  2. 上下标 OCR 伪影：_{-}i → _i，^{\\wedge}{N} → ^{N}，^{\\wedge}{} → ^{*}
     \\{\\text{原}\\} 作为下标时还原为 {\\text{原}}
  3. 被拆散的数字/多字母：1 0 0 0 → 1000，M A S K → MASK，0. 0001 → 0.0001
  4. 数学模式里的转义下划线 \\_ 还原为下标 _
  5. 伪 cases 环境：{cases} … {cases}（含 \\begin{array}{rl} 包壳）→ \\begin{cases}
     其中 \\backslash 作为换行符、\\& 作为对齐符；顺带修正常见的 OCR 不等式
  6. 求和：\\Sigma (i = 1.. N) → \\sum_{i=1}^{N}
  7. 取模：\\pm \\operatorname{od} {12} → \\bmod 12
  8. \\theta 被识别成 0：下标/不等式里的 \\theta → 0
  9. 派生的 \\mathrm{X_4} / \\mathrm{G_3P_2} → \\mathrm{X}_4 / \\mathrm{G}_3\\mathrm{P}_2

另外处理 Markdown 正文层面的问题（只动非代码区域）：
  - 汇编寄存器 $r3 / $t0 等被当成行内公式定界符：转义为 \\$r3
  - 被换行/空行拆断的行内公式：重新拼回一行
  - 明显的坏公式 $\\$ [B] _$ {补}$ → $[B]_{\\text{补}}$

用法：
    python scripts/normalize_math.py <book.md> [--dry-run]
也可在代码里 import：normalize_latex() / normalize_markdown()
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

# ---------------------------------------------------------------- 单条公式整形

RE_CTRL_SPACE = re.compile(r"\\([A-Za-z]+)[ \t]+\{")
RE_TEXT_WRAP_MATH = re.compile(r"\\text\{([^{}]*\\[A-Za-z][^{}]*)\}")
RE_CARET_WEDGE_BRACED = re.compile(r"\^\s*\{\s*\\wedge\s*\}\s*\\\{\s*((?:[^{}]|\{[^{}]*\})*?)\s*\\\}")
RE_CARET_WEDGE = re.compile(r"\^\s*\{\s*\\wedge\s*\}")
RE_EMPTY_SUP_ESC = re.compile(r"\^\s*\\\{\s*\\\}\s*")
RE_EMPTY_SUP = re.compile(r"\^\s*\{\s*\}")
RE_ESCAPED_TEXT_SCRIPT = re.compile(r"([_^])\s*\\\{\s*(\\text\s*\{[^{}]*\})\s*\\\}")
RE_ESCAPED_SCRIPT_GROUP = re.compile(r"([_^])\s*\\\{\s*((?:[^{}]|\{[^{}]*\})*?)\s*\\\}")
RE_SUB_MINUS = re.compile(r"([_^])\s*\{\s*-\s*\}")
RE_SCRIPT_SPACE = re.compile(r"([_^])\s+(?=[{A-Za-z0-9\\])")
RE_SCRIPT_TIGHT = re.compile(r"(?<!\\)\s*([_^])\s*")
RE_DIGIT_GAP = re.compile(r"(?<=\d)[ \t]+(?=\d)")
RE_DECIMAL_GAP = re.compile(r"(?<=\d)\.\s+(?=\d)")
RE_TRAILING_CARET = re.compile(r"\^\s*$")

PSEUDO_CASES = r"(?:\\\{\s*\\text\s*\{\s*cases\s*\}\s*\\\}|\\\{\s*cases\s*\\\})"


def _join_upper_runs(text: str) -> str:
    """M A S K → MASK（只合并被单个空格隔开的连续大写单字母）。"""
    return re.sub(
        r"(?<![A-Za-z\\])(?:[A-Z]\s+)+[A-Z](?![A-Za-z])",
        lambda m: m.group(0).replace(" ", ""),
        text,
    )


def _expand_mathrm_scripts(text: str) -> str:
    """\\mathrm{C_4} → \\mathrm{C}_4；\\mathrm{P_3G_2} → \\mathrm{P}_3\\mathrm{G}_2。"""
    def repl(m: re.Match) -> str:
        body = m.group(1)
        if "_" not in body:
            return m.group(0)
        parts: list[str] = []
        pos = 0
        for sm in re.finditer(r"([A-Za-z]+)_(\{[^{}]*\}|[A-Za-z0-9])", body):
            if sm.start() > pos:
                chunk = body[pos:sm.start()]
                if chunk:
                    parts.append(f"\\mathrm{{{chunk}}}")
            parts.append(f"\\mathrm{{{sm.group(1)}}}_{sm.group(2)}")
            pos = sm.end()
        if pos < len(body):
            tail = body[pos:]
            if tail:
                parts.append(f"\\mathrm{{{tail}}}")
        return "".join(parts) or m.group(0)

    return re.sub(r"\\mathrm\{([^{}]*_[^{}]*)\}", repl, text)


def _fix_pseudo_cases(latex: str) -> str:
    """把 MinerU 写坏的 {cases} 伪环境还原为 \\begin{cases}…\\end{cases}。"""
    # 1) \\begin{array}{r l} [X] & = {cases} ... \\\\ & {cases} \\end{array} → 去掉数组壳
    def unwrap(m: re.Match) -> str:
        inner = m.group(1)
        if not re.search(PSEUDO_CASES, inner):
            return m.group(0)
        inner = re.sub(r"&\s*=\s*", "= ", inner)
        inner = re.sub(r"\\\\\s*&\s*(?=" + PSEUDO_CASES + r")", " ", inner)
        return inner
    latex = re.sub(r"\\begin\{array\}\{[^{}]*\}(.*?)\\end\{array\}", unwrap, latex, flags=re.S)

    spans = list(re.finditer(PSEUDO_CASES, latex))
    if not spans:
        return latex
    out, pos = [], 0
    i = 0
    while i + 1 < len(spans):
        a, b = spans[i], spans[i + 1]
        out.append(latex[pos:a.start()])
        body = latex[a.end():b.start()].strip()
        # 行分隔：\\backslash（OCR 把 \\ 认成了 \backslash）
        body = re.sub(r"\\backslash\b", r"\\\\", body)
        body = body.replace(r"\&", "&")
        # OCR 不等式修补
        body = re.sub(r"(^|&)\s*\\theta\s+([A-Za-z])\s*<", r"\1 0 \\le \2 <", body)
        body = re.sub(r"(^|&)\s*0\s+([A-Za-z])\s*<", r"\1 0 \\le \2 <", body)
        body = re.sub(r"([A-Za-z0-9}])\s+0\b", r"\1 < 0", body)
        body = re.sub(r"(-?\s*[A-Za-z0-9^{}]+)\s*<\s*([A-Za-z])\s*<\s*0\b", r"\1 \\le \2 < 0", body)
        body = re.sub(r"<\s*([A-Za-z])\s+0\b", r"\\le \1 < 0", body)
        body = re.sub(r"(-?\s*[A-Za-z0-9^{}]+)\s+([A-Za-z])\s*<\s*0\b", r"\1 \\le \2 < 0", body)
        body = re.sub(r"([_^])\s*\{\s*-\s*([A-Za-z0-9]+)\s*\}", r"\1{-\2}", body)
        body = re.sub(r"\s*\\\\\s*", r" \\\\ ", body)
        out.append("\\begin{cases} " + body + " \\end{cases}")
        pos = b.end()
        i += 2
    out.append(latex[pos:])
    rest = "".join(out)
    # 落单的伪 cases 标记直接去掉，别把 {cases} 印出来
    rest = re.sub(PSEUDO_CASES, "", rest)
    return rest


def _fix_sigma(latex: str) -> str:
    """\\Sigma (i = 1.. N) → \\sum_{i=1}^{N}。"""
    def repl(m: re.Match) -> str:
        inner = m.group(1).strip()
        if ".." not in inner:
            return m.group(0)
        left, right = [x.strip() for x in inner.split("..", 1)]
        if "=" in left:
            var, low = [x.strip() for x in left.split("=", 1)]
            return f"\\sum_{{{var}={low}}}^{{{right}}}"
        return f"\\sum_{{{left}}}^{{{right}}}"

    latex = re.sub(r"\\Sigma\s*\(([^()]*?\.\.[^()]*?)\)", repl, latex)
    latex = re.sub(r"\\Sigma\b", r"\\sum", latex)
    return latex


def _fix_bmod(latex: str) -> str:
    """修复 OCR 把 bmod / pmod 认成 ± od 的问题。

    - ``- 4 + 8 \\pm \\operatorname{od}{12}`` → ``-4 \\equiv 8 \\pmod{12}``
    - ``= 1 6 4 \\pm od{1 2}`` → ``= 16 \\equiv 4 \\pmod{12}``（拆开 16 和余数 4）
    - 其余 ``\\pm od{12}`` → ``\\pmod{12}``
    """
    OD = r"(?:\\operatorname\s*\{\s*od\s*\}|od)"

    def _equiv_plus(m: re.Match) -> str:
        a = re.sub(r"\s+", "", m.group(1))
        b = re.sub(r"\s+", "", m.group(2))
        mod = re.sub(r"\s+", "", m.group(3))
        try:
            if int(a) % int(mod) != int(b) % int(mod):
                return m.group(0)
        except Exception:
            return m.group(0)
        return f"{a} \\equiv {b} \\pmod{{{mod}}}"

    # 1) a + b ± od{m}（同余等价式）
    latex = re.sub(
        r"(-?\s*\d+(?:\s+\d+)*)\s*\+\s*(\d+(?:\s+\d+)*)\s*\\pm\s+" + OD + r"\s*\\\{\s*((?:\d\s*)+)\\\}",
        _equiv_plus, latex,
    )

    # 2) = 1 6 4 ± od{1 2} → = 16 ≡ 4 (mod 12)：拆最后一位作余数，并校验同余
    def _equiv_digits(m: re.Match) -> str:
        digits = re.sub(r"\s+", "", m.group(1))
        mod = re.sub(r"\s+", "", m.group(2))
        if len(digits) < 3:
            return m.group(0)
        left, right = digits[:-1], digits[-1]
        try:
            if int(left) % int(mod) != int(right):
                return m.group(0)
        except Exception:
            return m.group(0)
        return f"= {left} \\equiv {right} \\pmod{{{mod}}}"

    latex = re.sub(
        r"=\s*((?:\d\s+){2,}\d)\s*\\pm\s+" + OD + r"\s*\\\{\s*((?:\d\s*)+)\\\}",
        _equiv_digits, latex,
    )

    # 3) 已归一化过的残留：-4 + 8 \bmod 12 / = 164 \bmod 12
    latex = re.sub(
        r"(-?\s*\d+)\s*\+\s*(\d+)\s*\\bmod\s*\{?(\d+)\}?",
        lambda m: _equiv_plus(m) if int(re.sub(r"\s+", "", m.group(1))) % int(m.group(3)) == int(m.group(2)) % int(m.group(3)) else m.group(0),
        latex,
    )

    def _equiv_bmod_merged(m: re.Match) -> str:
        digits, mod = m.group(1), m.group(2)
        if len(digits) < 3:
            return m.group(0)
        left, right = digits[:-1], digits[-1]
        try:
            if int(left) % int(mod) != int(right):
                return m.group(0)
        except Exception:
            return m.group(0)
        return f"= {left} \\equiv {right} \\pmod{{{mod}}}"

    latex = re.sub(r"=\s*(\d{3,})\s*\\bmod\s*\{?(\d+)\}?", _equiv_bmod_merged, latex)

    # 4) 其余 ± od{m} 或 \operatorname{od}（必须带空格，避免误伤 \pmod）
    latex = re.sub(
        r"\\pm\s+" + OD + r"\s*\\\{\s*([^{}]*?)\s*\\\}",
        lambda m: r"\pmod{" + re.sub(r"\s+", "", m.group(1)) + "}",
        latex,
    )
    latex = re.sub(r"\\pm\s+" + OD + r"\b", r"\\bmod ", latex)
    latex = re.sub(r"\\operatorname\s*\{\s*od\s*\}", r"\\bmod", latex)
    return latex


def _fix_lost_overlines(latex: str) -> str:
    """OCR 常把上划线（非/反变量）丢成裸花括号：{AB} → \\overline{AB}。

    只在纯逻辑/布尔等式里做（含 =、不含分式/文本/环境/上下标之外的命令），
    避免误伤 \\frac{..}{..}、\\mathrm{..} 这类正常分组。
    """
    if "=" not in latex or re.search(r"\\frac|\\sqrt|\\text|\\begin|\\sum|\\int|\\left|\\right", latex):
        return latex

    latex = latex.replace(r"\{", "{").replace(r"\}", "}")

    # 只匹配位于行首、=、+ 后面的裸分组；用括号配对扫描，支持嵌套上下标
    out: list[str] = []
    i, n = 0, len(latex)
    while i < n:
        ch = latex[i]
        if ch == "{" and (i == 0 or latex[i - 1] in " \t\n=+"):
            depth, j = 1, i + 1
            while j < n and depth:
                if latex[j] == "{":
                    depth += 1
                elif latex[j] == "}":
                    depth -= 1
                j += 1
            if depth == 0:
                body = latex[i + 1:j - 1].strip()
                ok = bool(body) and bool(re.search(r"[A-Za-z]", body))
                ok = ok and not (set(re.findall(r"\\[A-Za-z]+", body)) - {"\\mathrm", "\\oplus"})
                ok = ok and bool(re.fullmatch(r"[A-Za-z0-9\s+\\{}_^\-]*", body))
                if ok:
                    out.append(r"\overline{" + body + "}")
                    i = j
                    continue
        out.append(ch)
        i += 1
    return "".join(out)


def _fix_misc_formulas(s: str) -> str:
    """几类可确定的 OCR 符号错误修复。"""
    # 重复关系符：\le \le → \le
    s = re.sub(r"\\(le|ge|ne)\s*\\\1", r"\\\1", s)
    # cases 的分段条件与表达式之间留出明显空隙，避免 2^{N+1}+X 与 -2^N≤X<0 粘在一起
    if "\\begin{cases}" in s:
        s = re.sub(r"&(?!\s*\\quad)", r"& \\quad ", s)
    # 伪 cases 残尾：\end{cases} {cases}
    s = re.sub(r"(\\end\{cases\})\s*(?:\{cases\}|\\\{\s*cases\s*\\\})", r"\1", s)
    s = re.sub(r"\\\{\s*cases\s*\\\}", "", s)
    # 原码整数分支：0, x → 0, X；2^N + X = 2^N + |X| → 2^N - X = 2^N + |X|
    s = re.sub(r"\b0,\s*x\s*&", "0, X &", s)
    s = re.sub(r"(2\^\{?N\}?)\s*\+\s*X\s*=\s*\1\s*\+\s*\|\s*X\s*\|", r"\1 - X = \1 + | X |", s)
    # 导数里的空集符号其实是 Φ：d∅/dt → dΦ/dt
    s = re.sub(r"\\mathrm\{d\}\s*\\emptyset\s*/\s*\\mathrm\{dt\}", r"\\mathrm{d}\\Phi/\\mathrm{dt}", s)
    s = re.sub(r"\bd\s*\\emptyset\s*/\s*dt\b", r"\\mathrm{d}\\Phi/\\mathrm{d}t", s)
    # x × 3 = x + (x 1) → x × 3 = x + (x << 1)
    s = re.sub(r"\(\s*([A-Za-z])\s+1\s*\)", r"(\1 \\ll 1)", s)
    # B6_MASK = 1 6 → B6_MASK = 1 << 6
    s = re.sub(r"B\s*6\s*(?:\\backslash\s*)?\\?_\s*M\s*A\s*S\s*K\s*=\s*1\s+6\b", r"\\text{B6\\_MASK} = 1 \\ll 6", s)
    s = re.sub(r"B6_MASK\s*=\s*16\b", r"\\text{B6\\_MASK} = 1 \\ll 6", s)
    # CRC 等式：M(x)·x^k + R(x) = Q(x)·G(x) → M(x)·x^k = Q(x)·G(x) + R(x)
    M = r"(?:\\mathrm\{M\}|M)"; X = r"(?:\\mathrm\{x\}|x)"
    K = r"\{?(?:\\mathrm\{k\}|k)\}?"
    s = re.sub(
        M + r"\s*\(\s*" + X + r"\s*\)\s*\\cdot\s*" + X + r"\^" + K + r"\s*\+\s*(?:\\mathrm\{R\}|R)\s*\(\s*" + X + r"\s*\)\s*=\s*(?:\\mathrm\{Q\}|Q)\s*\(\s*" + X + r"\s*\)\s*\\cdot\s*(?:\\mathrm\{G\}|G)\s*\(\s*" + X + r"\s*\)",
        r"M(x) \\cdot x^k = Q(x) \\cdot G(x) + R(x)", s,
    )
    # 加速比 / 吞吐率分母漏括号
    s = re.sub(r"/\s*\(([^()]*)\)\s*(?:\\mathrm\{T\}|T)\b", r"/((\1) \\mathrm{T})", s)
    s = re.sub(r"=\s*(?:\\mathrm\{nk\}|nk)\s*/\s*(?:\\mathrm\{k\}|k)\s*\+\s*(?:\\mathrm\{n\}|n)\s*-\s*1\b", r"= nk / (k + n - 1)", s)
    return s


def normalize_latex(src: str) -> str:
    """规范化一条数学公式（不含 $ 定界符）。幂等。"""
    if not src:
        return src
    s = src.strip()

    # 1) 控制词与 { 之间空格
    s = RE_CTRL_SPACE.sub(r"\\\1{", s)
    # OCR 常把整段公式塞进 \text{...}，里面还有 \oplus 等数学命令 → 去掉 \text 壳
    s = RE_TEXT_WRAP_MATH.sub(r"\1", s)
    s = RE_TEXT_WRAP_MATH.sub(r"\1", s)

    # 2) OCR 上下标伪影
    s = RE_CARET_WEDGE_BRACED.sub(r"^{\1}", s)     # ^ {\wedge} \{N\} → ^{N}
    s = RE_CARET_WEDGE.sub("^", s)
    s = re.sub(r"\\backslash\s*\\_", "_", s)       # B6 \backslash \_ MASK → B6_MASK
    s = s.replace(r"\_", "_")                      # 数学模式里的 \_ 是下标
    s = RE_SUB_MINUS.sub(r"\1", s)                 # _{-}i → _i
    s = RE_ESCAPED_TEXT_SCRIPT.sub(r"\1{\2}", s)   # _\{\text{原}\} → _{\text{原}}
    s = RE_ESCAPED_SCRIPT_GROUP.sub(r"\1{\2}", s)  # _\{\mathrm{i}+1\} → _{\mathrm{i}+1}
    s = _fix_pseudo_cases(s)
    s = RE_EMPTY_SUP_ESC.sub("^{*}", s)            # ^\{\} → ^{*}
    s = RE_EMPTY_SUP.sub("^{*}", s)                # ^{} → ^{*}
    s = RE_TRAILING_CARET.sub("^{*}", s)           # 行内 $G^$ → $G^*$

    # 3) 取模 / 求和
    s = _fix_bmod(s)
    s = _fix_sigma(s)
    s = _fix_misc_formulas(s)

    # 4) \theta 当 0 用（只在下标位/明显数值位替换）
    s = re.sub(r"([_^])\s*\\theta\b", r"\1 0", s)
    s = re.sub(r"&\s*\\theta\s+([A-Za-z])\s*<", r"& 0 \\le \1 <", s)
    s = _fix_pseudo_cases(s)   # 上一步可能又造出可修的不等式
    # 非 cases 的 \backslash 多为除号
    s = re.sub(r"\\backslash\b", "/", s)

    # 5) 收紧上下标空格，再合并被拆散的数字/大写字母
    s = RE_SCRIPT_SPACE.sub(r"\1", s)
    s = RE_DIGIT_GAP.sub("", s)
    s = re.sub(r"(?<![A-Za-z\\])([A-Za-z])\s+(?=\d)", r"\1", s)   # M 1 → M1，B 6 → B6（不碰 \bmod 12 这类命令）
    s = RE_DECIMAL_GAP.sub(".", s)
    s = _join_upper_runs(s)
    s = RE_SCRIPT_TIGHT.sub(lambda m: m.group(1), s)
    s = re.sub(r"([_^])\{\s*-\s*([A-Za-z0-9]+)\s*\}", r"\1{-\2}", s)

    # 6) \mathrm{...} 里夹着下标时拆开
    s = _expand_mathrm_scripts(s)
    s = _fix_misc_formulas(s)
    s = _fix_lost_overlines(s)
    return s.strip()


# ---------------------------------------------------------------- Markdown 层面

REG_DOLLAR = re.compile(
    r"(?<!\\)\$(r\d+|R\d+|t\d+|s\d+|a[0-7]|v[01]|x\d+|ra|sp|gp|tp|fp|zero|pc|lo|hi)(?![A-Za-z0-9_])"
)
BAD_INLINE_B = re.compile(
    r"\$\s*\\\$\s*\[\s*([A-Za-z])\s*\]\s*_\s*\$\s*\{\s*([^{}]+?)\s*\}\$?"
)
RE_DISPLAY = re.compile(r"(?<!\\)\$\$(.*?)(?<!\\)\$\$", re.S)
RE_FENCE = re.compile(r"^(```|~~~).*?^\1[^\n]*$", re.M | re.S)


def _single_dollar_count(line: str) -> int:
    """一行里未被转义、且不属于 $$ 的 $ 个数。"""
    s = re.sub(r"\\\$", "", line)
    s = s.replace("$$", "")
    return s.count("$")


def _escape_registers(text: str) -> str:
    """只处理数学区之外的汇编寄存器（$r3、$t0…），避免被当公式定界符。"""
    out, pos = [], 0
    for m in RE_DISPLAY.finditer(text):
        out.append(_escape_registers_inline(text[pos:m.start()]))
        out.append(m.group(0))
        pos = m.end()
    out.append(_escape_registers_inline(text[pos:]))
    return "".join(out)


def _escape_registers_inline(seg: str) -> str:
    # 寄存器写法（$r3、$t0…）一律不当公式定界符
    return REG_DOLLAR.sub(r"\\$\1", seg)


def _join_broken_inline(text: str) -> str:
    """把被换行（甚至空行）拆成两半的行内公式拼回一行。"""
    lines = text.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.strip() == "$$" or ln.lstrip().startswith(("```", "~~~", "#", "|", "![")):
            out.append(ln)
            i += 1
            continue
        if _single_dollar_count(ln) % 2 == 1:
            j = i + 1
            pieces = [ln.rstrip()]
            while j < len(lines):
                if _single_dollar_count(" ".join(pieces)) % 2 == 0:
                    break
                nxt = lines[j]
                if not nxt.strip():
                    j += 1
                    continue
                if nxt.lstrip().startswith(("#", "|", "![", "$$", "```", "~~~")):
                    break
                pieces.append(nxt.strip())
                j += 1
            if _single_dollar_count(" ".join(pieces)) % 2 == 0 and j > i + 1:
                out.append(" ".join(pieces))
                i = j
                continue
        out.append(ln)
        i += 1
    return "\n".join(out)


def _normalize_segment(seg: str) -> str:
    """处理一段非代码文本：$$ 块 + 行内 $...$ + 坏公式。"""
    seg = BAD_INLINE_B.sub(r"$[\1]_{\\text{\2}}$", seg)
    seg = _escape_registers(seg)
    seg = _join_broken_inline(seg)

    out: list[str] = []
    pos = 0
    for m in RE_DISPLAY.finditer(seg):
        out.append(_normalize_inline_part(seg[pos:m.start()]))
        body = normalize_latex(m.group(1))
        out.append("$$\n" + body + "\n$$" if "\n" in m.group(1).strip() or body else "$$" + body + "$$")
        pos = m.end()
    out.append(_normalize_inline_part(seg[pos:]))
    return "".join(out)


def _normalize_inline_part(seg: str) -> str:
    def repl(m: re.Match) -> str:
        inner = m.group(1)
        if inner.strip() == "":
            return m.group(0)
        return "$" + normalize_latex(inner) + "$"
    return re.sub(r"(?<!\\)\$([^$\n]+?)(?<!\\)\$", repl, seg)


def normalize_markdown(text: str) -> tuple[str, dict]:
    """整篇 Markdown 规范化；代码块原样保留。返回 (新文本, 统计)。"""
    stats = {"math": 0, "handled": 0}
    out: list[str] = []
    pos = 0
    for m in RE_FENCE.finditer(text):
        out.append(_normalize_segment(text[pos:m.start()]))
        out.append(m.group(0))
        pos = m.end()
    out.append(_normalize_segment(text[pos:]))
    new = "".join(out)
    stats["math"] = len(RE_DISPLAY.findall(new)) + len(re.findall(r"(?<!\\)\$[^$\n]+?(?<!\\)\$", new))
    return new, stats


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    p = Path(a.path)
    txt = p.read_text(encoding="utf-8")
    new, stats = normalize_markdown(txt)
    print(f"公式规范化：{stats['math']} 处公式，字符 {len(txt):,} → {len(new):,}")
    if new != txt and not a.dry_run:
        p.write_text(new, encoding="utf-8")
        print("已写回", p.name)
    elif new == txt:
        print("无需修改")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())