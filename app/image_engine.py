"""Zero-AI Image (PNG/JPG/WEBP/BMP) OCR extractor, zero-blur canvas restorer, font-matched cloner, and signature placer."""

from __future__ import annotations

import base64
import io
import statistics
from collections import Counter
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
    ("script", False, False): ["C:/Windows/Fonts/FRSCRIPT.TTF", "C:/Windows/Fonts/BRUSHSCI.TTF", "C:/Windows/Fonts/SCRIPTBL.TTF"],
    ("script", True, False): ["C:/Windows/Fonts/SCRIPTBL.TTF", "C:/Windows/Fonts/BRUSHSCI.TTF", "C:/Windows/Fonts/FRSCRIPT.TTF"],
    ("script", False, True): ["C:/Windows/Fonts/BRUSHSCI.TTF", "C:/Windows/Fonts/FRSCRIPT.TTF"],
    ("script", True, True): ["C:/Windows/Fonts/BRUSHSCI.TTF", "C:/Windows/Fonts/SCRIPTBL.TTF"],
}


def _get_ocr() -> RapidOCR:
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE


def _hex_to_rgb(hex_str: str) -> tuple[int, int, int]:
    s = (hex_str or "#141414").lstrip("#")
    if len(s) != 6:
        return (20, 20, 20)
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except ValueError:
        return (20, 20, 20)


def _decode_data_url(data_url: str) -> bytes:
    if "," in data_url:
        _, b64 = data_url.split(",", 1)
    else:
        b64 = data_url
    return base64.b64decode(b64)


def prepare_overlay_image(img_bytes: bytes, remove_white_bg: bool = True) -> Image.Image:
    """Decode an uploaded signature/logo image and optionally knock out white paper background."""
    im = Image.open(io.BytesIO(img_bytes)).convert("RGBA")
    if remove_white_bg:
        arr = np.array(im)
        r, g, b, a = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2], arr[:, :, 3]
        # Smooth alpha fade for near-white background pixels while keeping dark/colored ink crisp
        lum = 0.299 * r + 0.587 * g + 0.114 * b
        sat = np.maximum(np.maximum(r, g), b) - np.minimum(np.minimum(r, g), b)
        white_bg = (lum > 222) & (sat < 28)
        soft_edge = (lum > 195) & (lum <= 222) & (sat < 28)
        arr[white_bg, 3] = 0
        arr[soft_edge, 3] = np.minimum(a[soft_edge], ((222 - lum[soft_edge]) / 27.0 * 255).astype(np.uint8))
        im = Image.fromarray(arr)
    bbox = im.getbbox()
    if bbox:
        im = im.crop(bbox)
    return im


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
                return ImageFont.truetype(path, max(8, size_px))
            except OSError:
                continue
    return ImageFont.load_default()


