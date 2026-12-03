"""Maintainer-run capture of the live BBall Index LEBRON pages (ADR-0052, #322).

This script is run by the maintainer, never by an agent. It opens the public LEBRON pages in a
headless browser, steps through every season or filter dropdown it finds, and saves every JSON
response the app loads, with one receipt per response, under a dated private directory.

It also writes ``endpoints.json``. That file holds only request URLs and response shapes (key
names, list lengths), never rating values, so it can be shared with an agent to build a direct
fetcher. ADR-0052 forbids reading the values before the #318 freeze record.

One-time setup:
    uv run --with playwright playwright install chromium
Run:
    uv run --with playwright python scripts/capture_lebron_live.py \\
        --out data/raw/external/bball-index/live/$(date -u +%Y-%m-%d)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from playwright.sync_api import Page, Response, sync_playwright

START_URLS = (
    "https://www.bball-index.com/nba",
    "https://www.bball-index.com/nba/about/lebron",
)
LINK_PATTERN = re.compile(r"lebron|ratings|leaderboard", re.IGNORECASE)
SKIP_HOSTS = re.compile(r"google|doubleclick|facebook|segment|sentry|hotjar|stripe|intercom")
# Direct JSON sources fetched once. nbarapm.com mirrors LEBRON, and its robots.txt disallows
# /load/ for crawlers, so only this maintainer-run script requests it.
DIRECT_JSON_URLS = ("https://nbarapm.com/load/lebron",)
MAX_PAGES = 25
MAX_OPTIONS_PER_SELECT = 60


def shape(value: Any, depth: int = 0) -> Any:
    """Describe structure only: key names and lengths, never values."""
    if depth > 3:
        return type(value).__name__
    if isinstance(value, dict):
        return {key: shape(item, depth + 1) for key, item in list(value.items())[:60]}
    if isinstance(value, list):
        return {"list_len": len(value), "item": shape(value[0], depth + 1) if value else None}
    return type(value).__name__


class Recorder:
    def __init__(self, out: Path) -> None:
        self.out = out
        self.count = 0
        self.endpoints: dict[str, dict[str, Any]] = {}
        (out / "responses").mkdir(parents=True, exist_ok=True)

    def save(self, url: str, method: str, post_data: str | None, status: int, body: bytes) -> None:
        try:
            parsed = json.loads(body)
        except ValueError:
            return
        digest = hashlib.sha256(body).hexdigest()
        self.count += 1
        name = f"{self.count:05d}_{digest[:12]}"
        (self.out / "responses" / f"{name}.json").write_bytes(body)
        receipt = {
            "url": url,
            "method": method,
            "post_data": post_data,
            "status": status,
            "retrieved_at_utc": datetime.now(UTC).isoformat(),
            "bytes": len(body),
            "sha256": digest,
        }
        (self.out / "responses" / f"{name}.receipt.json").write_text(json.dumps(receipt, indent=2))
        key = f"{method} {url.split('?')[0]}"
        entry = self.endpoints.setdefault(key, {"examples": [], "shape": shape(parsed)})
        if len(entry["examples"]) < 10:
            entry["examples"].append({"url": url, "post_data": post_data})

    def on_response(self, response: Response) -> None:
        url = response.url
        if SKIP_HOSTS.search(urlsplit(url).netloc):
            return
        if "json" not in (response.headers.get("content-type") or ""):
            return
        try:
            body = response.body()
        except Exception:  # noqa: BLE001 - failed bodies are skipped, not fatal
            return
        request = response.request
        self.save(url, request.method, request.post_data, response.status, body)


def settle(page: Page) -> None:
    try:
        page.wait_for_load_state("networkidle", timeout=20000)
    except Exception:  # noqa: BLE001 - some pages keep polling; continue
        pass
    for _ in range(6):
        page.mouse.wheel(0, 4000)
        time.sleep(0.7)


def exercise_selects(page: Page) -> None:
    selects = page.locator("select")
    for index in range(selects.count()):
        select = selects.nth(index)
        try:
            values = select.evaluate("s => Array.from(s.options).map(o => o.value)")
        except Exception:  # noqa: BLE001
            continue
        for value in values[:MAX_OPTIONS_PER_SELECT]:
            try:
                select.select_option(value)
                settle(page)
            except Exception:  # noqa: BLE001
                continue


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--headed", action="store_true", help="show the browser window")
    args = parser.parse_args()
    recorder = Recorder(args.out)
    for url in DIRECT_JSON_URLS:
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(request, timeout=120) as response:
                recorder.save(url, "GET", None, response.status, response.read())
        except OSError as error:
            print(f"skip {url}: {error}")
    visited: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=not args.headed)
        page = browser.new_page()
        page.on("response", recorder.on_response)
        queue = list(START_URLS)
        while queue and len(visited) < MAX_PAGES:
            url = queue.pop(0)
            if url in visited:
                continue
            visited.append(url)
            try:
                page.goto(url, timeout=60000)
            except Exception as error:  # noqa: BLE001
                print(f"skip {url}: {error}")
                continue
            settle(page)
            exercise_selects(page)
            hrefs = page.eval_on_selector_all(
                "a[href]", "links => links.map(a => [a.href, a.textContent || ''])"
            )
            for href, text in hrefs:
                same_site = urlsplit(href).netloc.endswith("bball-index.com")
                if same_site and (LINK_PATTERN.search(href) or LINK_PATTERN.search(text)):
                    clean = href.split("#")[0]
                    if clean not in visited and clean not in queue and "/api/" not in clean:
                        queue.append(clean)
        browser.close()
    summary = {"visited": visited, "responses": recorder.count, "endpoints": recorder.endpoints}
    (args.out / "endpoints.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"visited {len(visited)} pages, saved {recorder.count} JSON responses")
    print(f"share {args.out / 'endpoints.json'} (URLs and shapes only, no values)")


if __name__ == "__main__":
    main()
