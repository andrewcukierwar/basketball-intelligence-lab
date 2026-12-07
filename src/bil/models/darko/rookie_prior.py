"""Dated debut attributes and a chronological rookie-prior ablation (#307)."""

from __future__ import annotations

import argparse
import csv
import json
import re
import unicodedata
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal

import duckdb
import numpy as np

from bil.data.draft_history import (
    classify_draft_slot,
    draft_coverage_years,
    load_draft_history,
)
from bil.features.box import FEATURES, Appearance
from bil.features.skill_history import season_start_year
from bil.models.darko.aging import load_birthdates
from bil.models.darko.career_history import load_warmup
from bil.models.darko.dpm import FloatArray, RidgeModel, _fit_ridge
from bil.models.darko.kalman_skills import OFFSEASON_GAP_DAYS, StatKalmanParams, fit_kalman_params
from bil.models.darko.run_skills_benchmark import load_2018_25_appearances
from bil.models.darko.validation import AGE_PARQUET

DraftStatus = Literal["lottery", "later_pick", "undrafted", "missing"]
TRAIN_END = date(2019, 7, 1)
BIOS_SHA256 = "993129eeb859a053103d3db24cc85da7350a389de324e2f0345eed8656d8c096"


@dataclass(frozen=True)
class RookieAttributes:
    player_id: str
    known_as_of: date
    birth_date: date | None
    height_inches: int | None
    draft_year: int | None
    pick: int | None
    draft_status: DraftStatus
    earlier_bio_season: int | None = None

    def design(self, day: date) -> FloatArray | None:
        if (
            self.known_as_of > day
            or self.birth_date is None
            or self.height_inches is None
            or self.draft_status == "missing"
            or (self.draft_status != "undrafted" and self.pick is None)
        ):
            return None
        return np.array(
            [
                ((day - self.birth_date).days / 365.2425 - 21) / 3,
                (self.height_inches - 78) / 5,
                np.log1p(self.pick or 60) / 4,
                float(self.draft_status == "undrafted"),
            ]
        )


@dataclass(frozen=True)
class RookiePrior:
    fitted_before: date
    common: Mapping[str, StatKalmanParams]
    skill_models: Mapping[str, RidgeModel]

    def as_of(
        self, origin: date, player_id: str, attributes: RookieAttributes | None = None
    ) -> dict[str, tuple[float, float]]:
        """Return means and variances for an eligible player with zero earlier appearances."""
        if origin < self.fitted_before:
            raise ValueError("rookie model has post-origin training outcomes")
        if attributes is not None and attributes.player_id != player_id:
            raise ValueError("rookie attributes belong to a different player")
        x = attributes.design(origin) if attributes else None
        projection = {}
        for feature in FEATURES:
            code = feature.code
            p = self.common[code]
            value = p.prior_mean
            if x is not None and (model := self.skill_models.get(code)) is not None:
                value = float(model.predict(x[None, :])[0])
                value = float(np.clip(value, 0, 1)) if feature.scale == 1 else max(0.0, value)
            projection[code] = (value, p.prior_var)
        return projection


def _identity(name: str) -> str:
    text = unicodedata.normalize("NFKD", name).casefold()
    return "".join(c for c in text if c.isalnum())


def _height(text: str | None) -> int | None:
    match = re.fullmatch(r"([5-7])-([0-9]{1,2})", text.strip()) if text else None
    if match is None or int(match[2]) > 11:
        return None
    return int(match[1]) * 12 + int(match[2])


