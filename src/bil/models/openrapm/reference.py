"""Played-date OpenRAPM reference stages over the pinned R2 archive."""

from __future__ import annotations

import argparse
import importlib
import json
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import duckdb
import numpy as np

from bil.data.pilot_sources import sha256_file
from bil.features.box_build import load_appearances
from bil.models.ei_2025_silver_replay import SILVER_2025_PIN, _load_silver_season
from bil.models.lebron.luck import _box_paths, season_sources
from bil.models.openrapm.coverage import DEFAULT_REGISTRATION, _registered_pins
from bil.models.openrapm.development import (
    FEATURE_SET,
    _adapt,
    _assert_bags,
    _body,
    _panel,
    _pieces,
    _source,
    _starting_lineups,
)
from bil.models.openrapm.held_back import (
    _box_line_sums,
    _context_rows,
    _shrink_fold,
    _sum_equations,
    _team_metadata,
    _teams,
    _write,
    game_folds,
    profile_team_game_controls,
)
from bil.models.openrapm.hustle import _assets, overlay
from bil.models.openrapm.reallocation import hold_team_totals
from bil.models.openrapm.targets import (
    BASE_EVENT_REVISION,
    SHOT_DETAIL_PINS,
    ShotTargets,
    event_inputs,
)
from bil.models.rapm.expanded_inputs import _load_registered_season
from bil.models.rapm.multiseason import load_season

SIDES = ("O", "D")
PENALTY = 13037.0
EARLY_DEVELOPMENT_YEARS = (2021, 2022)
SHRINK_PARENTS = 8
MIN_PARENTS = 3
MIN_ADJUSTMENT_LINES = 3
MIN_WARMUP_BOX_PARENTS = 4
MIN_BOX_SCALE = 0.15
MIN_MATURE_ADJ_SCALE = 0.5
MIN_WITHIN, MAX_WITHIN = 0.25, 4.0
REGULAR_SCHEDULE = {2012: 990, 2020: 1059, 2021: 1080}
CLOCK = "historical archive replay; game_date < cutoff"
EXPOSURE = {
    "2023-24": "gold, previously inspected",
    "2024-25": "gold, previously inspected",
    "2025-26": "silver, development-exposed",
}


def source_modules(path: Path) -> dict[str, Any]:
    modules = _source(path)
    for name in (
        "prior_rapm",
        "prior_shrink",
        "rating_line",
        "second_prior",
        "trade_set",
        "data.within_folds",
    ):
        modules[name.rsplit(".", 1)[-1]] = importlib.import_module(f"openrapm.{name}")
    return modules


def played_before(dates: np.ndarray, cutoff: date) -> np.ndarray:
    return np.asarray(dates, dtype="datetime64[D]") < np.datetime64(cutoff, "D")


@dataclass
class FitData:
    design: Any
    parents: dict[str, Any]
    stints: Any
    off: Any
    defense: Any


