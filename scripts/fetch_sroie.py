"""Download 10 fixed public receipt scans (ICDAR 2019 SROIE) for the "real scans" eval.

Raw files stay local (data/raw/sroie/, gitignored) and are never redistributed. The 10 are every
60th image of a pinned commit of a public mirror, so the choice is reproducible. If you are
offline the script says so and exits 0: `make seed` still works, and `make eval` reports the
real-scan section as skipped.

SROIE labels cover only company, date, address and total (receipts have no invoice number, PO or
line items), so this measures reading messy scans, not invoice matching. Dataset: Huang et al.,
ICDAR 2019 Robust Reading Challenge on Scanned Receipts OCR and Information Extraction.
"""

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data/raw/sroie"
COMMIT = "27be4271b251c256f695acbade9a801bffe85994"  # zzzDavid/ICDAR-2019-SROIE, pinned
BASE = f"https://raw.githubusercontent.com/zzzDavid/ICDAR-2019-SROIE/{COMMIT}/data"
NAMES = [f"{i:03d}" for i in range(0, 600, 60)]  # 000, 060, ..., 540


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "matchmind-eval"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    got = 0
    for n in NAMES:
        img, key = OUT / f"{n}.jpg", OUT / f"{n}.json"
        if img.exists() and key.exists():
            got += 1
            continue
        try:
            data = _get(f"{BASE}/img/{n}.jpg")
            label = json.loads(_get(f"{BASE}/key/{n}.json"))
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            print(
                f"SROIE: could not download {n} ({type(exc).__name__}); skipping real-scan eval data."
            )
            return 0
        if not data.startswith(b"\xff\xd8\xff") or not {"company", "date", "total"} <= set(label):
            print(f"SROIE: {n} is not what we expected; skipping it.")
            continue
        img.write_bytes(data)
        key.write_text(json.dumps(label, indent=2), encoding="utf-8")
        got += 1
    print(f"SROIE: {got}/{len(NAMES)} scans in {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
