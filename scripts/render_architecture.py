"""Render the Mermaid diagram in docs/ARCHITECTURE.md to docs/assets/architecture.png.

Dev-only (Playwright + Edge, and Mermaid from a CDN). The source of truth stays the Mermaid block in
ARCHITECTURE.md; this only colours it: amber = may talk to the LLM, green = deterministic code that
decides. The LLM never decides status.
"""

import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs/assets/architecture.png"
STYLE = """
    classDef llm fill:#fff3cd,stroke:#b58900,color:#1a1a1a
    classDef code fill:#e3f2e1,stroke:#2e7d32,color:#1a1a1a
    classDef store fill:#e8eef7,stroke:#1f4e79,color:#1a1a1a
    class EXT,AG,ASK,LLM llm
    class VAL,TOOLS,RULES,DEC,AUD,ING,API,EVAL,UI code
    class DB,RO store
"""


def main() -> int:
    md = (ROOT / "docs/ARCHITECTURE.md").read_text(encoding="utf-8")
    m = re.search(r"```mermaid\n(.*?)```", md, re.DOTALL)
    if not m:
        print("no mermaid block found")
        return 1
    # top-to-bottom reads far better at README width than the doc's left-to-right layout
    diagram = m.group(1).replace("flowchart LR", "flowchart TB").rstrip() + "\n" + STYLE
    html = f"""<html><body style="margin:0;background:white;font-family:Segoe UI,Arial">
    <div id="wrap" style="display:inline-block;padding:24px;background:white">
      <div style="font-size:20px;font-weight:600;margin-bottom:4px">MatchMind: the LLM reads and explains; code decides</div>
      <div style="font-size:13px;color:#444;margin-bottom:10px">
        <span style="background:#fff3cd;border:1px solid #b58900;padding:2px 8px;border-radius:4px">may call the LLM</span>
        <span style="background:#e3f2e1;border:1px solid #2e7d32;padding:2px 8px;border-radius:4px;margin-left:6px">deterministic code (status comes only from here)</span>
        <span style="background:#e8eef7;border:1px solid #1f4e79;padding:2px 8px;border-radius:4px;margin-left:6px">data</span>
      </div>
      <pre class="mermaid">{diagram}</pre></div>
    <script type="module">
      import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.esm.min.mjs";
      mermaid.initialize({{startOnLoad: false, theme: "base", themeVariables: {{fontSize: "17px"}}, flowchart: {{curve: "basis", nodeSpacing: 40, rankSpacing: 46}}}});
      await mermaid.run();
      document.body.setAttribute("data-done", "1");
    </script></body></html>"""
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        page = browser.new_context(
            viewport={"width": 1100, "height": 900}, device_scale_factor=2
        ).new_page()
        page.set_content(html)
        page.wait_for_selector("body[data-done='1'] svg", timeout=60000)
        page.locator("#wrap").screenshot(path=str(OUT))
        browser.close()
    print(f"wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
