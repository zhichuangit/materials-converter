# -*- coding: utf-8 -*-
"""上传前的格式归一：Word(.docx/.doc) / Markdown → PDF；多张图片 → 合并成一份 PDF。

上传入口统一把非 PDF 素材先转成「一个 PDF」，后面的体检 / 方案 / 解析 / 重建
流水线完全不需要区分来源。
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from . import config

WORD_EXTS = (".docx", ".doc")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif")
MD_EXTS = (".md", ".markdown", ".mdown", ".mkd")
MAX_IMAGES = 300
MAX_MD_FILES = 300

WORD_LABEL = "Word（.docx / .doc）"
IMAGE_LABEL = "图片（.png / .jpg / .jpeg / .webp / .bmp / .tif / .gif）"
MD_LABEL = "Markdown（.md / .markdown）"


class IngestError(Exception):
    """转换失败，带面向用户的错误码与说明。"""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


_num_re = re.compile(r"(\d+)")


def natural_key(name: str) -> list:
    """自然排序键：img2.png 排在 img10.png 前面。"""
    return [int(t) if t.isdigit() else t.lower() for t in _num_re.split(Path(name).name)]


def clean_title(title: str) -> str:
    """书名清洗：去掉路径分隔符等非法字符，限制长度。"""
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", str(title or "")).strip(" ._")
    return s[:80].strip(" ._")


# ---------------------------------------------------------------- Word → PDF

def docx_to_pdf(src: Path, out_dir: Path, timeout: int = 300) -> Path:
    """用 LibreOffice 无头模式把 Word 文档转成 PDF，返回生成的 PDF 路径。

    src 必须带正确的扩展名（.docx / .doc），LibreOffice 靠扩展名识别格式。
    """
    soffice = config.find_soffice()
    if not soffice:
        raise IngestError(
            "NO_SOFFICE",
            "服务器上没有找到 LibreOffice，无法把 Word 转成 PDF。请安装 LibreOffice，或在环境变量 SOFFICE_PATH 里指定 soffice.exe 的路径。",
            501,
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    # 独立的用户配置目录，避免和正在运行的 LibreOffice 实例抢锁
    profile = out_dir / "lo-profile"
    cmd = [
        soffice,
        f"-env:UserInstallation={profile.resolve().as_uri()}",
        "--headless", "--norestore", "--nolockcheck", "--nodefault",
        "--convert-to", "pdf:writer_pdf_Export",
        "--outdir", str(out_dir),
        str(src),
    ]
    try:
        p = subprocess.run(
            cmd, capture_output=True, timeout=timeout, env=config.base_env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise IngestError("WORD_CONVERT_TIMEOUT", f"Word 转 PDF 超时（超过 {timeout} 秒），文档可能过大或已损坏", 422)
    except OSError as e:
        raise IngestError("WORD_CONVERT_FAIL", f"无法启动 LibreOffice：{e}", 500)

    out = out_dir / (src.stem + ".pdf")
    head = b""
    if out.exists():
        with open(out, "rb") as f:
            head = f.read(1024)
    if not out.exists() or b"%PDF-" not in head:
        tail = ((p.stderr or b"") + (p.stdout or b"")).decode("utf-8", errors="replace").strip()[-300:]
        raise IngestError(
            "WORD_CONVERT_FAIL",
            "Word 文档转 PDF 失败，可能文件已损坏、加密或不是有效的 Word 文档" + (f"（{tail}）" if tail else ""),
            422,
        )
    return out


# ---------------------------------------------------------------- Markdown → PDF

def _read_text_any(path: Path) -> str:
    """读取文本文件：优先 UTF-8（含 BOM），失败再试 GB18030，最后按 UTF-8 容错。"""
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def merge_markdown(files: list[tuple[str, Path]], out_md: Path) -> str:
    """把多个 Markdown 按给定顺序拼成一个 Markdown 文件（空行分隔），返回合并后的文本。"""
    parts: list[str] = []
    for name, path in files:
        text = _read_text_any(path).replace("\r\n", "\n").replace("\r", "\n").strip()
        if text:
            parts.append(text)
    if not parts:
        raise IngestError("MD_EMPTY", "Markdown 文件内容为空，没有可处理的文字", 422)
    merged = "\n\n".join(parts) + "\n"
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(merged, encoding="utf-8")
    return merged


def markdown_to_pdf(md_path: Path, out_dir: Path, timeout: int = 180) -> Path:
    """Markdown →（pandoc）docx →（LibreOffice）PDF，返回 PDF 路径。

    走 docx 中转可以复用 Word 那条已经验证过的 LibreOffice 转换链路，
    并且 pandoc 会把 $...$ 公式转成 OMML、表格转成 Word 表格，再由 LibreOffice 正常渲染。
    """
    pandoc = config.find_pandoc()
    if not pandoc:
        raise IngestError(
            "NO_PANDOC",
            "服务器上没有找到 pandoc，无法把 Markdown 转成 PDF。请安装 pandoc（winget install JohnMacFarlane.Pandoc）或检查 PATH。",
            501,
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    docx = out_dir / "markdown.docx"
    cmd = [
        pandoc, str(md_path), "-f", "markdown+tex_math_dollars+pipe_tables",
        "-t", "docx", "-o", str(docx),
        "--metadata", "lang=zh-CN",
    ]
    try:
        p = subprocess.run(
            cmd, capture_output=True, timeout=timeout, env=config.base_env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise IngestError("MD_CONVERT_TIMEOUT", f"Markdown 转文档超时（超过 {timeout} 秒），内容可能过大", 422)
    except OSError as e:
        raise IngestError("MD_CONVERT_FAIL", f"无法启动 pandoc：{e}", 500)
    if p.returncode != 0 or not docx.exists():
        tail = ((p.stderr or b"") + (p.stdout or b"")).decode("utf-8", errors="replace").strip()[-300:]
        raise IngestError("MD_CONVERT_FAIL", "Markdown 转换失败" + (f"（{tail}）" if tail else ""), 422)
    _normalize_md_docx(docx)
    return docx_to_pdf(docx, out_dir)


def _normalize_md_docx(docx: Path) -> None:
    """修正 pandoc 默认 docx 的版式：显式西文/中文字体（避免 LibreOffice 把西文渲染成斜体），并设为 A4 页面。

    只改 word/styles.xml 的字体声明与 word/document.xml 的节页面尺寸，其它部件原样拷贝。
    """
    import zipfile

    try:
        zin = zipfile.ZipFile(docx)
    except (OSError, zipfile.BadZipFile):
        return
    tmp = docx.with_suffix(".norm.docx")
    try:
        with zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == "word/styles.xml":
                    s = data.decode("utf-8")
                    # 正文：西文 Times New Roman，中文宋体；标题（major）：西文 Arial，中文黑体
                    s = re.sub(
                        r'<w:rFonts w:asciiTheme="majorHAnsi" w:eastAsiaTheme="majorEastAsia" w:hAnsiTheme="majorHAnsi" w:cstheme="majorBidi"([^/]*)/>',
                        r'<w:rFonts w:ascii="Arial" w:eastAsia="SimHei" w:hAnsi="Arial" w:cs="Arial"\1/>', s)
                    s = re.sub(
                        r'<w:rFonts w:asciiTheme="[^"]*" w:eastAsiaTheme="[^"]*" w:hAnsiTheme="[^"]*" w:cstheme="[^"]*"([^/]*)/>',
                        r'<w:rFonts w:ascii="Times New Roman" w:eastAsia="SimSun" w:hAnsi="Times New Roman" w:cs="Times New Roman"\1/>', s)
                    s = re.sub(
                        r'<w:rFonts w:asciiTheme="majorHAnsi" w:hAnsiTheme="majorHAnsi"([^/]*)/>',
                        r'<w:rFonts w:ascii="Arial" w:eastAsia="SimHei" w:hAnsi="Arial"\1/>', s)
                    s = re.sub(
                        r'<w:rFonts w:asciiTheme="[^"]*" w:hAnsiTheme="[^"]*"([^/]*)/>',
                        r'<w:rFonts w:ascii="Times New Roman" w:eastAsia="SimSun" w:hAnsi="Times New Roman"\1/>', s)
                    data = s.encode("utf-8")
                elif item.filename == "word/document.xml":
                    d = data.decode("utf-8")

                    def _fix_sect(m: re.Match) -> str:
                        blk = m.group(0)
                        pg = '<w:pgSz w:w="11906" w:h="16838"/>'
                        mar = '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" w:header="720" w:footer="720" w:gutter="0"/>'
                        if "<w:pgSz" in blk:
                            blk = re.sub(r'<w:pgSz[^>]*/>', pg, blk, count=1)
                        else:
                            blk = re.sub(r'(<w:sectPr[^>]*>)', r'\1' + pg, blk, count=1)
                        if "<w:pgMar" in blk:
                            blk = re.sub(r'<w:pgMar[^>]*/>', mar, blk, count=1)
                        else:
                            blk = blk.replace(pg, pg + mar, 1)
                        return blk

                    d = re.sub(r'<w:sectPr[^>]*>.*?</w:sectPr>', _fix_sect, d, flags=re.S)
                    data = d.encode("utf-8")
                zout.writestr(item, data)
        tmp.replace(docx)
    finally:
        tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------- 图片 → PDF

def _flatten_to_rgb(im):
    """把任意模式的图片统一成白底 RGB（透明区域铺白，避免变黑）。"""
    from PIL import Image

    if im.mode == "RGB":
        return im
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[-1])
        return bg
    return im.convert("RGB")


def images_to_pdf(images: list[tuple[str, Path]], out_pdf: Path, margin: float = 18.0) -> int:
    """把多张图片按给定顺序合并成一个 PDF（每张图一页，按 A4 等比缩放居中），返回页数。

    - 自动按 EXIF 方向旋正；透明背景铺白；统一转 JPEG 嵌入以控制体积。
    - 多帧图片（GIF / 多页 TIFF）只取第一帧。
    """
    from PIL import Image, ImageOps
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.pdfgen import canvas as pdfcanvas

    if not images:
        raise IngestError("NO_IMAGES", "没有可合并的图片")
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = out_pdf.parent / (out_pdf.stem + "_pages")
    tmp_dir.mkdir(parents=True, exist_ok=True)
    c = None
    try:
        for idx, (name, path) in enumerate(images, 1):
            try:
                with Image.open(path) as im:
                    im.seek(0)
                    im = ImageOps.exif_transpose(im)
                    rgb = _flatten_to_rgb(im)
                    w, h = rgb.size
                    if w < 1 or h < 1:
                        raise ValueError("图片尺寸为空")
                    jpg = tmp_dir / f"p{idx:04d}.jpg"
                    rgb.save(jpg, "JPEG", quality=92, optimize=True)
            except Exception as e:  # noqa: BLE001
                raise IngestError("IMAGE_DECODE_FAIL", f"第 {idx} 张图片「{name}」无法读取：{str(e)[:120]}", 422)

            page_w, page_h = A4
            if w > h:
                page_w, page_h = landscape(A4)
            if c is None:
                c = pdfcanvas.Canvas(str(out_pdf), pagesize=(page_w, page_h), invariant=1, pageCompression=1)
            else:
                c.setPageSize((page_w, page_h))
            avail_w, avail_h = page_w - 2 * margin, page_h - 2 * margin
            scale = min(avail_w / w, avail_h / h)
            dw, dh = w * scale, h * scale
            c.drawImage(str(jpg), (page_w - dw) / 2, (page_h - dh) / 2, width=dw, height=dh)
            c.showPage()
        assert c is not None
        c.save()
    finally:
        import shutil

        shutil.rmtree(tmp_dir, ignore_errors=True)
    return len(images)