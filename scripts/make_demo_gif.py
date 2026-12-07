"""Stitch the demo screenshots (docs/assets/ui_*.png) into docs/assets/demo.gif with captions.

Dev-only (Pillow, which ships with Streamlit). Run `python scripts/browser_demo.py` first.
Frames are cropped to the useful top of each page and shrunk so the GIF stays small.
"""

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ASSETS = Path(__file__).resolve().parent.parent / "docs/assets"
OUT = ASSETS / "demo.gif"
WIDTH = 960
# (file, caption, crop height in source pixels, seconds)
FRAMES = [
    ("ui_04_upload_done", "1. Upload invoices: each gets a live progress row", 900, 2.6),
    ("ui_06_queue", "2. The queue puts blocked and exception invoices first", 700, 2.4),
    (
        "ui_07_invoice_exception",
        "3. Review: file beside findings, with the PO / GRN / invoice table",
        1500,
        3.6,
    ),
    ("ui_08_hold_dialog", "4. Hold and email the supplier: draft only, never sent", 1000, 2.8),
    ("ui_11_invoice_blocked", "5. Blocked invoice: no approve button, and it says why", 1400, 3.0),
    ("ui_12_analytics", "6. Analytics: STP rate, exceptions, value at risk", 1100, 2.4),
    ("ui_15_ask_chip", "7. Ask your invoices: one read-only query, SQL on view", 1000, 3.0),
    ("ui_16_ask_chart", "8. Category + number answers get a chart automatically", 1000, 2.6),
    ("ui_17_ask_refused", "9. Anything that is not a read-only question is refused", 800, 2.8),
]


def font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def frame(name: str, caption: str, crop_h: int) -> Image.Image:
    img = Image.open(ASSETS / f"{name}.png").convert("RGB")
    img = img.crop((0, 0, img.width, min(crop_h, img.height)))
    h = round(img.height * WIDTH / img.width)
    img = img.resize((WIDTH, h), Image.Resampling.LANCZOS)
    bar = 44
    canvas = Image.new("RGB", (WIDTH, h + bar), (26, 26, 26))
    canvas.paste(img, (0, bar))
    ImageDraw.Draw(canvas).text((14, 9), caption, fill=(255, 255, 255), font=font(22))
    return canvas


def main() -> int:
    missing = [f for f, *_ in FRAMES if not (ASSETS / f"{f}.png").exists()]
    if missing:
        print("missing screenshots (run scripts/browser_demo.py first):", ", ".join(missing))
        return 1
    frames = [frame(f, cap, h) for f, cap, h, _ in FRAMES]
    height = max(f.height for f in frames)  # one canvas size, so the GIF does not jump around
    padded = []
    for f in frames:
        c = Image.new("RGB", (WIDTH, height), (255, 255, 255))
        c.paste(f, (0, 0))
        padded.append(
            c.quantize(colors=96, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        )
    padded[0].save(
        OUT,
        save_all=True,
        append_images=padded[1:],
        duration=[int(s * 1000) for *_, s in FRAMES],
        loop=0,
        optimize=True,
        disposal=2,
    )
    print(
        f"wrote {OUT.relative_to(ASSETS.parent.parent)} ({OUT.stat().st_size / 1e6:.1f} MB, {len(frames)} frames)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
