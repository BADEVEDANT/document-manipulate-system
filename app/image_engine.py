"""Zero-AI Image (PNG/JPG/WEBP/BMP) OCR extractor, graphic detector, and in-place cloner."""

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


def _get_ocr() -> RapidOCR:
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE


def _load_font(size_px: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load a crisp TrueType font from Windows Fonts (or fallback to Pillow default)."""
    candidates = (
        ["C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/calibrib.ttf", "C:/Windows/Fonts/segoeuib.ttf"]
        if bold
        else ["C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/calibri.ttf", "C:/Windows/Fonts/segoeui.ttf"]
    )
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, max(10, size_px))
            except OSError:
                continue
    return ImageFont.load_default()


def _sample_bg_and_fg(img_rgb: np.ndarray, bbox: list[float]) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """Sample median background RGB around bbox and foreground text RGB inside bbox."""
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

    # Foreground: pixel inside bbox with maximum Euclidean distance from bg
    cx0, cy0 = max(0, x0), max(0, y0)
    cx1, cy1 = min(w, x1), min(h, y1)
    crop = img_rgb[cy0:cy1, cx0:cx1]
    if crop.size == 0:
        return bg, (20, 20, 20)

    diff = np.linalg.norm(crop.astype(np.float32) - np.array(bg, dtype=np.float32), axis=2)
    flat_idx = int(np.argmax(diff))
    py, px = divmod(flat_idx, crop.shape[1])
    fg = tuple(int(v) for v in crop[py, px])
    return bg, fg


def _detect_image_graphics(img_rgb: np.ndarray, text_bboxes: list[list[float]]) -> list[dict[str, Any]]:
    """Detect non-text graphic regions (logos, seals, stamps) using contour clustering."""
    h, w, _ = img_rgb.shape
    gray = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2GRAY)

    # Estimate dominant background brightness from image interior corners (cast to int to avoid uint8 overflow)
    corners = [int(gray[5, 5]), int(gray[5, w - 6]), int(gray[h - 6, 5]), int(gray[h - 6, w - 6])]
    bg_lum = float(statistics.median(corners))

    # Difference from background
    diff = np.abs(gray.astype(np.float32) - bg_lum)
    mask = (diff > 24).astype(np.uint8) * 255

    # Mask out text regions so we only find logos/seals/graphics
    for tb in text_bboxes:
        tx0, ty0, tx1, ty1 = max(0, int(tb[0]) - 4), max(0, int(tb[1]) - 4), min(w, int(tb[2]) + 4), min(h, int(tb[3]) + 4)
        mask[ty0:ty1, tx0:tx1] = 0

    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9))
    closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    contours, _ = cv2.findContours(closed, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)

    graphics: list[dict[str, Any]] = []
    page_area = w * h
    for idx, cnt in enumerate(contours):
        gx, gy, gw, gh = cv2.boundingRect(cnt)
        area = gw * gh
        # Filter out tiny noise and full-page borders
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
    """Extract OCR text boxes, colors, label hints, and graphic regions from an image."""
    pil_img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    w, h = pil_img.size
    img_np = np.array(pil_img)

    ocr = _get_ocr()
    result, _ = ocr(img_np)

    fields: list[dict[str, Any]] = []
    text_bboxes: list[list[float]] = []

    if result:
        for idx, item in enumerate(result):
            box_pts, text, _conf = item
            if not text or not str(text).strip():
                continue
            xs = [p[0] for p in box_pts]
            ys = [p[1] for p in box_pts]
            x0, y0, x1, y1 = float(min(xs)), float(min(ys)), float(max(xs)), float(max(ys))
            text_bboxes.append([x0, y0, x1, y1])

            bg_rgb, fg_rgb = _sample_bg_and_fg(img_np, [x0, y0, x1, y1])
            box_h = max(10.0, y1 - y0)
            cx = (x0 + x1) / 2.0

            fields.append(
                {
                    "id": f"p0_f{len(fields)}",
                    "page": 0,
                    "text": str(text).strip(),
                    "label_hint": "",
                    "entity_type": detect_entity_type(str(text)),
                    "bbox": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
                    "origin": [round(x0, 2), round(y1, 2)],
                    "font_size": round(box_h * 0.78, 1),
                    "is_bold": box_h >= 24.0,
                    "color_rgb": [c / 255.0 for c in fg_rgb],
                    "fg_rgb_255": list(fg_rgb),
                    "bg_rgb_255": list(bg_rgb),
                    "centered": abs(cx - w / 2.0) <= w * 0.05,
                    "page_width": float(w),
                    "page_height": float(h),
                }
            )

    # Spatial label hint assignment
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
    """Clone an image by inpainting only modified/moved regions and rendering matched text/graphics."""
    offsets = offsets or {}
    graphic_offsets = graphic_offsets or {}

    extracted = extract_image_fields(img_bytes)
    field_map = {f["id"]: f for f in extracted["fields"]}
    graphic_map = {g["id"]: g for g in extracted.get("graphics", [])}

    pil_orig = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    img_np = np.array(pil_orig)
    h, w, _ = img_np.shape
    inpaint_mask = np.zeros((h, w), dtype=np.uint8)

    # 1. Snapshot movable graphics before erasing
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
        inpaint_mask[max(0, gy0 - 2) : min(h, gy1 + 2), max(0, gx0 - 2) : min(w, gx1 + 2)] = 255
        moved_graphics.append((crop, int(gx0 + dx), int(gy0 + dy)))

    # 2. Mark modified or moved text boxes for clean inpainting
    text_ops: list[tuple[dict[str, Any], str, float, float]] = []
    for fid, f in field_map.items():
        new_text = replacements.get(fid, f["text"])
        off = offsets.get(fid, {})
        dx, dy = float(off.get("dx", 0)), float(off.get("dy", 0))
        is_changed = new_text != f["text"]
        is_moved = abs(dx) >= 1 or abs(dy) >= 1
        if not is_changed and not is_moved:
            continue

        x0, y0, x1, y1 = [int(v) for v in f["bbox"]]
        inpaint_mask[max(0, y0 - 2) : min(h, y1 + 2), max(0, x0 - 2) : min(w, x1 + 2)] = 255
        text_ops.append((f, new_text, dx, dy))

    # Apply Telea inpainting so gradients/textures blend naturally
    if np.any(inpaint_mask):
        img_bgr = cv2.cvtColor(img_np, cv2.COLOR_RGB2BGR)
        inpainted_bgr = cv2.inpaint(img_bgr, inpaint_mask, inpaintRadius=4, flags=cv2.INPAINT_TELEA)
        img_np = cv2.cvtColor(inpainted_bgr, cv2.COLOR_BGR2RGB)

    pil_out = Image.fromarray(img_np)

    # 3. Paste moved graphics
    for crop, nx, ny in moved_graphics:
        pil_out.paste(crop, (nx, ny))

    # 4. Draw updated/moved text
    draw = ImageDraw.Draw(pil_out)
    for f, new_text, dx, dy in text_ops:
        x0, y0, x1, y1 = f["bbox"]
        fs = int(round(f["font_size"]))
        font = _load_font(fs, bold=f.get("is_bold", False))

        # Auto-scale if wider than available space
        max_w = (w - 40) if f["centered"] else max(x1 - x0 + 40, w - x0 - 20)
        tb = draw.textbbox((0, 0), new_text, font=font)
        tw = tb[2] - tb[0]
        if tw > max_w and tw > 0:
            fs = max(10, int(fs * (max_w / tw)))
            font = _load_font(fs, bold=f.get("is_bold", False))
            tb = draw.textbbox((0, 0), new_text, font=font)
            tw = tb[2] - tb[0]

        if f["centered"]:
            orig_cx = (x0 + x1) / 2.0 + dx
            tx = orig_cx - tw / 2.0
        else:
            tx = x0 + dx
        ty = y0 + dy

        fg = tuple(f.get("fg_rgb_255", [20, 20, 20]))
        draw.text((tx, ty), new_text, font=font, fill=fg)

    out_buf = io.BytesIO()
    fmt = "JPEG" if out_ext.lower() in ("jpg", "jpeg") else "PNG"
    pil_out.save(out_buf, format=fmt, quality=95)
    return out_buf.getvalue()
