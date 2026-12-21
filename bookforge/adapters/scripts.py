# -*- coding: utf-8 -*-
"""薄封装：把现有 scripts\\ 下的能力以子进程方式调用，并解析进度输出。

约定：所有函数在失败时抛 RuntimeError（带日志尾部），取消时抛 Canceled。
"""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from .. import config
from .. import textrules

NOISE = re.compile(r"rope_parameters|Qwen2VLConfig")
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class Canceled(Exception):
    pass


def kill_tree(pid: int) -> None:
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
                creationflags=CREATE_NO_WINDOW,
            )
        else:
            os.kill(pid, 9)
    except Exception:
        pass


def run_proc(args: list[str], log_path: Path, on_line: Callable[[str], None] | None = None,
             cancel: threading.Event | None = None, timeout: float | None = None,
             cwd: Path | None = None) -> int:
    config.ensure_dirs()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    env = config.base_env()
    with open(log_path, "a", encoding="utf-8", errors="replace") as lf:
        lf.write(f"\n$ {' '.join(args)}\n")
        lf.flush()
        proc = subprocess.Popen(
            args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", bufsize=1, cwd=str(cwd) if cwd else None,
            env=env, creationflags=CREATE_NO_WINDOW,
        )
        q: "queue.Queue[str | None]" = queue.Queue()

        def reader() -> None:
            try:
                assert proc.stdout is not None
                for line in proc.stdout:
                    q.put(line)
            finally:
                q.put(None)

        t = threading.Thread(target=reader, daemon=True)
        t.start()
        deadline = time.time() + timeout if timeout else None
        while True:
            if cancel is not None and cancel.is_set():
                kill_tree(proc.pid)
                raise Canceled()
            try:
                line = q.get(timeout=0.2)
            except queue.Empty:
                if proc.poll() is not None and not t.is_alive() and q.empty():
                    break
                if deadline and time.time() > deadline:
                    kill_tree(proc.pid)
                    raise RuntimeError(f"子进程超时（{timeout:.0f}s）：{Path(args[0]).name}")
                continue
            if line is None:
                break
            s = line.rstrip("\r\n")
            if NOISE.search(s):
                continue
            lf.write(s + "\n")
            lf.flush()
            if on_line:
                try:
                    on_line(s)
                except Exception:
                    pass
        rc = proc.wait()
        lf.write(f"[exit] {rc}\n")
        lf.flush()
    return rc


def tail_log(log_path: Path, n: int = 12) -> str:
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(lines[-n:])
    except Exception:
        return ""


def run_script(script: str, args: list[str], log_path: Path, **kw) -> int:
    return run_proc([config.PYTHON, str(config.SCRIPTS_DIR / script), *args], log_path, **kw)


def need_ok(rc: int, log_path: Path, what: str) -> None:
    if rc != 0:
        raise RuntimeError(f"{what} 失败（退出码 {rc}）\n{tail_log(log_path)}")


# ---------------- 体检 / 方案 ----------------

def profile_book(pdf: Path, out_json: Path, log_path: Path, cancel=None) -> dict:
    rc = run_script("30-profile-book.py", [str(pdf), "-o", str(out_json)], log_path, cancel=cancel, timeout=180)
    need_ok(rc, log_path, "书籍体检")
    return json.loads(out_json.read_text(encoding="utf-8"))


def make_plan(profile_json: Path, plan_json: Path, log_path: Path, metrics_json: Path | None = None, cancel=None) -> dict:
    args = ["--profile", str(profile_json), "-o", str(plan_json)]
    if metrics_json:
        args += ["--metrics", str(metrics_json)]
    rc = run_script("31-plan.py", args, log_path, cancel=cancel, timeout=120)
    need_ok(rc, log_path, "方案决策")
    return json.loads(plan_json.read_text(encoding="utf-8"))


def probe_metrics(middle_json: Path, out_json: Path, log_path: Path, cancel=None) -> dict:
    rc = run_script("32-probe-metrics.py", [str(middle_json), "-o", str(out_json)], log_path, cancel=cancel, timeout=120)
    need_ok(rc, log_path, "抽样指标统计")
    return json.loads(out_json.read_text(encoding="utf-8"))


