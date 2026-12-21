# -*- coding: utf-8 -*-
"""上传前的格式归一：Word(.docx/.doc) → PDF；多张图片 → 合并成一份 PDF。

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
MAX_IMAGES = 300

WORD_LABEL = "Word（.docx / .doc）"
IMAGE_LABEL = "图片（.png / .jpg / .jpeg / .webp / .bmp / .tif / .gif）"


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