"""Cross-format export helpers supporting PDF, DOCX, PNG, and JPG outputs."""

from __future__ import annotations

import io
from typing import Tuple

import pymupdf as fitz
from docx import Document
from docx.shared import Inches
from PIL import Image


def _images_to_docx(images: list[Image.Image]) -> bytes:
    """Embed one or more page images full-width into a clean DOCX document."""
    doc = Document()
    section = doc.sections[0]
    section.top_margin = Inches(0.3)
    section.bottom_margin = Inches(0.3)
    section.left_margin = Inches(0.3)
    section.right_margin = Inches(0.3)

    usable_w = section.page_width.inches - section.left_margin.inches - section.right_margin.inches

    for idx, im in enumerate(images):
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        buf.seek(0)
        p = doc.add_paragraph()
        p.add_run().add_picture(buf, width=Inches(usable_w))
        if idx < len(images) - 1:
            doc.add_page_break()

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _docx_to_pdf_bytes(docx_bytes: bytes) -> bytes:
    """Render DOCX paragraphs and tables into a clean PDF using PyMuPDF."""
    d = Document(io.BytesIO(docx_bytes))
    pdf = fitz.open()
    page = pdf.new_page(width=595, height=842)
    y = 54.0
    margin_x = 50.0
    max_w = 595.0 - 2 * margin_x

    def ensure_space(needed: float) -> None:
        nonlocal page, y
        if y + needed > 790:
            page = pdf.new_page(width=595, height=842)
            y = 54.0

    # Render inline images if present in document
    for shape in d.inline_shapes:
        try:
            r_id = shape._inline.graphic.graphicData.pic.blipFill.blip.embed
            img_part = d.part.related_parts[r_id]
            img_bytes = img_part.blob
            im = Image.open(io.BytesIO(img_bytes))
            iw, ih = im.size
            disp_w = min(140.0, iw)
            disp_h = disp_w * (ih / max(1, iw))
            ensure_space(disp_h + 12)
            x0 = (595.0 - disp_w) / 2.0
            page.insert_image(fitz.Rect(x0, y, x0 + disp_w, y + disp_h), stream=img_bytes)
            y += disp_h + 14
        except Exception:
            continue

    for p in d.paragraphs:
        txt = p.text.strip()
        if not txt:
            y += 10
            continue
        fs = 12.0
        if p.runs and p.runs[0].font.size:
            fs = float(p.runs[0].font.size.pt)
        is_bold = any(r.bold for r in p.runs if r.text.strip())
        fontname = "hebo" if is_bold else "helv"
        lines = max(1, int(fitz.get_text_length(txt, fontname=fontname, fontsize=fs) // max_w) + 1)
        ensure_space(lines * (fs * 1.4) + 8)
        rect = fitz.Rect(margin_x, y, margin_x + max_w, y + lines * (fs * 1.5) + 12)
        align = 1 if p.alignment == 1 else (2 if p.alignment == 2 else 0)
        page.insert_textbox(rect, txt, fontname=fontname, fontsize=fs, align=align, color=(0.1, 0.12, 0.16))
        y += lines * (fs * 1.45) + 8

    for tbl in d.tables:
        for row in tbl.rows:
            row_txt = "   |   ".join(c.text.strip() for c in row.cells)
            ensure_space(22)
            page.insert_text(fitz.Point(margin_x, y + 12), row_txt, fontname="helv", fontsize=11, color=(0.15, 0.18, 0.22))
            y += 22

    return pdf.tobytes(garbage=3, deflate=True)


def convert_output(
    raw_bytes: bytes,
    source_ext: str,
    target_ext: str,
) -> Tuple[bytes, str, str]:
    """Convert cloned document bytes from source_ext to target_ext.

    Returns (output_bytes, media_type, final_ext).
    """
    src = source_ext.lower()
    tgt = target_ext.lower()
    if tgt == "jpeg":
        tgt = "jpg"

    if tgt == "original" or tgt == src or (src in ("jpg", "jpeg") and tgt == "jpg"):
        media_map = {
            "pdf": "application/pdf",
            "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "png": "image/png",
            "jpg": "image/jpeg",
            "jpeg": "image/jpeg",
            "webp": "image/webp",
            "bmp": "image/bmp",
        }
        return raw_bytes, media_map.get(src, "application/octet-stream"), src

    # Normalize source to PDF or Images for conversion
    if src == "docx":
        pdf_bytes = _docx_to_pdf_bytes(raw_bytes)
        if tgt == "pdf":
            return pdf_bytes, "application/pdf", "pdf"
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        pix = doc[0].get_pixmap(dpi=200)
        im = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        buf = io.BytesIO()
        fmt = "JPEG" if tgt == "jpg" else "PNG"
        im.save(buf, format=fmt, quality=95)
        return buf.getvalue(), ("image/jpeg" if tgt == "jpg" else "image/png"), tgt

    if src == "pdf":
        doc = fitz.open(stream=raw_bytes, filetype="pdf")
        page_imgs = []
        for page in doc:
            pix = page.get_pixmap(dpi=200, alpha=False)
            page_imgs.append(Image.frombytes("RGB", [pix.width, pix.height], pix.samples))

        if tgt == "docx":
            return _images_to_docx(page_imgs), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"

        if tgt in ("png", "jpg"):
            if len(page_imgs) == 1:
                out_im = page_imgs[0]
            else:
                # Stitch multi-page PDF vertically into one image
                max_w = max(im.width for im in page_imgs)
                total_h = sum(im.height for im in page_imgs)
                out_im = Image.new("RGB", (max_w, total_h), (255, 255, 255))
                y_off = 0
                for im in page_imgs:
                    out_im.paste(im, (0, y_off))
                    y_off += im.height
            buf = io.BytesIO()
            fmt = "JPEG" if tgt == "jpg" else "PNG"
            out_im.save(buf, format=fmt, quality=95)
            return buf.getvalue(), ("image/jpeg" if tgt == "jpg" else "image/png"), tgt

    # Source is an image
    im = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
    if tgt in ("png", "jpg"):
        buf = io.BytesIO()
        fmt = "JPEG" if tgt == "jpg" else "PNG"
        im.save(buf, format=fmt, quality=95)
        return buf.getvalue(), ("image/jpeg" if tgt == "jpg" else "image/png"), tgt

    if tgt == "pdf":
        pdf = fitz.open()
        w_pt = im.width * 72.0 / 150.0
        h_pt = im.height * 72.0 / 150.0
        page = pdf.new_page(width=w_pt, height=h_pt)
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        page.insert_image(page.rect, stream=buf.getvalue())
        return pdf.tobytes(garbage=3, deflate=True), "application/pdf", "pdf"

    if tgt == "docx":
        return _images_to_docx([im]), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"

    return raw_bytes, "application/octet-stream", src
