"""Zero-AI Image (PNG/JPG/WEBP/BMP) OCR extractor, zero-blur glyph remover, and font-style cloner."""

from __future__ import annotations

import base64
import io
import statistics
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from rapidocr_onnxruntime import RapidOCR

from app.mapper import detect_entity_type

_OCR_ENGINE: RapidOCR | None = None

FONT_MAP = {
    ("sans", False, False): ["C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/calibri.ttf", "C:/Windows/Fonts/segoeui.ttf"],
    ("sans", True, False): ["C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/calibrib.ttf", "C:/Windows/Fonts/segoeuib.ttf"],
    ("sans", False, True): ["C:/Windows/Fonts/ariali.ttf", "C:/Windows/Fonts/calibrii.ttf", "C:/Windows/Fonts/segoeuii.ttf"],
    ("sans", True, True): ["C:/Windows/Fonts/arialbi.ttf", "C:/Windows/Fonts/calibriz.ttf", "C:/Windows/Fonts/segoeuiz.ttf"],
    ("serif", False, False): ["C:/Windows/Fonts/georgia.ttf", "C:/Windows/Fonts/times.ttf", "C:/Windows/Fonts/BOOKOS.TTF"],
    ("serif", True, False): ["C:/Windows/Fonts/georgiab.ttf", "C:/Windows/Fonts/timesbd.ttf", "C:/Windows/Fonts/BOOKOSB.TTF"],
    ("serif", False, True): ["C:/Windows/Fonts/georgiai.ttf", "C:/Windows/Fonts/timesi.ttf", "C:/Windows/Fonts/BOOKOSI.TTF"],
    ("serif", True, True): ["C:/Windows/Fonts/georgiaz.ttf", "C:/Windows/Fonts/timesbi.ttf", "C:/Windows/Fonts/BOOKOSBI.TTF"],
    ("script", False, False): ["C:/Windows/Fonts/segoesc.ttf", "C:/Windows/Fonts/segoepr.ttf", "C:/Windows/Fonts/FRSCRIPT.TTF"],
    ("script", True, False): ["C:/Windows/Fonts/SCRIPTBL.TTF", "C:/Windows/Fonts/segoescb.ttf", "C:/Windows/Fonts/BRUSHSCI.TTF"],
    ("script", False, True): ["C:/Windows/Fonts/BRUSHSCI.TTF", "C:/Windows/Fonts/segoesc.ttf"],
    ("script", True, True): ["C:/Windows/Fonts/BRUSHSCI.TTF", "C:/Windows/Fonts/SCRIPTBL.TTF"],
}


def _get_ocr() -> RapidOCR:
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE


