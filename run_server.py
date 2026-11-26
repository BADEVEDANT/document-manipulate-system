"""Launcher for the Zero-AI Document Cloner FastAPI server."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PACKAGES = ROOT / ".packages"
if PACKAGES.exists() and str(PACKAGES) not in sys.path:
    sys.path.insert(0, str(PACKAGES))

import uvicorn

if __name__ == "__main__":
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=False)
