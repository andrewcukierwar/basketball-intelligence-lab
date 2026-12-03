"""Capture archived BBall Index LEBRON pages from the Internet Archive (ADR-0052, #322).

Downloads every distinct HTTP-200 Wayback snapshot of the listed LEBRON data pages as raw bytes
(``id_`` mode) into a private, gitignored directory, with one receipt per snapshot. The script
then writes a schema-only manifest: table columns, row counts, rows per season and truncation flags.

It never prints or summarizes rating values. ADR-0052 forbids reading published LEBRON values
before the #318 freeze record. Each capture is a dated as-published snapshot, which makes
restatements visible.

Usage:
    python scripts/capture_lebron_wayback.py --out data/raw/external/bball-index/wayback
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import time
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path

PAGES = (
    "lebron-database",
    "2020-21-lebron-data",
    "2021-22-lebron-data",
    "lebron-box-prior",
    "multi-year-lebron",
    "playoff-lebron-database",
    "daily-lebron",
    "lebron-trends",
)
CDX = "https://web.archive.org/cdx/search/cdx"
USER_AGENT = "bil-research-archive-capture/1.0 (private noncommercial research)"
DELAY_SECONDS = 1.5


OFFLINE_MARKERS = (b"Internet Archive: Temporarily Offline", b"<title>Wayback Machine</title>")


def fetch(url: str, attempts: int = 6) -> bytes:
    """Fetch with backoff. Archive outage pages raise instead of being stored as snapshots."""
    for attempt in range(attempts):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=120) as response:
                raw = bytes(response.read())
            if any(marker in raw[:4096] for marker in OFFLINE_MARKERS):
                raise OSError(f"archive outage page for {url}")
            return raw
        except OSError:
            if attempt == attempts - 1:
                raise
            time.sleep(30 * (attempt + 1))
    raise AssertionError("unreachable")


def snapshots(page: str) -> list[tuple[str, str]]:
    query = urllib.parse.urlencode(
        {
            "url": f"www.bball-index.com/{page}/",
            "filter": "statuscode:200",
            "collapse": "digest",
            "fl": "timestamp,digest",
        }
    )
    lines = fetch(f"{CDX}?{query}").decode().split("\n")
    return [(parts[0], parts[1]) for parts in (line.split() for line in lines) if len(parts) == 2]


class TableSchema(HTMLParser):
    """Collect table cells to count rows and seasons. Values are never emitted."""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self.row: list[str] | None = None
        self.cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self.tables.append([])
        elif tag == "tr" and self.tables:
            self.row = []
            self.tables[-1].append(self.row)
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self.cell is not None and self.row is not None:
            self.row.append(" ".join(self.cell).strip())
            self.cell = None

    def handle_data(self, data: str) -> None:
        if self.cell is not None:
            self.cell.append(data.strip())


def schema(raw: bytes) -> dict[str, object]:
    text = raw.decode("utf-8", errors="replace")
    parser = TableSchema()
    parser.feed(text)
    tables = []
    for rows in parser.tables:
        rows = [row for row in rows if row]
        if len(rows) < 3:
            continue
        header, body = rows[0], rows[1:]
        lowered = [name.lower() for name in header]
        season_col = next((i for i, h in enumerate(lowered) if h in ("season", "year")), None)
        seasons: collections.Counter[str] = collections.Counter()
        if season_col is not None:
            seasons.update(row[season_col] for row in body if len(row) > season_col)
        tables.append({"columns": header, "rows": len(body), "rows_by_season": dict(seasons)})
    return {"complete_html": "</html>" in text[-4096:].lower(), "tables": tables}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    manifest: list[dict[str, object]] = []
    for page in PAGES:
        found = snapshots(page)
        time.sleep(DELAY_SECONDS)
        for timestamp, digest in found:
            target = args.out / page / f"{timestamp}.html"
            receipt_path = target.with_suffix(".receipt.json")
            if receipt_path.exists() and target.exists():
                receipt = json.loads(receipt_path.read_text())
                raw = target.read_bytes()
            else:
                source = f"https://web.archive.org/web/{timestamp}id_/https://www.bball-index.com/{page}/"
                raw = fetch(source)
                time.sleep(DELAY_SECONDS)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(raw)
                receipt = {
                    "page": page,
                    "wayback_timestamp": timestamp,
                    "cdx_digest": digest,
                    "source_url": source,
                    "retrieved_at_utc": datetime.now(UTC).isoformat(),
                    "bytes": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                }
                receipt_path.write_text(json.dumps(receipt, indent=2) + "\n")
            manifest.append({**receipt, **schema(raw)})
        print(f"{page}: {len(found)} snapshots")
    (args.out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    data_snapshots = sum(1 for m in manifest if m["tables"])
    print(f"manifest: {len(manifest)} snapshots, {data_snapshots} with data tables")


if __name__ == "__main__":
    main()
