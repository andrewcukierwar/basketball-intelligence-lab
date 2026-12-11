"""Hydrate pinned SportsDataverse assets from public GitHub releases (#487, #488)."""

from __future__ import annotations

import argparse
import json
import re
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bil.data.mirror_capture import (
    SDV_DOWNLOAD,
    http_fetch,
    inspect_parquet,
    sha256_bytes,
    sha256_path,
)

ASSETS = {
    "nba_stats_leaguedash": {
        "player_tracking_defense",
        "player_tracking_drives",
        "player_tracking_passing",
        "player_tracking_possessions",
        "player_tracking_catchshoot",
        "player_tracking_pullupshot",
        "player_tracking_elbowtouch",
        "player_tracking_painttouch",
        "player_tracking_posttouch",
        "player_tracking_efficiency",
        "player_stats_misc",
        "player_stats_scoring",
        "player_stats_usage",
        "player_bio",
        "standings",
    },
    "nba_stats_hustle": {
        "leaguehustlestatsplayer_regular-season_totals",
        "leaguehustlestatsplayer_playoffs_totals",
    },
    "nba_stats_draft_combine": {"draftcombinestats"},
    "nba_stats_coaches": {"coaches"},
    "nba_stats_schedules": {"nba_schedule"},
    "espn_nba_schedules": {"nba_schedule"},
    "nba_crosswalk": {"nba_schedule_crosswalk"},
}


def wanted(tag: str, name: str) -> bool:
    match = re.fullmatch(r"(.+)_(\d{4})\.parquet", name)
    if match is None:
        return False
    prefix, year = match[1], int(match[2])
    if prefix not in ASSETS[tag]:
        return False
    if tag == "nba_stats_leaguedash":
        return 2013 <= year <= (2027 if prefix == "standings" else 2026)
    return 2001 <= year <= 2027 if tag != "nba_stats_hustle" else 2016 <= year <= 2026


def hydrate_item(root: Path, tag: str, item: dict[str, Any]) -> dict[str, Any]:
    name = item["name"]
    path = root / name
    published = item.get("digest") or ""
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", published):
        raise ValueError(f"{name}: missing published SHA-256")
    digest = published.removeprefix("sha256:")
    url = f"{SDV_DOWNLOAD}/{tag}/{name}"
    if path.exists():
        if sha256_path(path) != digest:
            raise ValueError(f"{name}: existing file differs from pinned inventory")
    else:
        for attempt in range(3):
            response = http_fetch(url)
            if response.status == 200:
                break
            time.sleep(1 << attempt)
        if response.status != 200:
            raise ValueError(f"{name}: GitHub returned {response.status}, {response.error}")
        if len(response.body) != item["size"] or sha256_bytes(response.body) != digest:
            raise ValueError(f"{name}: asset bytes differ from pinned inventory")
        with tempfile.TemporaryDirectory(dir=root) as temporary:
            staged = Path(temporary) / name
            staged.write_bytes(response.body)
            if inspect_parquet(staged, scan=True)[0] is None:
                raise ValueError(f"{name}: unreadable parquet")
            staged.chmod(0o444)
            staged.rename(path)
    rows, columns = inspect_parquet(path)
    if rows is None:
        raise ValueError(f"{name}: unreadable parquet")
    return {
        "name": name,
        "source_url": url,
        "release_asset_id": item["id"],
        "publisher_updated_at": item["updated_at"],
        "sha256": digest,
        "rows": rows,
        "columns": columns,
    }


def hydrate(tag: str, inventory: Path, root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    index = json.loads(inventory.read_bytes())
    if index["tag_name"] != tag:
        raise ValueError("Inventory tag mismatch")
    inventory_digest = sha256_path(inventory)
    selected = [a for a in index["assets"] if wanted(tag, a["name"])]
    if not selected or len({item["name"] for item in selected}) != len(selected):
        raise ValueError("Missing or duplicate release asset names")
    assets, errors = [], []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = []
        for item in selected:
            futures.append((item["name"], pool.submit(hydrate_item, root, tag, item)))
            time.sleep(0.4)
        for name, task in futures:
            try:
                assets.append(task.result())
            except (OSError, ValueError) as error:
                errors.append({"name": name, "reason": str(error)})
    receipt = {
        "tier": "retrospective",
        "verified_at": datetime.now(UTC).isoformat(),
        "tag": tag,
        "inventory_sha256": inventory_digest,
        "assets": assets,
        "gaps": errors,
    }
    (root / f"{tag}-manifest.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(tag, len(assets), "verified", len(errors), "gaps", flush=True)
    if errors:
        raise ValueError(f"See {root / f'{tag}-manifest.json'} for verification gaps")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag", choices=ASSETS)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    hydrate(args.tag, args.inventory, args.output)


if __name__ == "__main__":
    main()
