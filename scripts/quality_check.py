#!/usr/bin/env python
# -*- coding: utf-8 -*-
r"""
自动质检：扫描 MinerU 输出的 Markdown + images，报出可定位的异常。

用法：
    python scripts/quality_check.py "E:/ProjectsMonth202612/output/书名"
    python scripts/quality_check.py <书名目录> --json

输出：控制台报告 + 同目录 quality-report.md
局限：只做机械检查，公式语义是否正确无法判断，必须配合人工抽检。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# 常见合法的 LaTeX 命令前缀（用于初筛"编造命令"，非穷举）
KNOWN_PREFIX = (
    "frac", "sqrt", "sum", "int", "prod", "lim", "log", "ln", "sin", "cos", "tan",
    "alpha", "beta", "gamma", "delta", "epsilon", "varepsilon", "zeta", "eta", "theta",
    "lambda", "mu", "nu", "xi", "pi", "rho", "sigma", "tau", "phi", "varphi", "chi",
    "psi", "omega", "Gamma", "Delta", "Theta", "Lambda", "Xi", "Pi", "Sigma", "Phi",
    "Psi", "Omega", "times", "cdot", "pm", "mp", "div", "leq", "geq", "neq", "approx",
    "equiv", "sim", "infty", "partial", "nabla", "forall", "exists", "in", "notin",
    "subset", "subseteq", "cup", "cap", "emptyset", "rightarrow", "leftarrow",
    "Rightarrow", "Leftarrow", "leftrightarrow", "to", "mapsto", "ldots", "cdots",
    "dots", "vdots", "ddots", "begin", "end", "left", "right", "text", "mathrm",
    "mathbf", "mathit", "mathcal", "mathbb", "operatorname", "overline", "underline",
    "hat", "bar", "vec", "dot", "ddot", "bar", "quad", "qquad", "hspace", "vspace",
    "mathrm", "circ", "prime", "angle", "triangle", "odot", "otimes", "oplus",
    "leqslant", "geqslant", "because", "therefore", "mid", "vert", "Vert",
    "array", "matrix", "pmatrix", "bmatrix", "vmatrix", "cases", "aligned", "align",
    "label", "tag", "nonumber", "notag", "displaystyle", "limits", "binom", "choose",
    "sinh", "cosh", "tanh", "arcsin", "arccos", "arctan", "exp", "max", "min", "sup",
    "inf", "det", "dim", "ker", "deg", "gcd", "bmod", "pmod", "mod",
    "le", "ge", "ne", "lt", "gt", "ll", "gg", "neg", "colon", "leftarrow", "rightarrow",
    "wedge", "vee", "backslash", "xleftarrow", "xrightarrow", "overset", "underset",
    "stackrel", "substack", "mathbb", "mathfrak", "mathbf", "boldsymbol", "bm",
    "limits", "nolimits", "phantom", "hphantom", "vphantom", "color", "boxed",
    "iff", "implies", "gets", "nleftarrow", "nrightarrow", "Leftrightarrow",
    "Longrightarrow", "Longleftarrow", "longleftrightarrow", "uparrow", "downarrow",
    "nearrow", "searrow", "perp", "parallel", "cong", "propto", "prime", "backprime",
)


def load_text(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


def check(txt: str, md_path: Path) -> dict:
    issues: list[dict] = []

    # 计算正文用：去掉代码块和行内代码后再查公式配平
    body = re.sub(r"```.*?```", "", txt, flags=re.S)
    body = re.sub(r"~~~.*?~~~", "", body, flags=re.S)
    body = re.sub(r"`[^`\n]*`", "", body)

    # 1. $ 配平（先按真正的 $$…$$ 块成对剥离，余下的才是行内 $）
    inline_zone = re.sub(r"(?<!\\)\$\$(.*?)(?<!\\)\$\$", "", body, flags=re.S)
    single = len(re.findall(r"(?<!\\)\$", inline_zone.replace("\\$", "")))
    if single % 2 != 0:
        issues.append({"level": "error", "type": "美元符号未配对",
                       "detail": f"行内公式 $ 出现 {single} 次（奇数）"})

    # 2. $$ 成对 + 空公式
    dbl = len(re.findall(r"(?<!\\)\$\$", body))
    if dbl % 2 != 0:
        issues.append({"level": "error", "type": "独立公式未闭合",
                       "detail": f"$$ 出现 {dbl} 次（奇数）"})
    blocks = re.findall(r"(?<!\\)\$\$(.*?)(?<!\\)\$\$", body, flags=re.S)
    empty = sum(1 for b in blocks if not b.strip())
    if empty:
        issues.append({"level": "error", "type": "空公式",
                       "detail": f"{empty} 处独立公式内容为空（识别失败）"})

    # 3. \left / \right 数量
    nl, nr = len(re.findall(r"\\left", body)), len(re.findall(r"\\right", body))
    if nl != nr:
        issues.append({"level": "error", "type": "括号未配对",
                       "detail": f"\\left {nl} 个，\\right {nr} 个"})

    # 5. 可疑 LaTeX 命令
    cmds = set(re.findall(r"\\([A-Za-z]{2,})", txt))
    suspicious = sorted(c for c in cmds if c not in KNOWN_PREFIX)
    if suspicious:
        issues.append({"level": "warn", "type": "可疑公式命令",
                       "detail": "、".join("\\" + c for c in suspicious[:30])})

    # 6. 超长行（可能是多行公式被合并成一行）
    over = [(i + 1, len(ln)) for i, ln in enumerate(txt.splitlines()) if len(ln) > 2000]
    if over:
        issues.append({"level": "warn", "type": "超长行",
                       "detail": "行号 " + "、".join(str(i) for i, _ in over[:20])})

    # 7. 图片引用完整性
    refs = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", txt)
    missing = []
    for r in refs:
        r2 = r.split(" ")[0].strip('<>')
        if r2.startswith("http"):
            continue
        if not (md_path.parent / r2).exists():
            missing.append(r2)
    if missing:
        issues.append({"level": "error", "type": "图片引用缺失",
                       "detail": f"{len(missing)} 个引用找不到文件，如：{missing[:5]}"})

    # 8. 图片数量比对（按文件名去重，避免 webp/png 同名副本被重复计数）
    img_dir = md_path.parent / "images"
    if img_dir.exists():
        stems = {p.stem for p in img_dir.iterdir() if p.is_file()}
        n_file = len(stems)
        n_ref = len({Path(r.split(" ")[0].strip('<>')).stem
                     for r in refs if not r.startswith("http")})
        if n_file != n_ref:
            issues.append({"level": "warn", "type": "图片数量不一致",
                           "detail": f"images 目录 {n_file} 张，正文引用 {n_ref} 张"
                                     f"（差值多为公式图或未被引用的区域）"})
        if n_file == 0 and refs:
            issues.append({"level": "error", "type": "图片丢失",
                           "detail": "正文有图片引用但 images 目录为空"})

    # 9. 乱码率（非常用字符占比）
    bad = len(re.findall(r"[\ufffd\u0000-\u0008\u000b\u000c\u000e-\u001f]", txt))
    ratio = bad / max(len(txt), 1)
    if ratio > 0.01:
        issues.append({"level": "error", "type": "乱码偏高",
                       "detail": f"异常字符 {bad} 个，占比 {ratio:.2%}"})

    # 10. 残留页眉页脚
    leftover = re.findall(r"^\s*(?:第\s*\d+\s*页(?:\s*[/，,]?\s*共\s*\d+\s*页)?|-\s*\d+\s*-)\s*$",
                          txt, re.M)
    if leftover:
        issues.append({"level": "warn", "type": "残留页码",
                       "detail": f"{len(leftover)} 行疑似页眉页脚，如：{leftover[:3]}"})

    # 11. 连续重复段落
    paras = [p.strip() for p in re.split(r"\n\s*\n", txt) if len(p.strip()) > 40]
    dup = [i for i in range(1, len(paras)) if paras[i] == paras[i - 1]]
    if dup:
        issues.append({"level": "warn", "type": "重复段落",
                       "detail": f"{len(dup)} 处相邻段落完全相同（可能跨页重复识别）"})

    # 12. 页数比对
    cj = list(md_path.parent.glob("*content*.json"))
    if cj:
        try:
            data = json.loads(cj[0].read_text(encoding="utf-8"))
            pages = set()
            def walk(o):
                if isinstance(o, dict):
                    for k, v in o.items():
                        if k in ("page_idx", "page_no", "page") and isinstance(v, int):
                            pages.add(v)
                        walk(v)
                elif isinstance(o, list):
                    for x in o:
                        walk(x)
            walk(data)
            if pages:
                issues.append({"level": "info", "type": "页数",
                               "detail": f"content.json 覆盖 {len(pages)} 页（最大页码 {max(pages)}）"})
        except Exception as e:  # noqa: BLE001
            issues.append({"level": "info", "type": "无法解析 content.json", "detail": str(e)})

    return {
        "file": str(md_path),
        "chars": len(txt),
        "formula_inline": single // 2,
        "formula_block": dbl // 2,
        "images": len(refs),
        "issues": issues,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("target", help="书名目录，或单个 .md 文件")
    ap.add_argument("--json", action="store_true", help="仅输出 JSON")
    ap.add_argument("-o", "--report", default="", help="报告写入路径（默认：目标为目录时写 目录/quality-report.md；目标为文件时不写）")
    a = ap.parse_args()

    t = Path(a.target)
    if t.is_file():
        mds = [t]
    elif t.is_dir():
        mds = sorted(t.glob("*.md"))
        mds = [m for m in mds if not m.name.startswith(("quality-report", "原始markdown"))]
    else:
        print(f"路径不存在：{t}", file=sys.stderr)
        return 2

    if not mds:
        print("未找到 Markdown 产物。", file=sys.stderr)
        return 2

    reports = [check(load_text(m), m) for m in mds]

    if a.json:
        print(json.dumps(reports, ensure_ascii=False, indent=2))
        return 0

    lines_out = ["# 自动质检报告", ""]
    total_err = total_warn = 0
    for r in reports:
        err = [i for i in r["issues"] if i["level"] == "error"]
        warn = [i for i in r["issues"] if i["level"] == "warn"]
        total_err += len(err)
        total_warn += len(warn)
        print(f"\n=== {Path(r['file']).name} ===")
        print(f"字符 {r['chars']}｜行内公式 {r['formula_inline']}｜独立公式 "
              f"{r['formula_block']}｜图片 {r['images']}")
        if not r["issues"]:
            print("  未发现异常")
        for i in r["issues"]:
            mark = {"error": "[X]", "warn": "[!]", "info": "[i]"}[i["level"]]
            print(f"  {mark} {i['type']}: {i['detail']}")
        lines_out += [f"## {Path(r['file']).name}", "",
                      f"- 字符数：{r['chars']}",
                      f"- 行内公式：{r['formula_inline']}",
                      f"- 独立公式：{r['formula_block']}",
                      f"- 图片：{r['images']}", ""]
        if r["issues"]:
            lines_out += ["| 级别 | 类型 | 说明 |", "|---|---|---|"]
            lines_out += [f"| {i['level']} | {i['type']} | {i['detail']} |" for i in r["issues"]]
        else:
            lines_out.append("未发现异常")
        lines_out.append("")

    report_path: Path | None = Path(a.report) if a.report else ((t / "quality-report.md") if t.is_dir() else None)
    if report_path is not None:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text("\n".join(lines_out), encoding="utf-8")
        print(f"\n报告已写入：{report_path}")

    print(f"\n合计：error {total_err} 项，warn {total_warn} 项")
    print("注意：本检查只抓机械错误，公式语义与阅读顺序必须人工抽检（docs\\07）。")
    return 1 if total_err else 0


if __name__ == "__main__":
    raise SystemExit(main())