# ---------------- 解析 ----------------

# tqdm 进度行：VLM Predict:  81%|██ | 1203/1488 [04:59<01:12, 3.95it/s]
TQDM_RE = re.compile(r"(\d+)%\|[^|]*\|\s*(\d+)/(\d+)\s*\[")


def parse_tqdm_fraction(line: str) -> float | None:
    m = TQDM_RE.search(line)
    if not m:
        return None
    cur, total = int(m.group(2)), int(m.group(3))
    if total <= 0:
        return None
    return max(0.0, min(1.0, cur / total))


def parse_chunk_timeout(span_pages: int) -> float:
    """解析超时：按页数给足预算（默认每页 300s，至少 1 小时）。

    扫描件整页 VLM OCR 在消费级显卡上约 1～1.5 分钟/页，100 页一段需要 2 小时上下，
    原先写死的 3600s 必然在段中途被杀。可用环境变量 BOOKFORGE_MINERU_TIMEOUT 覆盖
    （单位秒，0 表示不设超时）；取消任务仍走 cancel 事件，不受该超时影响。
    """
    env = os.environ.get("BOOKFORGE_MINERU_TIMEOUT", "").strip()
    if env:
        try:
            return max(0.0, float(env))
        except ValueError:
            pass
    return max(3600.0, max(1, int(span_pages)) * 300.0)


def mineru_parse(pdf: Path, out_zip: Path, tier: str, ocr_mode: str, pages: str | None,
                 log_path: Path, on_line=None, cancel=None, timeout: float | None = None) -> None:
    if timeout is None:
        timeout = parse_chunk_timeout(0)
    args = [config.PYTHON, "-m", config.MINERU_MODULE, "parse", str(pdf), "-o", str(out_zip),
            "--format", "zip", "--tier", tier, "--ocr-mode", ocr_mode]
    if pages:
        args += ["--pages", pages]
    rc = run_proc(args, log_path, on_line=on_line, cancel=cancel, timeout=timeout)
    if rc != 0 or not out_zip.exists():
        raise RuntimeError(f"MinerU 解析失败（退出码 {rc}，{'未生成 zip' if not out_zip.exists() else 'zip 已生成'}）\n{tail_log(log_path)}")


def unzip_file(zp: Path, dest: Path) -> None:
    import zipfile

    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zp) as z:
        z.extractall(dest)


def find_middle_json(d: Path) -> Path | None:
    for name in ("middle_json.json", "middle.json"):
        if (d / name).exists():
            return d / name
    c = list(d.rglob("middle*.json"))
    return c[0] if c else None


# ---------------- 合并 / 质检 ----------------

def merge_chunks(slug: str, log_path: Path, on_line=None, cancel=None) -> int:
    rc = run_script("13-merge-chunks.py", ["--book", slug], log_path, on_line=on_line, cancel=cancel, timeout=1800)
    need_ok(rc, log_path, "合并分段")
    return rc


def _quality_md_target(book_dir: Path, log_path: Path, cancel=None) -> Path | None:
    """为质检找到要检查的 Markdown：优先书名目录顶层 *.md（整本解析 / reflow 产物）；

    保真版式分块解析后顶层没有 md，则退到 merged 的合并 Markdown；还没有就用 merged（或整本）的
    middle_json.json 现场重建一份，避免「未找到 Markdown 产物」导致质检失败。
    """
    top = [m for m in sorted(book_dir.glob("*.md")) if not m.name.startswith("quality-report")]
    if top:
        return None  # 让 quality_check 直接检查整个书名目录（与原行为一致）
    merged_dir = book_dir / "merged"
    merged_md = merged_dir / "markdown-合并.md"
    merged_json = merged_dir / "middle_json.json"
    candidates: list[tuple[Path, Path]] = []
    if merged_json.exists():
        candidates.append((merged_json, merged_md))
    whole_json = book_dir / "middle_json.json"
    if whole_json.exists():
        candidates.append((whole_json, book_dir / f"{book_dir.name}.md"))
    for mid, out_md in candidates:
        if out_md.exists() and out_md.stat().st_size > 0:
            with open(log_path, "a", encoding="utf-8") as lf:
                lf.write(f"[quality] 书名目录无顶层 md，改用 {_rel(out_md)} 作为质检对象\n")
            return out_md
        out_md.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as lf:
            lf.write(f"[quality] 书名目录无顶层 md，从 {_rel(mid)} 重建 Markdown 供质检：{_rel(out_md)}\n")
        rc = run_script("md_from_json.py", [str(mid), "-o", str(out_md), "--images-dir", "images"],
                        log_path, cancel=cancel, timeout=600)
        if rc == 0 and out_md.exists() and out_md.stat().st_size > 0:
            return out_md
        with open(log_path, "a", encoding="utf-8") as lf:
            lf.write(f"[quality] 从 {_rel(mid)} 重建 Markdown 失败（退出码 {rc}）\n")
    return None


