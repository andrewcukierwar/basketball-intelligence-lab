"""Frozen #221/#249 anchor fold specification and extension blockers for #486.

The retrospective validator anchors on the archived #249 shrinkage-v2 index
(folds 2019-2022). Extending that anchor to the 2023-24/2024-25 holdout
requires upstream #28 target coverage that does not exist in the pinned
``issue-28-v1`` package; :func:`anchor_extension_blockers` names each missing
piece precisely instead of silently fabricating a fold.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from bil.data.mirror_capture import sha256_path

ANCHOR_INDEX_SHA256 = "a67239dae866a1b4f969a6b9cf0e0b7a5553fb9094a26c7e6826c15148438ba8"


@dataclass(frozen=True)
class AnchorFoldSpec:
    season: int
    origin: str
    cutoff: date
    opening: date
    training_seasons: tuple[int, ...]
    closes_season: int


def _registered_folds(registered: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    contiguous = registered.get("contiguous")
    if not isinstance(contiguous, Mapping):
        raise ValueError("registration has no contiguous reference")
    folds = contiguous.get("folds")
    if not isinstance(folds, list):
        raise ValueError("contiguous registration has no folds")
    return [fold for fold in folds if isinstance(fold, Mapping)]


def registered_anchor_spec(
    season: int,
    *,
    registered: Mapping[str, Any],
    frozen: Mapping[str, Mapping[str, Any]],
    calendar: Mapping[int, tuple[date, date]],
) -> AnchorFoldSpec:
    """Derive the frozen anchor fold for ``season`` from #28 registration inputs."""
    blockers = anchor_extension_blockers(
        season,
        registered=registered,
        frozen=frozen,
        calendar=calendar,
        authorized_seasons=tuple(sorted(calendar)),
    )
    fold = next(
        (item for item in _registered_folds(registered) if item.get("evaluation_season") == season),
        None,
    )
    if fold is None or season not in calendar:
        raise ValueError(
            f"no registered #249 anchor fold for {season}; missing: {'; '.join(blockers)}"
        )
    origin_name = str(fold["training_target_set"])
    origin = frozen.get(origin_name)
    if origin is None:
        raise ValueError(f"frozen origin {origin_name} for season {season} is missing")
    cutoff = date.fromisoformat(str(origin["cutoff"]))
    opening = calendar[season][0]
    training_seasons = tuple(int(year) for year in origin["seasons"])
    if training_seasons != tuple(int(year) for year in fold["training_seasons"]):
        raise ValueError(
            f"training seasons for {season} differ between registration and frozen origin"
        )
    closes = int(origin["closes_season"])
    if closes != season - 1:
        raise ValueError(f"frozen origin for {season} closes {closes}, expected {season - 1}")
    if cutoff >= opening:
        raise ValueError(f"anchor cutoff for {season} is not before its opening day")
    return AnchorFoldSpec(
        season=season,
        origin=origin_name,
        cutoff=cutoff,
        opening=opening,
        training_seasons=training_seasons,
        closes_season=closes,
    )


def anchor_extension_blockers(
    season: int,
    *,
    registered: Mapping[str, Any],
    frozen: Mapping[str, Mapping[str, Any]],
    calendar: Mapping[int, tuple[date, date]],
    authorized_seasons: Sequence[int] = (),
) -> list[str]:
    """List what a frozen #249-style anchor for ``season`` is still missing."""
    blockers: list[str] = []
    if authorized_seasons and season not in authorized_seasons:
        blockers.append(
            f"season {season} is outside AUTHORIZED_SEASONS {tuple(authorized_seasons)}"
        )
    if season - 1 not in calendar:
        blockers.append(f"no #28 calendar entry for training season {season - 1}")
    if season not in calendar:
        blockers.append(f"no #28 calendar entry (opening/closing) for season {season}")
    folds = _registered_folds(registered) if "contiguous" in registered else []
    fold = next((item for item in folds if item.get("evaluation_season") == season), None)
    if fold is None:
        blockers.append(f"no registered contiguous evaluation fold for season {season}")
        if not any(
            int(record.get("closes_season", -1)) == season - 1 for record in frozen.values()
        ):
            blockers.append(
                f"no frozen #28 origin closing season {season - 1} to train the {season} anchor"
            )
    else:
        origin_name = str(fold.get("training_target_set", ""))
        if origin_name not in frozen:
            blockers.append(f"registered origin {origin_name} has no frozen #28 record")
    return blockers


def verify_anchor_archive(
    archive: Path, spec: AnchorFoldSpec, index_entry: Mapping[str, Any]
) -> dict[str, str]:
    """Re-hash one archived fold folder and check it against its index entry."""
    if (
        str(spec.cutoff) != str(index_entry.get("cutoff"))
        or str(spec.opening) != str(index_entry.get("opening"))
        or spec.origin != str(index_entry.get("origin"))
    ):
        raise ValueError(f"anchor index entry for {spec.season} disagrees with the derived spec")
    folder = archive / f"contiguous-{spec.season}"
    inputs = index_entry.get("inputs_sha256")
    if not isinstance(inputs, Mapping) or not inputs:
        raise ValueError(f"anchor index entry for {spec.season} has no input hashes")
    verified: dict[str, str] = {}
    for name, digest in inputs.items():
        path = folder / str(name)
        if not path.exists():
            raise ValueError(f"anchor input {path} is missing")
        actual = sha256_path(path)
        if actual != str(digest):
            raise ValueError(f"{path}: anchor hash differs from the index entry")
        verified[str(name)] = actual
    return verified
