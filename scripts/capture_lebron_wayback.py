"""Capture archived BBall Index LEBRON pages from the Internet Archive (ADR-0052, #322).

Downloads every distinct HTTP-200 Wayback snapshot of the listed LEBRON data pages as raw bytes
(``id_`` mode) into a private, gitignored directory. Each snapshot gets a receipt: timestamp, CDX
digest and digest check, final URL, SHA-256 and retrieval time. A schema-only manifest (column
names or counts, rows, season counts, truncation flags) is written outside the raw directory.

The script parses the stored HTML only to build that schema, through helpers in
``lebron_capture_common``, which cannot emit rating values. ADR-0052 forbids agents from reading
the raw files before the #318 freeze record. Re-runs resume from verified receipts. Unavailable
snapshots are recorded and skipped.

Usage:
    python scripts/capture_lebron_wayback.py \\
        --out data/raw/external/bball-index/wayback \\
        --schema-out data/interim/bball-index-schema/wayback
"""

from __future__ import annotations

import argparse
import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path

from lebron_capture_common import (
    atomic_write,
    safe_columns,
    season_counts,
    sha256_hex,
    wayback_digest,
)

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
DELAY_SECONDS = 3.5
OUTAGE_MARKERS = (b"Internet Archive: Temporarily Offline", b"<title>Wayback Machine</title>")


class Unavailable(Exception):
    """A snapshot that the archive will not serve (403/404). It is recorded and skipped."""


def fetch(url: str, attempts: int = 6) -> tuple[bytes, str]:
    """Fetch with backoff. Outage pages and truncated reads are retried, never stored."""
    for attempt in range(attempts):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=120) as response:
                raw = bytes(response.read())
                final_url = str(response.geturl())
            if any(marker in raw[:4096] for marker in OUTAGE_MARKERS):
                raise OSError(f"archive outage page for {url}")
            return raw, final_url
        except urllib.error.HTTPError as error:
            if error.code in (403, 404, 410):
                raise Unavailable(f"{error.code} {url}") from error
            retry_after = str(error.headers.get("Retry-After") or "")
            wait = int(retry_after) if retry_after.isdigit() else 30 * (attempt + 1)
            if attempt == attempts - 1:
                raise
            time.sleep(wait)
        except (OSError, http.client.IncompleteRead):
            if attempt == attempts - 1:
                raise
            time.sleep(30 * (attempt + 1))
    raise AssertionError("unreachable")


def snapshots(page: str) -> list[tuple[str, str, str]]:
    query = urllib.parse.urlencode(
        {
            "url": f"www.bball-index.com/{page}/",
            "filter": "statuscode:200",
            "collapse": "digest",
            "fl": "timestamp,digest,original",
        }
    )
    raw, _ = fetch(f"{CDX}?{query}")
    rows = (line.split() for line in raw.decode().split("\n"))
    return [(row[0], row[1], row[2]) for row in rows if len(row) == 3]


class Tables(HTMLParser):
    """Table structure with nesting. Rows record whether every cell was <th>."""

    def __init__(self) -> None:
        super().__init__()
        self.done: list[list[tuple[bool, list[str]]]] = []
        self.stack: list[list[tuple[bool, list[str]]]] = []
        self.row: list[str] | None = None
        self.row_all_th = True
        self.cell: list[str] | None = None
        self.saved: list[tuple[list[str] | None, bool, list[str] | None]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self.saved.append((self.row, self.row_all_th, self.cell))
            self.row, self.row_all_th, self.cell = None, True, None
            self.stack.append([])
        elif tag == "tr" and self.stack:
            self.flush_row()
            self.row, self.row_all_th = [], True
        elif tag in ("td", "th") and self.row is not None:
            self.flush_cell()
            self.cell = []
            self.row_all_th &= tag == "th"

    def flush_cell(self) -> None:
        if self.cell is not None and self.row is not None:
            self.row.append(" ".join(self.cell).strip())
        self.cell = None

    def flush_row(self) -> None:
        self.flush_cell()
        if self.row and self.stack:
            self.stack[-1].append((self.row_all_th, self.row))
        self.row = None

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th"):
            self.flush_cell()
        elif tag == "tr":
            self.flush_row()
        elif tag == "table" and self.stack:
            self.flush_row()
            self.done.append(self.stack.pop())
            if self.saved:
                self.row, self.row_all_th, self.cell = self.saved.pop()

    def handle_data(self, data: str) -> None:
        if self.cell is not None:
            self.cell.append(data.strip())


def schema(raw: bytes) -> dict[str, object]:
    text = raw.decode("utf-8", errors="replace")
    parser = Tables()
    parser.feed(text)
    tables = []
    for rows in parser.done:
        if len(rows) < 3:
            continue
        header_at = next((i for i, (all_th, _) in enumerate(rows) if all_th), None)
        body = [cells for _, cells in rows[(header_at + 1 if header_at is not None else 0) :]]
        header = rows[header_at][1] if header_at is not None else []
        table: dict[str, object] = {"rows": len(body)}
        table.update(safe_columns(header) if header else {"columns_unknown": True})
        table["rows_by_season"] = season_counts(header, body) if header else {}
        tables.append(table)
    return {"complete_html": "</html>" in text[-4096:].lower(), "tables": tables}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--schema-out", type=Path, required=True)
    args = parser.parse_args()
    manifest: list[dict[str, object]] = []
    unavailable: list[str] = []
    for page in PAGES:
        try:
            found = snapshots(page)
        except Unavailable as error:
            unavailable.append(f"cdx {page}: {error}")
            continue
        time.sleep(DELAY_SECONDS)
        for timestamp, digest, original in found:
            target = args.out / page / f"{timestamp}.html"
            receipt_path = target.with_name(f"{timestamp}.receipt.json")
            receipt: dict[str, object] | None = None
            if receipt_path.exists() and target.exists():
                stored = json.loads(receipt_path.read_text())
                if stored.get("sha256") == sha256_hex(target.read_bytes()):
                    stored.setdefault("digest_match", wayback_digest(target.read_bytes()) == digest)
                    receipt = stored
            if receipt is None:
                source = f"https://web.archive.org/web/{timestamp}id_/{original}"
                try:
                    raw, final_url = fetch(source)
                except Unavailable as error:
                    unavailable.append(str(error))
                    continue
                time.sleep(DELAY_SECONDS)
                atomic_write(target, raw)
                receipt = {
                    "page": page,
                    "wayback_timestamp": timestamp,
                    "cdx_digest": digest,
                    "digest_match": wayback_digest(raw) == digest,
                    "source_url": source,
                    "final_url": final_url,
                    "retrieved_at_utc": datetime.now(UTC).isoformat(),
                    "bytes": len(raw),
                    "sha256": sha256_hex(raw),
                }
                atomic_write(receipt_path, (json.dumps(receipt, indent=2) + "\n").encode())
            manifest.append({**receipt, **schema(target.read_bytes())})
        print(f"{page}: {len(found)} snapshots")
    summary = {"snapshots": manifest, "unavailable": unavailable}
    atomic_write(args.schema_out / "manifest.json", (json.dumps(summary, indent=2) + "\n").encode())
    data_snapshots = sum(1 for m in manifest if m["tables"])
    print(
        f"{len(manifest)} snapshots ({data_snapshots} with tables), {len(unavailable)} unavailable"
    )


if __name__ == "__main__":
    main()