def _dominant_canvas_color(pixels_rgb: np.ndarray) -> tuple[int, int, int]:
    """Find the dominant clean background RGB color using quantized 3D mode."""
    if len(pixels_rgb) == 0:
        return (255, 255, 255)
    q = (pixels_rgb // 8).astype(np.int32)
    keys = q[:, 0] * 1024 + q[:, 1] * 32 + q[:, 2]
    vals, counts = np.unique(keys, return_counts=True)
    dom_key = vals[int(np.argmax(counts))]
    cluster = pixels_rgb[keys == dom_key]
    return tuple(int(v) for v in np.median(cluster, axis=0))


def _sample_bg_and_fg(img_rgb: np.ndarray, bbox: list[float]) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """Sample dominant clean canvas RGB around bbox and high-contrast text ink RGB inside bbox."""
    h, w, _ = img_rgb.shape
    x0, y0, x1, y1 = int(bbox[0]), int(bbox[1]), int(bbox[2]), int(bbox[3])

    bx0, by0 = max(0, x0 - 6), max(0, y0 - 6)
    bx1, by1 = min(w - 1, x1 + 6), min(h - 1, y1 + 6)

    border_pixels = np.concatenate(
        [
            img_rgb[by0 : min(h, y0 + 1), bx0 : bx1 + 1].reshape(-1, 3),
            img_rgb[max(0, y1 - 1) : by1 + 1, bx0 : bx1 + 1].reshape(-1, 3),
            img_rgb[by0 : by1 + 1, bx0 : min(w, x0 + 1)].reshape(-1, 3),
            img_rgb[by0 : by1 + 1, max(0, x1 - 1) : bx1 + 1].reshape(-1, 3),
        ],
        axis=0,
    )
    bg = _dominant_canvas_color(border_pixels)

    cx0, cy0 = max(0, x0), max(0, y0)
    cx1, cy1 = min(w, x1), min(h, y1)
    crop = img_rgb[cy0:cy1, cx0:cx1]
    if crop.size == 0:
        return bg, (20, 20, 20)

    diff = np.linalg.norm(crop.astype(np.float32) - np.array(bg, dtype=np.float32), axis=2)
    thresh = max(25.0, float(np.percentile(diff, 84)))
    ink_pixels = crop[diff >= thresh]
    if len(ink_pixels) == 0:
        flat_idx = int(np.argmax(diff))
        py, px = divmod(flat_idx, crop.shape[1])
        fg = tuple(int(v) for v in crop[py, px])
    else:
        fg = tuple(int(v) for v in np.median(ink_pixels, axis=0))
    return bg, fg


def _build_core_glyph_mask(crop_rgb: np.ndarray, bg_rgb: tuple[int, int, int], fg_rgb: tuple[int, int, int]) -> np.ndarray:
    """Detect core text glyph pixels while leaving pale background watermarks untouched."""
    bg_arr = np.array(bg_rgb, dtype=np.float32)
    fg_arr = np.array(fg_rgb, dtype=np.float32)
    fg_bg_dist = float(np.linalg.norm(fg_arr - bg_arr))

    crop_f = crop_rgb.astype(np.float32)
    dist_bg = np.linalg.norm(crop_f - bg_arr, axis=2)
    dist_fg = np.linalg.norm(crop_f - fg_arr, axis=2)

    min_bg_delta = max(28.0, fg_bg_dist * 0.38)
    mask = ((dist_bg > min_bg_delta) & (dist_fg < dist_bg * 1.2)).astype(np.uint8)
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

    glyph = _build_core_glyph_mask(crop, bg_rgb, fg_rgb)
    ys, _ = np.where(glyph > 0)
    if len(ys) < 12:
        return default_style

    y_min, y_max = int(ys.min()), int(ys.max())
    ink_h = max(8.0, float(y_max - y_min + 1))
    ink_top = float(y0 + y_min)

    sub = glyph[y_min : y_max + 1, :]
    row_inks = sub.sum(axis=1)
    transitions = np.abs(np.diff(np.pad(sub, ((0, 0), (1, 1)), constant_values=0), axis=1)).sum(axis=1) / 2.0
    valid = transitions > 0
    avg_stroke = float(np.median(row_inks[valid] / transitions[valid])) if np.any(valid) else 2.0
    is_bold = (avg_stroke / ink_h) >= 0.115

    third = max(1, (y_max - y_min + 1) // 3)
    top_xs = np.where(glyph[y_min : y_min + third, :] > 0)[1]
    bot_xs = np.where(glyph[y_max - third + 1 : y_max + 1, :] > 0)[1]
    is_italic = False
    if len(top_xs) > 4 and len(bot_xs) > 4:
        slant_shift = float(top_xs.mean() - bot_xs.mean())
        is_italic = slant_shift > ink_h * 0.09

    col_has_ink = np.any(sub > 0, axis=0)
    gap_transitions = int(np.sum(np.diff(col_has_ink.astype(np.int8)) == 1))
    non_space_chars = max(1, len(text.replace(" ", "")))

    family = "sans"
    # Connected cursive strokes indicate script only if not pure short all-caps
    if non_space_chars >= 4 and gap_transitions < non_space_chars * 0.50 and not text.isupper():
        family = "script"
    else:
        band = max(1, int(ink_h * 0.14))
        top_fill = float(sub[:band, :].mean())
        mid_start = max(band, int(ink_h * 0.35))
        mid_end = min(sub.shape[0] - band, int(ink_h * 0.65))
        mid_fill = float(sub[mid_start:mid_end, :].mean()) if mid_end > mid_start else top_fill
        bot_fill = float(sub[-band:, :].mean())
        if top_fill > mid_fill * 1.12 or bot_fill > mid_fill * 1.12:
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
    """Erase old text glyphs and anti-aliasing halos tightly without eating into surrounding watermarks or blurring."""
    h, w, _ = img_np.shape
    box_h = max(10.0, bbox[3] - bbox[1])
    pad = max(4, min(8, int(box_h * 0.06)))
    x0, y0 = max(0, int(bbox[0]) - pad), max(0, int(bbox[1]) - pad)
    x1, y1 = min(w, int(bbox[2]) + pad), min(h, int(bbox[3]) + pad)
    crop = img_np[y0:y1, x0:x1]
    if crop.size == 0:
        return

    bg_arr = np.array(bg_rgb, dtype=np.float32)
    fg_arr = np.array(fg_rgb, dtype=np.float32)
    fg_bg_dist = float(np.linalg.norm(fg_arr - bg_arr))
    crop_f = crop.astype(np.float32)
    dist_bg = np.linalg.norm(crop_f - bg_arr, axis=2)

    core = _build_core_glyph_mask(crop, bg_rgb, fg_rgb)
    # 3-5px elliptical halo dilation catches 100% of anti-aliased & JPEG ringing fringes
    dilate_r = max(3, min(5, int(box_h * 0.045)))
    k_size = dilate_r * 2 + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_size, k_size))
    halo_zone = cv2.dilate(core, kernel, iterations=1)

    # Erase core + any tinted fringe pixel in the immediate halo around the glyph
    erase_mask = (core > 0) | ((halo_zone > 0) & (dist_bg > 13.0))
    if not np.any(erase_mask):
        return

    # Strictly sample clean canvas / untouched pixels outside the dilated halo zone (zero yellow fringe bleed!)
    valid_bg = (halo_zone == 0) & (~erase_mask) & (dist_bg <= max(46.0, fg_bg_dist * 0.32))
    if np.sum(valid_bg) < 12:
        valid_bg = ~erase_mask

    ch, cw, _ = crop.shape
    pure_canvas = (halo_zone == 0) & (dist_bg <= 13.0)
    fallback_rgb = (
        np.median(crop[pure_canvas], axis=0).astype(np.float32)
        if np.sum(pure_canvas) >= 12
        else bg_arr
    )

    # Reconstruct each erased pixel via nearest valid neighbor along 4 cardinal rays (vertical + horizontal)
    # Using median of vertical & horizontal bridges preserves watermark lines cleanly with ZERO blur!
    horiz_est = np.broadcast_to(fallback_rgb, crop.shape).copy()
    vert_est = np.broadcast_to(fallback_rgb, crop.shape).copy()

    for ry in range(ch):
        cols = np.where(valid_bg[ry])[0]
        if len(cols) >= 2:
            for c in range(3):
                horiz_est[ry, :, c] = np.interp(np.arange(cw), cols, crop_f[ry, cols, c])

    for rx in range(cw):
        rows = np.where(valid_bg[:, rx])[0]
        if len(rows) >= 2:
            for c in range(3):
                vert_est[:, rx, c] = np.interp(np.arange(ch), rows, crop_f[rows, rx, c])

    # Take the brighter/closer-to-canvas estimate where one ray hits a watermark and the other hits cream,
    # or blend cleanly without dark halo bleeding
    recon = np.where(
        np.linalg.norm(vert_est - bg_arr, axis=2, keepdims=True)
        < np.linalg.norm(horiz_est - bg_arr, axis=2, keepdims=True),
        0.65 * vert_est + 0.35 * horiz_est,
        0.65 * horiz_est + 0.35 * vert_est,
    )
    crop[erase_mask] = np.clip(recon[erase_mask], 0, 255).astype(np.uint8)


