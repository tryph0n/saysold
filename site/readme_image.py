#!/usr/bin/env python3
"""Draw the picture of the README, site/readme.png: three phones of the public page, by day, on no background.

    uv run python site/build.py && uv run python site/readme_image.py

It needs Chromium (`uv run playwright install chromium`). The check of the CI does not draw it again, because the pixels
depend on the version of the browser: draw it again when one of the three screens looks different.
"""

import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright

SRC = Path(__file__).resolve().parent
SCREENS = ["home", "customer", "sale"]


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


# The frames load the font from their own folder, which a browser refuses for a file:// address.
server = ThreadingHTTPServer(
    ("127.0.0.1", 0), partial(Quiet, directory=SRC.parent / "docs")
)
threading.Thread(target=server.serve_forever, daemon=True).start()

with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    page = browser.new_page(
        viewport={"width": 1200, "height": 900},
        device_scale_factor=1.5,
        color_scheme="light",
    )
    page.goto(f"http://127.0.0.1:{server.server_port}/")
    page.evaluate(
        """(screens) => {
            const phones = screens.map((name) => document.querySelector(`iframe[src="screens/${name}.html"]`).closest(".phone"));
            const row = document.createElement("div");
            row.id = "readme";
            row.style = "display: flex; gap: 36px; width: max-content; padding: 4px";
            row.append(...phones);
            document.body.replaceChildren(row);
            document.documentElement.style.background = document.body.style.background = "none";
        }""",
        SCREENS,
    )
    page.wait_for_load_state("networkidle")
    for frame in page.frames:
        frame.evaluate("document.fonts.ready.then(() => true)")
    page.locator("#readme").screenshot(path=SRC / "readme.png", omit_background=True)
    browser.close()
server.shutdown()