class Season:
    def __init__(self, data: Path, year: int, cache: Path, mod: dict[str, Any], temp: Path):
        self.year, self.data, self.mod = year, data, mod
        self.end_year = year + 1
        self.pd = pd = mod["pandas"]
        pins = _registered_pins(DEFAULT_REGISTRATION)
        registration = json.loads(DEFAULT_REGISTRATION.read_text())
        if year < 2018:
            record = next(s for s in registration["seasons"] if s["year"] == year)
            loaded = _load_registered_season(data, temp, record)
        elif year == 2025:
            loaded = _load_silver_season(
                data / "processed", year, SILVER_2025_PIN, temp, include_stream_revision=True
            )
        else:
            loaded = load_season(
                data / "processed", year, pins, temp, pins, include_stream_revision=True
            )
        self.loaded = loaded
        player_box, team_box = _box_paths(data / "raw", year)
        with duckdb.connect() as db:
            self.boxes, _ = load_appearances(db, player_box.parent, season_start_year=year)
        self.schedule_days = sorted({row.game_date for row in self.boxes})
        self.stints, self.box = _adapt(loaded, self.boxes, mod)
        day = np.asarray(loaded.data["game_date"], dtype="datetime64[D]")
        self.first_played, self.last_played = str(day.min()), str(day.max())
        self.day = day
        self.games = self.stints[["game_id", "game_date", "phase"]].drop_duplicates()
        self.game_ids = set(self.games.game_id)
        self.regular_games = set(self.games.loc[self.games.phase == "RS", "game_id"])
        self.meta = _team_metadata(loaded, self.boxes, pd)
        self.roster = _body(data / "raw", self.end_year)
        if self.end_year < 2020:
            self.roster["height_in"] -= 0.575
        self.starts = _starting_lineups(loaded, data / "processed")
        source = next(s for s in season_sources(DEFAULT_REGISTRATION) if s.year == year)
        self.receipt: dict[str, Any] = {
            "year": year,
            "model_rows": len(self.stints),
            "first_played": self.first_played,
            "last_played": self.last_played,
            "model_manifest": loaded.pin.row_manifest_sha256,
            "pilot_manifest": loaded.pin.pilot_manifest_sha256,
            "player_box": sha256_file(player_box),
            "team_box": sha256_file(team_box),
        }
        # Verified cache keys include the event bridge, warehouse pins and selected box revisions.
        cache.mkdir(parents=True, exist_ok=True)
        revision = (
            sha256_file(Path(__file__).with_name("targets.py"))[:12]
            if year in SHOT_DETAIL_PINS
            else BASE_EVENT_REVISION
        )
        key = f"{year}-{loaded.pin.pilot_manifest_sha256[:12]}-{revision}"
        events_file = cache / f"events-{key}.parquet"
        receipt_file = cache / f"events-{key}.json"
        if receipt_file.exists():
            receipt = json.loads(receipt_file.read_text())
            if sha256_file(events_file) != receipt["sha256"]:
                raise ValueError(f"Invalid event cache for {year}")
            with duckdb.connect() as db:
                events = db.read_parquet(str(events_file)).df()
        else:
            events, receipt = event_inputs(source, data, pd)
            receipt["sha256"] = _write(events, events_file)
            receipt_file.write_text(json.dumps(receipt, indent=2) + "\n")
        stable_field_goals = events[events.stable & events.cls.isin(["fg2", "fg3"])]
        receipt["stable_field_goal_distance_missing"] = {
            key: int(value)
            for key, value in stable_field_goals[stable_field_goals.distance.isna()]
            .groupby("cls")
            .size()
            .items()
        }
        self.receipt["events"] = receipt
        self.targets = ShotTargets(loaded, events, self.stints, pd)
        self.counts = self.targets.counts()
        self.weights = np.ones(len(self.stints))

    def before(self, cutoff: date) -> set[str]:
        return set(self.stints.loc[played_before(self.day, cutoff), "game_id"])

    def assemble(self, stints: Any, games: set[str]) -> Any:
        return self.mod["design"].assemble(
            _pieces(stints, self.box[self.box.game_id.isin(games)], self.mod),
            {"player_unit": "player"},
        )

    def select(self, games: set[str], share: float) -> FitData:
        stints = self.stints[self.stints.game_id.isin(games)]
        design = self.assemble(stints, games)
        parents = _panel(
            design,
            self.data / "raw",
            self.loaded,
            self.boxes,
            games,
            self.data / "processed",
            share,
            self.mod,
            starting_lineups=self.starts,
            roster=self.roster,
        )
        targets = self.targets.for_games(games, self.weights, self.mod["box_rates"].mom_k)
        ordered = np.concatenate(
            [phase.index.to_numpy() for _, phase in stints.groupby("phase", sort=False)]
        )
        row = ordered[design.rows.stint.to_numpy(np.int64)]
        if not np.array_equal(
            design.rows.game_idx.map(design.games.set_index("game_idx").game_id).to_numpy(),
            self.stints.game_id.to_numpy()[row],
        ):
            raise ValueError("Played-date design and canonical response rows are misaligned")
        return FitData(
            design,
            parents,
            row,
            replace(design, y=100 * targets.offense[row]),
            replace(design, y=100 * targets.defense[row]),
        )

    def prefixes(self) -> list[tuple[float, set[str]]]:
        games = self.games[self.games.phase == "RS"].sort_values(["game_date", "game_id"])
        return [
            (
                share,
                set(
                    games.loc[
                        games.game_date
                        <= games.game_date.iloc[int(np.ceil(len(games) * share)) - 1],
                        "game_id",
                    ]
                ),
            )
            for share in (0.25, 0.5, 0.75)
        ]

    def share(self, games: set[str]) -> float:
        # Use fixed regular calendar lengths so daily estimates cannot read future archive coverage.
        return min(1.0, len(games & self.regular_games) / REGULAR_SCHEDULE.get(self.end_year, 1230))

    def features(
        self, fit: FitData, models: dict[str, Any], context: bool = True
    ) -> tuple[Any, ...]:
        b, second = self.mod["box_prior"], self.mod["second_prior"]
        features = self.mod["features"].FEATURE_SETS[FEATURE_SET]
        box, answers = {}, {}
        for side in SIDES:
            panel = fit.parents[side]
            sample = b.rated_rows(
                panel, features[side], share=float(panel.season_share.iloc[0]), least=0.25
            )
            if context:
                answers[side] = second.booster_answers(models[side], sample)
                box[side] = second.own_priors(answers[side])
            else:
                box[side] = self.pd.Series(b.predict(models[side], sample), index=sample.player_id)
        rows = _context_rows(fit.design, self.meta, self.pd)
        exposure = {side: second.team_possessions(rows, side) for side in SIDES}
        if not context:
            return box, {}, exposure
        source = self.mod["settings"].PriorSettings()
        for name, values in self.counts.items():
            rows[name] = values[fit.stints]
        stints = self.stints.iloc[fit.stints]
        rows["clutch"] = (
            ((stints.period.to_numpy() == 4) & (stints.frac_rem.to_numpy() <= 5 / 48))
            | (stints.period.to_numpy() > 4)
        ) & (np.abs(stints.margin_h.to_numpy()) <= 5)
        typ = second.standardised_types(self.type_panel(fit), models["type_scale"])
        inputs = second.side_inputs(
            box,
            second.context_numbers(rows, answers["O"], answers["D"]),
            types=typ,
            input_set=source.second_prior_inputs,
            team_rates=second.team_rate_numbers(rows),
            defence_only=second.defence_only_numbers(rows, fit.parents["D"]),
        )
        for side in SIDES:
            inputs[side] = inputs[side].fillna(0.0)
        return box, inputs, exposure

    def type_panel(self, fit: FitData) -> Any:
        panel = fit.parents["O"].copy()
        panel["age"] = 0.0
        # Use offensive possession exposure and the pre-possession garbage flag.
        rows = _context_rows(fit.design, self.meta, self.pd)
        long = self.pd.DataFrame(
            {
                "player_id": rows[[f"o{i}" for i in range(1, 6)]].to_numpy().ravel(),
                "garbage": np.repeat(self.stints.iloc[fit.stints].is_gt.to_numpy(float), 5),
            }
        )
        panel["garbage_time_share"] = panel.player_id.map(long.groupby("player_id").garbage.mean())
        return panel


def rate(
    fit: FitData,
    prior: dict[str, Any],
    mod: dict[str, Any],
    *,
    held: tuple[float, float] | None = None,
    blend: float = 1.0,
) -> Any:
    pp = mod["prior_rapm"]
    args = (prior["O"].to_dict(), prior["D"].to_dict(), PENALTY)
    if held is not None and blend <= 0:
        off, defense = pp.fit(fit.off, *args, scale=held), pp.fit(fit.defense, *args, scale=held)
    else:
        off, defense = pp.fit(fit.off, *args), pp.fit(fit.defense, *args)
        if held is not None and blend < 1:
            fitted = (off.prior_scale[0], defense.prior_scale[1])
            scale = pp.blended_scale(held, fitted, blend)
            off, defense = (
                pp.fit(fit.off, *args, scale=scale),
                pp.fit(fit.defense, *args, scale=scale),
            )
    return pp.centre(
        pp.season_table(
            off, defense, pp.defence_possessions(fit.design), int(fit.design.rows.season.iloc[0])
        )
    )


def adjusted(
    box: dict[str, Any],
    inputs: dict[str, Any],
    exposures: dict[str, Any],
    line: Any,
    mod: dict[str, Any],
) -> tuple[Any, ...]:
    if line is None:
        return box, box, 0.0
    pd = mod["pandas"]
    values, anchors = {}, {}
    error = 0.0
    for side in SIDES:
        frame = inputs[side]
        exp = exposures[side].pivot(index="team", columns="player_id", values="poss")
        matrix = exp.reindex(columns=frame.index).fillna(0).to_numpy(float)
        array = frame.to_numpy(float)
        array = array - np.average(array, axis=0, weights=matrix.sum(axis=0))
        coeff = line[side][0]
        anchor = array[:, 0] * coeff[0]
        projection = hold_team_totals(array @ coeff, anchor, matrix)
        prior = pd.Series(anchor, index=frame.index)
        # Use upstream spread_held to prevent the fitted context from dominating the box
        # anchor. Reapply the exact team constraint for players shared across teams.
        held, _ = mod["second_prior"].hold_spread(
            pd.Series(projection, index=frame.index), prior, exposures[side]
        )
        projection = hold_team_totals(held.to_numpy(float), anchor, matrix)
        error = max(error, float(np.max(np.abs(matrix @ (projection - anchor)))))
        values[side] = pd.Series(projection, index=frame.index)
        anchors[side] = prior
    if error > 1e-6:
        raise ValueError(f"Box Adj does not conserve team credit: {error}")
    return values, anchors, error


