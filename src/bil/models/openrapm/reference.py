"""Played-date OpenRAPM reference stages over the pinned R2 archive."""

from __future__ import annotations

import argparse
import importlib
import json
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from datetime import date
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
from bil.models.openrapm.hustle import overlay
from bil.models.openrapm.reallocation import hold_team_totals
from bil.models.openrapm.targets import ShotTargets, event_inputs
from bil.models.rapm.expanded_inputs import _load_registered_season
from bil.models.rapm.multiseason import load_season

SIDES = ("O", "D")
PENALTY = 13037.0
PARENTS = 8
MIN_PARENTS = 3
REGULAR_SCHEDULE = {2012: 990, 2020: 1230, 2021: 1080}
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
        source = next(s for s in season_sources() if s.year == year)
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
        key = f"{year}-{loaded.pin.pilot_manifest_sha256[:12]}-{sha256_file(Path(__file__).with_name('targets.py'))[:12]}"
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
        typ = fit.parents["O"].copy()
        typ["age"] = 0.0
        # The pinned type pack includes garbage exposure. Use the adapter's pre-possession flag.
        long = self.pd.DataFrame(
            {
                "player_id": rows[[f"o{i}" for i in range(1, 6)]].to_numpy().ravel(),
                "garbage": np.repeat(stints.is_gt.to_numpy(float), 5),
            }
        )
        typ["garbage_time_share"] = typ.player_id.map(long.groupby("player_id").garbage.mean())
        typ = second.standardised_types(typ, second.type_scale(typ))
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
        error = max(error, float(np.max(np.abs(matrix @ (projection - anchor)))))
        values[side] = mod["pandas"].Series(projection, index=frame.index)
        anchors[side] = mod["pandas"].Series(anchor, index=frame.index)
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
        hashes[path.name] = _write(fit.parents[side], path)
        path = target / f"prefix-{side}.parquet"
        hashes[path.name] = _write(pd.concat(part[side], ignore_index=True), path)
    receipt["artifacts"] = hashes
    (target / "manifest.json").write_text(json.dumps(receipt, indent=2, allow_nan=False) + "\n")


def _parents(cache: Path, target: int, descriptive: bool) -> list[int]:
    existing = []
    for folder in cache.glob("training-*"):
        if (folder / "manifest.json").is_file():
            year = int(folder.name.removeprefix("training-"))
            if year != target and (descriptive or year < target):
                existing.append(year)
    nearest = sorted(existing, key=lambda year: (abs(target - year), year))[:PARENTS]
    if len(nearest) < MIN_PARENTS:
        raise ValueError(
            f"Need {MIN_PARENTS} finished box-prior parents for {target}, got {nearest}"
        )
    return sorted(nearest)


def train(
    cache: Path,
    upstream: Path,
    target: int,
    mod: dict[str, Any],
    descriptive: bool = False,
    *,
    before: str | None = None,
    descriptive_raw: Path | None = None,
) -> tuple[Any, ...]:
    rapm, b, pd = (mod[m] for m in ("rapm", "box_prior", "pandas"))
    params = json.loads((upstream / mod["settings"].PriorSettings().booster_file).read_text())
    parents = _parents(cache, target, descriptive)
    receipts = {}
    models = {}
    for side, value in (("O", "offense"), ("D", "defense")):
        sums = rapm.SeasonSums(min_possessions=100)
        panels, prefixes = [], []
        for year in parents:
            folder = cache / f"training-{year}"
            path = folder / "manifest.json"
            receipts[str(year)] = sha256_file(path)
            receipt = json.loads(path.read_text())
            if not descriptive and receipt["last_played"] >= (before or f"{target}-10-15"):
                raise ValueError(f"Box-prior parent {year} had yet to finish before {target}")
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
                receipts.update(assets)
            panels.append(panel)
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
    return models, receipts


def _donors(
    cache: Path, target: int, descriptive: bool = False
) -> list[tuple[int, dict[str, Any]]]:
    available = {}
    for path in cache.glob("donor-*.json"):
        year = int(path.stem.split("-")[1])
        if year != target and (descriptive or year < target):
            payload = json.loads(path.read_text())
            if descriptive or payload["last_played"] < f"{target}-10-15":
                available[year] = payload
    return [
        (y, available[y]) for y in sorted(available, key=lambda y: (abs(y - target), y))[:PARENTS]
    ]


def _line_parents(
    cache: Path, target: int, descriptive: bool = False
) -> list[tuple[int, dict[str, Any]]]:
    rows = []
    for path in sorted(cache.glob("line-*.json")):
        year = int(path.stem.split("-")[1])
        if year != target and (descriptive or year < target):
            rows.append((year, json.loads(path.read_text())))
    return rows


