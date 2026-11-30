"""Where the source PDFs live, and which document maps to which file.

The evidence panel's "open in PDF" link has to land on the *printed page* a
citation names, so the API serves the original file rather than a re-render.
The files are gitignored (20 MB of government PDFs) and located through
`data/manifest.json`, so a deployment without them says so instead of linking
into a 404.

Every path is resolved and checked against `data/raw` before being touched: a
`doc_id` never reaches the filesystem unvalidated.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
RAW = ROOT / "data" / "raw"
MANIFEST = ROOT / "data" / "manifest.json"


@lru_cache(maxsize=1)
def doc_files() -> dict[str, str]:
    """doc_id -> filename, from the ingestion manifest."""
    if not MANIFEST.exists():
        return {}
    docs = json.loads(MANIFEST.read_text(encoding="utf-8")).get("documents", [])
    return {d["doc_id"]: d["file"] for d in docs if d.get("file")}


def pdf_path(doc_id: str) -> Path | None:
    """Absolute path to a document's PDF, or None when it is not available.

    Returns None for unknown ids, missing files, and anything that would escape
    `data/raw` — the caller turns that into an honest 404 instead of a path
    traversal.
    """
    name = doc_files().get(doc_id)
    if not name:
        return None
    try:
        candidate = (RAW / name).resolve(strict=True)
        candidate.relative_to(RAW.resolve())
    except (OSError, ValueError):
        return None
    return candidate if candidate.is_file() else None