def _load_font(
    size_px: int,
    family: str = "sans",
    bold: bool = False,
    italic: bool = False,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load the closest matching Windows TrueType font for the detected style."""
    candidates = FONT_MAP.get((family, bold, italic)) or FONT_MAP[("sans", bold, False)]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, max(10, size_px))
            except OSError:
                continue
    return ImageFont.load_default()


def _sample_bg_and_fg(img_rgb: np.ndarray, bbox: list[float]) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """Sample median background RGB around bbox and median high-contrast foreground RGB inside bbox."""
    h, w, _ = img_rgb.shape
    x0, y0, x1, y1 = int(bbox[0]), int(bbox[1]), int(bbox[2]), int(bbox[3])

    bx0, by0 = max(0, x0 - 4), max(0, y0 - 4)
    bx1, by1 = min(w - 1, x1 + 4), min(h - 1, y1 + 4)

    border_pixels = np.concatenate(
        [
            img_rgb[by0, bx0 : bx1 + 1],
            img_rgb[by1, bx0 : bx1 + 1],
            img_rgb[by0 : by1 + 1, bx0],
            img_rgb[by0 : by1 + 1, bx1],
        ],
        axis=0,
    )
    bg = tuple(int(v) for v in np.median(border_pixels, axis=0))

    cx0, cy0 = max(0, x0), max(0, y0)
    cx1, cy1 = min(w, x1), min(h, y1)
    crop = img_rgb[cy0:cy1, cx0:cx1]
    if crop.size == 0:
        return bg, (20, 20, 20)

    diff = np.linalg.norm(crop.astype(np.float32) - np.array(bg, dtype=np.float32), axis=2)
    thresh = max(25.0, float(np.percentile(diff, 82)))
    ink_pixels = crop[diff >= thresh]
    if len(ink_pixels) == 0:
        flat_idx = int(np.argmax(diff))
        py, px = divmod(flat_idx, crop.shape[1])
        fg = tuple(int(v) for v in crop[py, px])
    else:
        fg = tuple(int(v) for v in np.median(ink_pixels, axis=0))
    return bg, fg


def _build_glyph_mask(crop_rgb: np.ndarray, bg_rgb: tuple[int, int, int], fg_rgb: tuple[int, int, int]) -> np.ndarray:
    """Identify only the pixels belonging to the text glyphs, preserving subtle watermarks/filigrees."""
    bg_arr = np.array(bg_rgb, dtype=np.float32)
    fg_arr = np.array(fg_rgb, dtype=np.float32)
    fg_bg_dist = float(np.linalg.norm(fg_arr - bg_arr))

    crop_f = crop_rgb.astype(np.float32)
    dist_bg = np.linalg.norm(crop_f - bg_arr, axis=2)
    dist_fg = np.linalg.norm(crop_f - fg_arr, axis=2)

    # A pixel is text if it is significantly far from background AND closer to text color than background
    min_bg_delta = max(24.0, fg_bg_dist * 0.34)
    mask = ((dist_bg > min_bg_delta) & (dist_fg < dist_bg * 1.15)).astype(np.uint8)
    return mask


def _analyze_text_style(
    img_rgb: np.ndarray,
    bbox: list[float],
    bg_rgb: tuple[int, int, int],
    fg_rgb: tuple[int, int, int],
    text: str,
) -> dict[str, Any]:
    """Infer font family (sans/serif/script), boldness, italic slant, and true ink cap-height."""
    h, w, _ = img_rgb.shape
    x0, y0, x1, y1 = max(0, int(bbox[0])), max(0, int(bbox[1])), min(w, int(bbox[2])), min(h, int(bbox[3]))
    crop = img_rgb[y0:y1, x0:x1]
    box_h = max(10.0, float(y1 - y0))

    default_style = {
        "family": "sans",
        "bold": box_h >= 24.0,
        "italic": False,
        "ink_height": round(box_h * 0.72, 1),
        "ink_top": float(y0),
    }
    if crop.size == 0:
        return default_style

    glyph = _build_glyph_mask(crop, bg_rgb, fg_rgb)
    ys, xs = np.where(glyph > 0)
    if len(ys) < 12:
        return default_style

    y_min, y_max = int(ys.min()), int(ys.max())
    ink_h = max(8.0, float(y_max - y_min + 1))
    ink_top = float(y0 + y_min)

    # 1. Boldness from average horizontal stroke width
    sub = glyph[y_min : y_max + 1, :]
    row_inks = sub.sum(axis=1)
    # Count horizontal runs per row
    transitions = np.abs(np.diff(np.pad(sub, ((0, 0), (1, 1)), constant_values=0), axis=1)).sum(axis=1) / 2.0
    valid = transitions > 0
    avg_stroke = float(np.median(row_inks[valid] / transitions[valid])) if np.any(valid) else 2.0
    is_bold = (avg_stroke / ink_h) >= 0.115

    # 2. Italic / slant from top-third vs bottom-third ink x-centroid
    third = max(1, (y_max - y_min + 1) // 3)
    top_xs = np.where(glyph[y_min : y_min + third, :] > 0)[1]
    bot_xs = np.where(glyph[y_max - third + 1 : y_max + 1, :] > 0)[1]
    is_italic = False
    if len(top_xs) > 4 and len(bot_xs) > 4:
        slant_shift = float(top_xs.mean() - bot_xs.mean())
        is_italic = slant_shift > ink_h * 0.09

    # 3. Script/Cursive vs Serif vs Sans-serif
    col_has_ink = np.any(sub > 0, axis=0)
    gap_transitions = int(np.sum(np.diff(col_has_ink.astype(np.int8)) == 1))
    non_space_chars = max(1, len(text.replace(" ", "")))

    family = "sans"
    if non_space_chars >= 4 and gap_transitions < non_space_chars * 0.52:
        family = "script"
    else:
        # Serif check: serifs widen horizontal ink presence near top & bottom caps vs middle
        band = max(1, int(ink_h * 0.14))
        top_fill = float(sub[:band, :].mean())
        mid_start = max(band, int(ink_h * 0.35))
        mid_end = min(sub.shape[0] - band, int(ink_h * 0.65))
        mid_fill = float(sub[mid_start:mid_end, :].mean()) if mid_end > mid_start else top_fill
        bot_fill = float(sub[-band:, :].mean())
        if (top_fill > mid_fill * 1.18 or bot_fill > mid_fill * 1.18) and not is_bold:
            family = "serif"
        elif top_fill > mid_fill * 1.12 and bot_fill > mid_fill * 1.12:
            family = "serif"

    return {
        "family": family,
        "bold": is_bold,
        "italic": is_italic,
        "ink_height": round(ink_h, 1),
        "ink_top": round(ink_top, 1),
    }


def _erase_text_zero_blur(
    img_np: np.ndarray,
    bbox: list[float],
    bg_rgb: tuple[int, int, int],
    fg_rgb: tuple[int, int, int],
) -> None:
    """Erase ONLY the old text glyph pixels in-place using scanline neighbor interpolation (zero blur)."""
    h, w, _ = img_np.shape
    x0, y0, x1, y1 = max(0, int(bbox[0]) - 2), max(0, int(bbox[1]) - 2), min(w, int(bbox[2]) + 2), min(h, int(bbox[3]) + 2)
    crop = img_np[y0:y1, x0:x1]
    if crop.size == 0:
        return

    glyph = _build_glyph_mask(crop, bg_rgb, fg_rgb)
    # Dilate by 1px to catch anti-aliasing halos cleanly
    kernel = np.ones((3, 3), dtype=np.uint8)
    glyph = cv2.dilate(glyph, kernel, iterations=1)

    ch, cw, _ = crop.shape
    bg_arr = np.array(bg_rgb, dtype=np.float32)

    # Reconstruct each masked pixel by linearly interpolating between nearest non-glyph pixels left/right & top/bottom
    for ry in range(ch):
        row_mask = glyph[ry]
        if not np.any(row_mask):
            continue
        non_mask_cols = np.where(row_mask == 0)[0]
        if len(non_mask_cols) == 0:
            crop[ry, :] = bg_arr.astype(np.uint8)
            continue
        for c in range(3):
            crop[ry, :, c] = np.interp(
                np.arange(cw),
                non_mask_cols,
                crop[ry, non_mask_cols, c],
            ).astype(np.uint8)


def _fill_box_smooth_edge(img_np: np.ndarray, bbox: list[float]) -> None:
    """Fill a moved graphic's old box cleanly using smooth horizontal/vertical edge interpolation (zero blur)."""
    h, w, _ = img_np.shape
    x0, y0, x1, y1 = max(1, int(bbox[0])), max(1, int(bbox[1])), min(w - 2, int(bbox[2])), min(h - 2, int(bbox[3]))
    if x1 <= x0 or y1 <= y0:
        return
    left_col = img_np[y0:y1, x0 - 1 : x0].astype(np.float32)
    right_col = img_np[y0:y1, x1 : x1 + 1].astype(np.float32)
    t = np.linspace(0.0, 1.0, x1 - x0, dtype=np.float32)[None, :, None]
    horiz = left_col * (1.0 - t) + right_col * t

    top_row = img_np[y0 - 1 : y0, x0:x1].astype(np.float32)
    bot_row = img_np[y1 : y1 + 1, x0:x1].astype(np.float32)
    s = np.linspace(0.0, 1.0, y1 - y0, dtype=np.float32)[:, None, None]
    vert = top_row * (1.0 - s) + bot_row * s

    img_np[y0:y1, x0:x1] = np.clip((horiz + vert) * 0.5, 0, 255).astype(np.uint8)


def _detect_image_graphics(img_rgb: np.ndarray, text_bboxes: list[list[float]]) -> list[dict[str, Any]]:
    """Detect non-text graphic regions (logos, seals, stamps) using contour clustering."""
    h, w, _ = img_rgb.shape
    gray = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2GRAY)

    corners = [int(gray[5, 5]), int(gray[5, w - 6]), int(gray[h - 6, 5]), int(gray[h - 6, w - 6])]
    bg_lum = float(statistics.median(corners))

    diff = np.abs(gray.astype(np.float32) - bg_lum)
    mask = (diff > 24).astype(np.uint8) * 255

    for tb in text_bboxes:
        tx0, ty0, tx1, ty1 = max(0, int(tb[0]) - 4), max(0, int(tb[1]) - 4), min(w, int(tb[2]) + 4), min(h, int(tb[3]) + 4)
        mask[ty0:ty1, tx0:tx1] = 0

    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9))
    closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    contours, _ = cv2.findContours(closed, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)

    graphics: list[dict[str, Any]] = []
    page_area = w * h
    for cnt in contours:
        gx, gy, gw, gh = cv2.boundingRect(cnt)
        area = gw * gh
        if area < 400 or area > page_area * 0.35:
            continue
        if gw > w * 0.88 and gh > h * 0.88:
            continue
        graphics.append(
            {
                "id": f"img_g{len(graphics)}",
                "page": 0,
                "kind": "graphic",
                "bbox": [float(gx), float(gy), float(gx + gw), float(gy + gh)],
            }
        )
    return graphics


