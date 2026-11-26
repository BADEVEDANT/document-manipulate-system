"""Zero-AI information parser and fuzzy/rule-based field mapper."""

from __future__ import annotations

import csv
import io
import json
import re
from typing import Any

from rapidfuzz import fuzz

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
PHONE_RE = re.compile(r"^(?:\+?\d[\d\s\-().]{6,}\d)$")
DATE_RE = re.compile(
    r"^(?:\d{1,4}[-/]\d{1,2}[-/]\d{1,4}|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{2,4}|"
    r"\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{2,4})$",
    re.IGNORECASE,
)
CURRENCY_RE = re.compile(r"^[\$\€\£\¥₹]?\s?\d{1,3}(?:,\d{3})*(?:\.\d{2})?$")
ID_RE = re.compile(r"^[A-Z]{1,6}[-_#]?\d{3,}[A-Z0-9-]*$")


def detect_entity_type(text: str) -> str:
    """Classify a text string into a lightweight entity type using regex."""
    s = text.strip()
    if not s:
        return "text"
    if EMAIL_RE.match(s):
        return "email"
    if DATE_RE.match(s):
        return "date"
    if CURRENCY_RE.match(s) and any(c in s for c in "$€£¥₹.,"):
        return "currency"
    if PHONE_RE.match(s):
        return "phone"
    if ID_RE.match(s):
        return "id"
    return "text"


def parse_user_info(raw_text: str = "", filename: str = "") -> dict[str, str]:
    """Parse user-supplied replacement info from JSON, CSV, or Key: Value lines."""
    content = (raw_text or "").strip()
    if not content:
        return {}

    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""

    # 1. JSON
    if ext == "json" or (content.startswith("{") and content.endswith("}")):
        try:
            data = json.loads(content)
            if isinstance(data, dict):
                return {str(k).strip(): str(v).strip() for k, v in data.items() if str(k).strip()}
        except json.JSONDecodeError:
            pass

    # 2. CSV (two-column key,value or header+row)
    if ext == "csv":
        reader = list(csv.reader(io.StringIO(content)))
        if len(reader) >= 2 and len(reader[0]) > 2:
            # Header + first data row
            headers = reader[0]
            values = reader[1]
            return {
                h.strip(): (values[i].strip() if i < len(values) else "")
                for i, h in enumerate(headers)
                if h.strip()
            }
        result: dict[str, str] = {}
        for row in reader:
            if len(row) >= 2 and row[0].strip():
                result[row[0].strip()] = row[1].strip()
        if result:
            return result

    # 3. Key: Value or Key = Value lines
    parsed: dict[str, str] = {}
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" in line:
            k, v = line.split(":", 1)
        elif "=" in line:
            k, v = line.split("=", 1)
        else:
            continue
        k = k.strip().strip('"').strip("'")
        v = v.strip().strip('"').strip("'")
        if k:
            parsed[k] = v
    return parsed


def _normalize(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _apply_word_or_full_replacement(
    orig_text: str,
    user_key: str,
    new_val: str,
    label_score: float,
    text_score: float,
) -> str:
    """If user_key targets a specific word/phrase inside orig_text, replace ONLY that part;
    otherwise replace the whole field value (e.g., label-based match like 'Issued On: ...').
    """
    uk = user_key.strip()
    if not uk or label_score >= text_score:
        return new_val

    # Whole-word / exact phrase match inside orig_text (case-insensitive)
    if len(uk) < len(orig_text.strip()):
        pattern = re.compile(r"\b" + re.escape(uk) + r"\b", re.IGNORECASE)
        if pattern.search(orig_text):
            return pattern.sub(lambda _: new_val, orig_text, count=1)

        # Fallback: case-insensitive substring if user_key >= 4 chars
        if len(uk) >= 4:
            sub_pat = re.compile(re.escape(uk), re.IGNORECASE)
            if sub_pat.search(orig_text):
                return sub_pat.sub(lambda _: new_val, orig_text, count=1)

    return new_val


def auto_map_fields(
    extracted_fields: list[dict[str, Any]],
    user_info: dict[str, str],
    threshold: int = 58,
) -> list[dict[str, Any]]:
    """Map user key-value pairs onto extracted document fields using rapidfuzz + entity rules.

    Supports both full-field label replacement and word-level in-text replacement.
    """
    if not user_info or not extracted_fields:
        return []

    field_texts: dict[str, str] = {f["id"]: f.get("text", "") for f in extracted_fields}
    field_meta: dict[str, dict[str, Any]] = {}

    for user_key, new_val in user_info.items():
        uk_norm = _normalize(user_key)
        val_type = detect_entity_type(new_val)
        best_field: dict[str, Any] | None = None
        best_score = 0.0
        best_label_score = 0.0
        best_text_score = 0.0

        for field in extracted_fields:
            fid = field["id"]
            orig_text = field.get("text", "")
            label_hint = field.get("label_hint", "")
            field_type = field.get("entity_type", "text")

            # Score against label hint (e.g., "Awarded To", "Invoice #", "Date")
            label_score = 0.0
            if label_hint:
                lh_norm = _normalize(label_hint)
                label_score = max(
                    fuzz.token_sort_ratio(uk_norm, lh_norm),
                    fuzz.token_set_ratio(uk_norm, lh_norm) * 0.94 if len(uk_norm) >= 3 else 0.0,
                    fuzz.partial_ratio(uk_norm, lh_norm) * 0.90 if len(uk_norm) >= 4 else 0.0,
                )

            # Score against original text (supports full match, partial name like "Elena" -> "Dr. Elena Vance")
            text_norm = _normalize(orig_text)
            text_score = 0.0
            if text_norm:
                uk_tokens = set(uk_norm.split())
                text_tokens = set(text_norm.split())
                token_subset_bonus = 94.0 if (uk_tokens and len(uk_norm) >= 3 and uk_tokens.issubset(text_tokens)) else 0.0
                text_score = max(
                    fuzz.token_sort_ratio(uk_norm, text_norm),
                    fuzz.token_set_ratio(uk_norm, text_norm) * 0.93 if len(uk_norm) >= 3 else 0.0,
                    fuzz.partial_ratio(uk_norm, text_norm) * 0.88 if len(uk_norm) >= 4 else 0.0,
                    token_subset_bonus,
                )

            score = max(label_score, text_score)

            if val_type != "text" and val_type == field_type:
                score = min(100.0, score + 14.0)

            if orig_text.strip().endswith(":"):
                score -= 25.0

            if score > best_score:
                best_score = score
                best_field = field
                best_label_score = label_score
                best_text_score = text_score

        if best_field is not None and best_score >= threshold:
            fid = best_field["id"]
            current_running = field_texts[fid]
            updated_text = _apply_word_or_full_replacement(
                current_running, user_key, new_val, best_label_score, best_text_score
            )
            field_texts[fid] = updated_text
            field_meta[fid] = {
                "field_id": fid,
                "original_text": best_field["text"],
                "new_text": updated_text,
                "matched_key": user_key,
                "score": round(best_score, 1),
            }

    return list(field_meta.values())