def _training(season: Season, output: Path) -> None:
    """Persist roster panels and season normal equations once for all origins."""
    mod, pd = season.mod, season.pd
    target = output / f"training-{season.year}"
    target.mkdir(parents=True, exist_ok=True)
    fit = season.select(season.game_ids, 1.0)
    part: dict[str, list[Any]] = {side: [] for side in SIDES}
    for share, games in season.prefixes():
        subset = season.select(games, season.share(games))
        for side in SIDES:
            part[side].append(subset.parents[side].assign(share=share))
    receipt = dict(season.receipt)
    hashes = {}
    for side, design in (("O", fit.off), ("D", fit.defense)):
        path = target / f"normal-{side}.npz"
        sums = mod["rapm"].SeasonSums(min_possessions=100.0).add(season.end_year, design)
        item = sums._seasons[season.end_year]
        np.savez_compressed(
            path,
            ids=sums.player_ids,
            possessions=item["possessions"],
            **item["sums"]._asdict(),
        )
        hashes[path.name] = sha256_file(path)
        path = target / f"full-{side}.parquet"
        panel = season.type_panel(fit) if side == "O" else fit.parents[side]
        hashes[path.name] = _write(panel, path)
        path = target / f"prefix-{side}.parquet"
        hashes[path.name] = _write(pd.concat(part[side], ignore_index=True), path)
    receipt["artifacts"] = hashes
    (target / "manifest.json").write_text(json.dumps(receipt, indent=2, allow_nan=False) + "\n")


def _eligible(year: int, target: int, last: str, before: str | None) -> bool:
    return year != target and (before is None or (year < target and last < before))


def _parents(cache: Path, target: int, before: str | None) -> list[int]:
    eligible = []
    for path in cache.glob("training-*/manifest.json"):
        year = int(path.parent.name.removeprefix("training-"))
        last = json.loads(path.read_text())["last_played"]
        if _eligible(year, target, last, before):
            eligible.append(year)
    if len(eligible) < MIN_PARENTS:
        raise ValueError(
            f"Need {MIN_PARENTS} finished box-prior parents for {target}, got {eligible}"
        )
    return sorted(eligible)


def train(
    cache: Path,
    upstream: Path,
    target: int,
    mod: dict[str, Any],
    *,
    before: str | None,
    descriptive_raw: Path | None = None,
) -> tuple[Any, ...]:
    rapm, b, pd = (mod[m] for m in ("rapm", "box_prior", "pandas"))
    params = json.loads((upstream / mod["settings"].PriorSettings().booster_file).read_text())
    parents = _parents(cache, target, before)
    receipts = {}
    hustle_assets = {}
    models = {}
    for side, value in (("O", "offense"), ("D", "defense")):
        sums = rapm.SeasonSums(min_possessions=100)
        panels, prefixes = [], []
        for year in parents:
            folder = cache / f"training-{year}"
            path = folder / "manifest.json"
            receipts[str(year)] = sha256_file(path)
            receipt = json.loads(path.read_text())
            for name in (f"normal-{side}.npz", f"full-{side}.parquet", f"prefix-{side}.parquet"):
                if sha256_file(folder / name) != receipt["artifacts"][name]:
                    raise ValueError(f"Invalid box-prior cache artifact {folder / name}")
            with np.load(folder / f"normal-{side}.npz") as record:
                equations = rapm.NormalEquations(
                    *(record[name] for name in rapm.NormalEquations._fields)
                )
                sums._seasons[year + 1] = {
                    "columns": sums._columns_for(record["ids"]),
                    "n_context": len(equations.rhs_context),
                    "team_ids": np.empty(0, dtype=np.int64),
                    "sums": equations,
                    "possessions": record["possessions"],
                }
            with duckdb.connect() as db:
                panel = db.read_parquet(str(folder / f"full-{side}.parquet")).df()
                prefixes.append(db.read_parquet(str(folder / f"prefix-{side}.parquet")).df())
            if descriptive_raw is not None:
                panel, assets = overlay(panel, descriptive_raw, year)
                hustle_assets.update(assets)
            panels.append(panel)
        if side == "O":
            # Use the same measurement scale for later donors and daily fits.
            # Box Adj starts after the first four archived seasons are complete.
            scale_years = {2004, 2005, 2006, 2007}
            scale_panels = [
                panel for year, panel in zip(parents, panels, strict=True) if year in scale_years
            ]
            if descriptive_raw is not None and target in scale_years:
                with duckdb.connect() as db:
                    scale_panels.append(
                        db.read_parquet(str(cache / f"training-{target}" / "full-O.parquet")).df()
                    )
            models["type_scale"] = mod["second_prior"].type_scale(
                pd.concat(scale_panels, ignore_index=True)
            )
        labels = sums.ratings(penalties=(40000, 40000, 0))
        if side == "D":
            labels = rapm.unshrink(labels, value, 40000)
        names = mod["features"].FEATURE_SETS[FEATURE_SET][side]
        training = b.training_rows(
            labels,
            pd.concat(panels, ignore_index=True),
            value,
            names,
            part_seasons=pd.concat(prefixes, ignore_index=True),
        )
        model = b.fit_prior(
            training,
            [*names, *mod["features"].ROW_FEATURES],
            params[side]["params"],
            n_folds=5,
            bags=10,
        )
        _assert_bags(model, training)
        models[side] = model
    return models, receipts, hustle_assets


def _scales_healthy(scales: Any, minimum: float) -> bool:
    values = np.asarray(scales, dtype=float)
    return bool(values.shape == (2,) and np.isfinite(values).all() and (values > minimum).all())


def _within_healthy(factors: Any) -> bool:
    values = np.asarray(factors, dtype=float)
    return bool(
        values.shape == (4,)
        and np.isfinite(values).all()
        and (values >= MIN_WITHIN).all()
        and (values <= MAX_WITHIN).all()
    )