def extract_image_fields(img_bytes: bytes) -> dict[str, Any]:
    """Extract OCR text boxes, font style metadata, colors, label hints, and graphics from an image."""
    pil_img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    w, h = pil_img.size
    img_np = np.array(pil_img)

    ocr = _get_ocr()
    result, _ = ocr(img_np)

    fields: list[dict[str, Any]] = []
    text_bboxes: list[list[float]] = []

    if result:
        for item in result:
            box_pts, text, _conf = item
            if not text or not str(text).strip():
                continue
            xs = [p[0] for p in box_pts]
            ys = [p[1] for p in box_pts]
            x0, y0, x1, y1 = float(min(xs)), float(min(ys)), float(max(xs)), float(max(ys))
            text_bboxes.append([x0, y0, x1, y1])

            bg_rgb, fg_rgb = _sample_bg_and_fg(img_np, [x0, y0, x1, y1])
            style = _analyze_text_style(img_np, [x0, y0, x1, y1], bg_rgb, fg_rgb, str(text).strip())
            cx = (x0 + x1) / 2.0

            # Calibrate TrueType point size from actual ink cap-height
            font_px = max(10.0, style["ink_height"] / 0.72)

            fields.append(
                {
                    "id": f"p0_f{len(fields)}",
                    "page": 0,
                    "text": str(text).strip(),
                    "label_hint": "",
                    "entity_type": detect_entity_type(str(text)),
                    "bbox": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
                    "origin": [round(x0, 2), round(y1, 2)],
                    "font_size": round(font_px, 1),
                    "font_family": style["family"],
                    "is_bold": style["bold"],
                    "is_italic": style["italic"],
                    "ink_top": style["ink_top"],
                    "color_rgb": [c / 255.0 for c in fg_rgb],
                    "fg_rgb_255": list(fg_rgb),
                    "bg_rgb_255": list(bg_rgb),
                    "centered": abs(cx - w / 2.0) <= w * 0.05,
                    "page_width": float(w),
                    "page_height": float(h),
                }
            )

    for i, sp in enumerate(fields):
        txt = sp["text"]
        if ":" in txt and not txt.endswith(":"):
            sp["label_hint"] = txt.split(":", 1)[0].strip()
            continue
        x0, y0, x1, y1 = sp["bbox"]
        best_label, best_dist = "", 1e9
        for j, other in enumerate(fields):
            if i == j:
                continue
            otxt = other["text"]
            ox0, oy0, ox1, oy1 = other["bbox"]
            same_row = abs((y0 + y1) / 2 - (oy0 + oy1) / 2) <= max(10.0, sp["font_size"] * 0.8)
            if same_row and ox1 <= x0 + 8 and otxt.endswith(":"):
                dist = x0 - ox1
                if dist < best_dist and dist < w * 0.45:
                    best_dist = dist
                    best_label = otxt.rstrip(":").strip()
        sp["label_hint"] = best_label

    graphics = _detect_image_graphics(img_np, text_bboxes)

    buf = io.BytesIO()
    pil_img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    return {
        "file_type": "image",
        "page_count": 1,
        "fields": fields,
        "graphics": graphics,
        "previews": [
            {
                "page": 0,
                "width": float(w),
                "height": float(h),
                "image_data_url": f"data:image/png;base64,{b64}",
            }
        ],
    }