def _fill_box_smooth_edge(img_np: np.ndarray, bbox: list[float]) -> None:
    """Fill a moved graphic's old box cleanly using smooth horizontal/vertical edge interpolation."""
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


def _merge_ocr_spans(raw_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group OCR boxes into horizontal rows via vertical overlap (not fixed pixel buckets) and merge same-line words."""
    if not raw_items:
        return []

    # Sort top-to-bottom by top y, then group into horizontal rows by >=45% vertical overlap
    by_y = sorted(raw_items, key=lambda it: ((it["bbox"][1] + it["bbox"][3]) / 2.0, it["bbox"][0]))
    rows: list[list[dict[str, Any]]] = []
    for item in by_y:
        iy0, iy1 = item["bbox"][1], item["bbox"][3]
        ih = max(1.0, iy1 - iy0)
        placed = False
        for row in rows:
            rep = row[0]
            ry0, ry1 = rep["bbox"][1], rep["bbox"][3]
            rh = max(1.0, ry1 - ry0)
            overlap = min(iy1, ry1) - max(iy0, ry0)
            if overlap >= min(ih, rh) * 0.45 and min(ih, rh) / max(ih, rh) >= 0.65:
                row.append(item)
                placed = True
                break
        if not placed:
            rows.append([item])

    merged: list[dict[str, Any]] = []
    for row in rows:
        row.sort(key=lambda it: it["bbox"][0])
        row_merged: list[dict[str, Any]] = []
        for item in row:
            if row_merged:
                prev = row_merged[-1]
                ph = prev["bbox"][3] - prev["bbox"][1]
                ch = item["bbox"][3] - item["bbox"][1]
                similar_h = min(ph, ch) / max(1.0, max(ph, ch)) >= 0.65
                gap = item["bbox"][0] - prev["bbox"][2]
                color_diff = float(np.linalg.norm(np.array(prev["fg_rgb_255"]) - np.array(item["fg_rgb_255"])))
                if similar_h and color_diff <= 75.0 and -12.0 <= gap <= max(ph, ch) * 1.15:
                    prev["text"] = prev["text"] + " " + item["text"]
                    prev["bbox"] = [
                        min(prev["bbox"][0], item["bbox"][0]),
                        min(prev["bbox"][1], item["bbox"][1]),
                        max(prev["bbox"][2], item["bbox"][2]),
                        max(prev["bbox"][3], item["bbox"][3]),
                    ]
                    continue
            row_merged.append(item)
        merged.extend(row_merged)

    return merged


def extract_image_fields(img_bytes: bytes) -> dict[str, Any]:
    """Extract OCR text boxes, font style metadata, dominant theme family, colors, and graphics."""
    pil_img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    w, h = pil_img.size
    img_np = np.array(pil_img)

    ocr = _get_ocr()
    result, _ = ocr(img_np)

    raw_items: list[dict[str, Any]] = []
    if result:
        for item in result:
            box_pts, text, _conf = item
            if not text or not str(text).strip():
                continue
            xs = [p[0] for p in box_pts]
            ys = [p[1] for p in box_pts]
            x0, y0, x1, y1 = float(min(xs)), float(min(ys)), float(max(xs)), float(max(ys))
            bg_rgb, fg_rgb = _sample_bg_and_fg(img_np, [x0, y0, x1, y1])
            raw_items.append(
                {
                    "text": str(text).strip(),
                    "bbox": [x0, y0, x1, y1],
                    "bg_rgb_255": list(bg_rgb),
                    "fg_rgb_255": list(fg_rgb),
                }
            )

    merged_items = _merge_ocr_spans(raw_items)
    fields: list[dict[str, Any]] = []
    text_bboxes: list[list[float]] = []

    for item in merged_items:
        x0, y0, x1, y1 = item["bbox"]
        text_bboxes.append([x0, y0, x1, y1])
        bg_rgb, fg_rgb = _sample_bg_and_fg(img_np, [x0, y0, x1, y1])
        style = _analyze_text_style(img_np, [x0, y0, x1, y1], bg_rgb, fg_rgb, item["text"])
        cx = (x0 + x1) / 2.0
        font_px = max(10.0, style["ink_height"] / 0.72)

        fields.append(
            {
                "id": f"p0_f{len(fields)}",
                "page": 0,
                "text": item["text"],
                "label_hint": "",
                "entity_type": detect_entity_type(item["text"]),
                "bbox": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
                "origin": [round(x0, 2), round(y1, 2)],
                "font_size": round(font_px, 1),
                "font_family": style["family"],
                "is_bold": style["bold"],
                "is_italic": style["italic"],
                "ink_top": style["ink_top"],
                "ink_height": style["ink_height"],
                "color_rgb": [c / 255.0 for c in fg_rgb],
                "fg_rgb_255": list(fg_rgb),
                "bg_rgb_255": list(bg_rgb),
                "centered": abs(cx - w / 2.0) <= w * 0.06,
                "page_width": float(w),
                "page_height": float(h),
            }
        )

    family_counts = Counter(f["font_family"] for f in fields)
    theme_family = family_counts.most_common(1)[0][0] if family_counts else "serif"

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
        "theme_family": theme_family,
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


def _fit_font_to_box(
    draw: ImageDraw.ImageDraw,
    text: str,
    start_fs: int,
    max_w: float,
    max_h: float,
    family: str,
    bold: bool,
    italic: bool,
) -> tuple[ImageFont.FreeTypeFont | ImageFont.ImageFont, tuple[int, int, int, int]]:
    """Dynamically scale font size down so text strictly fits within the original box dimensions."""
    fs = max(8, start_fs)
    while fs > 8:
        font = _load_font(fs, family=family, bold=bold, italic=italic)
        tb = draw.textbbox((0, 0), text, font=font)
        tw = tb[2] - tb[0]
        th = tb[3] - tb[1]
        if tw <= max_w and th <= max_h:
            return font, tb
        ratio_w = (max_w / tw) if tw > max_w else 1.0
        ratio_h = (max_h / th) if th > max_h else 1.0
        next_fs = int(fs * min(ratio_w, ratio_h) * 0.96)
        fs = next_fs if next_fs < fs else fs - 1
    font = _load_font(8, family=family, bold=bold, italic=italic)
    return font, draw.textbbox((0, 0), text, font=font)


def extract_image_region_png(img_bytes: bytes, bbox: list[float]) -> tuple[bytes, int, int]:
    """Extract a crisp PNG crop of a specific region from an image for copy/paste/crop."""
    pil_orig = Image.open(io.BytesIO(img_bytes)).convert("RGBA")
    w, h = pil_orig.size
    x0 = max(0, int(round(bbox[0])))
    y0 = max(0, int(round(bbox[1])))
    x1 = min(w, int(round(bbox[2])))
    y1 = min(h, int(round(bbox[3])))
    crop = pil_orig.crop((x0, y0, max(x0 + 1, x1), max(y0 + 1, y1)))
    buf = io.BytesIO()
    crop.save(buf, format="PNG")
    return buf.getvalue(), crop.width, crop.height


def clone_image(
    img_bytes: bytes,
    replacements: dict[str, str],
    offsets: dict[str, dict[str, float]] | None = None,
    graphic_offsets: dict[str, dict[str, float]] | None = None,
    graphic_transforms: dict[str, dict[str, Any]] | None = None,
    added_texts: list[dict[str, Any]] | None = None,
    font_overrides: dict[str, dict[str, Any]] | None = None,
    added_images: list[dict[str, Any]] | None = None,
    out_ext: str = "png",
) -> bytes:
    """Clone an image with zero-blur restoration, graphic remove/crop/resize/move, added texts, and signatures."""
    offsets = offsets or {}
    graphic_offsets = graphic_offsets or {}
    graphic_transforms = graphic_transforms or {}
    added_texts = added_texts or []
    font_overrides = font_overrides or {}
    added_images = added_images or []

    merged_gfx: dict[str, dict[str, Any]] = {}
    for gid, off in graphic_offsets.items():
        merged_gfx[gid] = {"dx": off.get("dx", 0.0), "dy": off.get("dy", 0.0)}
    for gid, tr in graphic_transforms.items():
        merged_gfx[gid] = {**merged_gfx.get(gid, {}), **tr}

    extracted = extract_image_fields(img_bytes)
    field_map = {f["id"]: f for f in extracted["fields"]}
    graphic_map = {g["id"]: g for g in extracted.get("graphics", [])}

    pil_orig = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    img_np = np.array(pil_orig).copy()

    # 1. Snapshot and cleanly erase manipulated or deleted graphics
    placed_graphics: list[tuple[Image.Image, int, int]] = []
    for gid, tr in merged_gfx.items():
        g = graphic_map.get(gid)
        if not g:
            continue
        gx0, gy0, gx1, gy1 = [int(v) for v in g["bbox"]]
        orig_w, orig_h = max(1, gx1 - gx0), max(1, gy1 - gy0)
        dx, dy = float(tr.get("dx", 0.0)), float(tr.get("dy", 0.0))
        deleted = bool(tr.get("deleted", False))
        has_crop = tr.get("crop") is not None and tr.get("crop") != [0.0, 0.0, 1.0, 1.0]
        has_resize = (
            (tr.get("width") is not None and abs(float(tr["width"]) - orig_w) >= 1.0)
            or (tr.get("height") is not None and abs(float(tr["height"]) - orig_h) >= 1.0)
        )
        if not (deleted or has_crop or has_resize or abs(dx) >= 1 or abs(dy) >= 1):
            continue

        _fill_box_smooth_edge(img_np, g["bbox"])
        if deleted:
            continue

        crop = pil_orig.crop((gx0, gy0, gx1, gy1))
        if has_crop:
            cx0, cy0, cx1, cy1 = [float(v) for v in tr["crop"]]
            cw, ch = crop.size
            crop = crop.crop((
                int(round(cx0 * cw)),
                int(round(cy0 * ch)),
                max(int(round(cx0 * cw)) + 1, int(round(cx1 * cw))),
                max(int(round(cy0 * ch)) + 1, int(round(cy1 * ch))),
            ))
        tw = max(8, int(round(float(tr.get("width") or crop.width))))
        th = max(8, int(round(float(tr.get("height") or crop.height))))
        if (tw, th) != crop.size:
            crop = crop.resize((tw, th), Image.Resampling.LANCZOS)
        placed_graphics.append((crop, int(round(gx0 + dx)), int(round(gy0 + dy))))

    # 2. Erase old text glyphs & halos if text, position, or font style/size changed
    text_ops: list[tuple[dict[str, Any], str, float, float, dict[str, Any]]] = []
    for fid, f in field_map.items():
        new_text = replacements.get(fid, f["text"])
        off = offsets.get(fid, {})
        dx, dy = float(off.get("dx", 0)), float(off.get("dy", 0))
        fov = font_overrides.get(fid, {})
        is_changed = new_text != f["text"] or bool(fov)
        is_moved = abs(dx) >= 1 or abs(dy) >= 1
        if not is_changed and not is_moved:
            continue

        _erase_text_zero_blur(
            img_np,
            f["bbox"],
            tuple(f.get("bg_rgb_255", [255, 255, 255])),
            tuple(f.get("fg_rgb_255", [20, 20, 20])),
        )
        text_ops.append((f, new_text, dx, dy, fov))

    pil_out = Image.fromarray(img_np)

    # 3. Paste manipulated graphics
    for crop, nx, ny in placed_graphics:
        pil_out.paste(crop, (nx, ny))

    # 4. Draw updated/moved/resized text
    draw = ImageDraw.Draw(pil_out)
    for f, new_text, dx, dy, fov in text_ops:
        x0, y0, x1, y1 = f["bbox"]
        orig_w = max(16.0, x1 - x0)
        orig_h = max(12.0, (y1 - y0) * 1.15)
        has_manual_size = fov.get("font_size") is not None
        start_fs = int(round(float(fov.get("font_size") or f["font_size"])))

        fam_ov = fov.get("font_family", "auto")
        family = f.get("font_family", "sans") if fam_ov == "auto" else fam_ov
        bold = bool(fov["is_bold"]) if fov.get("is_bold") is not None else f.get("is_bold", False)
        italic = f.get("is_italic", False)

        if has_manual_size:
            font = _load_font(start_fs, family=family, bold=bold, italic=italic)
            tb = draw.textbbox((0, 0), new_text, font=font)
        else:
            font, tb = _fit_font_to_box(draw, new_text, start_fs, orig_w, orig_h, family, bold, italic)

        tw = tb[2] - tb[0]
        th = tb[3] - tb[1]

        if f["centered"]:
            box_cx = (x0 + x1) / 2.0 + dx
            tx = box_cx - tw / 2.0
        else:
            tx = x0 + dx

        orig_ink_h = float(f.get("ink_height", y1 - y0))
        v_pad = max(0.0, (orig_ink_h - th) / 2.0) if not has_manual_size else 0.0
        ty = float(f.get("ink_top", y0)) + v_pad + dy - tb[1]

        fg = tuple(f.get("fg_rgb_255", [20, 20, 20]))
        draw.text((tx, ty), new_text, font=font, fill=fg)

    # 5. Draw user-added custom text elements
    for item in added_texts:
        txt = str(item.get("text", "")).strip()
        if not txt:
            continue
        ax = float(item.get("x", 40))
        ay = float(item.get("y", 40))
        afs = int(round(float(item.get("font_size", 28))))
        afam = item.get("family", "sans")
        abold = bool(item.get("bold", False))
        aitalic = bool(item.get("italic", False))
        aclr = _hex_to_rgb(item.get("color_hex", "#1e293b"))
        afont = _load_font(afs, family=afam, bold=abold, italic=aitalic)
        tb = draw.textbbox((0, 0), txt, font=afont)
        draw.text((ax, ay - tb[1]), txt, font=afont, fill=aclr)

    # 6. Paste user-uploaded signatures / graphics
    for img_item in added_images:
        data_url = img_item.get("data_url", "")
        if not data_url:
            continue
        try:
            raw = _decode_data_url(data_url)
            sig = prepare_overlay_image(raw, remove_white_bg=bool(img_item.get("remove_bg", True)))
            iw = max(16, int(round(float(img_item.get("width", 180)))))
            ih = max(16, int(round(float(img_item.get("height", 80)))))
            sig = sig.resize((iw, ih), Image.Resampling.LANCZOS)
            ix = int(round(float(img_item.get("x", 50))))
            iy = int(round(float(img_item.get("y", 50))))
            pil_out.paste(sig, (ix, iy), mask=sig)
        except Exception:
            continue

    out_buf = io.BytesIO()
    fmt = "JPEG" if out_ext.lower() in ("jpg", "jpeg") else "PNG"
    pil_out.save(out_buf, format=fmt, quality=95)
    return out_buf.getvalue()