def _rel(p: Path) -> str:
    try:
        return str(p.relative_to(config.ROOT))
    except Exception:
        return str(p)


def quality_check(book_dir: Path, log_path: Path, cancel=None) -> int:
    report = book_dir / "quality-report.md"
    target = _quality_md_target(book_dir, log_path, cancel=cancel)
    if target is None and not [m for m in book_dir.glob("*.md") if not m.name.startswith("quality-report")]:
        raise RuntimeError("质检失败：输出目录里既没有 Markdown 产物，也没有可用于重建的 middle_json.json（请先完成「解析 / 合并」）")
    args = [str(target if target is not None else book_dir), "-o", str(report)]
    rc = run_script("quality_check.py", args, log_path, cancel=cancel, timeout=300)
    if rc not in (0, 1):  # 1 = 有 error 项但报告已生成
        raise RuntimeError(f"质检脚本异常（退出码 {rc}）\n{tail_log(log_path)}")
    return rc


# ---------------- 构建 ----------------

def _normalize_images(src: Path, dst: Path) -> tuple[int, int, int]:
    """把插图统一转 png；按 (mtime,size) 指纹判断是否需要重转（修复旧脚本 stale png 问题）。"""
    from PIL import Image

    dst.mkdir(parents=True, exist_ok=True)
    fp_file = dst / ".fingerprint.json"
    try:
        fp = json.loads(fp_file.read_text(encoding="utf-8"))
    except Exception:
        fp = {}
    n = skip = bad = 0
    if not src.is_dir():
        return n, skip, bad
    for f in src.iterdir():
        if not f.is_file() or f.name.startswith("."):
            continue
        out = dst / (f.stem + ".png")
        sig = f"{f.stat().st_mtime_ns}:{f.stat().st_size}"
        if out.exists() and fp.get(f.name) == sig:
            skip += 1
            continue
        try:
            im = Image.open(f)
            im = im.convert("RGBA") if im.mode in ("RGBA", "LA", "P") else im.convert("RGB")
            im.save(out, "PNG", optimize=True)
            fp[f.name] = sig
            n += 1
        except Exception:
            bad += 1
    fp_file.write_text(json.dumps(fp, ensure_ascii=False), encoding="utf-8")
    return n, skip, bad


def _pick_middle(book_dir: Path) -> tuple[Path, Path]:
    mid = book_dir / "merged" / "middle_json.json"
    imgs = book_dir / "merged" / "images"
    if not mid.exists():
        mid = book_dir / "middle_json.json"
        imgs = book_dir / "images"
    if not mid.exists():
        raise RuntimeError("找不到 middle_json.json（先完成解析与合并）")
    return mid, imgs


def _typst_compile(typst: str, cwd: Path, src: str, out_pdf: Path, log_path: Path, cancel=None) -> Path:
    """typst 编译：先写 .building.pdf 再原子替换为成品；成品被占用时给出可读报错。"""
    tmp_pdf = out_pdf.with_name(out_pdf.stem + ".building.pdf")
    try:
        if tmp_pdf.exists():
            tmp_pdf.unlink()
    except OSError:
        pass
    rc = run_proc([typst, "compile", src, str(tmp_pdf)], log_path, cancel=cancel, timeout=900, cwd=cwd)
    if rc != 0 or not tmp_pdf.exists():
        raise RuntimeError(f"typst 编译失败（退出码 {rc}）\n{tail_log(log_path)}")
    try:
        os.replace(tmp_pdf, out_pdf)
    except PermissionError:
        try:
            tmp_pdf.unlink()
        except OSError:
            pass
        raise RuntimeError(f"成品 PDF 正被其他程序占用（如 PDF 阅读器或浏览器预览窗口），无法覆盖：{out_pdf}\n请关闭占用它的程序后重试「仅排版」。")
    return out_pdf


