"""Extend the frozen #684 player ratings by the live season (#861).

Every candidate uses these ratings in its schedule-strength feature. The learned settings stay as
frozen in ``m12-v2-config.json``. A 2026-27 fold follows the same rule as the earlier ones: its
priors train on 2003 to Y-3 and its filter starts at Y-2. Only three pieces are new: 2026-27
features, 2023-24 season targets, and the fold itself. The rest comes from the reviewed #684 run.
"""

from __future__ import annotations

import csv
import json
import subprocess
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from bil.data.pilot_sources import sha256_file
from bil.data.season_extension import YEAR, ExtensionError, season_source
from bil.models import m12_impact_v2 as impact
from bil.models import m12_skills, m12_v2_features
from bil.models.lebron import luck


@contextmanager
def _through_live_season(data: Path) -> Iterator[None]:
    """The store builder's literal 2003-2025 loads, with the live season added."""
    games, tracking = m12_skills.load_player_games, m12_v2_features.load_tracking_by_season
    sources = luck.season_sources

    def load_games(root: Path, seasons: Sequence[int], **options: Any) -> Any:
        return games(root, (*seasons, YEAR), **options)

    def load_tracking(folder: Path, seasons: Sequence[int]) -> Any:
        return tracking(folder, (*seasons, YEAR))

    m12_skills.load_player_games = load_games  # type: ignore[assignment]
    m12_v2_features.load_tracking_by_season = load_tracking  # type: ignore[assignment]
    luck.season_sources = lambda *a: [*sources(*a), season_source(data)]
    try:
        yield
    finally:
        m12_skills.load_player_games = games
        m12_v2_features.load_tracking_by_season = tracking
        luck.season_sources = sources


def _join(old: Path, new: Path, key: str) -> None:
    """Put the reviewed run's files beside the new ones and list both in the manifest."""
    before, after = (json.loads((p / "manifest.json").read_text()) for p in (old, new))
    for name, entry in before[key].items():
        if name in after[key]:
            continue
        (new / entry["file"]).symlink_to((old / entry["file"]).resolve())
        after[key][name] = entry
    if "opening_ord_by_season" in after:
        after["opening_ord_by_season"] = (
            before["opening_ord_by_season"] | after["opening_ord_by_season"]
        )
    after["extends_manifest_sha256"] = sha256_file(old / "manifest.json")
    (new / "manifest.json").write_text(json.dumps(after, indent=2, sort_keys=True) + "\n")


def build(
    data: Path,
    panel: Path,
    reviewed: Path,
    config: Path,
    out: Path,
    seasons: Sequence[int] = (YEAR,),
) -> dict[str, Any]:
    """Write ``out/ratings.csv``: the reviewed ratings plus one fold for the live season.

    ``season_extension.register`` must have run. ``seasons`` can add past folds as a parity test.
    """
    out.mkdir(parents=True)
    store, targets = out / "feature-store", out / "season-targets"
    with _through_live_season(data):
        impact.build_feature_store(
            data, panel, store, opening_seasons=seasons, gameday_seasons=seasons,
            eval_seasons=seasons,
        )  # fmt: skip
    _join(reviewed / "feature-store", store, "seasons")
    impact.build_season_targets(panel, targets, [YEAR - 3])
    _join(reviewed / "season-targets-v2", targets, "entries")
    evidence = impact.run_final_folds(
        panel, store, targets, config, reviewed / "dev/dev-evidence.json", out / "fold",
        folds=seasons,
    )  # fmt: skip
    combined, old = out / "ratings.csv", reviewed / "final-r1/ratings.csv"
    # A copy-on-write clone: the reviewed file is 520 MB and only the new season is appended.
    subprocess.run(["/bin/cp", "-c", str(old), str(combined)], check=True)
    combined.chmod(0o644)
    fresh = 0
    with (
        (out / "fold/ratings.csv").open(newline="", encoding="utf-8") as source,
        combined.open("a", newline="", encoding="utf-8") as target,
    ):
        reader = csv.DictReader(source)
        with old.open(newline="", encoding="utf-8") as handle:
            if next(csv.reader(handle)) != reader.fieldnames:
                raise ExtensionError("the reviewed ratings have other columns")
        writer = csv.DictWriter(target, fieldnames=list(reader.fieldnames or ()))
        for row in reader:
            if int(row["season_start_year"]) == YEAR:
                writer.writerow(row)
                fresh += 1
    return {
        "live_rows": fresh,
        "ratings_sha256": sha256_file(combined),
        "reviewed_sha256": sha256_file(old),
        "config_sha256": sha256_file(config),
        "folds": sorted(evidence["folds"]),
    }