def _donor_healthy(year: int, payload: dict[str, Any], *, warmup: bool) -> bool:
    if not _scales_healthy(payload["scale"]["box"], MIN_BOX_SCALE):
        return False
    if warmup:
        return len(payload["box_parents"]) >= MIN_WARMUP_BOX_PARENTS and _within_healthy(
            payload["within"]
        )
    minimum = MIN_MATURE_ADJ_SCALE if year >= 2016 else MIN_BOX_SCALE
    return len(payload["line_parent_years"]) >= MIN_ADJUSTMENT_LINES and _scales_healthy(
        payload["scale"]["adj"], minimum
    )


def _anchors(line: Any, order: dict[str, list[str]]) -> dict[str, float]:
    return {side: float(line[side][0, order[side].index("box_prior")]) for side in SIDES}


def _anchors_healthy(anchors: dict[str, float]) -> bool:
    return all(np.isfinite(anchors[side]) and anchors[side] > 0 for side in SIDES)


def _donors(
    cache: Path, target: int, before: str | None, *, warmup: bool = False
) -> list[tuple[int, dict[str, Any]]]:
    available = {}
    prefix = "warmup" if warmup else "donor"
    for path in cache.glob(f"{prefix}-*.json"):
        year = int(path.stem.split("-")[1])
        payload = json.loads(path.read_text())
        if _eligible(year, target, payload["last_played"], before):
            if not _donor_healthy(year, payload, warmup=warmup):
                raise ValueError(f"Unhealthy {prefix} in active cache: {year}")
            available[year] = payload
    nearest = sorted(available, key=lambda y: (abs(y - target), y))[:SHRINK_PARENTS]
    return [(year, available[year]) for year in nearest]


def _line_parents(cache: Path, target: int, before: str | None) -> list[tuple[int, dict[str, Any]]]:
    rows = []
    for path in sorted(cache.glob("line-*.json")):
        year = int(path.stem.split("-")[1])
        payload = json.loads(path.read_text())
        if _eligible(year, target, payload["last_played"], before):
            if not _within_healthy(payload["within"]) or not _anchors_healthy(payload["anchors"]):
                raise ValueError(f"Unhealthy line in active cache: {year}")
            rows.append((year, payload))
    return rows


def _line_coefficients(
    parents: list[tuple[int, dict[str, Any]]],
    year: int,
    mod: dict[str, Any],
    *,
    diagnostic: bool = False,
) -> Any:
    if not parents:
        return None
    line, second = mod["rating_line"], mod["second_prior"]
    half_life = mod["settings"].PriorSettings().second_prior_halflife
    order = parents[0][1]["column_order"]
    normals = []
    for parent, record in parents:
        if record["column_order"] != order:
            raise ValueError("Box Adj donor inputs differ")
        d = record["line"]
        normals.append(
            line.RatingSums(np.array(d["gram"]), np.array(d["rhs"]), d["yy"], d["weight"]).scaled(
                second.season_weight(parent, year, half_life)
            )
        )
    result = line.coefficients(normals, 5, 1e-4)
    anchors = _anchors(result, order)
    if not diagnostic and not _anchors_healthy(anchors):
        raise ValueError(f"{year}: unacceptable pooled Box Adj anchors {anchors}")
    return result


def _parameters(
    donors: list[tuple[int, dict[str, Any]]], year: int, mod: dict[str, Any]
) -> dict[float, Any] | None:
    if not donors:
        return None
    shrink, pd = (mod[m] for m in ("prior_shrink", "pandas"))
    frames = {}
    for count in (4, 10):
        fits = []
        for layer in ("between", "within"):
            gram, rhs = _sum_equations(
                [
                    (
                        np.array(donor["shrink"][str(count)][layer]["gram"]),
                        np.array(donor["shrink"][str(count)][layer]["rhs"]),
                    )
                    for _, donor in donors
                ]
            )
            fits.extend(np.linalg.lstsq(gram, rhs, rcond=None)[0])
        frames[1 - 1 / count] = pd.DataFrame(
            [{"season": year + 1, **dict(zip(shrink.MULTIPLIER_COLUMNS, fits, strict=True))}]
        )
    return frames


def _multipliers(frames: dict[float, Any], year: int, share: float, mod: dict[str, Any]) -> Any:
    shrink, settings = mod["prior_shrink"], mod["settings"].ShrinkSettings()
    table = shrink.multipliers_at_share(frames, share).assign(season=year + 1)
    defense = settings.defence_factor_for(year + 1)
    table[list(shrink.MULTIPLIER_COLUMNS)] *= np.array(
        [
            1.0,
            defense,
            1.0,
            defense,
            *([settings.within_factors[0]] * 2),
            *([settings.within_factors[1] * defense] * 2),
        ]
    )
    return table


def _folds(season: Season, count: int) -> Any:
    full = season.assemble(season.stints, season.game_ids)
    row_game = full.rows.game_idx.map(full.games.set_index("game_idx").game_id)
    for repeat in range(3):
        assignment = game_folds(list(season.game_ids), season.end_year, repeat, count)
        for fold in range(count):
            held = {game for game, folded in assignment.items() if folded == fold}
            fit = season.select(season.game_ids - held, 1.0)
            yield repeat, fold, fit, full.subset(row_game.isin(held).to_numpy())
        print(f"{season.year} {count}-fold repeat {repeat + 1}/3", flush=True)


def _line_donor(
    season: Season, models: dict[str, Any], within: tuple[float, ...]
) -> dict[str, Any]:
    """Fit Box Adj on raw box-centered held-game ridges independently of shrink donors."""
    mod, lines, names = season.mod, [], {}
    for repeat, fold, fit, test in _folds(season, 4):
        box, features, exposure = season.features(fit, models)
        rated = rate(fit, box, mod)
        holder, _, fills = _shrink_fold(
            rated, test, season.meta, exposure, season.end_year, repeat, fold, mod
        )
        names = {side: list(features[side].columns) for side in SIDES}
        lines.append(
            _box_line_sums(
                fit.design,
                test,
                features,
                exposure,
                season.meta,
                fills,
                holder.rows,
                mod,
                (fit.off.y, fit.defense.y),
                within=within,
            )
        )
    total = sum(lines[1:], lines[0])
    return {
        "last_played": season.last_played,
        "column_order": names,
        "folds": len(lines),
        "within": list(within),
        "line": {
            "gram": total.Q.tolist(),
            "rhs": total.c.tolist(),
            "yy": total.yy,
            "weight": total.sw,
        },
    }