def build_preserve(book_dir: Path, plan: dict | None, log_path: Path, cancel=None, rules: list | None = None) -> Path:
    mid, img_src = _pick_middle(book_dir)
    page_pt = (plan or {}).get("page_pt")
    if not page_pt:
        prof = book_dir / "book-profile.json"
        if prof.exists():
            page_pt = json.loads(prof.read_text(encoding="utf-8")).get("page_pt")
    if not page_pt:
        raise RuntimeError("缺少页面尺寸（book-profile.json）")
    typst = config.find_typst()
    if not typst:
        raise RuntimeError("缺少 typst 可执行文件")
    build = book_dir / "_build"
    (build / "images").mkdir(parents=True, exist_ok=True)
    n, skip, bad = _normalize_images(img_src, build / "images")
    with open(log_path, "a", encoding="utf-8") as lf:
        lf.write(f"[build] 插图归一化：转换 {n} 张，已有 {skip} 张，失败 {bad} 张\n")
    layout = build / "layout.typ"
    args = [str(mid), "--page-pt", f"{page_pt[0]},{page_pt[1]}", "-o", str(layout), "--images-dir", "images"]
    if rules is None:
        rules = textrules.load_rules()
    if rules:
        rules_file = build / "text-rules.json"
        rules_file.write_text(json.dumps(rules, ensure_ascii=False, indent=2), encoding="utf-8")
        args += ["--rules", str(rules_file)]
        with open(log_path, "a", encoding="utf-8") as lf:
            lf.write(f"[build] 应用文本规则 {len(rules)} 条："
                     + "；".join(f"{r['mode']}「{r['find']}」" + (f"→「{r['replace']}」" if r["mode"] != "drop" else "（整块删除）") for r in rules) + "\n")
    rc = run_script("build_preserve.py", args, log_path, cancel=cancel, timeout=600)
    need_ok(rc, log_path, "保真排版生成")
    out_pdf = book_dir / f"{book_dir.name}.pdf"
    return _typst_compile(typst, build, "layout.typ", out_pdf, log_path, cancel=cancel)


