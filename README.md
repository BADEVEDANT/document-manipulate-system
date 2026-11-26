# Document Manipulate System

A zero-AI document, certificate, and invoice cloning application built with FastAPI, HTML/CSS/JavaScript, PyMuPDF, python-docx, RapidOCR, OpenCV, and RapidFuzz.

## Features

- **PDF In-Place Cloning**: Preserves logos, vector seals, signatures, borders, and page backgrounds by redacting only modified or moved text boxes with local background color sampling.
- **DOCX Style-Preserving Cloning**: Updates text in paragraphs, tables, headers, footers, and textboxes while keeping embedded media, fonts, and formatting intact.
- **Image Cloning (PNG, JPG, WEBP, BMP)**: Extracts text via RapidOCR, inpaints modified or moved regions using OpenCV Telea inpainting, and renders matched TrueType text.
- **Zero-AI Auto-Mapping**: Parses `Key: Value` text, JSON, and CSV inputs and maps them to detected document fields using RapidFuzz and regex entity matching, supporting both full-field and word-level replacements.
- **Interactive Preview**: Click-to-edit text overlays, drag-to-move text and graphic regions, live auto-update toggle, and manual preview refresh.
- **Built-in Demo Documents**: Includes sample PDF certificates, PDF invoices, DOCX certificates, and PNG certificate images for immediate testing.

## Project Structure

```text
app/
  main.py            FastAPI server and API endpoints
  pdf_engine.py      PDF field/graphic extraction and in-place cloning
  docx_engine.py     DOCX field extraction and XML-preserving cloning
  image_engine.py    Image OCR, graphic detection, and inpainting cloner
  mapper.py          Zero-AI info parser and fuzzy/word-level mapper
  demo_generator.py  Generator for built-in demo certificates and invoices
static/
  index.html         Web UI
  styles.css         Application styles
  app.js             Interactive preview, drag-and-drop, and API client
run_server.py        Local server launcher
pyproject.toml       Project metadata and dependencies
```

## Setup and Usage

1. Install dependencies (Python 3.12+):

```powershell
uv pip install --target .packages --python python fastapi uvicorn python-multipart pymupdf python-docx rapidfuzz pillow rapidocr-onnxruntime opencv-python
```

2. Start the server:

```powershell
python run_server.py
```

3. Open `http://127.0.0.1:8000` in your browser.
