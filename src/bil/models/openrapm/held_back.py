"""Experimental OpenRAPM held-game calibration on pre-July-2023 raw points."""

from __future__ import annotations

import importlib
from hashlib import sha256
from pathlib import Path
from types import ModuleType
from typing import Any

import duckdb
import numpy as np

from bil.data.pilot_sources import sha256_file
from bil.features.box import Appearance
from bil.models.openrapm.development import FEATURE_SET, _panel, _pieces
from bil.models.openrapm.reallocation import hold_team_totals
from bil.models.rapm.multiseason import SeasonLoad


def game_folds(game_ids: list[str], season: int, repeat: int, count: int) -> dict[str, int]:
    """Reproduce upstream's sorted whole-game assignment."""
    games = sorted(set(game_ids))
    if not 2 <= count <= len(games):
        raise ValueError("Need at least one distinct game per fold")
    rng = np.random.default_rng([season, repeat, 9701])
    return dict(zip(games, (rng.permutation(len(games)) % count).tolist(), strict=True))


def profile_team_game_controls(
    target: np.ndarray,
    parts: np.ndarray,
    controls: np.ndarray,
    weights: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Return compact WLS sums after removing a fold's own nuisance controls."""
    weighted = np.column_stack((parts, target)) * np.sqrt(weights)[:, None]
    nuisance = controls * np.sqrt(weights)[:, None]
    if nuisance.shape[1]:
        weighted -= nuisance @ np.linalg.lstsq(nuisance, weighted, rcond=None)[0]
    predictors, response = weighted[:, :-1], weighted[:, -1]
    return predictors.T @ predictors, predictors.T @ response


def _sum_equations(blocks: list[tuple[np.ndarray, np.ndarray]]) -> tuple[np.ndarray, np.ndarray]:
    gram, rhs = zip(*blocks, strict=True)
    return np.sum(gram, axis=0), np.sum(rhs, axis=0)


def _equations_record(gram: np.ndarray, rhs: np.ndarray) -> dict[str, Any]:
    return {"gram": gram.tolist(), "rhs": rhs.tolist()}


def _write(table: Any, output: Path) -> str:
    with duckdb.connect() as db:
        db.register("held_back_output", table)
        db.execute("COPY held_back_output TO ? (FORMAT PARQUET)", [str(output)])
    return sha256_file(output)


def _team_metadata(loaded: SeasonLoad, boxes: list[Appearance], pd: ModuleType) -> Any:
    data = loaded.data
    opponents = {(a.game_id, a.team_id): a.opp_team_id for a in boxes}
    offense = data["offense_team_id"].astype(str)
    defense = np.array(
        [opponents[str(g), t] for g, t in zip(data["game_id"], offense, strict=True)]
    )
    home_off = data["offense_home"].astype(bool)
    return (
        pd.DataFrame(
            {
                "game_id": data["game_id"].astype(str),
                "home_team": np.where(home_off, offense, defense).astype(np.int64),
                "away_team": np.where(home_off, defense, offense).astype(np.int64),
            }
        )
        .drop_duplicates()
        .set_index("game_id", verify_integrity=True)
    )


def _teams(design: Any, metadata: Any) -> tuple[np.ndarray, np.ndarray]:
    game_ids = design.games.set_index("game_idx").game_id
    actual = metadata.loc[design.rows.game_idx.map(game_ids)]
    home = design.rows.is_home_off.to_numpy(bool)
    return (
        np.where(home, actual.home_team, actual.away_team),
        np.where(home, actual.away_team, actual.home_team),
    )


def _context_rows(design: Any, metadata: Any, pd: ModuleType) -> Any:
    ids = design.spec.players.player_id.to_numpy(np.int64)
    team_off, team_def = _teams(design, metadata)
    table = {
        "game_id": design.rows.game_idx.map(design.games.set_index("game_idx").game_id),
        "team_off": team_off,
        "team_def": team_def,
        "poss": design.w,
    }
    for side in ("o", "d"):
        lineups = ids[design.parts[f"lineup_{side}"]]
        for i in range(5):
            table[f"{side}{i + 1}"] = lineups[:, i]
    return pd.DataFrame(table)


def _fit_priors(
    design: Any,
    panels: dict[str, Any],
    models: dict[str, Any],
    metadata: Any,
    mods: dict[str, Any],
    *,
    include_context: bool = True,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    box, second = mods["box_prior"], mods["second_prior"]
    features = mods["features"].FEATURE_SETS[FEATURE_SET]
    answers, values = {}, {}
    for side in ("O", "D"):
        synthetic = box.rated_rows(panels[side], features[side])
        if include_context:
            answers[side] = second.booster_answers(models[side], synthetic)
            values[side] = second.own_priors(answers[side])
        else:
            values[side] = mods["pandas"].Series(
                box.predict(models[side], synthetic), index=synthetic.player_id
            )
    stints = _context_rows(design, metadata, mods["pandas"])
    exposures = {side: second.team_possessions(stints, side) for side in values}
    inputs = {}
    if include_context:
        context = second.context_numbers(stints, answers["O"], answers["D"])
        inputs = {
            side: rating.rename("box_prior").to_frame().join(context).fillna(0.0)
            for side, rating in values.items()
        }
    return values, inputs, exposures


def _shrink_fold(
    fit_table: Any,
    test: Any,
    metadata: Any,
    exposures: dict[str, Any],
    season: int,
    repeat: int,
    fold_id: int,
    mods: dict[str, Any],
) -> tuple[Any, tuple[np.ndarray, np.ndarray], tuple[float, float]]:
    pd = mods["pandas"]
    within, shrink = mods["within_folds"], mods["prior_shrink"]
    trade = mods["trade_set"]
    subset = fit_table[fit_table.possessions > 0].set_index("player_id")
    rating = pd.DataFrame(
        {
            "o": subset.offense,
            "d": subset.defense,
            "poss": subset.possessions,
        }
    )
    fills = trade.replacement_fill(rating)
    pooled = trade.team_game_design(test)
    rows, blocks = {}, {}
    total_exposure = (
        pd.concat(exposures.values(), ignore_index=True)
        .groupby(["player_id", "team"], as_index=False)
        .poss.sum()
    )
    main_team = (
        total_exposure.sort_values(["poss", "team"], ascending=[False, True])
        .drop_duplicates("player_id")
        .set_index("player_id")
        .team
    )
    for side, a, raw, prior, weight in (
        ("O", 0, "offense", "prior_offense", "possessions"),
        ("D", 1, "defense", "prior_defense", "poss_def"),
    ):
        role = subset[subset[weight] > 0]
        ids = role.index.to_numpy(np.int64)
        positions = pd.Index(pooled.player_ids).get_indexer(ids)
        if np.any(positions < 0):
            raise ValueError("A fit player is missing from the shared full-season index")
        main = main_team.reindex(ids).to_numpy(float)
        if not np.isfinite(main).all():
            raise ValueError("Rated player lacks fit-team exposure")
        suffix = "off" if side == "O" else "def"
        sign = 1 if side == "O" else -1
        rows[side] = pd.DataFrame(
            {
                "player_id": ids,
                "team_id": main.astype(np.int64),
                f"poss_{suffix}": role[weight],
                f"prior_{suffix}": sign * role[prior],
                f"u_{suffix}": sign * (role[raw] - role[prior]),
            }
        ).reset_index(drop=True)
        blocks[side] = pooled.Z[:, a * pooled.n_players + positions]
    base = np.asarray(
        pooled.Z[:, : pooled.n_players] @ subset.offense.reindex(pooled.player_ids).fillna(fills[0])
        + pooled.Z[:, pooled.n_players :]
        @ subset.defense.reindex(pooled.player_ids).fillna(fills[1])
    )
    holder = within.Fold(
        stem=f"{season}_{repeat}_{fold_id}",
        season=season,
        repeat=repeat,
        fold=fold_id,
        fill_o=fills[0],
        fill_d=fills[1],
        y=pooled.y,
        w=pooled.w,
        F=pooled.F,
        game_idx=pooled.keys.game_idx.to_numpy(),
        base=base,
        rows=rows,
        Z=blocks,
    )
    test_ids = test.spec.players.player_id.to_numpy(np.int64)
    lineup_o, lineup_d = mods["box_rates"].lineups(test)
    game = test.rows.game_idx.to_numpy()
    team_off, _ = _teams(test, metadata)
    _, groups = np.unique(np.column_stack((game, team_off)), axis=0, return_inverse=True)
    held = within.HeldStints(
        y=test.y,
        w=test.w,
        lineup_o=test_ids[lineup_o],
        lineup_d=test_ids[lineup_d],
        team_game=groups,
    )
    return holder, shrink.stint_equations(holder, held), fills


def _box_line_sums(
    fit: Any,
    test: Any,
    values: dict[str, Any],
    exposures: dict[str, Any],
    metadata: Any,
    fills: tuple[float, float],
    rated_rows: dict[str, Any],
    mods: dict[str, Any],
    fitted_targets: tuple[np.ndarray, np.ndarray] | None = None,
) -> Any:
    line = mods["rating_line"]
    pd = mods["pandas"]
    ids = fit.spec.players.player_id.to_numpy(np.int64)
    train_z, train_f = mods["rapm"].design_blocks(fit)
    priors = line.prior_columns(values, ids, exposures)
    offense_target, defense_target = (fit.y, fit.y) if fitted_targets is None else fitted_targets
    offense, defense, explained = line.ridge_parts(
        train_z,
        train_f,
        fit.w,
        offense_target,
        defense_target,
        priors,
        13037,
    )
    test_z, _ = mods["rapm"].design_blocks(test)
    test_ids = test.spec.players.player_id.to_numpy(np.int64)
    alignment = pd.Index(ids).get_indexer(test_ids)
    found = alignment >= 0
    # Preserve test-only players as explicit unrated columns for replacement fills.
    n = len(test_ids)
    params = np.zeros((2 * n, priors.shape[1]))
    correction = np.zeros_like(params)
    targets = np.zeros(2 * n)
    mapped = np.r_[np.flatnonzero(found), n + np.flatnonzero(found)]
    source = np.r_[alignment[found], len(ids) + alignment[found]]
    params[mapped], correction[mapped] = priors[source], explained[source]
    targets[mapped] = np.r_[offense, defense][source]
    team_off, team_def = _teams(test, metadata)
    levels = line.team_levels(team_off, team_def, test.rows.is_home_off, test.rows.phase == "PO")
    rated = np.concatenate(
        [np.isin(test_ids, rated_rows[side].player_id.to_numpy(np.int64)) for side in ("O", "D")]
    )
    held = line.HeldBack(test_z, test.y, test.w, levels, rated, fills)
    # The pilot isolates the context line before shrink and holds the within weights at 1.
    return line.held_back_sums(held, (targets[:n], targets[n:]), params, correction, (1, 1, 1, 1))


def _project_same_donor(
    full: Any,
    data: Path,
    loaded: SeasonLoad,
    boxes: list[Appearance],
    metadata: Any,
    models: dict[str, Any],
    coefficients: dict[str, Any],
    mods: dict[str, Any],
    output: Path,
) -> dict[str, Any]:
    season = loaded.season + 1
    pd = mods["pandas"]
    panels = _panel(
        full, data / "raw", loaded, boxes, set(full.games.game_id), data / "processed", 1.0, mods
    )
    _, values, exposures = _fit_priors(full, panels, models, metadata, mods)
    priors = {}
    measured = {}
    components = []
    for side in ("O", "D"):
        frame = values[side]
        possessions = (
            exposures[side]
            .pivot(index="team", columns="player_id", values="poss")
            .reindex(columns=frame.index)
            .fillna(0.0)
            .to_numpy(float)
        )
        beta = coefficients[side][0]
        box = frame.box_prior.to_numpy(float)
        centered = box - np.average(box, weights=possessions.sum(axis=0))
        anchor = beta[0] * centered
        projected = hold_team_totals(
            anchor + frame.to_numpy()[:, 1:] @ beta[1:], anchor, possessions
        )
        residual = float(np.max(np.abs(possessions @ (projected - anchor))))
        if residual > 1e-6:
            raise ValueError(f"{side} team credit exceeds the registered tolerance")
        measured[side] = residual
        priors[side] = dict(zip(frame.index.to_numpy(), projected, strict=True))
        sign = 1 if side == "O" else -1
        components.append(
            pd.DataFrame(
                {
                    "player_id": frame.index,
                    "side": side,
                    "box_prior": sign * box,
                    "box_anchor": sign * anchor,
                    "box_adj_delta": sign * (projected - anchor),
                    "box_adj_prior": sign * projected,
                }
            )
        )
    pp = mods["prior_rapm"]
    fit = pp.fit(full, priors["O"], priors["D"])
    ratings = pp.centre(pp.season_table(fit, fit, pp.defence_possessions(full), season))
    table = pd.concat(components, ignore_index=True).merge(
        ratings[["player_id", "season", "offense", "defense", "prior_offense", "prior_defense"]],
        on="player_id",
        validate="many_to_one",
    )
    table["prior_rapm"] = np.where(table.side == "O", table.offense, -table.defense)
    table["scaled_prior"] = np.where(table.side == "O", table.prior_offense, -table.prior_defense)
    table["on_court_deviation"] = table.prior_rapm - table.scaled_prior
    columns = [
        "player_id",
        "season",
        "side",
        "box_prior",
        "box_anchor",
        "box_adj_delta",
        "box_adj_prior",
        "prior_rapm",
        "scaled_prior",
        "on_court_deviation",
    ]
    return {
        "kind": "same-donor decomposition diagnostic",
        "team_conservation_max_abs_possession_weighted": measured,
        "player_sides": len(table),
        "artifact_sha256": _write(table[columns], output / "donor-components.parquet"),
    }


def calibrate(
    data: Path,
    output: Path,
    loaded: SeasonLoad,
    boxes: list[Appearance],
    stints: Any,
    box: Any,
    full: Any,
    models: dict[str, Any],
    mods: dict[str, ModuleType],
) -> dict[str, Any]:
    """Fit a pre-outer donor season's experimental line and both shrink layers."""
    libs: dict[str, Any] = dict(mods)
    for name in (
        "prior_rapm",
        "prior_shrink",
        "second_prior",
        "rating_line",
        "trade_set",
        "data.within_folds",
    ):
        libs[name.rsplit(".", 1)[-1]] = importlib.import_module(f"openrapm.{name}")
    pp, shrink, pd = libs["prior_rapm"], libs["prior_shrink"], libs["pandas"]
    season = loaded.season + 1
    metadata = _team_metadata(loaded, boxes, pd)
    game_by_row = full.rows.game_idx.map(full.games.set_index("game_idx").game_id)
    all_games = set(game_by_row)
    line_parts: list[Any] = []
    multipliers = {}
    donor_sums = {}
    split_receipts = []
    names = list(shrink.MULTIPLIER_COLUMNS)
    for count in (4, 10):
        between = []
        within = []
        for repeat in range(3):
            assignment = game_folds(list(all_games), season, repeat, count)
            for fold_id in range(count):
                held = {g for g, f in assignment.items() if f == fold_id}
                keep = all_games - held
                fit_stints = stints[stints.game_id.isin(keep)]
                fit_box = box[box.game_id.isin(keep)]
                fit = libs["design"].assemble(
                    _pieces(fit_stints, fit_box, mods), {"player_unit": "player"}
                )
                if (set(fit.games.game_id) | set(fit_box.game_id)) & held:
                    raise ValueError("Held game leaked into fold stints or box input")
                panels = _panel(
                    fit, data / "raw", loaded, boxes, keep, data / "processed", 1.0, mods
                )
                prior, inputs, exposures = _fit_priors(
                    fit, panels, models, metadata, libs, include_context=count == 4
                )
                result = pp.fit(fit, prior["O"].to_dict(), prior["D"].to_dict())
                table = pp.centre(
                    pp.season_table(result, result, pp.defence_possessions(fit), season)
                )
                test = full.subset(game_by_row.isin(held).to_numpy())
                entry, grams, fills = _shrink_fold(
                    table, test, metadata, exposures, season, repeat, fold_id, libs
                )
                between.append(entry)
                within.append(grams)
                if count == 4:
                    line_parts.append(
                        _box_line_sums(
                            fit, test, inputs, exposures, metadata, fills, entry.rows, libs
                        )
                    )
                split_receipts.append(
                    {
                        "folds": count,
                        "repeat": repeat,
                        "fold": fold_id,
                        "fit_games": len(keep),
                        "held_games": len(held),
                        "held_game_ids_sha256": sha256(
                            "\n".join(sorted(held)).encode()
                        ).hexdigest(),
                        "held_team_games": len(entry.y),
                        "held_possessions": int(entry.w.sum()),
                    }
                )
            print(f"Held-back {count}-fold repeat {repeat + 1} complete", flush=True)
        source_betas = shrink.fit_multipliers(between, free_games=True)
        between_blocks = []
        for fold in between:
            target, parts = shrink.fold_terms(fold, free_games=True)
            between_blocks.append(profile_team_game_controls(target, parts, fold.F, fold.w))
        between_gram, between_rhs = _sum_equations(between_blocks)
        raw_between = np.linalg.lstsq(between_gram, between_rhs, rcond=None)[0]
        np.testing.assert_allclose(raw_between, source_betas, atol=1e-8, rtol=0)
        within_gram, within_rhs = _sum_equations(within)
        raw_within = np.linalg.solve(within_gram, within_rhs)
        donor_sums[str(count)] = {
            "between": _equations_record(between_gram, between_rhs),
            "within": _equations_record(within_gram, within_rhs),
        }
        multipliers[1 - 1 / count] = pd.DataFrame(
            [{"season": season, **dict(zip(names, (*raw_between, *raw_within), strict=True))}]
        )

    shrink_cfg = libs["settings"].ShrinkSettings()
    whole = shrink.multipliers_at_share(multipliers, 1.0)
    adjustment = np.array(
        [
            1,
            shrink_cfg.defence_factor_for(season),
            1,
            shrink_cfg.defence_factor_for(season),
            *([shrink_cfg.within_factors[0]] * 2),
            *([shrink_cfg.within_factors[1] * shrink_cfg.defence_factor_for(season)] * 2),
        ]
    )
    coefficients = libs["rating_line"].coefficients(line_parts, 5, 1e-4)
    line_total = sum(line_parts[1:], line_parts[0])
    diagnostic = _project_same_donor(
        full, data, loaded, boxes, metadata, models, coefficients, libs, output
    )
    feature_order = ["box_prior", *libs["second_prior"].CONTEXT]
    return {
        "same_donor_diagnostic": diagnostic,
        "mode": "retrospective-development-raw-points-held-games",
        "donor_end_year": season,
        "shrinkage_rating_input": "unadjusted O/D box priors",
        "folds": split_receipts,
        "donor_normal_equations": donor_sums,
        "between_column_order": list(shrink.MULTIPLIER_COLUMNS[:4]),
        "within_column_order": list(shrink.WITHIN_COLUMNS),
        "context_only_line_normal_equations": {
            **_equations_record(line_total.Q, line_total.c),
            "response_sum_squares": line_total.yy,
            "total_weight": line_total.sw,
        },
        "quarter_holdback": multipliers[0.75].iloc[0].to_dict(),
        "tenth_holdback": multipliers[0.90].iloc[0].to_dict(),
        "full_season_multipliers": dict(
            zip(names, whole[names].to_numpy()[0] * adjustment, strict=True)
        ),
        "context_only_line": {side: coef[0].tolist() for side, coef in coefficients.items()},
        "context_only_feature_order": feature_order,
        "context_only_line_column_order": [
            "fitted_offense",
            "fitted_defense",
            *(f"{side}.{name}" for side in ("O", "D") for name in feature_order),
        ],
    }