def _apply_ai_patches(book_dir: Path, md: Path, log_path: Path, cancel=None) -> None:
    """应用 AI 行级补丁（AI-03 可疑行清洗 ai-clean.patch.json、AI-08 跨页断段合并 ai-join.patch.json）。

    只在 build 参数 ai_patch=1 时调用；补丁里每条都带 original，只有当前行与 original 完全一致才应用，
    否则跳过（避免行号漂移改错正文）。不改写任何文字：drop 删行、replace 换成模型的 new_text（已服务端校验）、join 拼接两行原文。
    """
    import json as _json

    from .. import textrules as _tr

    text = md.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    before = len(lines)
    notes: list[str] = []
    clean_p = book_dir / "ai-clean.patch.json"
    if clean_p.exists():
        try:
            patch = _json.loads(clean_p.read_text(encoding="utf-8"))
            items = patch.get("items") or []
            drop_idx, repl = set(), {}
            applied = skipped = 0
            for it in items:
                try:
                    no = int(it.get("line_no"))
                except Exception:
                    continue
                if no < 1 or no > len(lines):
                    skipped += 1
                    continue
                if lines[no - 1].strip() != str(it.get("original") or "").strip():
                    skipped += 1
                    continue
                if it.get("action") == "drop":
                    drop_idx.add(no - 1)
                    applied += 1
                elif it.get("action") == "replace":
                    repl[no - 1] = str(it.get("new_text") or "")
                    applied += 1
            new_lines = []
            for i, ln in enumerate(lines):
                if i in drop_idx:
                    continue
                new_lines.append(repl.get(i, ln))
            lines = new_lines
            notes.append(f"AI 清洗补丁：应用 {applied} 条，跳过 {skipped} 条")
        except Exception as e:  # noqa: BLE001
            notes.append(f"AI 清洗补丁读取失败（已忽略）：{e}")
    join_p = book_dir / "ai-join.patch.json"
    if join_p.exists():
        try:
            patch = _json.loads(join_p.read_text(encoding="utf-8"))
            items = patch.get("items") or []
            join_at: dict[int, str] = {}
            applied = skipped = 0
            for it in items:
                try:
                    no = int(it.get("line_no"))
                except Exception:
                    continue
                if no < 1 or no >= len(lines):
                    skipped += 1
                    continue
                a, b = lines[no - 1], lines[no]
                if a.strip() != str(it.get("original") or "").strip() or b.strip() != str(it.get("next_original") or "").strip():
                    skipped += 1
                    continue
                join_at[no - 1] = a.rstrip() + b.strip()
                applied += 1
            if join_at:
                out, i = [], 0
                consumed: set[int] = set()
                while i < len(lines):
                    if i in join_at and (i + 1) not in consumed:
                        out.append(join_at[i])
                        consumed.add(i + 1)
                        i += 2
                        continue
                    out.append(lines[i])
                    i += 1
                lines = out
            notes.append(f"AI 断段合并补丁：应用 {applied} 处，跳过 {skipped} 处")
        except Exception as e:  # noqa: BLE001
            notes.append(f"AI 断段合并补丁读取失败（已忽略）：{e}")
    out_text = "\n".join(lines) + "\n"
    # 若配置了全局文本规则，补丁后再套一次（避免补丁里的 new_text 仍需规则清洗）
    if notes:
        md.write_text(out_text, encoding="utf-8")
        with open(log_path, "a", encoding="utf-8") as lf:
            lf.write(f"[build] {'；'.join(notes)}（行数 {before} → {len(lines)}）\n")


