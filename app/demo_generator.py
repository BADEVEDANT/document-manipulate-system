"""Generate realistic demo certificates and documents with logos, seals, and sample info files."""

from __future__ import annotations

import io
import json
import math
from pathlib import Path

import pymupdf as fitz  # PyMuPDF
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt, RGBColor
from PIL import Image, ImageDraw


def _draw_seal_png(size: int = 240) -> bytes:
    """Create a crisp gold/navy emblem seal PNG for DOCX demo."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx, cy = size // 2, size // 2

    # Outer scalloped/double ring
    draw.ellipse((8, 8, size - 8, size - 8), fill=(22, 45, 86, 255), outline=(196, 154, 62, 255), width=6)
    draw.ellipse((24, 24, size - 24, size - 24), outline=(230, 194, 102, 255), width=3)

    # Inner star/diamond emblem
    pts = []
    for i in range(16):
        ang = i * math.pi / 8
        r = 52 if i % 2 == 0 else 28
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    draw.polygon(pts, fill=(212, 168, 72, 255))
    draw.ellipse((cx - 16, cy - 16, cx + 16, cy + 16), fill=(22, 45, 86, 255))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _create_certificate_pdf(out_path: Path) -> None:
    """Create a landscape Certificate of Achievement PDF with cream background, double border, and vector seal."""
    doc = fitz.open()
    page = doc.new_page(width=842, height=595)  # A4 Landscape

    navy = (0.09, 0.18, 0.34)
    gold = (0.76, 0.58, 0.20)
    cream = (0.992, 0.980, 0.945)
    charcoal = (0.18, 0.20, 0.24)
    muted = (0.42, 0.45, 0.50)

    # Cream parchment background
    page.draw_rect(page.rect, color=None, fill=cream)

    # Outer navy + inner gold decorative borders
    page.draw_rect(fitz.Rect(24, 24, 818, 571), color=navy, width=4)
    page.draw_rect(fitz.Rect(34, 34, 808, 561), color=gold, width=1.8)

    # Corner accents
    for cx, cy in [(34, 34), (808, 34), (34, 561), (808, 561)]:
        page.draw_circle(fitz.Point(cx, cy), 6, color=gold, fill=gold)

    # Vector Logo / Seal at top center
    seal_cx, seal_cy = 421, 96
    page.draw_circle(fitz.Point(seal_cx, seal_cy), 32, color=gold, fill=navy, width=2.5)
    page.draw_circle(fitz.Point(seal_cx, seal_cy), 25, color=gold, width=1.2)
    # Star inside seal
    star_pts = []
    for i in range(10):
        ang = -math.pi / 2 + i * math.pi / 5
        r = 16 if i % 2 == 0 else 7
        star_pts.append(fitz.Point(seal_cx + r * math.cos(ang), seal_cy + r * math.sin(ang)))
    page.draw_polyline(star_pts + [star_pts[0]], color=gold, fill=gold, width=1)

    def center_text(y: float, text: str, font: str, size: float, color: tuple[float, float, float]) -> None:
        w = fitz.get_text_length(text, fontname=font, fontsize=size)
        page.insert_text(fitz.Point(421 - w / 2, y), text, fontname=font, fontsize=size, color=color)

    center_text(155, "VERTIQ ACADEMY OF ENGINEERING", "hebo", 12, gold)
    center_text(200, "CERTIFICATE OF ACHIEVEMENT", "tibo", 30, navy)
    center_text(238, "This certificate is proudly presented to", "tiit", 14, muted)

    # Recipient Name (centered, large)
    center_text(295, "Aarav Sharma", "tibo", 34, navy)
    page.draw_line(fitz.Point(240, 308), fitz.Point(602, 308), color=gold, width=1.5)

    center_text(340, "for successfully completing the intensive program in", "tiro", 14, charcoal)
    center_text(378, "Full-Stack Systems & Document Engineering", "hebo", 20, navy)

    def put_text(x: float, y: float, text: str, font: str, size: float, color: tuple[float, float, float]) -> None:
        page.insert_text(fitz.Point(x, y), text, fontname=font, fontsize=size, color=color)

    # Bottom metadata & signature blocks
    put_text(95, 455, "Issued On:", "hebo", 10, muted)
    put_text(95, 475, "November 15, 2026", "tiro", 13, charcoal)

    put_text(95, 505, "Certificate ID:", "hebo", 10, muted)
    put_text(95, 523, "VQ-2026-8841", "cour", 12, navy)

    # Signature line & cursive-like vector flourish on right
    sig_x = 565
    flourish = [
        fitz.Point(sig_x + 10, 465),
        fitz.Point(sig_x + 35, 442),
        fitz.Point(sig_x + 55, 468),
        fitz.Point(sig_x + 85, 448),
        fitz.Point(sig_x + 125, 462),
    ]
    page.draw_polyline(flourish, color=navy, width=1.8)
    page.draw_line(fitz.Point(550, 475), fitz.Point(740, 475), color=charcoal, width=1)
    put_text(575, 493, "Dr. Elena Vance", "hebo", 12, navy)
    put_text(575, 510, "Director of Certification", "tiro", 10, muted)

    doc.save(out_path)


def _create_invoice_pdf(out_path: Path) -> None:
    """Create a realistic corporate Invoice PDF with colored header banner, logo, and table."""
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)  # A4 Portrait

    navy = (0.09, 0.17, 0.31)
    accent = (0.16, 0.45, 0.78)
    white = (1.0, 1.0, 1.0)
    dark = (0.15, 0.17, 0.20)
    muted = (0.45, 0.48, 0.52)
    light_bg = (0.95, 0.97, 0.99)

    def put_text(x: float, y: float, text: str, font: str, size: float, color: tuple[float, float, float]) -> None:
        page.insert_text(fitz.Point(x, y), text, fontname=font, fontsize=size, color=color)

    # Header banner
    page.draw_rect(fitz.Rect(0, 0, 595, 115), color=None, fill=navy)
    # Vector hexagon logo
    logo_cx, logo_cy = 58, 58
    hex_pts = [
        fitz.Point(logo_cx + 22 * math.cos(i * math.pi / 3), logo_cy + 22 * math.sin(i * math.pi / 3))
        for i in range(6)
    ]
    page.draw_polyline(hex_pts + [hex_pts[0]], color=white, fill=accent, width=2)
    put_text(49, 64, "V", "hebo", 20, white)

    put_text(95, 54, "VERTIQ SOLUTIONS INC.", "hebo", 18, white)
    put_text(95, 74, "420 Tech Park Blvd, Austin, TX 78701", "helv", 10, (0.8, 0.85, 0.92))
    put_text(445, 62, "INVOICE", "hebo", 26, white)

    # Metadata block
    put_text(48, 155, "Billed To:", "hebo", 11, accent)
    put_text(48, 175, "Marcus Sterling", "hebo", 13, dark)
    put_text(48, 193, "Sterling Logistics Ltd.", "helv", 11, dark)
    put_text(48, 211, "marcus@sterlinglogistics.com", "helv", 10, muted)

    put_text(360, 155, "Invoice Number:", "hebo", 10, muted)
    put_text(460, 155, "INV-2026-1042", "cour", 11, dark)

    put_text(360, 178, "Invoice Date:", "hebo", 10, muted)
    put_text(460, 178, "Nov 10, 2026", "helv", 11, dark)

    put_text(360, 201, "Due Date:", "hebo", 10, muted)
    put_text(460, 201, "Dec 10, 2026", "helv", 11, dark)

    # Table header
    page.draw_rect(fitz.Rect(48, 255, 547, 283), color=None, fill=light_bg)
    put_text(58, 273, "Description", "hebo", 10, navy)
    put_text(350, 273, "Qty", "hebo", 10, navy)
    put_text(415, 273, "Rate", "hebo", 10, navy)
    put_text(485, 273, "Amount", "hebo", 10, navy)

    # Row 1
    put_text(58, 308, "Enterprise Document Automation Setup", "helv", 10.5, dark)
    put_text(355, 308, "1", "helv", 10.5, dark)
    put_text(415, 308, "$2,400.00", "helv", 10.5, dark)
    put_text(485, 308, "$2,400.00", "helv", 10.5, dark)
    page.draw_line(fitz.Point(48, 322), fitz.Point(547, 322), color=(0.88, 0.90, 0.93), width=0.8)

    # Row 2
    put_text(58, 345, "Custom Template Integration & QA", "helv", 10.5, dark)
    put_text(355, 345, "2", "helv", 10.5, dark)
    put_text(415, 345, "$450.00", "helv", 10.5, dark)
    put_text(485, 345, "$900.00", "helv", 10.5, dark)
    page.draw_line(fitz.Point(48, 360), fitz.Point(547, 360), color=(0.88, 0.90, 0.93), width=0.8)

    # Total box
    page.draw_rect(fitz.Rect(350, 395, 547, 435), color=navy, fill=light_bg, width=1.2)
    put_text(365, 420, "Total Due:", "hebo", 12, navy)
    put_text(465, 420, "$3,300.00", "hebo", 13, accent)

    put_text(48, 780, "Thank you for your business. Please remit payment within 30 days.", "helv", 9.5, muted)
    doc.save(out_path)


def _create_certificate_docx(out_path: Path) -> None:
    """Create a styled Word Certificate DOCX with an embedded PNG seal logo and table."""
    doc = Document()

    # Seal image centered at top
    seal_bytes = _draw_seal_png()
    p_img = doc.add_paragraph()
    p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_img.add_run().add_picture(io.BytesIO(seal_bytes), width=Inches(1.1))

    p_org = doc.add_paragraph()
    p_org.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r_org = p_org.add_run("VERTIQ ACADEMY OF ENGINEERING")
    r_org.bold = True
    r_org.font.size = Pt(12)
    r_org.font.color.rgb = RGBColor(196, 154, 62)

    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r_title = p_title.add_run("CERTIFICATE OF COMPLETION")
    r_title.bold = True
    r_title.font.size = Pt(24)
    r_title.font.color.rgb = RGBColor(22, 45, 86)

    p_sub = doc.add_paragraph()
    p_sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r_sub = p_sub.add_run("This is to certify that")
    r_sub.italic = True
    r_sub.font.size = Pt(12)

    p_name = doc.add_paragraph()
    p_name.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r_name = p_name.add_run("Aarav Sharma")
    r_name.bold = True
    r_name.font.size = Pt(26)
    r_name.font.color.rgb = RGBColor(22, 45, 86)

    p_desc = doc.add_paragraph()
    p_desc.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r_desc = p_desc.add_run("has successfully completed the specialization in")
    r_desc.font.size = Pt(12)

    p_course = doc.add_paragraph()
    p_course.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r_course = p_course.add_run("Applied Document Systems")
    r_course.bold = True
    r_course.font.size = Pt(16)
    r_course.font.color.rgb = RGBColor(40, 100, 175)

    doc.add_paragraph("")
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Issued On:"
    tbl.cell(0, 1).text = "November 15, 2026"
    tbl.cell(1, 0).text = "Certificate ID:"
    tbl.cell(1, 1).text = "VQ-DOCX-5501"

    doc.save(out_path)


def ensure_demo_files(demo_dir: Path) -> list[dict[str, str]]:
    """Generate all demo documents and matching info files if not present."""
    demo_dir.mkdir(parents=True, exist_ok=True)

    cert_pdf = demo_dir / "demo_certificate.pdf"
    inv_pdf = demo_dir / "demo_invoice.pdf"
    cert_docx = demo_dir / "demo_certificate.docx"
    cert_png = demo_dir / "demo_certificate.png"

    _create_certificate_pdf(cert_pdf)
    _create_invoice_pdf(inv_pdf)
    _create_certificate_docx(cert_docx)

    # Render a crisp 150-DPI PNG certificate demo for testing image cloning
    pdf_doc = fitz.open(cert_pdf)
    pdf_doc[0].get_pixmap(dpi=150).save(str(cert_png))

    (demo_dir / "demo_certificate_info.txt").write_text(
        "Aarav Sharma: Priya Nair\n"
        "Full-Stack Systems & Document Engineering: Cloud Architecture & AI Systems\n"
        "Issued On: November 26, 2026\n"
        "Certificate ID: VQ-2026-9920\n",
        encoding="utf-8",
    )

    (demo_dir / "demo_invoice_info.json").write_text(
        json.dumps(
            {
                "Billed To": "Nadia Al-Mansoor",
                "Sterling Logistics Ltd.": "Al-Mansoor Global Trading",
                "marcus@sterlinglogistics.com": "nadia@almansoor.ae",
                "Invoice Number": "INV-2026-2099",
                "Invoice Date": "Nov 26, 2026",
                "Due Date": "Dec 26, 2026",
                "Total Due": "$4,850.00",
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    (demo_dir / "demo_certificate_docx_info.txt").write_text(
        "Aarav Sharma: Rohan Kulkarni\n"
        "Applied Document Systems: High-Speed Backend Engineering\n"
        "Issued On: November 26, 2026\n"
        "Certificate ID: VQ-DOCX-7742\n",
        encoding="utf-8",
    )

    return [
        {
            "id": "cert_pdf",
            "title": "Certificate of Achievement (PDF)",
            "description": "Cream parchment certificate with vector gold/navy seal, centered name, signature & ID.",
            "doc_file": "demo_certificate.pdf",
            "info_file": "demo_certificate_info.txt",
        },
        {
            "id": "invoice_pdf",
            "title": "Corporate Invoice (PDF)",
            "description": "Navy header banner, vector logo, client block, itemized table & total.",
            "doc_file": "demo_invoice.pdf",
            "info_file": "demo_invoice_info.json",
        },
        {
            "id": "cert_docx",
            "title": "Certificate of Completion (DOCX)",
            "description": "Word document with embedded PNG seal logo, styled headings & metadata table.",
            "doc_file": "demo_certificate.docx",
            "info_file": "demo_certificate_docx_info.txt",
        },
        {
            "id": "cert_png",
            "title": "Certificate Image (PNG)",
            "description": "Raster certificate image tested with Zero-AI RapidOCR & Telea inpainting.",
            "doc_file": "demo_certificate.png",
            "info_file": "demo_certificate_info.txt",
        },
    ]
