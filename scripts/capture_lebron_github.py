"""Capture third-party GitHub copies of published LEBRON tables with their git history (#322).

Public repositories redistribute BBall Index LEBRON tables. Their git history turns each commit of
a file into a dated snapshot: the commit time is an upper bound on when those values were published.
This script stores every distinct blob version of each listed file under a private, gitignored
directory, with one receipt per version (repo, path, commit SHA and date, blob SHA, SHA-256). It
then writes a schema-only manifest: columns, row count and rows per season or year.

These are secondary sources with weaker provenance than BBall Index itself. Values are never
printed. ADR-0052 forbids reading them before the #318 freeze record. Listing commits uses the
authenticated `gh` CLI.

Usage:
    python scripts/capture_lebron_github.py --out data/raw/external/bball-index/github
    python scripts/capture_lebron_github.py --out ... --inventory   # counts only, no downloads
"""

from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import io
import json
import subprocess
import time
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

# (repository, file or directory). A directory captures files whose names contain "lebron".
SOURCES = (
    ("gabriel1200/site_Data", "lebron.csv"),
    ("spencerjmac/macfax", "data/nba"),
    ("jeremydumalig/DataBank", "LEBRON21.csv"),
    ("jeremydumalig/DataBank", "LEBRON22.csv"),
    ("COGS108/Group135_WI26", "data/00-raw/lebron_raw"),
    ("giocld/sieve", "data/LEBRON.csv"),
    ("giocld/sieve", "data/LEBRON_2025-26.csv"),
    ("giocld/sieve", "data/lebron-data-2026.csv"),
    ("mathgonzaga/NBADraftModel", "data/raw/lebron.csv"),
    ("zakhij/NBA-Stats", "itp487/LEBRON.csv"),
)
SEASON_COLUMNS = ("season", "year", "yr")


def gh_json(endpoint: str) -> object:
    output = subprocess.run(
        ["gh", "api", "--paginate", "--slurp", endpoint], check=True, capture_output=True, text=True
    ).stdout
    pages = json.loads(output)
    if isinstance(pages, list) and pages and isinstance(pages[0], list):
        return [item for page in pages for item in page]
    return pages[0] if isinstance(pages, list) and len(pages) == 1 else pages


def files_for(repo: str, path: str) -> list[str]:
    listing = gh_json(f"repos/{repo}/contents/{urllib.parse.quote(path)}")
    if isinstance(listing, list):
        return [
            item["path"]
            for item in listing
            if isinstance(item, dict)
            and item.get("type") == "file"
            and "lebron" in item["name"].lower()
            and item["name"].lower().endswith(".csv")
        ]
    return [path]


def commits_for(repo: str, path: str) -> list[tuple[str, str]]:
    query = urllib.parse.urlencode({"path": path, "per_page": 100})
    commits = gh_json(f"repos/{repo}/commits?{query}")
    assert isinstance(commits, list)
    return [(c["sha"], c["commit"]["committer"]["date"]) for c in commits]


def blob_sha(repo: str, path: str, ref: str) -> str | None:
    try:
        meta = gh_json(f"repos/{repo}/contents/{urllib.parse.quote(path)}?ref={ref}")
    except subprocess.CalledProcessError:
        return None  # file deleted at this commit
    return meta.get("sha") if isinstance(meta, dict) else None


def schema(raw: bytes) -> dict[str, object]:
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8", errors="replace"))))
    if not rows:
        return {"columns": [], "rows": 0, "rows_by_season": {}}
    header, body = rows[0], rows[1:]
    lowered = [name.strip().lower() for name in header]
    index = next((i for i, h in enumerate(lowered) if h in SEASON_COLUMNS), None)
    seasons: collections.Counter[str] = collections.Counter()
    if index is not None:
        seasons.update(row[index] for row in body if len(row) > index)
    return {"columns": header, "rows": len(body), "rows_by_season": dict(sorted(seasons.items()))}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--inventory", action="store_true", help="count commits only")
    args = parser.parse_args()
    manifest: list[dict[str, object]] = []
    for repo, root in SOURCES:
        for path in files_for(repo, root):
            commits = commits_for(repo, path)
            if args.inventory:
                span = f"{commits[-1][1]} .. {commits[0][1]}" if commits else "none"
                print(f"{repo} {path}: {len(commits)} commits, {span}")
                continue
            folder = args.out / repo.replace("/", "__") / path.replace("/", "__")
            folder.mkdir(parents=True, exist_ok=True)
            seen: dict[str, Path] = {}
            for sha, date in reversed(commits):
                blob = blob_sha(repo, path, sha)
                if blob is None:
                    continue
                target = folder / f"blob_{blob}.csv"
                if not target.exists():
                    raw_url = (
                        f"https://raw.githubusercontent.com/{repo}/{sha}/{urllib.parse.quote(path)}"
                    )
                    with urllib.request.urlopen(raw_url, timeout=120) as response:
                        target.write_bytes(response.read())
                    time.sleep(0.3)
                raw = target.read_bytes()
                receipt = {
                    "repo": repo,
                    "path": path,
                    "commit_sha": sha,
                    "commit_date_utc": date,
                    "blob_sha": blob,
                    "file": target.name,
                    "first_seen_commit": blob not in seen,
                    "bytes": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "retrieved_at_utc": datetime.now(UTC).isoformat(),
                }
                seen.setdefault(blob, target)
                manifest.append({**receipt, **schema(raw)})
            print(f"{repo} {path}: {len(commits)} commits, {len(seen)} distinct versions")
    if not args.inventory:
        (args.out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    main()