def build_reflow(book_dir: Path, slug: str, title: str, log_path: Path, cancel=None, use_ai_patch: bool = False,
                 header: dict | None = None, plan: dict | None = None, src_pdf: str | None = None,
                 rules: list | None = None) -> Path:
    from PIL import Image

    mid_file = book_dir / "middle_json.json"
    merged_mid = book_dir / "merged" / "middle_json.json"
    md = book_dir / f"{slug}.md"
    img_dir = book_dir / "images"

    # 若解析产物在 merged/，先把 merged 的 middle_json 与 images 作为重排输入
    if merged_mid.exists() and not mid_file.exists():
        mid_file = merged_mid
        merged_imgs = book_dir / "merged" / "images"
        if merged_imgs.is_dir():
            img_dir.mkdir(exist_ok=True)
            for f in merged_imgs.iterdir():
                if f.is_file():
                    shutil.copy2(f, img_dir / f.name)

    if mid_file.exists():
        backup = book_dir / "原始markdown-未结构化.md"
        if md.exists() and not backup.exists():
            shutil.copy2(md, backup)
        rc = run_script("md_from_json.py", [str(mid_file), "-o", str(md), "--images-dir", "images"],
                        log_path, cancel=cancel, timeout=600)
        need_ok(rc, log_path, "从 middle_json 重建 Markdown")
    if not md.exists():
        raise RuntimeError(f"找不到 {md.name}（先完成解析）")

    rc = run_script("clean_md.py", [str(md)], log_path, cancel=cancel, timeout=300)
    need_ok(rc, log_path, "Markdown 清洗")

    if rules is None:
        rules = textrules.load_rules()
    if rules:
        with open(log_path, "a", encoding="utf-8") as lf:
            lf.write(f"[build] 应用文本规则 {len(rules)} 条（重排版式按行处理）："
                     + "；".join(f"{r['mode']}「{r['find']}」" + (f"→「{r['replace']}」" if r["mode"] != "drop" else "（整行删除）") for r in rules) + "\n")
        textrules.apply_to_markdown(md, rules, log_path)

    if use_ai_patch:
        _apply_ai_patches(book_dir, md, log_path, cancel=cancel)

    # webp -> png（xelatex/typst 兼容）
    if img_dir.is_dir():
        for p in list(img_dir.glob("*.webp")):
            out = p.with_suffix(".png")
            if not out.exists():
                try:
                    Image.open(p).convert("RGBA").save(out, "PNG", optimize=True)
                except Exception:
                    pass
        raw = md.read_text(encoding="utf-8")
        fixed = raw.replace(".webp)", ".png)")
        if fixed != raw:
            md.write_text(fixed, encoding="utf-8")

    build = book_dir / "_build"
    (build / "images").mkdir(parents=True, exist_ok=True)
    if img_dir.is_dir():
        for f in img_dir.iterdir():
            if f.is_file():
                shutil.copy2(f, build / "images" / f.name)

    pandoc = config.find_pandoc()
    typst = config.find_typst()
    if not pandoc:
        raise RuntimeError("缺少 pandoc")
    if not typst:
        raise RuntimeError("缺少 typst")

    rc = run_proc([pandoc, str(md), "-o", str(build / "content.typ"), f"--resource-path={book_dir}",
                   "-f", "markdown+tex_math_dollars+pipe_tables-citations", "--wrap=none"],
                  log_path, cancel=cancel, timeout=600)
    need_ok(rc, log_path, "pandoc 转换")

    tpl = (config.CONFIG_DIR / "book-template.typ").read_text(encoding="utf-8")
    def _esc(s: str) -> str:
        return re.sub(r"([\\_*#$@\[\]<>])", r"\\\1", s or "")

    from .. import presentation
    plan_eff = dict(plan or {})
    if isinstance(header, dict) and not plan_eff.get("header"):
        plan_eff["header"] = header
    cfg = presentation.effective(plan_eff)
    hdr, ftr, wm, cv, tc, bk = cfg["header"], cfg["footer"], cfg["watermark"], cfg["cover"], cfg["toc"], cfg["back"]
    with open(log_path, "a", encoding="utf-8") as lf:
        lf.write(f"[build] 主题色：{presentation.THEMES[cfg['theme']]['name']}；页眉：{'开启' if hdr['enabled'] else '关闭'}"
                 f" · 左「{hdr['left']}」 · 右「{hdr['right']}」\n")
        lf.write(f"[build] 页脚：{'开启' if ftr['enabled'] else '关闭'} · 左「{ftr['left']}」 · 中「{ftr['center']}」 · 右「{ftr['right']}」\n")
        lf.write(f"[build] 封面：{'开启' if cv['enabled'] else '关闭'}（{'原书首页图片' if cv['style'] == 'image' else '纯色版式'}）；"
                 f"目录：{'开启' if tc['enabled'] else '关闭'}（标题「{tc['title']}」· 深度 {tc['depth']}）；尾页：{bk['kind']}\n")
        lf.write(f"[build] 水印：{'开启「' + wm['text'] + '」' if wm['enabled'] and wm['text'].strip() else '关闭'}\n")
    rendered = presentation.render(tpl, title, cfg, build, src_pdf=src_pdf, log=log_path)
    (build / "book.typ").write_text(rendered, encoding="utf-8")

    out_pdf = book_dir / f"{slug}.pdf"
    return _typst_compile(typst, build, "book.typ", out_pdf, log_path, cancel=cancel)


def build(book_dir: Path, plan: dict | None, slug: str, title: str, layout: str, log_path: Path, cancel=None,
          use_ai_patch: bool = False, src_pdf: str | None = None, rules: list | None = None) -> Path:
    if layout == "reflow":
        return build_reflow(book_dir, slug, title, log_path, cancel=cancel, use_ai_patch=use_ai_patch,
                            header=(plan or {}).get("header"), plan=plan, src_pdf=src_pdf, rules=rules)
    if use_ai_patch:
        with open(log_path, "a", encoding="utf-8") as lf:
            lf.write("[build] 当前方案为保真版式（preserve），AI 清洗/合并补丁仅支持重排（reflow）路线，已忽略 ai_patch\n")
    return build_preserve(book_dir, plan, log_path, cancel=cancel, rules=rules)