def clone_image(
    img_bytes: bytes,
    replacements: dict[str, str],
    offsets: dict[str, dict[str, float]] | None = None,
    graphic_offsets: dict[str, dict[str, float]] | None = None,
    out_ext: str = "png",
) -> bytes:
    """Clone an image with zero-blur glyph removal and matched font family/weight/size."""
    offsets = offsets or {}
    graphic_offsets = graphic_offsets or {}

    extracted = extract_image_fields(img_bytes)
    field_map = {f["id"]: f for f in extracted["fields"]}
    graphic_map = {g["id"]: g for g in extracted.get("graphics", [])}

    pil_orig = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    img_np = np.array(pil_orig).copy()
    h, w, _ = img_np.shape

    # 1. Snapshot and cleanly erase moved graphics (no blur)
    moved_graphics: list[tuple[Image.Image, int, int]] = []
    for gid, off in graphic_offsets.items():
        dx, dy = float(off.get("dx", 0)), float(off.get("dy", 0))
        if abs(dx) < 1 and abs(dy) < 1:
            continue
        g = graphic_map.get(gid)
        if not g:
            continue
        gx0, gy0, gx1, gy1 = [int(v) for v in g["bbox"]]
        crop = pil_orig.crop((gx0, gy0, gx1, gy1))
        _fill_box_smooth_edge(img_np, g["bbox"])
        moved_graphics.append((crop, int(gx0 + dx), int(gy0 + dy)))

    # 2. Erase ONLY old text glyph pixels (preserves watermarks/filigrees with zero blur)
    text_ops: list[tuple[dict[str, Any], str, float, float]] = []
    for fid, f in field_map.items():
        new_text = replacements.get(fid, f["text"])
        off = offsets.get(fid, {})
        dx, dy = float(off.get("dx", 0)), float(off.get("dy", 0))
        is_changed = new_text != f["text"]
        is_moved = abs(dx) >= 1 or abs(dy) >= 1
        if not is_changed and not is_moved:
            continue

        _erase_text_zero_blur(
            img_np,
            f["bbox"],
            tuple(f.get("bg_rgb_255", [255, 255, 255])),
            tuple(f.get("fg_rgb_255", [20, 20, 20])),
        )
        text_ops.append((f, new_text, dx, dy))

    pil_out = Image.fromarray(img_np)

    # 3. Paste moved graphics
    for crop, nx, ny in moved_graphics:
        pil_out.paste(crop, (nx, ny))

    # 4. Draw updated/moved text with matched font family, bold, italic, and cap-height alignment
    draw = ImageDraw.Draw(pil_out)
    for f, new_text, dx, dy in text_ops:
        x0, y0, x1, y1 = f["bbox"]
        fs = int(round(f["font_size"]))
        family = f.get("font_family", "sans")
        bold = f.get("is_bold", False)
        italic = f.get("is_italic", False)
        font = _load_font(fs, family=family, bold=bold, italic=italic)

        max_w = (w - 40) if f["centered"] else max(x1 - x0 + 40, w - x0 - 20)
        tb = draw.textbbox((0, 0), new_text, font=font)
        tw = tb[2] - tb[0]
        if tw > max_w and tw > 0:
            fs = max(10, int(fs * (max_w / tw)))
            font = _load_font(fs, family=family, bold=bold, italic=italic)
            tb = draw.textbbox((0, 0), new_text, font=font)
            tw = tb[2] - tb[0]

        if f["centered"]:
            orig_cx = (x0 + x1) / 2.0 + dx
            tx = orig_cx - tw / 2.0
        else:
            tx = x0 + dx

        # Align top of rendered glyphs to the original ink_top
        ty = float(f.get("ink_top", y0)) + dy - tb[1]

        fg = tuple(f.get("fg_rgb_255", [20, 20, 20]))
        draw.text((tx, ty), new_text, font=font, fill=fg)

    out_buf = io.BytesIO()
    fmt = "JPEG" if out_ext.lower() in ("jpg", "jpeg") else "PNG"
    pil_out.save(out_buf, format=fmt, quality=95)
    return out_buf.getvalue()
