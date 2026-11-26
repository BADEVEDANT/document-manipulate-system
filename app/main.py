"""FastAPI backend for the Zero-AI Document Cloning Application."""

from __future__ import annotations

import base64
import io
import json
import shutil
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image

from app.converter import convert_output
from app.demo_generator import ensure_demo_files
from app.docx_engine import clone_docx, extract_docx_fields
from app.image_engine import clone_image, extract_image_fields, extract_image_region_png, prepare_overlay_image
from app.mapper import auto_map_fields, parse_user_info
from app.pdf_engine import clone_pdf, extract_pdf_fields, extract_pdf_region_png

IMAGE_EXTS = {"png", "jpg", "jpeg", "webp", "bmp"}

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
DEMO_DIR = BASE_DIR / "demo_docs"
SESSION_DIR = BASE_DIR / ".sessions"

app = FastAPI(title="Vertiq Document Cloner", version="1.1.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

SESSIONS: dict[str, dict[str, Any]] = {}


def _save_session_to_disk(session_id: str, filename: str, ext: str, doc_bytes: bytes, extracted: dict[str, Any]) -> None:
    sdir = SESSION_DIR / session_id
    sdir.mkdir(parents=True, exist_ok=True)
    (sdir / f"source.{ext}").write_bytes(doc_bytes)
    meta = {"filename": filename, "ext": ext, "extracted": extracted}
    (sdir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")


def _get_session(session_id: str) -> dict[str, Any] | None:
    if session_id in SESSIONS:
        return SESSIONS[session_id]
    safe_id = Path(session_id).name
    sdir = SESSION_DIR / safe_id
    meta_path = sdir / "meta.json"
    if not meta_path.exists():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        ext = meta["ext"]
        src_path = sdir / f"source.{ext}"
        if not src_path.exists():
            return None
        session = {
            "filename": meta["filename"],
            "ext": ext,
            "bytes": src_path.read_bytes(),
            "extracted": meta["extracted"],
        }
        SESSIONS[session_id] = session
        return session
    except Exception:
        return None


@app.on_event("startup")
def _startup() -> None:
    ensure_demo_files(DEMO_DIR)
    SESSION_DIR.mkdir(parents=True, exist_ok=True)


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return HTMLResponse((STATIC_DIR / "index.html").read_text(encoding="utf-8"))


@app.get("/api/demos")
def list_demos() -> dict[str, Any]:
    demos = ensure_demo_files(DEMO_DIR)
    return {"demos": demos}


@app.get("/api/demos/download/{filename}")
def download_demo_file(filename: str) -> FileResponse:
    safe_path = (DEMO_DIR / Path(filename).name).resolve()
    if not safe_path.exists() or safe_path.parent != DEMO_DIR.resolve():
        raise HTTPException(status_code=404, detail="Demo file not found")
    return FileResponse(safe_path, filename=safe_path.name)


@app.post("/api/demos/load/{demo_id}")
def load_demo(demo_id: str) -> dict[str, Any]:
    demos = ensure_demo_files(DEMO_DIR)
    match = next((d for d in demos if d["id"] == demo_id), None)
    if not match:
        raise HTTPException(status_code=404, detail="Demo not found")

    doc_path = DEMO_DIR / match["doc_file"]
    info_path = DEMO_DIR / match["info_file"]
    doc_bytes = doc_path.read_bytes()
    info_text = info_path.read_text(encoding="utf-8")

    result = _register_document(doc_bytes, doc_path.name)
    result["sample_info_text"] = info_text
    result["sample_info_filename"] = info_path.name
    return result


def _register_document(doc_bytes: bytes, filename: str) -> dict[str, Any]:
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if ext == "pdf":
        extracted = extract_pdf_fields(doc_bytes)
    elif ext == "docx":
        extracted = extract_docx_fields(doc_bytes)
    elif ext in IMAGE_EXTS:
        extracted = extract_image_fields(doc_bytes)
    else:
        raise HTTPException(
            status_code=400,
            detail="Unsupported file type. Please upload .pdf, .docx, .png, .jpg, .webp, or .bmp.",
        )

    session_id = str(uuid.uuid4())
    SESSIONS[session_id] = {
        "filename": filename,
        "ext": ext,
        "bytes": doc_bytes,
        "extracted": extracted,
    }
    _save_session_to_disk(session_id, filename, ext, doc_bytes, extracted)

    return {
        "session_id": session_id,
        "filename": filename,
        "file_type": extracted["file_type"],
        "ext": ext,
        "page_count": extracted["page_count"],
        "theme_family": extracted.get("theme_family", "sans"),
        "fields": extracted["fields"],
        "graphics": extracted.get("graphics", []),
        "previews": extracted["previews"],
    }


@app.post("/api/upload-doc")
async def upload_document(file: UploadFile = File(...)) -> dict[str, Any]:
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Empty file uploaded.")
    return _register_document(content, file.filename or "document.pdf")


@app.get("/api/session/{session_id}")
def get_saved_session(session_id: str) -> dict[str, Any]:
    session = _get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found.")
    ext_data = session["extracted"]
    return {
        "session_id": session_id,
        "filename": session["filename"],
        "file_type": ext_data["file_type"],
        "ext": session["ext"],
        "page_count": ext_data["page_count"],
        "theme_family": ext_data.get("theme_family", "sans"),
        "fields": ext_data["fields"],
        "graphics": ext_data.get("graphics", []),
        "previews": ext_data["previews"],
    }


@app.delete("/api/session/{session_id}")
def delete_saved_session(session_id: str) -> dict[str, bool]:
    SESSIONS.pop(session_id, None)
    safe_id = Path(session_id).name
    sdir = SESSION_DIR / safe_id
    if sdir.exists():
        shutil.rmtree(sdir, ignore_errors=True)
    return {"deleted": True}


@app.post("/api/auto-map")
async def auto_map(
    session_id: str = Form(...),
    info_text: str = Form(""),
    info_file: UploadFile | None = File(None),
) -> dict[str, Any]:
    session = _get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session expired or not found. Please re-upload the document.")

    raw_text = info_text
    fname = ""
    if info_file is not None and info_file.filename:
        raw_bytes = await info_file.read()
        raw_text = raw_bytes.decode("utf-8", errors="replace")
        fname = info_file.filename

    parsed_info = parse_user_info(raw_text, fname)
    if not parsed_info:
        raise HTTPException(
            status_code=400,
            detail="Could not parse any Key: Value pairs. Use 'Key: Value' lines, JSON, or CSV.",
        )

    proposals = auto_map_fields(session["extracted"]["fields"], parsed_info)
    return {
        "parsed_count": len(parsed_info),
        "mapped_count": len(proposals),
        "proposals": proposals,
    }


@app.post("/api/prepare-signature")
async def prepare_signature(
    file: UploadFile = File(...),
    remove_bg: bool = Form(True),
) -> dict[str, Any]:
    """Convert an uploaded signature/logo into a transparent trimmed PNG data URL."""
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty signature file.")
    im = prepare_overlay_image(raw, remove_white_bg=remove_bg)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return {
        "name": file.filename or "signature.png",
        "width": im.width,
        "height": im.height,
        "data_url": f"data:image/png;base64,{b64}",
    }


@app.post("/api/extract-graphic")
async def extract_graphic_region(
    session_id: str = Form(...),
    page: int = Form(0),
    bbox_json: str = Form(...),
    remove_bg: bool = Form(False),
) -> dict[str, Any]:
    """Extract a graphic or arbitrary rectangular area from the source document as a PNG data URL."""
    session = _get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found.")
    bbox = [float(v) for v in json.loads(bbox_json)]
    ext = session["ext"]
    if ext == "pdf":
        png_bytes, w, h = extract_pdf_region_png(session["bytes"], page, bbox, dpi=240)
    elif ext in IMAGE_EXTS:
        png_bytes, w, h = extract_image_region_png(session["bytes"], bbox)
    else:
        raise HTTPException(status_code=400, detail="Region extraction not supported for DOCX.")

    if remove_bg:
        im = prepare_overlay_image(png_bytes, remove_white_bg=True)
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        png_bytes = buf.getvalue()
        w, h = im.width, im.height

    b64 = base64.b64encode(png_bytes).decode("ascii")
    return {
        "width": w,
        "height": h,
        "data_url": f"data:image/png;base64,{b64}",
    }


@app.post("/api/crop-image-data")
async def crop_image_data(
    data_url: str = Form(...),
    crop_json: str = Form(...),
) -> dict[str, Any]:
    """Crop a data URL image using normalized [x0, y0, x1, y1] coordinates."""
    cx0, cy0, cx1, cy1 = [float(v) for v in json.loads(crop_json)]
    raw_b64 = data_url.split(",", 1)[1] if "," in data_url else data_url
    im = Image.open(io.BytesIO(base64.b64decode(raw_b64))).convert("RGBA")
    w, h = im.size
    x0 = max(0, min(w - 1, int(round(cx0 * w))))
    y0 = max(0, min(h - 1, int(round(cy0 * h))))
    x1 = max(x0 + 1, min(w, int(round(cx1 * w))))
    y1 = max(y0 + 1, min(h, int(round(cy1 * h))))
    cropped = im.crop((x0, y0, x1, y1))
    buf = io.BytesIO()
    cropped.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return {
        "width": cropped.width,
        "height": cropped.height,
        "data_url": f"data:image/png;base64,{b64}",
    }


@app.post("/api/generate")
async def generate_cloned_document(
    session_id: str = Form(...),
    replacements_json: str = Form(...),
    offsets_json: str = Form("{}"),
    graphic_offsets_json: str = Form("{}"),
    graphic_transforms_json: str = Form("{}"),
    added_texts_json: str = Form("[]"),
    font_overrides_json: str = Form("{}"),
    added_images_json: str = Form("[]"),
    output_format: str = Form("original"),
) -> Response:
    session = _get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session expired or not found.")

    try:
        replacements: dict[str, str] = json.loads(replacements_json)
        offsets: dict[str, dict[str, float]] = json.loads(offsets_json)
        graphic_offsets: dict[str, dict[str, float]] = json.loads(graphic_offsets_json)
        graphic_transforms: dict[str, dict[str, Any]] = json.loads(graphic_transforms_json)
        added_texts: list[dict[str, Any]] = json.loads(added_texts_json)
        font_overrides: dict[str, dict[str, Any]] = json.loads(font_overrides_json)
        added_images: list[dict[str, Any]] = json.loads(added_images_json)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON payload.") from exc

    ext = session["ext"]
    orig_bytes = session["bytes"]

    if ext == "pdf":
        cloned_bytes = clone_pdf(
            orig_bytes,
            replacements,
            offsets=offsets,
            graphic_offsets=graphic_offsets,
            graphic_transforms=graphic_transforms,
            added_texts=added_texts,
            font_overrides=font_overrides,
            added_images=added_images,
        )
    elif ext == "docx":
        cloned_bytes = clone_docx(orig_bytes, replacements)
    elif ext in IMAGE_EXTS:
        cloned_bytes = clone_image(
            orig_bytes,
            replacements,
            offsets=offsets,
            graphic_offsets=graphic_offsets,
            graphic_transforms=graphic_transforms,
            added_texts=added_texts,
            font_overrides=font_overrides,
            added_images=added_images,
            out_ext="png" if output_format != ext else ext,
        )
    else:
        raise HTTPException(status_code=400, detail="Unsupported document type.")

    out_bytes, media_type, final_ext = convert_output(cloned_bytes, ext, output_format)
    stem = session["filename"].rsplit(".", 1)[0]
    out_name = f"{stem}_cloned.{final_ext}"

    return Response(
        content=out_bytes,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{out_name}"'},
    )


@app.post("/api/preview-cloned")
async def preview_cloned_document(
    session_id: str = Form(...),
    replacements_json: str = Form(...),
    offsets_json: str = Form("{}"),
    graphic_offsets_json: str = Form("{}"),
    graphic_transforms_json: str = Form("{}"),
    added_texts_json: str = Form("[]"),
    font_overrides_json: str = Form("{}"),
    added_images_json: str = Form("[]"),
) -> dict[str, Any]:
    """Generate the cloned PDF/Image and return PNG previews so the user can inspect the exact replica."""
    session = _get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session expired or not found.")

    ext = session["ext"]
    if ext == "docx":
        return {"previews": []}

    replacements: dict[str, str] = json.loads(replacements_json)
    offsets: dict[str, dict[str, float]] = json.loads(offsets_json)
    graphic_offsets: dict[str, dict[str, float]] = json.loads(graphic_offsets_json)
    graphic_transforms: dict[str, dict[str, Any]] = json.loads(graphic_transforms_json)
    added_texts: list[dict[str, Any]] = json.loads(added_texts_json)
    font_overrides: dict[str, dict[str, Any]] = json.loads(font_overrides_json)
    added_images: list[dict[str, Any]] = json.loads(added_images_json)

    if ext == "pdf":
        out_bytes = clone_pdf(
            session["bytes"],
            replacements,
            offsets=offsets,
            graphic_offsets=graphic_offsets,
            graphic_transforms=graphic_transforms,
            added_texts=added_texts,
            font_overrides=font_overrides,
            added_images=added_images,
        )
        extracted = extract_pdf_fields(out_bytes, preview_dpi=120)
        return {"previews": extracted["previews"]}

    if ext in IMAGE_EXTS:
        out_bytes = clone_image(
            session["bytes"],
            replacements,
            offsets=offsets,
            graphic_offsets=graphic_offsets,
            graphic_transforms=graphic_transforms,
            added_texts=added_texts,
            font_overrides=font_overrides,
            added_images=added_images,
            out_ext="png",
        )
        b64 = base64.b64encode(out_bytes).decode("ascii")
        orig_prev = session["extracted"]["previews"][0]
        return {
            "previews": [
                {
                    "page": 0,
                    "width": orig_prev["width"],
                    "height": orig_prev["height"],
                    "image_data_url": f"data:image/png;base64,{b64}",
                }
            ]
        }

    return {"previews": []}
