import hashlib
from pathlib import Path

import pytest

from core.config import Settings
from core.ingest import IngestError, ingest
from tests.fakes import blank_pdf, png_bytes, text_pdf


def test_accepts_pdf_png_jpg_and_hashes() -> None:
    pdf = text_pdf("hello")
    f = ingest(pdf)
    assert (f.mime, f.pages) == ("application/pdf", 1)
    assert f.sha256 == hashlib.sha256(pdf).hexdigest()
    assert ingest(png_bytes()).mime == "image/png"
    assert ingest(b"\xff\xd8\xff\xe0" + b"0" * 20).mime == "image/jpeg"


def test_rejects_executable_renamed_pdf() -> None:
    with pytest.raises(IngestError) as e:
        ingest(b"MZ\x90\x00" + b"\x00" * 100)
    assert e.value.reason == "type"


def test_size_cap() -> None:
    big = b"%PDF-1.4" + b"0" * (1024 * 1024 + 1)
    with pytest.raises(IngestError) as e:
        ingest(big, Settings(max_upload_mb=1))
    assert e.value.reason == "size"


def test_page_cap() -> None:
    with pytest.raises(IngestError) as e:
        ingest(blank_pdf(pages=3), Settings(max_pdf_pages=2))
    assert e.value.reason == "pages"
    assert ingest(blank_pdf(pages=2), Settings(max_pdf_pages=2)).pages == 2


def test_truncated_pdf_is_corrupt() -> None:
    with pytest.raises(IngestError) as e:
        ingest(b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog\n\x00\xff truncated")
    assert e.value.reason == "corrupt"


def test_seed_fixture_fx_002_is_corrupt() -> None:
    p = Path("data/processed/invoices/fx_002.pdf")
    if not p.exists():
        pytest.skip("run `python -m scripts.build_seed` first")
    with pytest.raises(IngestError) as e:
        ingest(p.read_bytes())
    assert e.value.reason == "corrupt"