def build_crosswalk(
    careers: Mapping[str, Sequence[Appearance]],
    bios: Path,
    rosters: Path,
    birthdates: Mapping[str, date],
) -> dict[str, RookieAttributes]:
    """Exact season/name join to NBA IDs through same-season roster name and height."""
    if sha256(bios.read_bytes()).hexdigest() != BIOS_SHA256:
        raise ValueError("Unexpected season-level NBA bios source revision")
    picks: dict[tuple[int, str], set[tuple[str, str]]] = defaultdict(set)
    bio_first: dict[str, int] = {}
    with bios.open(newline="", encoding="utf-8") as src:
        for row in csv.DictReader(src):
            bio_year, name = int(row["season"][:4]), _identity(row["player_name"])
            picks[bio_year, name].add((row["draft_year"], row["draft_number"]))
            if int(row["gp"]) > 0:
                bio_first[name] = min(bio_year, bio_first.get(name, bio_year))
    ids: dict[tuple[int, str], set[str]] = defaultdict(set)
    roster: dict[tuple[int, str], set[tuple[str, str | None]]] = defaultdict(set)
    identity_names: dict[str, set[str]] = defaultdict(set)
    seasons = sorted({season_start_year(rows[0].game_id) for rows in careers.values()})
    with duckdb.connect() as db:
        for season in seasons:
            path = rosters / f"rosters_{season + 1}.parquet"
            for pid, player, height in db.execute(
                "SELECT DISTINCT player_id, player, height FROM read_parquet(?) "
                "WHERE player_id IS NOT NULL AND player IS NOT NULL",
                [str(path)],
            ).fetchall():
                name = _identity(player)
                ids[season, name].add(str(pid))
                identity_names[str(pid)].add(name)
                roster[season, str(pid)].add((name, height))
    crosswalk = {}
    for pid, rows in careers.items():
        debut = rows[0]
        season = season_start_year(debut.game_id)
        info = roster[season, pid]
        names = {name for name, _ in info}
        heights = {h for _, text in info if (h := _height(text)) is not None}
        options: set[tuple[str, str]] = set()
        if len(names) == 1 and len(ids[season, next(iter(names))]) == 1:
            options = picks[season, next(iter(names))]
        status: DraftStatus = "missing"
        year, pick = None, None
        if len(options) == 1:
            draft_year, draft_pick = next(iter(options))
            if draft_year == draft_pick == "Undrafted":
                status = "undrafted"
            elif draft_year.isdigit() and draft_pick.isdigit() and int(draft_year) <= season:
                year, pick = int(draft_year), int(draft_pick)
                if 1 <= pick <= 60:
                    status = "lottery" if pick <= 14 else "later_pick"
        earlier = min(
            (bio_first[n] for n in identity_names[pid] if n in bio_first and bio_first[n] < season),
            default=None,
        )
        crosswalk[pid] = RookieAttributes(
            pid,
            debut.game_date,
            birthdates.get(pid),
            next(iter(heights)) if len(heights) == 1 else None,
            year,
            pick,
            status,
            earlier,
        )
    return crosswalk


def build_crosswalk_from_draft_history(
    careers: Mapping[str, Sequence[Appearance]],
    draft_dir: Path,
    rosters: Path,
    birthdates: Mapping[str, date],
    *,
    digests: dict[str, str] | None = None,
    min_covered_draft_year: int | None = None,
    max_covered_draft_year: int | None = None,
) -> dict[str, RookieAttributes]:
    """Direct ``player_id`` join to pinned SportsDataverse draft history (#413).

    Preserves leak-free ``known_as_of`` semantics: scans all roster files up to
    the latest debut season in ``careers`` so earlier-season experience records
    are captured, while ignoring any roster with ``season > debut_season`` for
    a given player. Draft records are accepted only when
    ``draft_year <= debut_season`` and ``draft_record.known_as_of <= debut.game_date``.
    """
    draft_records = load_draft_history(draft_dir, verify=True, digests=digests)
    manifest_min, manifest_max = draft_coverage_years(draft_dir)
    min_year = manifest_min if min_covered_draft_year is None else min_covered_draft_year
    max_year = manifest_max if max_covered_draft_year is None else max_covered_draft_year

    debut_seasons = {pid: season_start_year(rows[0].game_id) for pid, rows in careers.items()}
    max_debut_season = max(debut_seasons.values(), default=-1)
    heights_by_season: dict[tuple[int, str], set[int]] = defaultdict(set)
    roster_first: dict[str, int] = {}
    with duckdb.connect() as db:
        for path in sorted(rosters.glob("rosters_*.parquet")):
            end_year = int(path.stem.split("_")[1])
            season = end_year - 1
            if season > max_debut_season:
                continue
            for pid, height_text, exp in db.execute(
                "SELECT DISTINCT player_id, height, exp FROM read_parquet(?) "
                "WHERE player_id IS NOT NULL",
                [str(path)],
            ).fetchall():
                key = str(pid)
                debut_season = debut_seasons.get(key)
                if debut_season is None or season > debut_season:
                    continue
                if season == debut_season:
                    inches = _height(height_text)
                    if inches is not None:
                        heights_by_season[season, key].add(inches)
                if exp == "R" or str(exp).isdigit():
                    implied = season - (0 if exp == "R" else int(exp))
                    roster_first[key] = min(roster_first.get(key, implied), implied)

    crosswalk: dict[str, RookieAttributes] = {}
    for pid, rows in careers.items():
        debut = rows[0]
        season = debut_seasons[pid]
        heights = heights_by_season[season, pid]
        career_first = min(season, roster_first.get(pid, season))
        year, pick, status = classify_draft_slot(
            pid,
            debut_season=season,
            debut_date=debut.game_date,
            first_career_season=career_first,
            draft_records=draft_records,
            min_covered_draft_year=min_year,
            max_covered_draft_year=max_year,
        )
        earlier = career_first if career_first < season else None
        crosswalk[pid] = RookieAttributes(
            pid,
            debut.game_date,
            birthdates.get(pid),
            next(iter(heights)) if len(heights) == 1 else None,
            year,
            pick,
            status,
            earlier,
        )
    return crosswalk


