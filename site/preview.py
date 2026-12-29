#!/usr/bin/env python3
"""Draw the share image, site/preview.png, from site/preview.html.

    uv run python site/preview.py

It needs Chromium (`uv run playwright install chromium`) and the network, for the font. So the build of the page does not
draw the image again: it copies the file to docs/. Other sites show its address, so its name never changes.
"""

from pathlib import Path

from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parent

with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    page = browser.new_page(viewport={"width": 1200, "height": 630})
    page.goto((SRC / "preview.html").as_uri())
    if not page.evaluate("document.fonts.ready.then((fonts) => fonts.size > 0)"):
        raise SystemExit("No font: is there a network?")
    page.screenshot(path=SRC / "preview.png")
    browser.close()
