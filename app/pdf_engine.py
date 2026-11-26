"""High-fidelity in-place PDF text extractor and cloner (zero-AI)."""

from __future__ import annotations

import base64
import io
import statistics
from collections import Counter
from pathlib import Path
from typing import Any

import pymupdf as fitz  # PyMuPDF
from PIL import Image

from app.image_engine import prepare_overlay_image
from app.mapper import detect_entity_type

WINDOWS_FONT_MATCHES: list[tuple[tuple[str, ...], str, str, str, str]] = [
    (("georgia",), "georgia.ttf", "georgiab.ttf", "georgiai.ttf", "georgiaz.ttf"),
    (("times", "nimbusrom"), "times.ttf", "timesbd.ttf", "timesi.ttf", "timesbi.ttf"),
    (("garamond", "palatino", "book", "cambria"), "BOOKOS.TTF", "BOOKOSB.TTF", "BOOKOSI.TTF", "BOOKOSBI.TTF"),
    (("calibri",), "calibri.ttf", "calibrib.ttf", "calibrii.ttf", "calibriz.ttf"),
    (("segoe",), "segoeui.ttf", "segoeuib.ttf", "segoeuii.ttf", "segoeuiz.ttf"),
    (("verdana",), "verdana.ttf", "verdanab.ttf", "verdanai.ttf", "verdanaz.ttf"),
    (("tahoma",), "tahoma.ttf", "tahomabd.ttf", "tahoma.ttf", "tahomabd.ttf"),
    (("consola",), "consola.ttf", "consolab.ttf", "consolai.ttf", "consolaz.ttf"),
    (("cour", "mono"), "cour.ttf", "courbd.ttf", "couri.ttf", "courbi.ttf"),
    (("brush", "script", "cursive", "callig"), "segoesc.ttf", "SCRIPTBL.TTF", "BRUSHSCI.TTF", "BRUSHSCI.TTF"),
    (("arial", "helv", "sans"), "arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"),
]


def _resolve_system_fontfile(font_name: str, flags: int) -> str | None:
    """Resolve a PDF font name + style flags to an exact Windows TrueType font file if available."""
    name = (font_name or "").lower()
    is_bold = bool(flags & 16) or any(k in name for k in ("bold", "black", "heavy", "demi", "medi"))
    is_italic = bool(flags & 2) or any(k in name for k in ("italic", "oblique", "slant"))

    for keywords, reg, bold, ital, bold_ital in WINDOWS_FONT_MATCHES:
        if any(kw in name for kw in keywords):
            chosen = bold_ital if (is_bold and is_italic) else (bold if is_bold else (ital if is_italic else reg))
            fp = Path("C:/Windows/Fonts") / chosen
            if fp.exists():
                return str(fp)
    return None


def _int_color_to_rgb(color_int: int) -> tuple[float, float, float]:
    """Convert PyMuPDF integer sRGB color to normalized (r, g, b) tuple."""
    r = ((color_int >> 16) & 0xFF) / 255.0
    g = ((color_int >> 8) & 0xFF) / 255.0
    b = (color_int & 0xFF) / 255.0
    return (r, g, b)


def _rgb_to_hex(rgb: tuple[float, float, float]) -> str:
    return "#{:02x}{:02x}{:02x}".format(
        int(round(rgb[0] * 255)),
        int(round(rgb[1] * 255)),
        int(round(rgb[2] * 255)),
    )


def _map_font_to_base14(font_name: str, flags: int) -> str:
    """Map PDF font name and style flags to PyMuPDF Base14 font code."""
    name = (font_name or "").lower()
    is_bold = bool(flags & 16) or any(k in name for k in ("bold", "black", "heavy", "demi", "medi"))
    is_italic = bool(flags & 2) or any(k in name for k in ("italic", "oblique", "slant"))

    if any(k in name for k in ("cour", "mono", "consol", "code")):
        if is_bold and is_italic:
            return "cobi"
        if is_bold:
            return "cobo"
        if is_italic:
            return "coit"
        return "cour"

    if any(k in name for k in ("times", "serif", "georgia", "garamond", "palatino", "cambria")):
        if is_bold and is_italic:
            return "tibi"
        if is_bold:
            return "tibo"
        if is_italic:
            return "tiit"
        return "tiro"

    # Default sans-serif (Helvetica / Arial / Calibri)
    if is_bold and is_italic:
        return "hebi"
    if is_bold:
        return "hebo"
    if is_italic:
        return "heit"
    return "helv"


