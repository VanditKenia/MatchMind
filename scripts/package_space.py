"""Build build/space/: the files a Hugging Face Docker Space needs, with the Space README header.

The GitHub README stays free of the front matter, so the Space gets its own copy here.
"""

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "space"
DIRS = ["app", "core", "ui", "prompts", "scripts", "eval", "demo", ".streamlit"]
FILES = ["Dockerfile", ".dockerignore", "requirements.txt", "LICENSE"]
FRONT = "---\ntitle: MatchMind\nemoji: 🧾\ncolorFrom: blue\ncolorTo: gray\nsdk: docker\napp_port: 7860\npinned: false\n---\n\n"
SKIP = shutil.ignore_patterns("__pycache__", "*.pyc")


def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    for d in DIRS:
        shutil.copytree(ROOT / d, OUT / d, ignore=SKIP)
    for f in FILES:
        shutil.copyfile(ROOT / f, OUT / f)
    (OUT / "README.md").write_text(
        FRONT + (ROOT / "README.md").read_text(encoding="utf-8"), encoding="utf-8"
    )
    print(f"packaged {OUT}")


if __name__ == "__main__":
    main()