def _line_coefficients(
    parents: list[tuple[int, dict[str, Any]]], year: int, mod: dict[str, Any]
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
    return line.coefficients(normals, 5, 1e-4)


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


def _line_donor(season: Season, models: dict[str, Any]) -> dict[str, Any]:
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
            )
        )
    total = sum(lines[1:], lines[0])
    return {
        "last_played": season.last_played,
        "column_order": names,
        "folds": len(lines),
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


def _daily(
    season: Season, cache: Path, upstream: Path, temp: Path, output: Path, *, descriptive: bool
) -> dict[str, Any]:
    mod = season.mod
    models, parents = train(
        cache,
        upstream,
        season.year,
        mod,
        descriptive,
        before=season.first_played,
        descriptive_raw=season.data / "raw" if descriptive else None,
    )
    donors = _donors(cache, season.year, descriptive)
    lines = _line_parents(cache, season.year, descriptive)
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
        "mode": "openrapm-descriptive" if descriptive else "openrapm-asof",
        "code": sha256_file(Path(__file__)),
        "settings": sha256_file(upstream / mod["settings"].PriorSettings().booster_file),
        "input": season.receipt,
        "box_parents": parents,
        "donors": {str(y): sha256_file(cache / f"donor-{y}.json") for y, _ in donors},
        "lines": {str(y): sha256_file(cache / f"line-{y}.json") for y, _ in lines},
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
    else:
        days = season.schedule_days
    for i, cutoff in enumerate(days):
        path = output / f"{cutoff}.parquet"
        if path.exists():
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
        else:
            previous = Season(season.data, max(map(int, parents)), cache, mod, temp)
            if previous.last_played >= cutoff.isoformat():
                raise ValueError("Opening-day carry is not from a finished played-date parent")
            rating, level, error = _ratings(
                previous,
                previous.select(previous.game_ids, 1.0),
                models,
                line,
                _multipliers(frames, previous.year, 1.0, mod),
            )
            parent_through = previous.last_played
        rating["season"] = season.year
        rating["cutoff"] = cutoff
        rating["fit_through"] = date.fromisoformat(parent_through)
        rating["poss_points_per100"] = level
        rating["max_team_credit_residual"] = error
        partial = path.with_suffix(".partial")
        _write(rating, partial)
        partial.replace(path)
        paths.append(path)
        if i % 10 == 0:
            print(f"{season.year} {cutoff} {i + 1}/{len(days)}", flush=True)
    combined = output / "ratings.parquet"
    if not combined.exists():
        with duckdb.connect() as db:
            partial = combined.with_suffix(".partial")
            db.read_parquet([str(p) for p in paths]).write_parquet(str(partial))
            partial.replace(combined)
    with duckdb.connect() as db:
        maximum = db.execute(
            "SELECT max(max_team_credit_residual) FROM read_parquet(?)", [str(combined)]
        ).fetchone()
        assert maximum is not None
        error = float(maximum[0])
    receipt = {
        **origin,
        "clock": "completed-season descriptive" if descriptive else CLOCK,
        "season": season.year,
        "archive_exposure": EXPOSURE.get(season.loaded.pin.label, "historical development"),
        "cutoffs": [d.isoformat() for d in days],
        "maximum_team_credit_residual": error,
        "ratings_sha256": sha256_file(combined),
    }
    (output / "manifest.json").write_text(json.dumps(receipt, indent=2, allow_nan=False) + "\n")
    return receipt


def _run_one(args: argparse.Namespace, year: int) -> None:
    mod = source_modules(args.upstream)
    path = args.cache / f"{'line' if args.stage == 'lines' else 'donor'}-{year}.json"
    with TemporaryDirectory(prefix="bil-openrapm-reference-") as temp:
        if args.stage == "prepare" and (args.cache / f"training-{year}/manifest.json").exists():
            return
        if args.stage in ("lines", "donors") and path.exists():
            return
        print(f"{args.stage} {year}", flush=True)
        season = Season(args.data, year, args.cache, mod, Path(temp))
        if args.stage == "prepare":
            _training(season, args.cache)
        elif args.stage in ("lines", "donors"):
            models, parents = train(
                args.cache, args.upstream, year, mod, before=season.first_played
            )
            if args.stage == "lines":
                result = _line_donor(season, models)
            else:
                result = _donor(
                    season, models, _line_parents(args.cache, year), _donors(args.cache, year)
                )
            result["box_parents"] = parents
            result["source"] = season.receipt
            partial = path.with_suffix(".partial")
            partial.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
            partial.replace(path)
        else:
            _daily(
                season,
                args.cache,
                args.upstream,
                Path(temp),
                args.output / args.stage / str(year),
                descriptive=args.stage == "descriptive",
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
    parser.add_argument("stage", choices=("prepare", "lines", "donors", "asof", "descriptive"))
    parser.add_argument("upstream", type=Path)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("data/processed/openrapm/v1"))
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("years", type=int, nargs="+")
    _run(parser.parse_intermixed_args())


if __name__ == "__main__":
    main()