def _donor(
    season: Season,
    models: dict[str, Any],
    lines: list[tuple[int, dict[str, Any]]],
    previous: list[tuple[int, dict[str, Any]]],
) -> dict[str, Any]:
    """Fit shrink on held games using Box Adj trained on earlier independent donors."""
    mod, year = season.mod, season.year
    line = _line_coefficients(lines, year, mod)
    frames = _parameters(previous, year, mod)
    shrink: dict[str, Any] = {}
    fold_counts = {}
    wowy: dict[str, list[float]] = {arm: [] for arm in ARMS}
    wowy_possessions = 0.0
    for count in (4, 10):
        layers: dict[str, list[Any]] = {"between": [], "within": []}
        for repeat, fold, fit, test in _folds(season, count):
            box, features, exposure = season.features(fit, models, context=line is not None)
            prior, _, _ = adjusted(box, features, exposure, line, mod)
            rated = rate(fit, prior, mod)
            holder, within, _ = _shrink_fold(
                rated, test, season.meta, exposure, season.end_year, repeat, fold, mod
            )
            target, parts = mod["prior_shrink"].fold_terms(holder, free_games=True)
            layers["between"].append(profile_team_game_controls(target, parts, holder.F, holder.w))
            layers["within"].append(within)
            if count == 4 and year >= 2023 and frames is not None:
                panel, _, _ = _ratings(
                    season,
                    fit,
                    models,
                    line,
                    _multipliers(frames, year, 0.75, mod),
                    precomputed=(box, features, exposure),
                )
                weighted_error = _wowy(test, season.meta, panel, mod)
                for arm, error in weighted_error.items():
                    wowy[arm].append(error)
                wowy_possessions += float(test.w.sum())
        shrink[str(count)] = {}
        fold_counts[str(count)] = len(layers["between"])
        for layer, terms in layers.items():
            gram, rhs = _sum_equations(terms)
            shrink[str(count)][layer] = {"gram": gram.tolist(), "rhs": rhs.tolist()}
    fit = season.select(season.game_ids, 1.0)
    box, features, exposure = season.features(fit, models, context=line is not None)
    prior, _, _ = adjusted(box, features, exposure, line, mod)
    scales = {}
    for key, values in (("box", box), ("adj", prior)):
        table = rate(fit, values, mod)
        scales[key] = [float(table.prior_scale_off.iloc[0]), float(table.prior_scale_def.iloc[0])]
    return {
        "last_played": season.last_played,
        "line_parent_years": [other for other, _ in lines],
        "fold_counts": fold_counts,
        "scale": scales,
        "shrink": shrink,
        "wowy": {
            "rows_weight": wowy_possessions,
            "mse": {arm: sum(errors) / wowy_possessions for arm, errors in wowy.items()},
        }
        if wowy_possessions
        else None,
    }


ARMS = ("rapm", "box", "box_adj", "prior_rapm", "prior_adj", "prior_shrink", "openrapm")


def _main_teams(exposure: dict[str, Any], mod: dict[str, Any], year: int) -> Any:
    return (
        mod["pandas"]
        .concat(exposure.values(), ignore_index=True)
        .groupby(["player_id", "team"], as_index=False)
        .poss.sum()
        .sort_values(["poss", "team"], ascending=[False, True])
        .drop_duplicates("player_id")
        .rename(columns={"team": "team_id"})[["player_id", "team_id"]]
        .assign(season=year + 1)
    )


def _shrunk(rated: Any, mult: Any, teams: Any, mod: dict[str, Any]) -> Any:
    if mult is None:
        return rated
    table = rated.rename(columns={"possessions": "poss_off"}).copy()
    table["prior_off"], table["prior_def"] = table.prior_offense, -table.prior_defense
    table["u_off"] = table.offense - table.prior_offense
    table["u_def"] = table.prior_defense - table.defense
    table["rating_off"], table["rating_def"] = table.offense, -table.defense
    for name in ("rating", "prior", "u"):
        table[f"{name}_total"] = table[f"{name}_off"] + table[f"{name}_def"]
    return mod["prior_shrink"].shrink(table, mult, teams)


def _ratings(
    season: Season,
    fit: FitData,
    models: dict[str, Any],
    line: Any,
    mult: Any,
    *,
    precomputed: tuple[Any, ...] | None = None,
    scales: dict[str, tuple[float, float]] | None = None,
    blend: float = 1.0,
) -> tuple[Any, ...]:
    mod = season.mod
    box, inputs, exposure = (
        season.features(fit, models, context=line is not None)
        if precomputed is None
        else precomputed
    )
    adj, anchor, error = adjusted(box, inputs, exposure, line, mod)
    raw_rating = rate(fit, box, mod, held=None if scales is None else scales["box"], blend=blend)
    adj_rating = (
        raw_rating
        if line is None
        else rate(fit, adj, mod, held=None if scales is None else scales["adj"], blend=blend)
    )
    zero = rate(fit, {side: box[side] * 0.0 for side in SIDES}, mod, held=(0.0, 0.0), blend=0)
    teams = _main_teams(exposure, mod, season.year)
    box_shrink = _shrunk(raw_rating, mult, teams, mod)
    full = _shrunk(adj_rating, mult, teams, mod)
    out = adj_rating[["player_id", "possessions", "poss_def"]].set_index("player_id")
    for side, raw, label, sign, weight in (
        ("O", "offense", "off", 1, out.possessions),
        ("D", "defense", "def", -1, out.poss_def),
    ):
        own = box[side].reindex(out.index).fillna(0)
        own -= np.average(own, weights=weight)
        projected = adj[side].reindex(out.index).fillna(0)
        for name, values in (
            ("box", own),
            ("box_adj", projected),
            ("box_anchor", anchor[side]),
            ("box_adj_delta", adj[side] - anchor[side]),
        ):
            out[f"{name}_{label}"] = sign * values.reindex(out.index).fillna(0)
        for name, table in (
            ("rapm", zero),
            ("prior_rapm", raw_rating),
            ("prior_adj", adj_rating),
            ("prior_shrink", box_shrink),
            ("openrapm", full),
        ):
            rated = table.set_index("player_id")
            out[f"{name}_{label}"] = sign * rated[raw]
        out[f"scaled_prior_{label}"] = sign * adj_rating.set_index("player_id")[f"prior_{raw}"]
        out[f"on_court_{label}"] = out[f"prior_adj_{label}"] - out[f"scaled_prior_{label}"]
        out[f"shrunk_prior_{label}"] = sign * full.set_index("player_id")[f"prior_{raw}"]
        out[f"shrunk_on_court_{label}"] = out[f"openrapm_{label}"] - out[f"shrunk_prior_{label}"]
    for name in ARMS:
        out[f"{name}_total"] = out[f"{name}_off"] + out[f"{name}_def"]
    if mult is not None:
        for name in mod["prior_shrink"].MULTIPLIER_COLUMNS:
            out[name] = float(mult[name].iloc[0])
    for side in ("off", "def"):
        out[f"box_scale_{side}"] = float(raw_rating[f"prior_scale_{side}"].iloc[0])
        out[f"adj_scale_{side}"] = float(adj_rating[f"prior_scale_{side}"].iloc[0])
    final = out.reset_index()
    if not np.isfinite(final.select_dtypes(include="number").to_numpy(float)).all():
        raise ValueError(f"{season.year}: nonfinite reference ratings")
    return final, float(np.average(fit.design.y, weights=fit.design.w)), error


