"""The PDF route is a filesystem boundary, so it gets its own tests.

A citation's "open in PDF" link must land on the page the department printed,
which means the API serves `data/raw/*.pdf` by doc_id. That makes doc_id an
input to a filesystem path, and the failure mode is path traversal — cheap to
test, expensive to miss.
"""

from __future__ import annotations

from pathlib import Path

from askdocs_api import corpus_files


def test_unknown_document_returns_none() -> None:
    assert corpus_files.pdf_path("no-such-document") is None


def test_traversal_out_of_raw_is_refused(monkeypatch, tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    secret = tmp_path / "secret.pdf"
    secret.write_bytes(b"%PDF-1.4 not yours")

    monkeypatch.setattr(corpus_files, "RAW", raw)
    monkeypatch.setattr(corpus_files, "doc_files", lambda: {"evil": "../secret.pdf"})

    assert corpus_files.pdf_path("evil") is None


def test_available_document_resolves_inside_raw(monkeypatch, tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    pdf = raw / "act.pdf"
    pdf.write_bytes(b"%PDF-1.4 corpus")

    monkeypatch.setattr(corpus_files, "RAW", raw)
    monkeypatch.setattr(corpus_files, "doc_files", lambda: {"it-act-1961": "act.pdf"})

    resolved = corpus_files.pdf_path("it-act-1961")
    assert resolved is not None
    assert resolved.name == "act.pdf"


def test_missing_file_returns_none(monkeypatch, tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    monkeypatch.setattr(corpus_files, "RAW", raw)
    monkeypatch.setattr(corpus_files, "doc_files", lambda: {"gone": "gone.pdf"})

    assert corpus_files.pdf_path("gone") is None
