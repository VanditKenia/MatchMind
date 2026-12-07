"""Fetch invoices for seeding. DocILE needs an access token; without one, use the fallback.

Fallback: drop Kaggle/HF invoice files into data/raw/kaggle/. Nothing here is committed.
Real-invoice annotation parsing is not implemented: the seed currently uses generated GST invoices.
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KAGGLE_DIR = ROOT / "data/raw/kaggle"


def main() -> int:
    if os.environ.get("DOCILE_TOKEN"):
        print(
            "DOCILE_TOKEN set: download the subset with DocILE's official script into "
            "data/raw/docile/ (automated download not implemented)."
        )
        return 0
    found = [
        p for p in KAGGLE_DIR.glob("*") if p.suffix.lower() in {".pdf", ".png", ".jpg", ".jpeg"}
    ]
    print(
        "No DOCILE_TOKEN. Using fallback: "
        f"{len(found)} files in {KAGGLE_DIR}; seed uses generated GST invoices only."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
