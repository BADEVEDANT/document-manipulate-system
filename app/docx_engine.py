"""Style-preserving DOCX extractor and in-place cloner."""

from __future__ import annotations

import io
from typing import Any

from docx import Document
from lxml import etree

from app.mapper import detect_entity_type

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _iter_all_paragraphs(doc: Document):
    """Yield (location_tag, paragraph) across body, tables, headers, footers, and textboxes."""
    for idx, p in enumerate(doc.paragraphs):
        yield f"body_p{idx}", p

    for t_idx, table in enumerate(doc.tables):
        for r_idx, row in enumerate(table.rows):
            for c_idx, cell in enumerate(row.cells):
                for p_idx, p in enumerate(cell.paragraphs):
                    yield f"tbl{t_idx}_r{r_idx}_c{c_idx}_p{p_idx}", p

    for s_idx, section in enumerate(doc.sections):
        for h_idx, p in enumerate(section.header.paragraphs):
            yield f"sec{s_idx}_hdr_p{h_idx}", p
        for f_idx, p in enumerate(section.footer.paragraphs):
            yield f"sec{s_idx}_ftr_p{f_idx}", p


def extract_docx_fields(docx_bytes: bytes) -> dict[str, Any]:
    """Extract editable text paragraphs/runs from a DOCX while leaving media/logos untouched."""
    doc = Document(io.BytesIO(docx_bytes))
    fields: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    prev_label = ""

    for loc, para in _iter_all_paragraphs(doc):
        text = para.text.strip()
        if not text:
            continue

        fid = loc
        if fid in seen_ids:
            continue
        seen_ids.add(fid)

        label_hint = ""
        if ":" in text and not text.endswith(":"):
            left, _ = text.split(":", 1)
            label_hint = left.strip()
        elif prev_label.endswith(":"):
            label_hint = prev_label.rstrip(":").strip()

        fields.append(
            {
                "id": fid,
                "page": 0,
                "text": para.text,
                "label_hint": label_hint,
                "entity_type": detect_entity_type(text),
                "is_bold": any(r.bold for r in para.runs if r.text.strip()),
                "font_size": (
                    round(para.runs[0].font.size.pt, 1)
                    if para.runs and para.runs[0].font.size
                    else None
                ),
            }
        )
        prev_label = text

    # Also scan XML textboxes (w:txbxContent//w:p) which python-docx doesn't expose directly
    txbx_paras = doc.element.xpath(".//w:txbxContent//w:p")
    for idx, p_el in enumerate(txbx_paras):
        t_nodes = p_el.xpath(".//w:t")
        full_text = "".join(t.text or "" for t in t_nodes)
        if not full_text.strip():
            continue
        fid = f"txbx_p{idx}"
        fields.append(
            {
                "id": fid,
                "page": 0,
                "text": full_text,
                "label_hint": "",
                "entity_type": detect_entity_type(full_text),
                "is_bold": False,
                "font_size": None,
            }
        )

    return {
        "file_type": "docx",
        "page_count": 1,
        "fields": fields,
        "previews": [],
    }


def _replace_paragraph_preserve_style(para, new_text: str) -> None:
    """Replace paragraph text while preserving the primary run's font, size, color, and bold/italic."""
    runs = para.runs
    if not runs:
        para.text = new_text
        return

    # Find the first non-empty run (usually carries the styling)
    primary_idx = 0
    for i, r in enumerate(runs):
        if r.text.strip():
            primary_idx = i
            break

    runs[primary_idx].text = new_text
    for i, r in enumerate(runs):
        if i != primary_idx:
            r.text = ""


def clone_docx(docx_bytes: bytes, replacements: dict[str, str]) -> bytes:
    """Apply field replacements in-place on the DOCX XML, preserving logos, borders, and styles."""
    doc = Document(io.BytesIO(docx_bytes))

    for loc, para in _iter_all_paragraphs(doc):
        if loc in replacements and replacements[loc] != para.text:
            _replace_paragraph_preserve_style(para, replacements[loc])

    # Replace in XML textboxes if targeted
    txbx_paras = doc.element.xpath(".//w:txbxContent//w:p")
    for idx, p_el in enumerate(txbx_paras):
        fid = f"txbx_p{idx}"
        if fid in replacements:
            t_nodes = p_el.xpath(".//w:t")
            if t_nodes:
                t_nodes[0].text = replacements[fid]
                for t in t_nodes[1:]:
                    t.text = ""

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()