def _wowy(test: Any, metadata: Any, ratings: Any, mod: dict[str, Any]) -> dict[str, float]:
    """Held-back possession squared errors, with source team and home effects removed."""
    off_team, def_team = _teams(test, metadata)
    levels = mod["rating_line"].team_levels(
        off_team, def_team, test.rows.is_home_off, test.rows.phase == "PO"
    )
    z, _ = mod["rapm"].design_blocks(test)
    ids = test.spec.players.player_id.to_numpy()
    aligned = ratings.set_index("player_id").reindex(ids)
    errors = []
    for arm in ARMS:
        columns = [f"{arm}_off", f"{arm}_def"]
        low = ratings[(ratings.possessions > 0) & (ratings.possessions < 500)]
        fill = (
            dict(
                zip(
                    columns,
                    0.25 * np.average(low[columns], weights=low.possessions, axis=0),
                    strict=True,
                )
            )
            if len(low)
            else 0.0
        )
        offense, defense = aligned[columns].fillna(fill).to_numpy().T
        prediction = z @ np.r_[offense, -defense]
        errors.append(test.y - prediction)
    root = np.sqrt(test.w)
    weighted = np.column_stack(errors) * root[:, None]
    nuisance = levels.multiply(root[:, None]).toarray()
    adjusted = weighted - nuisance @ np.linalg.lstsq(nuisance, weighted, rcond=None)[0]
    return dict(zip(ARMS, np.square(adjusted).sum(axis=0).tolist(), strict=True))


def _opening_parent(output: Path, year: int, opening: date) -> tuple[Any, str]:
    folder = output / "terminal" / str(year - 1)
    path = folder / "ratings.parquet"
    manifest_path = folder / "manifest.json"
    receipt = json.loads(manifest_path.read_text())
    if (
        receipt["season"] != year - 1
        or receipt["mode"] != "openrapm-asof-terminal"
        or receipt["ratings_sha256"] != sha256_file(path)
        or receipt["input"]["last_played"] >= receipt["cutoffs"][0]
        or receipt["cutoffs"][0] > opening.isoformat()
    ):
        raise ValueError(f"Opening parent for {year} is not a verified finished as-of snapshot")
    with duckdb.connect() as db:
        prior = db.read_parquet(str(path)).df()
    cutoff = date.fromisoformat(receipt["cutoffs"][0])
    if (
        prior.empty
        or prior.player_id.duplicated().any()
        or not (prior.cutoff.dt.date == cutoff).all()
        or not (prior.fit_through.dt.date < cutoff).all()
        or not (prior.source_clock == "current-season").all()
    ):
        raise ValueError(f"Opening parent for {year} has invalid player or cutoff rows")
    return prior, sha256_file(manifest_path)


def _carry(
    rating: Any, prior: Any, level: float, *, elapsed: int, games: int, enable: bool, pd: Any
) -> tuple[Any, float]:
    """Blend current observations with the finished prior and retain unplayed players."""
    if rating is None:
        opening = prior.copy()
        opening[["possessions", "poss_def"]] = 0
        opening["source_clock"] = "prior-season-terminal"
        return opening, float(prior.poss_points_per100.iloc[0])
    if not enable:
        return rating, level
    previous = prior.set_index("player_id")
    current = rating.set_index("player_id")
    # Give the prior about one full slate of games initially, fading it out
    # by day 45. An unseen rookie starts from the league-centred zero prior.
    pseudo_games = 15.0 * max(1.0 - elapsed / 45.0, 0.0)
    weight = games / (games + pseudo_games)
    if weight < 1.0:
        point_columns = [
            f"{name}_{side}"
            for name in (*ARMS, "scaled_prior", "on_court", "shrunk_prior", "shrunk_on_court")
            for side in ("off", "def")
        ]
        matched = current.index.isin(previous.index)
        exposure = (current.possessions + current.poss_def) / 2
        # A rookie's box counts can have zero fitted padding prior to their second game.
        # Limit early reliance on that observation independently of the league calendar.
        pseudo_possessions = 100.0 * max(1.0 - elapsed / 45.0, 0.0)
        own_weight = (exposure / (exposure + pseudo_possessions)).clip(upper=weight)
        current[point_columns] = current[point_columns].mul(own_weight, axis=0) + previous[
            point_columns
        ].reindex(current.index).fillna(0).mul(1 - own_weight, axis=0)
        for side in ("off", "def"):
            current[f"box_adj_delta_{side}"] *= weight
            current[f"box_anchor_{side}"] = (
                current[f"box_adj_{side}"] - current[f"box_adj_delta_{side}"]
            )
        for arm in ARMS:
            current[f"{arm}_total"] = current[f"{arm}_off"] + current[f"{arm}_def"]
        current.loc[matched, "source_clock"] = "current-and-prior-season"
        current.loc[matched, "carryover_fit_through"] = previous.fit_through.reindex(
            current.index[matched]
        )
        level = weight * level + (1 - weight) * float(prior.poss_points_per100.iloc[0])
        current["max_team_credit_residual"] *= weight
    missing = previous.loc[~previous.index.isin(current.index)].copy()
    missing[["possessions", "poss_def"]] = 0
    missing["source_clock"] = "prior-season-terminal"
    missing["carryover_fit_through"] = missing["fit_through"]
    # A season of inactivity makes the terminal estimate less representative.
    stale_weight = 1.0 - 0.5 * min(max((elapsed - 14) / 31.0, 0.0), 1.0)
    carried_columns = [f"{arm}_{part}" for arm in ARMS for part in ("off", "def", "total")] + [
        f"{name}_{side}"
        for name in (
            "box_adj_delta",
            "box_anchor",
            "scaled_prior",
            "on_court",
            "shrunk_prior",
            "shrunk_on_court",
        )
        for side in ("off", "def")
    ]
    missing[carried_columns] *= stale_weight
    result = current if missing.empty else pd.concat([current, missing], axis=0)
    if 1 <= elapsed <= 7:
        # Each ablation uses its own total for the cap, including veteran carry rows.
        components = {
            "prior_adj": ("scaled_prior", "on_court"),
            "openrapm": ("shrunk_prior", "shrunk_on_court"),
        }
        for arm in ARMS:
            amplitude = result[f"{arm}_total"].abs()
            sparse = (result.possessions < 20) & (amplitude > 5.0)
            point_columns = [f"{arm}_{part}" for part in ("off", "def", "total")]
            point_columns.extend(
                f"{name}_{side}" for name in components.get(arm, ()) for side in ("off", "def")
            )
            result.loc[sparse, point_columns] = result.loc[sparse, point_columns].mul(
                np.nextafter(5.0, 0.0) / amplitude[sparse], axis=0
            )
        for side in ("off", "def"):
            result[f"box_anchor_{side}"] = (
                result[f"box_adj_{side}"] - result[f"box_adj_delta_{side}"]
            )
    return result.reset_index(), level


