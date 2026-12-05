"""Post-freeze aggregate agreement with a locally held OpenRAPM ratings file."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np

from bil.data.pilot_sources import sha256_file
from bil.models.openrapm.validation import FREEZE, _alignment, _ratings, require_freeze


def _defense_slice(ours: Any, published: dict[int, float]) -> dict[str, Any]:
    return _alignment(ours.to_numpy(float), ours.index.map(published).to_numpy(float))


def compare(artifact: Path, published: Path) -> dict[str, Any]:
    rows = json.loads(published.read_text())["rows"]
    seasons = {}
    clocks = {}
    defense = {}
    for folder in sorted((artifact / "descriptive").iterdir()):
        if not (folder / "manifest.json").is_file():
            continue
        year = int(folder.name)
        ratings = _ratings(artifact, "descriptive", year).set_index("player_id")
        components = {}
        published_total = {}
        for short, field in (("o", "off"), ("d", "def"), ("t", "total")):
            other = {
                int(row["id"]): float(row[short])
                for row in rows
                if int(row["s"]) == year + 1
                and row.get("id") is not None
                and row.get(short) is not None
                and np.isfinite(float(row[short]))
            }
            ours = ratings.loc[ratings.index.intersection(other), f"openrapm_{field}"]
            if not ours.empty:
                components[field] = _alignment(
                    ours.to_numpy(float), ours.index.map(other).to_numpy(float)
                )
                if short == "d" and year >= 2023:
                    possessions = ratings.loc[ours.index, "poss_def"]
                    defense[str(year + 1)] = {
                        "target_hustle_assets": sorted(
                            json.loads((folder / "manifest.json").read_text())[
                                "target_hustle_assets"
                            ]
                        ),
                        "below_1000_defensive_possessions": _defense_slice(
                            ours[possessions < 1000], other
                        ),
                        "at_least_1000_defensive_possessions": _defense_slice(
                            ours[possessions >= 1000], other
                        ),
                    }
            if short == "t":
                published_total = other
        if components:
            seasons[str(year + 1)] = {"components": components, "descriptive_players": len(ratings)}
        if "total" in components:
            ours = ratings.loc[ratings.index.intersection(published_total), "openrapm_total"]
            source_total = ours.copy()
            source_total.iloc[:] = ours.index.map(published_total).to_numpy(float)
            top = min(20, len(ours))
            seasons[str(year + 1)].update(
                {
                    **components["total"],
                    "top_20_overlap": len(
                        set(ours.nlargest(top).index) & set(source_total.nlargest(top).index)
                    ),
                    "top_k": top,
                    "published_players": len(published_total),
                }
            )

        if (artifact / "asof" / folder.name / "manifest.json").is_file():
            daily = _ratings(artifact, "asof", year)
            last = daily.loc[daily.cutoff == daily.cutoff.max()].set_index("player_id")
            match = last.join(ratings, lsuffix="_asof", rsuffix="_desc", how="inner")
            clocks[str(year + 1)] = {
                "asof_cutoff": str(last.cutoff.iloc[0]),
                **_alignment(
                    match.openrapm_total_asof.to_numpy(), match.openrapm_total_desc.to_numpy()
                ),
            }
    if not seasons:
        raise ValueError("No overlapping descriptive seasons and player IDs")
    return {
        "attribution": "OpenRAPM by Nathan Walker",
        "website": "https://openrapm.com",
        "comparison_scope": "season aggregates over matching NBA player IDs",
        "scale_slope": "OLS slope of BIL ratings on published ratings, with intercept",
        "freeze_sha256": sha256_file(FREEZE),
        "published_file_sha256": sha256_file(published),
        "seasons": seasons,
        "descriptive_vs_final_game_day": clocks,
        "outer_defense_by_exposure": defense,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--upstream", type=Path, required=True)
    parser.add_argument("--published", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    require_freeze(args.cache, args.upstream)
    result = compare(args.artifact, args.published)
    args.out.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