def fit_rookie_prior(
    careers: Mapping[str, Sequence[Appearance]],
    attrs: Mapping[str, RookieAttributes],
    common: Mapping[str, StatKalmanParams],
    cutoff: date,
) -> RookiePrior:
    design, outcomes, weights = [], [], []
    for pid, games in careers.items():
        debut = games[0].game_date
        if debut >= cutoff or pid not in attrs:
            continue
        x = attrs[pid].design(debut)
        if x is None:
            continue
        games = [a for a in games[:25] if a.game_date < cutoff]
        exposure = np.array(
            [
                sum(f.denominator(a) or 0 for a in games if f.numerator(a) is not None)
                for f in FEATURES
            ]
        )
        # Require both components on each observation.
        counts = np.array(
            [
                sum(
                    n
                    for a in games
                    if (f.denominator(a) or 0) > 0 and (n := f.numerator(a)) is not None
                )
                for f in FEATURES
            ]
        )
        design.append(x)
        outcomes.append(counts * np.array([f.scale for f in FEATURES]) / np.maximum(exposure, 1))
        weights.append(exposure)
    x_all = np.array(design).reshape(-1, 4)
    models = {}
    if len(x_all) >= 30:
        for j, feature in enumerate(FEATURES):
            w = np.asarray(weights)[:, j]
            valid = w > 0
            if valid.sum() >= 30:
                models[feature.code] = _fit_ridge(
                    x_all[valid], np.asarray(outcomes)[valid, j], w[valid] / w[valid].mean(), 10.0
                )
    return RookiePrior(cutoff, common, models)