def _merge_line_spans(raw_spans: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge adjacent spans on the same baseline with matching font/size/color."""
    if not raw_spans:
        return []

    merged: list[dict[str, Any]] = []
    for sp in raw_spans:
        text = sp["text"]
        if not text.strip():
            continue

        if merged:
            prev = merged[-1]
            same_line = abs(prev["origin"][1] - sp["origin"][1]) <= max(2.0, prev["font_size"] * 0.25)
            same_style = (
                prev["base14_font"] == sp["base14_font"]
                and abs(prev["font_size"] - sp["font_size"]) <= 0.6
                and prev["color_int"] == sp["color_int"]
            )
            gap = sp["bbox"][0] - prev["bbox"][2]
            if same_line and same_style and -2.0 <= gap <= prev["font_size"] * 0.85:
                sep = " " if gap > prev["font_size"] * 0.18 and not prev["text"].endswith(" ") and not text.startswith(" ") else ""
                prev["text"] = prev["text"] + sep + text
                prev["bbox"] = [
                    min(prev["bbox"][0], sp["bbox"][0]),
                    min(prev["bbox"][1], sp["bbox"][1]),
                    max(prev["bbox"][2], sp["bbox"][2]),
                    max(prev["bbox"][3], sp["bbox"][3]),
                ]
                continue

        merged.append(sp)

    return merged


def _assign_label_hints(spans: list[dict[str, Any]], page_width: float) -> None:
    """Infer label hints for each span using spatial neighbors (left or above)."""
    for i, sp in enumerate(spans):
        txt = sp["text"].strip()
        if ":" in txt and not txt.endswith(":"):
            sp["label_hint"] = txt.split(":", 1)[0].strip()
            continue

        x0, y0, x1, y1 = sp["bbox"]
        best_label = ""
        best_dist = 1e9

        for j, other in enumerate(spans):
            if i == j:
                continue
            otxt = other["text"].strip()
            if not otxt:
                continue
            ox0, oy0, ox1, oy1 = other["bbox"]

            # 1. Left neighbor on same row ending with ':'
            same_row = abs((y0 + y1) / 2 - (oy0 + oy1) / 2) <= max(6.0, sp["font_size"] * 0.7)
            if same_row and ox1 <= x0 + 4 and otxt.endswith(":"):
                dist = x0 - ox1
                if dist < best_dist and dist < page_width * 0.45:
                    best_dist = dist
                    best_label = otxt.rstrip(":").strip()

            # 2. Directly above neighbor ending with ':' or small uppercase label
            vert_gap = y0 - oy1
            horiz_overlap = min(x1, ox1) - max(x0, ox0)
            if 0 <= vert_gap <= sp["font_size"] * 2.2 and (horiz_overlap > -20 or abs((x0 + x1) / 2 - (ox0 + ox1) / 2) < 40):
                if otxt.endswith(":") or (other["font_size"] < sp["font_size"] * 0.8 and len(otxt) <= 32):
                    if vert_gap < best_dist:
                        best_dist = vert_gap
                        best_label = otxt.rstrip(":").strip()

        sp["label_hint"] = best_label


def extract_pdf_fields(pdf_bytes: bytes, preview_dpi: int = 120) -> dict[str, Any]:
    """Extract editable text fields, styles, bounding boxes, and page previews from a PDF."""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    all_fields: list[dict[str, Any]] = []
    all_graphics: list[dict[str, Any]] = []
    previews: list[dict[str, Any]] = []

    for page_idx, page in enumerate(doc):
        pw, ph = page.rect.width, page.rect.height
        page_dict = page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)
        raw_spans: list[dict[str, Any]] = []

        for block in page_dict.get("blocks", []):
            if block.get("type") == 1:
                # Embedded raster image
                ib = block.get("bbox", [])
                if len(ib) == 4 and (ib[2] - ib[0]) > 10 and (ib[3] - ib[1]) > 10:
                    all_graphics.append(
                        {
                            "id": f"p{page_idx}_g{len(all_graphics)}",
                            "page": page_idx,
                            "kind": "image",
                            "bbox": [round(float(v), 2) for v in ib],
                        }
                    )
                continue
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    txt = span.get("text", "")
                    if not txt.strip():
                        continue
                    fname = span.get("font", "Helvetica")
                    flags = span.get("flags", 0)
                    color_int = span.get("color", 0)
                    raw_spans.append(
                        {
                            "page": page_idx,
                            "text": txt,
                            "bbox": list(span["bbox"]),
                            "origin": list(span["origin"]),
                            "font_name": fname,
                            "base14_font": _map_font_to_base14(fname, flags),
                            "font_size": round(float(span["size"]), 2),
                            "flags": flags,
                            "color_int": color_int,
                            "color_rgb": _int_color_to_rgb(color_int),
                        }
                    )

        merged = _merge_line_spans(raw_spans)
        _assign_label_hints(merged, pw)

        for idx, sp in enumerate(merged):
            fid = f"p{page_idx}_f{idx}"
            cx = (sp["bbox"][0] + sp["bbox"][2]) / 2.0
            is_centered = abs(cx - pw / 2.0) <= 18.0
            all_fields.append(
                {
                    "id": fid,
                    "page": page_idx,
                    "text": sp["text"],
                    "label_hint": sp.get("label_hint", ""),
                    "entity_type": detect_entity_type(sp["text"]),
                    "bbox": [round(v, 2) for v in sp["bbox"]],
                    "origin": [round(v, 2) for v in sp["origin"]],
                    "font_name": sp["font_name"],
                    "base14_font": sp["base14_font"],
                    "font_family": (
                        "script" if any(k in sp["font_name"].lower() for k in ("script", "brush", "cursive", "callig"))
                        else ("serif" if sp["base14_font"].startswith("ti") else "sans")
                    ),
                    "font_size": sp["font_size"],
                    "is_bold": bool(sp["flags"] & 16) or "bo" in sp["base14_font"],
                    "color_hex": _rgb_to_hex(sp["color_rgb"]),
                    "color_rgb": sp["color_rgb"],
                    "centered": is_centered,
                    "page_width": round(pw, 2),
                    "page_height": round(ph, 2),
                }
            )

        # Detect vector graphic clusters (logos, seals, signatures, banners)
        # Filter out full-page backgrounds/borders BEFORE clustering so they don't swallow inner logos
        try:
            drawings = page.get_drawings()
            filtered_rects: list[fitz.Rect] = []
            for d in drawings:
                dr = fitz.Rect(d["rect"])
                if dr.width > pw * 0.75 and dr.height > ph * 0.75:
                    continue
                if dr.width < 2 and dr.height < 2:
                    continue
                filtered_rects.append(dr)

            # Simple greedy bounding-box clustering (10pt tolerance)
            clusters: list[fitz.Rect] = []
            for dr in filtered_rects:
                expanded = fitz.Rect(dr.x0 - 10, dr.y0 - 10, dr.x1 + 10, dr.y1 + 10)
                merged_idx = None
                for ci, cl in enumerate(clusters):
                    if expanded.intersects(cl):
                        clusters[ci] = cl | dr
                        merged_idx = ci
                        break
                if merged_idx is None:
                    clusters.append(dr)
        except Exception:
            clusters = []
        for rect in clusters:
            rw, rh = rect.width, rect.height
            # Skip tiny rules/dots and full-page backgrounds/borders
            if rw < 14 or rh < 14:
                continue
            if rw > pw * 0.80 and rh > ph * 0.80:
                continue
            if rw > pw * 0.85 and rh < 6:
                continue
            all_graphics.append(
                {
                    "id": f"p{page_idx}_g{len(all_graphics)}",
                    "page": page_idx,
                    "kind": "vector",
                    "bbox": [round(rect.x0, 2), round(rect.y0, 2), round(rect.x1, 2), round(rect.y1, 2)],
                }
            )

        # Render PNG preview for the UI
        pix = page.get_pixmap(dpi=preview_dpi)
        b64 = base64.b64encode(pix.tobytes("png")).decode("ascii")
        previews.append(
            {
                "page": page_idx,
                "width": round(pw, 2),
                "height": round(ph, 2),
                "image_data_url": f"data:image/png;base64,{b64}",
            }
        )

    family_counts = Counter(f.get("font_family", "sans") for f in all_fields)
    theme_family = family_counts.most_common(1)[0][0] if family_counts else "sans"

    return {
        "file_type": "pdf",
        "page_count": len(doc),
        "theme_family": theme_family,
        "fields": all_fields,
        "graphics": all_graphics,
        "previews": previews,
    }


def _sample_bg_color(pil_img: Image.Image, bbox: list[float], scale: float) -> tuple[float, float, float]:
    """Sample median RGB color from a thin border just outside the text bbox."""
    w, h = pil_img.size
    x0 = max(0, int(bbox[0] * scale) - 3)
    y0 = max(0, int(bbox[1] * scale) - 3)
    x1 = min(w - 1, int(bbox[2] * scale) + 3)
    y1 = min(h - 1, int(bbox[3] * scale) + 3)

    samples: list[tuple[int, int, int]] = []
    step_x = max(1, (x1 - x0) // 16)
    step_y = max(1, (y1 - y0) // 8)

    for x in range(x0, x1 + 1, step_x):
        samples.append(pil_img.getpixel((x, y0))[:3])
        samples.append(pil_img.getpixel((x, y1))[:3])
    for y in range(y0, y1 + 1, step_y):
        samples.append(pil_img.getpixel((x0, y))[:3])
        samples.append(pil_img.getpixel((x1, y))[:3])

    if not samples:
        return (1.0, 1.0, 1.0)

    r = statistics.median(p[0] for p in samples) / 255.0
    g = statistics.median(p[1] for p in samples) / 255.0
    b = statistics.median(p[2] for p in samples) / 255.0
    return (r, g, b)


def extract_pdf_region_png(pdf_bytes: bytes, page_idx: int, bbox: list[float], dpi: int = 240) -> tuple[bytes, int, int]:
    """Extract a crisp PNG snapshot of a specific PDF region for copy/paste/crop manipulation."""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    page = doc[page_idx]
    clip = fitz.Rect(bbox[0], bbox[1], bbox[2], bbox[3]) & page.rect
    pix = page.get_pixmap(dpi=dpi, clip=clip, alpha=False)
    return pix.tobytes("png"), pix.width, pix.height


def clone_pdf(
    pdf_bytes: bytes,
    replacements: dict[str, str],
    offsets: dict[str, dict[str, float]] | None = None,
    graphic_offsets: dict[str, dict[str, float]] | None = None,
    graphic_transforms: dict[str, dict[str, Any]] | None = None,
    added_texts: list[dict[str, Any]] | None = None,
    font_overrides: dict[str, dict[str, Any]] | None = None,
    added_images: list[dict[str, Any]] | None = None,
) -> bytes:
    """Redact modified/moved text and moved/deleted/cropped graphics in-place, then re-render losslessly."""
    offsets = offsets or {}
    graphic_offsets = graphic_offsets or {}
    graphic_transforms = graphic_transforms or {}
    added_texts = added_texts or []
    font_overrides = font_overrides or {}
    added_images = added_images or []

    # Merge legacy graphic_offsets into graphic_transforms cleanly
    merged_gfx: dict[str, dict[str, Any]] = {}
    for gid, off in graphic_offsets.items():
        merged_gfx[gid] = {"dx": off.get("dx", 0.0), "dy": off.get("dy", 0.0)}
    for gid, tr in graphic_transforms.items():
        merged_gfx[gid] = {**merged_gfx.get(gid, {}), **tr}

    extracted = extract_pdf_fields(pdf_bytes, preview_dpi=72)
    field_map = {f["id"]: f for f in extracted["fields"]}
    graphic_map = {g["id"]: g for g in extracted.get("graphics", [])}

    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    src_doc = fitz.open(stream=pdf_bytes, filetype="pdf")

    # Group targeted text fields and manipulated graphics by page
    text_by_page: dict[int, list[tuple[dict[str, Any], str, float, float, dict[str, Any]]]] = {}
    for fid, field in field_map.items():
        new_text = replacements.get(fid, field["text"])
        off = offsets.get(fid, {})
        fov = font_overrides.get(fid, {})
        dx, dy = float(off.get("dx", 0.0)), float(off.get("dy", 0.0))
        if new_text == field["text"] and not fov and abs(dx) < 0.5 and abs(dy) < 0.5:
            continue
        text_by_page.setdefault(field["page"], []).append((field, new_text, dx, dy, fov))

    gfx_by_page: dict[int, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
    for gid, tr in merged_gfx.items():
        g = graphic_map.get(gid)
        if not g:
            continue
        gb = g["bbox"]
        orig_w, orig_h = gb[2] - gb[0], gb[3] - gb[1]
        dx, dy = float(tr.get("dx", 0.0)), float(tr.get("dy", 0.0))
        deleted = bool(tr.get("deleted", False))
        has_crop = tr.get("crop") is not None and tr.get("crop") != [0.0, 0.0, 1.0, 1.0]
        has_resize = (
            (tr.get("width") is not None and abs(float(tr["width"]) - orig_w) >= 1.0)
            or (tr.get("height") is not None and abs(float(tr["height"]) - orig_h) >= 1.0)
        )
        if deleted or has_crop or has_resize or abs(dx) >= 0.5 or abs(dy) >= 0.5:
            gfx_by_page.setdefault(g["page"], []).append((g, tr))

    added_by_page: dict[int, list[dict[str, Any]]] = {}
    for item in added_texts:
        if str(item.get("text", "")).strip():
            added_by_page.setdefault(int(item.get("page", 0)), []).append(item)

    added_img_by_page: dict[int, list[dict[str, Any]]] = {}
    for img_item in added_images:
        if img_item.get("data_url"):
            added_img_by_page.setdefault(int(img_item.get("page", 0)), []).append(img_item)

    sample_dpi = 144
    scale = sample_dpi / 72.0
    affected_pages = sorted(
        set(text_by_page.keys()) | set(gfx_by_page.keys()) | set(added_by_page.keys()) | set(added_img_by_page.keys())
    )

    for page_idx in affected_pages:
        page = doc[page_idx]
        pw = page.rect.width

        # Render page once to sample exact local background colors (cream, parchment, banners, etc.)
        pix = page.get_pixmap(dpi=sample_dpi, alpha=False)
        pil_img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)

        # 1. Redact manipulated/deleted graphics (erase old location)
        gfx_items = gfx_by_page.get(page_idx, [])
        for g, _tr in gfx_items:
            gb = g["bbox"]
            bg_rgb = _sample_bg_color(pil_img, gb, scale)
            page.add_redact_annot(fitz.Rect(gb[0] - 1, gb[1] - 1, gb[2] + 1, gb[3] + 1), fill=bg_rgb)

        # 2. Redact modified/moved text boxes
        draw_ops: list[dict[str, Any]] = []
        for field, new_text, dx, dy, fov in text_by_page.get(page_idx, []):
            bbox = field["bbox"]
            bg_rgb = _sample_bg_color(pil_img, bbox, scale)
            redact_rect = fitz.Rect(bbox[0] - 1.5, bbox[1] - 0.8, bbox[2] + 1.5, bbox[3] + 0.8)
            page.add_redact_annot(redact_rect, fill=bg_rgb)
            draw_ops.append({"field": field, "new_text": new_text, "dx": dx, "dy": dy, "fov": fov})

        # Apply text redactions without touching unmoved graphics; for moved/deleted graphics, remove old art
        if gfx_items:
            page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_REMOVE, graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED)
        else:
            page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE)

        # 3. Re-place non-deleted graphics losslessly from src_doc (with crop, resize & move!)
        for g, tr in gfx_items:
            if bool(tr.get("deleted", False)):
                continue
            gb = g["bbox"]
            orig_w, orig_h = gb[2] - gb[0], gb[3] - gb[1]
            crop_norm = tr.get("crop")
            if crop_norm and len(crop_norm) == 4:
                cx0, cy0, cx1, cy1 = [float(v) for v in crop_norm]
                src_clip = fitz.Rect(
                    gb[0] + cx0 * orig_w,
                    gb[1] + cy0 * orig_h,
                    gb[0] + cx1 * orig_w,
                    gb[1] + cy1 * orig_h,
                )
            else:
                src_clip = fitz.Rect(gb[0], gb[1], gb[2], gb[3])

            dx, dy = float(tr.get("dx", 0.0)), float(tr.get("dy", 0.0))
            tw = max(8.0, float(tr.get("width") or src_clip.width))
            th = max(8.0, float(tr.get("height") or src_clip.height))
            dest_rect = fitz.Rect(gb[0] + dx, gb[1] + dy, gb[0] + dx + tw, gb[1] + dy + th)
            page.show_pdf_page(dest_rect, src_doc, page_idx, clip=src_clip)

        # 4. Draw updated/moved/resized text with matched system font or Base14 fallback
        for op in draw_ops:
            field = op["field"]
            new_text = op["new_text"]
            dx, dy = op["dx"], op["dy"]
            fov = op["fov"]
            fontname = field["base14_font"]

            fam_ov = fov.get("font_family", "auto")
            bold_ov = fov.get("is_bold")
            use_bold = bool(bold_ov) if bold_ov is not None else field.get("is_bold", False)
            font_hint = field.get("font_name", "") if fam_ov == "auto" else (
                "georgia" if fam_ov == "serif" else ("script" if fam_ov == "script" else "arial")
            )
            fontfile = _resolve_system_fontfile(font_hint, 16 if use_bold else 0)
            if fontfile:
                custom_fname = f"sys_{Path(fontfile).stem}"
                page.insert_font(fontname=custom_fname, fontfile=fontfile)
                fontname = custom_fname
                font_obj = fitz.Font(fontfile=fontfile)
            else:
                font_obj = fitz.Font(fontname=fontname)

            has_manual_size = fov.get("font_size") is not None
            fs = float(fov.get("font_size") or field["font_size"])
            orig_x0, _, orig_x1, _ = field["bbox"]
            orig_y = float(field["origin"][1]) + dy
            color_rgb = tuple(field["color_rgb"])

            if not has_manual_size:
                orig_w = max(24.0, orig_x1 - orig_x0)
                max_w = min(orig_w, pw - (orig_x0 + dx) - 18.0) if not field["centered"] else min(orig_w, pw - 36.0)
                text_w = font_obj.text_length(new_text, fontsize=fs)
                if text_w > max_w and text_w > 0:
                    fs = max(5.5, fs * (max_w / text_w))
                    text_w = font_obj.text_length(new_text, fontsize=fs)
            else:
                text_w = font_obj.text_length(new_text, fontsize=fs)

            if field["centered"]:
                orig_cx = (orig_x0 + orig_x1) / 2.0 + dx
                insert_x = orig_cx - text_w / 2.0
            else:
                insert_x = orig_x0 + dx

            page.insert_text(
                fitz.Point(insert_x, orig_y),
                new_text,
                fontname=fontname,
                fontsize=fs,
                color=color_rgb,
            )

        # 5. Draw user-added custom text elements
        for item in added_by_page.get(page_idx, []):
            txt = str(item.get("text", "")).strip()
            if not txt:
                continue
            ax = float(item.get("x", 40))
            ay = float(item.get("y", 40))
            afs = float(item.get("font_size", 16))
            hex_c = str(item.get("color_hex", "#1e293b")).lstrip("#")
            try:
                cr = int(hex_c[0:2], 16) / 255.0
                cg = int(hex_c[2:4], 16) / 255.0
                cb = int(hex_c[4:6], 16) / 255.0
            except Exception:
                cr, cg, cb = 0.1, 0.15, 0.2
            fam = item.get("family", "sans")
            bold = bool(item.get("bold", False))
            italic = bool(item.get("italic", False))
            flags = (16 if bold else 0) | (2 if italic else 0)
            fname_hint = "georgia" if fam == "serif" else ("script" if fam == "script" else "arial")
            ffile = _resolve_system_fontfile(fname_hint, flags)
            if ffile:
                cfn = f"add_{Path(ffile).stem}"
                page.insert_font(fontname=cfn, fontfile=ffile)
                use_fn = cfn
            else:
                use_fn = "hebo" if bold else "helv"
            page.insert_text(fitz.Point(ax, ay + afs * 0.85), txt, fontname=use_fn, fontsize=afs, color=(cr, cg, cb))

        # 6. Insert user-uploaded signatures / graphics
        for img_item in added_img_by_page.get(page_idx, []):
            data_url = img_item.get("data_url", "")
            if not data_url:
                continue
            try:
                raw_b64 = data_url.split(",", 1)[1] if "," in data_url else data_url
                raw_bytes = base64.b64decode(raw_b64)
                sig_im = prepare_overlay_image(raw_bytes, remove_white_bg=bool(img_item.get("remove_bg", True)))
                buf = io.BytesIO()
                sig_im.save(buf, format="PNG")
                ix = float(img_item.get("x", 50))
                iy = float(img_item.get("y", 50))
                iw = max(12.0, float(img_item.get("width", 140)))
                ih = max(12.0, float(img_item.get("height", 60)))
                page.insert_image(fitz.Rect(ix, iy, ix + iw, iy + ih), stream=buf.getvalue())
            except Exception:
                continue

    return doc.tobytes(garbage=3, deflate=True)
