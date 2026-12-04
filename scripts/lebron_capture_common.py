"""Shared helpers for the published-LEBRON capture scripts (ADR-0052, #322).

The schema helpers are built so a manifest cannot carry rating values:
- Column names are emitted only from a header row made entirely of ``<th>`` cells, or a CSV first
  row, where no cell looks numeric. Otherwise only the column count is emitted.
- Season counts keep only keys that match a season pattern. Every other value is counted as
  ``"other"``.

Schema outputs are written outside the protected raw directory (``data/interim/bball-index-schema``),
so agents never need to open ``data/raw/external/bball-index`` before the #318 freeze record.
"""

from __future__ import annotations

import base64
import collections
import hashlib
import os
import re
from collections.abc import Iterable, Sequence
from pathlib import Path

SEASON_PATTERN = re.compile(r"^(19|20)\d{2}(-\d{2}|-\d{4})?$")
NUMERIC_PATTERN = re.compile(r"^[\s+\-−]*[\d.,]+\s*%?$")
SEASON_HEADERS = ("season", "year", "yr")


def safe_columns(header: Sequence[str], all_th: bool = True) -> dict[str, object]:
    """Emit column names only when the row is a genuine header. Otherwise emit the count."""
    names = [cell.strip() for cell in header]
    if names and not names[0]:
        names = ["<index>", *names[1:]]  # unnamed pandas index column
    genuine = (
        all_th
        and bool(names)
        and all(names)
        and not any(NUMERIC_PATTERN.match(name) for name in names)
        and all(len(name) <= 40 for name in names)
    )
    return {"columns": names} if genuine else {"column_count": len(names)}


def season_counts(header: Sequence[str], rows: Iterable[Sequence[str]]) -> dict[str, int]:
    """Count rows by season. Keys that are not season labels collapse into "other"."""
    lowered = [cell.strip().lower() for cell in header]
    index = next((i for i, h in enumerate(lowered) if h in SEASON_HEADERS), None)
    counts: collections.Counter[str] = collections.Counter()
    if index is None:
        return {}
    for row in rows:
        value = row[index].strip() if len(row) > index else ""
        counts[value if SEASON_PATTERN.match(value) else "other"] += 1
    return dict(sorted(counts.items()))


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".partial")
    temporary.write_bytes(data)
    os.replace(temporary, path)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def wayback_digest(data: bytes) -> str:
    """The Internet Archive CDX digest: base32 of the payload's SHA-1."""
    return base64.b32encode(hashlib.sha1(data).digest()).decode()  # noqa: S324 - archive format


def git_blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()  # noqa: S324 - git format