def evaluate(
    prior: RookiePrior,
    careers: Mapping[str, Sequence[Appearance]],
    attrs: Mapping[str, RookieAttributes],
) -> dict[str, Any]:
    scores: dict[tuple[str, int, str], list[tuple[str, float, float, float, bool, bool]]] = (
        defaultdict(list)
    )
    for pid, apps in careers.items():
        debut = apps[0].game_date
        if not prior.fitted_before <= debut < date(2023, 7, 1):
            continue
        attributes = attrs[pid]
        estimates = prior.as_of(debut, pid, attributes)
        group: str = attributes.draft_status if attributes.design(debut) is not None else "fallback"
        for feature in FEATURES:
            p = prior.common[feature.code]
            m = np.array([p.prior_mean, estimates[feature.code][0]])
            v = p.prior_var
            last = None
            for no, a in enumerate(apps[:25], 1):
                den, num = feature.denominator(a), feature.numerator(a)
                if den is None or den <= 0 or num is None:
                    continue
                dt = (a.game_date - last).days if last else 0
                if last == a.game_date:
                    # Ignore anomalous same-day duplicate appearances in this rookie comparison.
                    continue
                if dt > OFFSEASON_GAP_DAYS:
                    m = (1 - p.rho_off) * m + p.rho_off * p.prior_mean
                v += p.q_day * min(dt, OFFSEASON_GAP_DAYS) + (
                    p.q_off if dt > OFFSEASON_GAP_DAYS else 0
                )
                r = p.obs_var * p.w_ref / den
                y = feature.scale * num / den
                err = y - m
                covered = np.abs(err) <= 1.96 * np.sqrt(v + r)
                for horizon in (1, 10, 25):
                    if no <= horizon:
                        scores[group, horizon, feature.code].append(
                            (
                                pid,
                                den,
                                float(err[0] ** 2),
                                float(err[1] ** 2),
                                bool(covered[0]),
                                bool(covered[1]),
                            )
                        )
                gain = v / (v + r)
                m += gain * err
                v *= 1 - gain
                last = a.game_date
    result: dict[str, Any] = {}
    for (group, horizon, stat), values in scores.items():
        scored_ids, weight, common, learned, ci_common, ci_learned = zip(*values, strict=True)
        result.setdefault(group, {}).setdefault(str(horizon), {})[stat] = {
            "players": len(set(scored_ids)),
            "observations": len(scored_ids),
            "common_mse": float(np.average(common, weights=weight)),
            "rookie_mse": float(np.average(learned, weights=weight)),
            "common_coverage": float(np.mean(ci_common)),
            "rookie_coverage": float(np.mean(ci_learned)),
        }
    return result


def run(raw: Path, processed: Path, bios: Path, output: Path) -> dict[str, Any]:
    modern = load_2018_25_appearances(raw)
    all_apps = sorted([*load_warmup(raw), *modern], key=lambda a: (a.game_date, a.key))
    careers: dict[str, list[Appearance]] = defaultdict(list)
    for a in all_apps:
        if a.minutes_ms > 0:
            careers[a.player_id].append(a)
    birthdates = load_birthdates(processed / AGE_PARQUET.relative_to("data/processed"))
    crosswalk = build_crosswalk(
        careers, bios, raw / "player-identity-2026-11-29/sportsdataverse-rosters", birthdates
    )
    coverage: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    eligible = {}
    truncated = set()
    for pid, games in careers.items():
        year = season_start_year(games[0].game_id)
        attr = crosswalk[pid]
        status = (
            "truncated_or_unverified"
            if year <= 2003
            or attr.earlier_bio_season is not None
            or (attr.draft_year is not None and attr.draft_year < 2001)
            else attr.draft_status
        )
        coverage[str(year)][status] += 1
        coverage[str(year)]["with_all_attributes"] += int(
            attr.design(games[0].game_date) is not None
        )
        if status == "truncated_or_unverified":
            truncated.add(pid)
        else:
            eligible[pid] = games
    # Estimate the baseline strictly on years that ended before the outer debut classes.
    common = fit_kalman_params(
        [a for a in all_apps if date(2014, 7, 1) <= a.game_date < TRAIN_END],
        {},
        score_after=date(2015, 10, 1),
        maxiter=45,
    )
    prior = fit_rookie_prior(eligible, crosswalk, common, TRAIN_END)
    result = {
        "source_sha256": BIOS_SHA256,
        "training_cutoff": str(TRAIN_END),
        "coverage_by_debut_season": coverage,
        "scores": evaluate(prior, eligible, crosswalk),
        "crosswalk": {
            pid: {**asdict(attrs), "left_censored_or_unverified": pid in truncated}
            for pid, attrs in crosswalk.items()
        },
    }
    output.write_text(json.dumps(result, default=str, indent=2, allow_nan=False) + "\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=Path("data/raw"))
    parser.add_argument("--processed", type=Path, default=Path("data/processed"))
    parser.add_argument("--bios", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.raw, args.processed, args.bios, args.output)