def _snapshot_coverage(combined: Path) -> dict[str, Any]:
    with duckdb.connect() as db:
        maximum = db.execute(
            "SELECT max(max_team_credit_residual) FROM read_parquet(?)", [str(combined)]
        ).fetchone()
        assert maximum is not None
        error = float(maximum[0])
        counts = db.execute(
            "SELECT CAST(cutoff AS VARCHAR), source_clock, count(*) FROM read_parquet(?) "
            "GROUP BY 1,2 ORDER BY 1,2",
            [str(combined)],
        ).fetchall()
    coverage: dict[str, dict[str, int]] = {}
    for day, clock, count in counts:
        coverage.setdefault(day, {})[clock] = count
    return {
        "maximum_team_credit_residual": error,
        "coverage": coverage,
        "ratings_sha256": sha256_file(combined),
    }


def _daily(
    season: Season, cache: Path, upstream: Path, root: Path, *, stage: str
) -> dict[str, Any]:
    output = root / stage / str(season.year)
    descriptive = stage == "descriptive"
    daily = stage == "asof"
    pd = season.mod["pandas"]
    prior = prior_digest = None
    opening = date.fromisoformat(season.first_played)
    early = daily and season.year in EARLY_DEVELOPMENT_YEARS
    if daily:
        prior, prior_digest = _opening_parent(root, season.year, opening)
    smoothing = daily and (
        early or json.loads((cache / "early-development.json").read_text())["promoted"]
    )
    raw_output = root / "early-control" / str(season.year) if early else None
    if raw_output is not None:
        raw_output.mkdir(parents=True, exist_ok=True)
    mod = season.mod
    before = None if descriptive else season.first_played
    models, parents, hustle_assets = train(
        cache,
        upstream,
        season.year,
        mod,
        before=before,
        descriptive_raw=season.data / "raw" if descriptive else None,
    )
    donors = _donors(cache, season.year, before)
    lines = _line_parents(cache, season.year, before)
    line = _line_coefficients(lines, season.year, mod)
    frames = _parameters(donors, season.year, mod)
    kept_scales = (
        {
            key: tuple(np.mean([record["scale"][key] for _, record in donors], axis=0))
            for key in ("box", "adj")
        }
        if donors
        else {}
    )
    if line is None or frames is None:
        raise ValueError("Reference needs at least one independent Box Adj and shrinkage donor")
    paths: list[Path] = []
    origin_path = output / "origin.json"
    origin = {
        "mode": f"openrapm-{stage}" if stage != "terminal" else "openrapm-asof-terminal",
        "opening_parent": prior_digest,
        "early_policy_enabled": smoothing,
        "code": sha256_file(Path(__file__)),
        "settings": sha256_file(upstream / mod["settings"].PriorSettings().booster_file),
        "input": season.receipt,
        "box_parents": parents,
        "hustle_assets": hustle_assets,
        "target_hustle_assets": {
            path.name: digest for path, digest in _assets(season.data / "raw", season.year)
        }
        if descriptive
        else {},
        "donors": {str(y): sha256_file(cache / f"donor-{y}.json") for y, _ in donors},
        "lines": {str(y): sha256_file(cache / f"line-{y}.json") for y, _ in lines},
        "box_adj_anchors": _anchors(line, lines[0][1]["column_order"]),
    }
    output.mkdir(parents=True, exist_ok=True)
    if origin_path.exists() and json.loads(origin_path.read_text()) != origin:
        raise ValueError(f"Ratings output {output} belongs to a different origin")
    if not origin_path.exists():
        if any(output.glob("*.parquet")):
            raise ValueError(f"Ratings output {output} lacks a verified origin")
        origin_path.write_text(json.dumps(origin, indent=2, allow_nan=False) + "\n")
    if descriptive:
        days = [date.fromisoformat(season.last_played)]
    elif daily:
        days = season.schedule_days
    else:
        days = [date.fromisoformat(season.last_played) + timedelta(days=1)]
    for i, cutoff in enumerate(days):
        path = output / f"{cutoff}.parquet"
        elapsed = (cutoff - opening).days
        raw_path = raw_output / path.name if raw_output is not None else None
        if path.exists() and (raw_path is None or raw_path.exists()):
            paths.append(path)
            continue
        games = season.game_ids if descriptive else season.before(cutoff)
        if games:
            share = 1.0 if descriptive else season.share(games)
            fit = season.select(games, share)
            if descriptive:
                fit.parents = {
                    side: overlay(panel, season.data / "raw", season.year)[0]
                    for side, panel in fit.parents.items()
                }
            rating, level, error = _ratings(
                season,
                fit,
                models,
                line,
                _multipliers(frames, season.year, share, mod),
                scales=kept_scales,
                blend=mod["prior_rapm"].blend_weight(share, 0.75, 0.25),
            )
            parent_through = str(season.day[np.isin(season.stints.game_id, sorted(games))].max())
            rating["source_clock"] = "current-season"
            rating["fit_through"] = pd.Timestamp(parent_through)
            rating["carryover_fit_through"] = pd.NaT
            rating["max_team_credit_residual"] = error
        else:
            rating, level = None, 0.0

        def write_snapshot(rows: Any, scoring_level: float, destination: Path) -> None:
            rows["season"] = season.year
            rows["cutoff"] = cutoff
            rows["poss_points_per100"] = scoring_level
            for column in ("fit_through", "carryover_fit_through"):
                rows[column] = pd.to_datetime(rows[column])
            partial = destination.with_suffix(".partial")
            _write(rows, partial)
            partial.replace(destination)

        if daily:
            if raw_path is not None:
                raw, raw_level = _carry(
                    rating, prior, level, elapsed=elapsed, games=len(games), enable=False, pd=pd
                )
                raw = raw.copy()
                if not games:
                    raw["carryover_fit_through"] = raw["fit_through"]
                write_snapshot(raw, raw_level, raw_path)
            rating, level = _carry(
                rating, prior, level, elapsed=elapsed, games=len(games), enable=smoothing, pd=pd
            )
            if not games:
                rating["carryover_fit_through"] = rating["fit_through"]
        write_snapshot(rating, level, path)
        paths.append(path)
        if i % 10 == 0:
            print(f"{season.year} {cutoff} {i + 1}/{len(days)}", flush=True)
    combined = output / "ratings.parquet"
    if not combined.exists():
        with duckdb.connect() as db:
            partial = combined.with_suffix(".partial")
            db.read_parquet([str(p) for p in paths]).write_parquet(str(partial))
            partial.replace(combined)
    receipt = {
        **origin,
        "clock": "completed-season descriptive" if descriptive else CLOCK,
        "season": season.year,
        "archive_exposure": EXPOSURE.get(season.loaded.pin.label, "historical development"),
        "cutoffs": [d.isoformat() for d in days],
        **_snapshot_coverage(combined),
    }
    (output / "manifest.json").write_text(json.dumps(receipt, indent=2, allow_nan=False) + "\n")
    if raw_output is not None:
        with duckdb.connect() as db:
            table = raw_output / "ratings.parquet"
            partial = table.with_suffix(".partial")
            db.read_parquet([str(raw_output / p.name) for p in paths]).write_parquet(str(partial))
            partial.replace(table)
        raw_receipt = {
            **receipt,
            "development_variant": "early-control",
            "early_policy_enabled": False,
            **_snapshot_coverage(table),
        }
        (raw_output / "manifest.json").write_text(
            json.dumps(raw_receipt, indent=2, allow_nan=False) + "\n"
        )
    return receipt


def _run_one(args: argparse.Namespace, year: int) -> None:
    mod = source_modules(args.upstream)
    prefix = {"lines": "line", "donors": "donor"}.get(args.stage, args.stage)
    path = args.cache / f"{prefix}-{year}.json"
    with TemporaryDirectory(prefix="bil-openrapm-reference-") as temp:
        if args.stage == "prepare" and (args.cache / f"training-{year}/manifest.json").exists():
            return
        rejected = path.with_name(f"rejected-{path.name}")
        if args.stage in ("warmup", "lines", "donors") and (path.exists() or rejected.exists()):
            return
        print(f"{args.stage} {year}", flush=True)
        season = Season(args.data, year, args.cache, mod, Path(temp))
        if args.stage == "prepare":
            _training(season, args.cache)
        elif args.stage in ("warmup", "lines", "donors"):
            models, parents, _ = train(
                args.cache, args.upstream, year, mod, before=season.first_played
            )
            reason = None
            if args.stage == "lines":
                warmup = _donors(args.cache, year, season.first_played, warmup=True)
                frames = _parameters(warmup, year, mod)
                if frames is None:
                    raise ValueError(f"No earlier box-only shrinkage donor for {year}")
                factors = _multipliers(frames, year, 0.75, mod)
                within = tuple(
                    float(factors[name].iloc[0]) for name in mod["prior_shrink"].WITHIN_COLUMNS
                )
                if not _within_healthy(within):
                    raise ValueError(f"{year}: unacceptable pooled within multipliers {within}")
                result = _line_donor(season, models, within)
                line = _line_coefficients([(year, result)], year, mod, diagnostic=True)
                result["anchors"] = _anchors(line, result["column_order"])
                if not _anchors_healthy(result["anchors"]):
                    reason = "standalone Box Adj anchor is nonpositive"
                result["warmup_parents"] = {
                    str(y): sha256_file(args.cache / f"warmup-{y}.json") for y, _ in warmup
                }
            elif args.stage == "warmup":
                if len(parents) < MIN_WARMUP_BOX_PARENTS:
                    raise ValueError(
                        f"{year}: need at least {MIN_WARMUP_BOX_PARENTS} finished box parents"
                    )
                result = _donor(season, models, [], [])
                result["box_parents"] = parents
                frames = _parameters([(year, result)], year, mod)
                assert frames is not None
                factors = _multipliers(frames, year, 0.75, mod)
                result["within"] = [
                    float(factors[name].iloc[0]) for name in mod["prior_shrink"].WITHIN_COLUMNS
                ]
                if not _donor_healthy(year, result, warmup=True):
                    reason = "invalid warm-up box scales or within multipliers"
            else:
                lines = _line_parents(args.cache, year, season.first_played)
                if len(lines) < MIN_ADJUSTMENT_LINES:
                    raise ValueError(
                        f"Need {MIN_ADJUSTMENT_LINES} earlier Box Adj lines for donor {year}"
                    )
                result = _donor(
                    season, models, lines, _donors(args.cache, year, season.first_played)
                )
                if not _donor_healthy(year, result, warmup=False):
                    reason = "box or adjusted prior scale is below the health floor"
            result["box_parents"] = parents
            result["source"] = season.receipt
            if reason is not None:
                print(f"{year}: {reason}; excluded from downstream fits", flush=True)
                result["rejected_because"] = reason
                path = rejected
            partial = path.with_suffix(".partial")
            partial.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
            partial.replace(path)
        else:
            _daily(
                season,
                args.cache,
                args.upstream,
                args.output,
                stage=args.stage,
            )


def _run(args: argparse.Namespace) -> None:
    args.cache.mkdir(parents=True, exist_ok=True)
    if any(y >= 2023 for y in args.years):
        from bil.models.openrapm.validation import require_freeze

        require_freeze(args.cache, args.upstream)
    years = sorted(set(args.years))
    if args.jobs == 1:
        for year in years:
            _run_one(args, year)
    else:
        if args.stage == "donors" and any(y >= 2023 for y in years):
            raise ValueError("Score outer WOWY donors in chronological order")
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            futures = [pool.submit(_run_one, args, year) for year in years]
            for future in futures:
                future.result()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "stage", choices=("prepare", "warmup", "lines", "donors", "terminal", "asof", "descriptive")
    )
    parser.add_argument("upstream", type=Path)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("data/processed/openrapm/v3"))
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("years", type=int, nargs="+")
    _run(parser.parse_intermixed_args())


if __name__ == "__main__":
    main()
