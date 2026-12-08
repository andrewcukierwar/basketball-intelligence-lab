"""Run the frozen four-model M11 harness and publish local benchmark tables."""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import time
from dataclasses import asdict
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np

from bil.data.pilot_sources import sha256_file
from bil.evaluation.m11 import (
    DEV_END,
    ContextHead,
    MinutesView,
    calibrate,
    daily_head,
    development_intercepts,
    development_possessions,
    fit_shared_context,
    game_raw,
    game_scores,
    player_diagnostics,
    possession_ratings,
    possession_scores,
)
from bil.evaluation.m11_inputs import (
    BASELINES,
    COHORTS,
    MODEL_SLOTS,
    RESEARCH,
    archived_inputs,
    load_rating_adapter,
    load_rows,
    match_games,
    match_possessions,
    read,
    season_pin,
    verify_cache,
    verify_silver_logs,
)
from bil.evaluation.m11_ratings import FloatArray, HeldRatings
from bil.models.darko import validation as darko
from bil.models.expected_impact_outer import ADDENDUM, parse_config
from bil.models.rapm.baseline import _peak_memory_mib
from bil.models.rapm.multiseason import (
    CONTEXT_COLUMNS,
    Rows,
    build_matrix,
    fit_players,
    paired_delta,
)
from bil.models.refresh_cadence import _published_games
from bil.models.team_outcomes import BoxIndex, Game, ridge_team_ratings

ROOT = RESEARCH.parents[1]
PROTOCOL = RESEARCH / "m11-benchmark-protocol.md"
CONTEXT_FREEZE = RESEARCH / "m11-context-freeze.json"
MODELS = MODEL_SLOTS[:4]
REFERENCES = ("ei_daily", "darko_dpm", *BASELINES)
DEV_YEARS = (2021, 2022)
SLOTS = ("projected", "actual", "actual_established")


def _write(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, indent=2, sort_keys=True, allow_nan=False) + "\n")


def context_record(data: Path) -> dict[str, Any]:
    with TemporaryDirectory(prefix="m11-context-") as tmp:
        rows = load_rows(data / "processed", DEV_YEARS, Path(tmp))
    head = fit_shared_context(rows, DEV_END)
    from bil.models.rapm.multiseason import SEASON_PINS

    return {
        "fit_through": head.fit_through.isoformat(),
        "fit_before": DEV_END.isoformat(),
        "level": head.level,
        "columns": list(CONTEXT_COLUMNS),
        "gamma": head.gamma.tolist(),
        "row_manifests": {str(s): SEASON_PINS[s].row_manifest_sha256 for s in DEV_YEARS},
        "regular_possessions": int((~rows.playoff & (rows.day < DEV_END.toordinal())).sum()),
    }


def team_raw(
    games: list[Game],
    history: list[Game],
    half_life: float,
    ridge: float,
    *,
    checkpoints: dict[int, date] | None = None,
) -> FloatArray:
    teams = sorted({t for g in history for t in g.teams})
    daily = {}
    raw = []
    for g in games:
        cutoff = g.day if checkpoints is None else checkpoints[g.season]
        if cutoff not in daily:
            daily[cutoff] = ridge_team_ratings(history, cutoff, teams, half_life, ridge)[1]
        assert g.home is not None and g.away is not None
        raw.append(daily[cutoff][g.home] - daily[cutoff][g.away])
    return np.asarray(raw)


def _parity(
    pos: dict[str, Any],
    game: dict[str, Any],
    reference: dict[str, Any],
    archived_mse: dict[str, float],
) -> dict[str, float]:
    actual = {
        "DARKO native possession MSE": pos["mse"]["darko_dpm"],
        "EI native possession MSE": pos["mse"]["ei_daily"],
        "DARKO minus EI native possession MSE": pos["paired"]["darko_dpm_minus_ei_daily"]["delta"],
        "DARKO daily-calibrated margin RMSE": game["arms"]["darko_dpm"]["margin_rmse"],
    }
    published = {
        "DARKO native possession MSE": archived_mse["darko_dpm"],
        "EI native possession MSE": archived_mse["ei_daily"],
        "DARKO minus EI native possession MSE": reference["possessions"]["deltas"][
            "darko_dpm_minus_ei_daily"
        ]["delta"],
        "DARKO daily-calibrated margin RMSE": reference["regular_season"]["arms"][
            "darko_dpm_daily"
        ]["margin_rmse"],
    }
    for label, key in (("DARKO", "darko_dpm_daily"), ("EI", "ei_daily")):
        field = f"{label} native possession MSE"
        np.testing.assert_allclose(
            round(actual[field], 4),
            reference["possessions"]["mse"][key],
            rtol=0,
            atol=1e-6,
            err_msg=field,
        )
    errors = {name: abs(actual[name] - published[name]) for name in actual}
    if max(errors.values()) > 1e-6:
        raise ValueError(f"M9.6 parity failure: {errors}")
    return errors


def _player_table(snapshot: Any) -> dict[int, tuple[float, float, float]]:
    return dict(
        zip(
            snapshot.player_id.tolist(),
            zip(
                snapshot.o_impact.tolist(),
                snapshot.d_impact.tolist(),
                snapshot.total_impact.tolist(),
                strict=True,
            ),
            strict=True,
        )
    )


def _next_season_target(rows: Rows, season: int) -> dict[int, tuple[float, float, float]]:
    at = np.flatnonzero(rows.season == season)
    design = build_matrix(rows.offense[at], rows.defense[at])
    alpha = 0.05 * len(at) / 2
    fit = fit_players(
        design, np.arange(len(at), dtype=np.int64), rows.y[at], np.ones(len(at)), alpha, alpha
    )
    counts = np.asarray(design.on_court.sum(axis=0)).ravel()
    off_exposure, def_exposure = np.split(counts, 2)
    off, defense = np.split(fit.effects, 2)
    off -= np.average(off, weights=off_exposure)
    defense -= np.average(defense, weights=def_exposure)
    return {
        int(p): (float(o), float(d), float(o + d))
        for p, o, d, wo, wd in zip(
            design.player_ids, off, defense, off_exposure, def_exposure, strict=True
        )
        if min(wo, wd) >= 250
    }


def _segments(
    season: Any,
    day: Any,
    offense: Any,
    defense: Any,
    index: BoxIndex,
) -> dict[str, Any]:
    rookie = np.zeros(len(day), dtype=bool)
    low = rookie.copy()
    traded = rookie.copy()
    rookie_offense = np.zeros(offense.shape, dtype=bool)
    rookie_defense = np.zeros(defense.shape, dtype=bool)
    for year in np.unique(season):
        prior = date(int(year), 7, 1)
        at = season == year
        ids = np.unique(np.concatenate((offense[at].ravel(), defense[at].ravel())))
        new = [p for p in ids if p not in index.player_days or index.player_days[p][0] >= prior]
        rookie_offense[at] = np.isin(offense[at], new)
        rookie_defense[at] = np.isin(defense[at], new)
        rookie[at] = rookie_offense[at].any(axis=1) | rookie_defense[at].any(axis=1)
        prior_minutes: dict[int, list[float]] = {}
        for (s, team), events in index.team_games.items():
            if s != year - 1:
                continue
            for _, gid in events:
                for p, value in index.minutes[gid, team].items():
                    prior_minutes.setdefault(p, []).append(value)
        small = [p for p, minutes in prior_minutes.items() if np.mean(minutes) < 15]
        low[at] = np.isin(offense[at], small).any(axis=1) | np.isin(defense[at], small).any(axis=1)
        for p in ids:
            dates = index.player_days.get(p, [])
            teams = index.player_teams.get(p, [])
            first = next((i for i, d in enumerate(dates) if d >= prior), len(dates))
            change = next(
                (dates[i] for i in range(first + 1, len(dates)) if teams[i] != teams[first]), None
            )
            if change is not None:
                traded |= (
                    at
                    & (day > change.toordinal())
                    & ((offense == p).any(axis=1) | (defense == p).any(axis=1))
                )
    return {
        "rookie": rookie,
        "established": ~rookie,
        "low_minute": low,
        "traded": traded,
        "rookie_offense": rookie_offense,
        "rookie_defense": rookie_defense,
    }


def run(
    data: Path,
    cache: Path,
    baseline: Path,
    output: Path,
    *,
    canonical: dict[str, tuple[Path, str]] | None = None,
) -> None:
    import duckdb

    started = time.perf_counter()
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    tracked = ["src/bil/evaluation", "src/bil/models", str(PROTOCOL.relative_to(ROOT))]
    if subprocess.check_output(["git", "diff", "HEAD", "--", *tracked], cwd=ROOT):
        raise ValueError("Commit the benchmark code and protocol before outer scoring")
    for path in (PROTOCOL, CONTEXT_FREEZE):
        frozen = subprocess.check_output(
            ["git", "show", f"{commit}:{path.relative_to(ROOT)}"], cwd=ROOT
        )
        if frozen != path.read_bytes():
            raise ValueError(f"Freeze {path.name} before outer scoring")
    context = read(CONTEXT_FREEZE)
    if context["columns"] != list(CONTEXT_COLUMNS):
        raise ValueError("Context feature order differs from the freeze")
    head = ContextHead(
        context["level"], np.asarray(context["gamma"]), date.fromisoformat(context["fit_through"])
    )
    reference, captures = archived_inputs(data, baseline)
    cache_receipt = verify_cache(cache, required={"outer", "development", "lebron"})
    model_sources = canonical or {}
    if set(model_sources).intersection((*MODELS, *BASELINES)):
        raise ValueError("Canonical slots cannot override a pinned model or baseline")
    model_ids = (*MODELS, *sorted(set(model_sources) - set(MODELS)))
    silver_logs = verify_silver_logs(data)
    config = parse_config(ADDENDUM.read_text())
    logs, games = darko._load_all_logs_and_games(data / "raw", config)
    index = BoxIndex.build(logs)
    published, _ = _published_games(data / "processed")
    pace = float(published["pace"])
    team_cfg = published["selected_team_config"]
    dev = [
        g
        for g in games
        if g.season in DEV_YEARS
        and not g.playoff
        and g.home is not None
        and g.away is not None
        and g.margin is not None
    ]
    dev.sort(key=lambda g: (g.day, g.game_id))
    dev_team = team_raw(dev, games, team_cfg["half_life"], team_cfg["ridge"])
    heads = {
        slot: {
            "team_daily": daily_head(dev, dev_team),
            "hca": daily_head(dev, np.zeros(len(dev))),
        }
        for slot in SLOTS
    }
    bindings: dict[str, str] = {}
    previous: dict[str, Any] | None = None
    diagnostics: dict[str, Any] = {}
    # #403 Option A: per-arm development intercepts on the context head's own fit set.
    with TemporaryDirectory(prefix="m11-dev-") as tmp:
        dev_rows = load_rows(data / "processed", DEV_YEARS, Path(tmp))
    dev_selected = development_possessions(dev_rows)
    if dev_selected.size != context["regular_possessions"]:
        raise ValueError("Development possessions differ from the context freeze")
    dev_team_by_game = {g.game_id: x for g, x in zip(dev, dev_team, strict=True)}
    dev_signals: dict[str, FloatArray] = {
        "hca": np.zeros(dev_selected.size),
        "team_daily": np.array(
            [dev_team_by_game.get(dev_rows.game_ids[i], 0.0) for i in dev_rows.game[dev_selected]]
        )
        * dev_rows.context[dev_selected, 0]
        * 50
        / pace,
    }
    for name in model_ids:
        adapter = load_rating_adapter(
            name, data, cache / "replay.duckdb", DEV_YEARS, canonical=model_sources.get(name)
        )
        bindings[name] = adapter.config_hash
        dev_signals[name] = possession_ratings(dev_rows, dev_selected, adapter).signal
        for slot in SLOTS:
            view: MinutesView = "projected" if slot == "projected" else "actual"
            raw, _ = game_raw(
                dev, index, adapter, pace, view=view, established=slot == "actual_established"
            )
            heads[slot][name] = daily_head(dev, raw)

    intercepts = development_intercepts(dev_rows, dev_selected, head, dev_signals)
    if abs(intercepts["hca"]) > 1e-6:
        raise ValueError("The zero-signal intercept must vanish on the context fit set")
    del dev_rows, dev_signals
    frozen_dpm_head = reference["dev_selection"]["oncourt_and_calibration"]["daily_calibration"]
    for key, value in frozen_dpm_head.items():
        np.testing.assert_allclose(heads["projected"]["darko_dpm"][key], value, rtol=0, atol=1e-9)

    result = {}
    table = []
    for label, (seasons, exposure) in COHORTS.items():
        capture = captures[label]
        with TemporaryDirectory(prefix="m11-rows-") as tmp:
            rows = load_rows(data / "processed", seasons, Path(tmp))
        selected = match_possessions(rows, capture)
        actual_games = match_games(games, capture, seasons)
        raw_team = team_raw(actual_games, games, team_cfg["half_life"], team_cfg["ridge"])
        team_by_game = {g.game_id: value for g, value in zip(actual_games, raw_team, strict=True)}
        # The context sign is +1 at home, -1 away, and zero at a neutral site.
        home_sign = rows.context[selected, 0]
        team_signal = np.array(
            [team_by_game.get(rows.game_ids[i], 0.0) for i in rows.game[selected]]
        )
        team_signal *= home_sign * 50 / pace
        signal = {"hca": np.zeros(len(selected)), "team_daily": team_signal}
        offset = head.offset(rows, selected)
        native = {}
        offsets = {}
        role_signals: dict[str, dict[str, FloatArray]] = {"offense_only": {}, "defense_only": {}}
        coverage: dict[str, dict[str, float | int]] = {}
        ps = _segments(
            rows.season[selected],
            rows.day[selected],
            rows.offense[selected],
            rows.defense[selected],
            index,
        )
        game_pred = {
            slot: {
                name: calibrate(raw, heads[slot][name])
                for name, raw in (("team_daily", raw_team), ("hca", np.zeros(len(actual_games))))
            }
            for slot in SLOTS
        }
        annual: dict[int, dict[str, Any]] = {s: {} for s in seasons}
        playoff = np.flatnonzero(rows.playoff)
        playoff_games = [
            g
            for g in games
            if g.season in seasons and g.playoff and g.home is not None and g.away is not None
        ]
        checkpoints = {s: max(g.day for g in actual_games if g.season == s) for s in seasons}
        playoff_raw = team_raw(
            playoff_games, games, team_cfg["half_life"], team_cfg["ridge"], checkpoints=checkpoints
        )
        playoff_team = {g.game_id: x for g, x in zip(playoff_games, playoff_raw, strict=True)}
        playoff_signal = {
            "team_daily": np.asarray(
                [playoff_team.get(rows.game_ids[i], 0.0) for i in rows.game[playoff]]
            )
            * rows.context[playoff, 0]
            * 50
            / pace,
            "hca": np.zeros(len(playoff)),
        }
        playoff_game_pred = {
            slot: {
                name: calibrate(raw, heads[slot][name])
                for name, raw in (
                    ("team_daily", playoff_raw),
                    ("hca", np.zeros(len(playoff_games))),
                )
            }
            for slot in SLOTS
        }
        for name in model_ids:
            adapter = load_rating_adapter(
                name, data, cache / "replay.duckdb", seasons, canonical=model_sources.get(name)
            )
            if adapter.config_hash != bindings[name]:
                raise ValueError(f"{name}: configuration changed between cohorts")
            pred = possession_ratings(rows, selected, adapter)
            signal[name] = pred.signal
            role_signals["offense_only"][name] = pred.offense_signal
            role_signals["defense_only"][name] = pred.defense_signal
            if pred.native is not None and pred.native_offset is not None:
                native[name] = pred.native
                offsets[name] = pred.native_offset
            coverage[name] = {
                "missing_offense_slots": int(pred.fallback_offense.sum()),
                "missing_defense_slots": int(pred.fallback_defense.sum()),
                "possessions_with_fallback": int(
                    (pred.fallback_offense.any(axis=1) | pred.fallback_defense.any(axis=1)).sum()
                ),
                "missing_rookie_offense_slots": int(
                    (pred.fallback_offense & ps["rookie_offense"]).sum()
                ),
                "missing_rookie_defense_slots": int(
                    (pred.fallback_defense & ps["rookie_defense"]).sum()
                ),
            }
            held = HeldRatings(adapter, checkpoints)
            playoff_signal[name] = possession_ratings(rows, playoff, held).signal
            for slot in SLOTS:
                view = "projected" if slot == "projected" else "actual"
                raw, cold = game_raw(
                    actual_games,
                    index,
                    adapter,
                    pace,
                    view=view,
                    established=slot == "actual_established",
                )
                game_pred[slot][name] = calibrate(raw, heads[slot][name])
                coverage[name][f"{slot}_cold_minute_share"] = float(np.mean(cold))
                if playoff_games:
                    playoff_prediction, _ = game_raw(
                        playoff_games,
                        index,
                        held,
                        pace,
                        view=view,
                        established=slot == "actual_established",
                    )
                    playoff_game_pred[slot][name] = calibrate(playoff_prediction, heads[slot][name])
            for season in seasons:
                end = max(g.day for g in actual_games if g.season == season)
                annual[season][name] = _player_table(adapter.snapshot(season, end))
        for season, snapshots in annual.items():
            diagnostics[str(season)] = {"agreement": player_diagnostics(snapshots)}
            if previous:
                diagnostics[str(season - 1)]["next_season_rapm"] = player_diagnostics(
                    {
                        **previous,
                        "independent_rapm": _next_season_target(rows, season),
                    }
                )
                diagnostics[str(season)]["year_to_year"] = {
                    name: player_diagnostics(
                        {"previous": previous[name], "current": snapshots[name]}
                    )
                    for name in snapshots
                }
            previous = snapshots

        y = rows.y[selected]
        clusters = rows.game[selected]
        for name, key in (("darko_dpm", "darko_dpm_daily"), ("ei_daily", "ei_daily")):
            np.testing.assert_allclose(
                native[name], capture[f"possession/{key}"], rtol=0, atol=1e-6
            )
            for estimate, field in zip(
                game_pred["projected"][name], ("margin", "win"), strict=True
            ):
                if name == "darko_dpm":
                    np.testing.assert_allclose(
                        estimate, capture[f"{field}/{key}"], rtol=0, atol=1e-6
                    )
        lebron_released = load_rating_adapter(
            "lebron_native", data, cache / "replay.duckdb", seasons
        )
        lebron_prediction = possession_ratings(rows, selected, lebron_released).native
        if lebron_prediction is None:
            raise ValueError("LEBRON v2 native parity export is missing")
        released_lebron_mse = float(np.mean((y - lebron_prediction) ** 2))
        released_openrapm_mse = float(np.mean((y - native["openrapm"]) ** 2))
        original_lebron = read(RESEARCH / "lebron-validation-v2.json")["periods"][label]
        original_openrapm = read(RESEARCH / "openrapm-validation-v3-results.json")["periods"][label]
        np.testing.assert_allclose(
            round(released_lebron_mse, 4),
            original_lebron["possession"]["mse"]["classic_A"],
            rtol=0,
            atol=1e-6,
        )
        np.testing.assert_allclose(
            released_openrapm_mse,
            original_openrapm["possessions"]["mse"]["openrapm"],
            rtol=0,
            atol=1e-6,
        )
        native_scores = possession_scores(y, clusters, native, ("ei_daily", "darko_dpm"))
        game_results = {
            slot: game_scores(actual_games, preds, REFERENCES) for slot, preds in game_pred.items()
        }
        archived_mse = {
            name: float(np.mean((capture[f"possession/{key}"] - y) ** 2))
            for name, key in (("darko_dpm", "darko_dpm_daily"), ("ei_daily", "ei_daily"))
        }
        parity = _parity(native_scores, game_results["projected"], reference[label], archived_mse)
        poss_results = {}
        for poss_view, common, level in (
            ("context_matched", head.level + offset, None),
            ("context_free", head.level, None),
            ("context_calibrated", head.level + offset, intercepts),
        ):
            predictions = {
                name: values + common + (0.0 if level is None else level[name])
                for name, values in signal.items()
            }
            scored = possession_scores(y, clusters, predictions, REFERENCES)
            masks = {key: ps[key] for key in ("rookie", "established", "low_minute", "traded")}
            masks.update(offense_home=home_sign > 0, offense_away=home_sign < 0)
            scored["segments"] = {
                key: possession_scores(
                    y[mask],
                    clusters[mask],
                    {name: a[mask] for name, a in predictions.items()},
                    REFERENCES,
                )
                for key, mask in masks.items()
                if mask.any()
            }
            for name, mse in scored["mse"].items():
                table.append((label, exposure, poss_view, name, "possession_mse", mse))
            poss_results[poss_view] = scored
        for slot, scores in game_results.items():
            for name, values in scores["arms"].items():
                for measure in ("margin_rmse", "log_loss"):
                    table.append((label, exposure, slot, name, measure, values[measure]))
        result[label] = {
            "exposure": exposure,
            "possessions": poss_results,
            "games": game_results,
            "native": native_scores,
            "m9_parity_absolute_error": parity,
            "reference_native_possession_mse": {
                "lebron_same_day_v2": released_lebron_mse,
                "openrapm_v3": released_openrapm_mse,
            },
            "native_context_only_minus_shared": {
                name: paired_delta(
                    y,
                    head.level + signal[name] + native_offset,
                    head.level + signal[name] + offset,
                    {"game": clusters},
                )
                for name, native_offset in offsets.items()
            },
            "role_only_context_matched": {
                role: possession_scores(
                    y,
                    clusters,
                    {name: head.level + offset + values for name, values in arms.items()},
                    ("ei_daily", "darko_dpm"),
                )
                for role, arms in role_signals.items()
            },
            "native_minus_shared_mse": {
                name: mse - poss_results["context_matched"]["mse"][name]
                for name, mse in native_scores["mse"].items()
            },
            "coverage": coverage,
            "rookie_offense_slots": int(ps["rookie_offense"].sum()),
            "rookie_defense_slots": int(ps["rookie_defense"].sum()),
            "rookie_possessions": int(ps["rookie"].sum()),
        }

        if playoff.size and playoff_games:
            po_offset = head.offset(rows, playoff)
            po_results = {
                view: possession_scores(
                    rows.y[playoff],
                    rows.game[playoff],
                    {
                        n: head.level + s + offset + (0.0 if level is None else level[n])
                        for n, s in playoff_signal.items()
                    },
                    REFERENCES,
                )
                for view, offset, level in (
                    ("context_matched", po_offset, None),
                    ("context_free", 0.0, None),
                    ("context_calibrated", po_offset, intercepts),
                )
            }
            po_games = {
                slot: game_scores(playoff_games, preds, REFERENCES)
                for slot, preds in playoff_game_pred.items()
            }
            result[f"{label}_playoffs"] = {
                "exposure": exposure,
                "rating_checkpoints": {str(s): d.isoformat() for s, d in checkpoints.items()},
                "possessions": po_results,
                "games": po_games,
            }
            for view_name, score in po_results.items():
                for name, mse in score["mse"].items():
                    table.append(
                        (f"{label}_playoffs", exposure, view_name, name, "possession_mse", mse)
                    )
            for slot, score in po_games.items():
                for name, values in score["arms"].items():
                    for measure in ("margin_rmse", "log_loss"):
                        table.append(
                            (f"{label}_playoffs", exposure, slot, name, measure, values[measure])
                        )

    output.mkdir(parents=True, exist_ok=False)
    _write(
        output / "benchmark.json",
        {
            "cohorts": result,
            "player_diagnostics": diagnostics,
            "unregistered_cohorts": {
                "silver_preliminary_2026_27": "awaiting cohort pin",
                "future_untouched": "awaiting authorized cohort pin",
            },
        },
    )
    with (output / "metrics.csv").open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(("cohort", "exposure", "view", "model_id", "metric", "value"))
        writer.writerows(table)
    with duckdb.connect() as db:
        db.read_csv(str(output / "metrics.csv")).write_parquet(str(output / "metrics.parquet"))
    _write(
        output / "manifest.json",
        {
            "commit": commit,
            "protocol_sha256": sha256_file(PROTOCOL),
            "context_sha256": sha256_file(CONTEXT_FREEZE),
            "adapter_config_hashes": bindings,
            "baseline_sha256": sha256_file(baseline),
            "rating_cache_sha256": sha256_file(cache / "replay.duckdb"),
            "freeze_manifest_hashes": {
                name: sha256_file(RESEARCH / name)
                for name in ("openrapm-freeze-v3.json", "lebron-freeze-v2.json")
            },
            "canonical_artifact_hashes": {
                model: sha256_file(path) for model, (path, _) in model_sources.items()
            },
            "cohorts": {
                label: {
                    "seasons": list(seasons),
                    "exposure": exposure,
                    "row_and_pilot_pins": {str(s): asdict(season_pin(s)) for s in seasons},
                }
                for label, (seasons, exposure) in COHORTS.items()
            },
            "calibration_row_and_pilot_pins": {str(s): asdict(season_pin(s)) for s in DEV_YEARS},
            "calibration_game_key_sha256": sha256(
                ("\n".join(g.game_id for g in dev) + "\n").encode()
            ).hexdigest(),
            "rating_cache_receipt": cache_receipt,
            "silver_game_and_minutes_log_hashes": silver_logs,
            "calibration_games": len(dev),
            "development_intercepts": intercepts,
            "development_possessions": int(dev_selected.size),
            "heads": heads,
            "runtime_seconds": time.perf_counter() - started,
            "peak_memory_mib": _peak_memory_mib(),
            "outputs_sha256": {
                p.name: sha256_file(p) for p in sorted(output.iterdir()) if p.is_file()
            },
        },
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    freeze = sub.add_parser("context")
    freeze.add_argument("--output", type=Path, required=True)
    score = sub.add_parser("score")
    for name in ("cache", "baseline", "output"):
        score.add_argument(f"--{name}", type=Path, required=True)
    score.add_argument(
        "--adapter",
        action="append",
        nargs=3,
        default=[],
        metavar=("MODEL", "PARQUET", "CONFIG_HASH"),
    )
    args = parser.parse_args()
    if args.command == "context":
        _write(args.output, context_record(args.data))
    else:
        artifacts = {name: (Path(path), digest) for name, path, digest in args.adapter}
        if len(artifacts) != len(args.adapter):
            parser.error("Each canonical adapter model ID must be unique")
        run(args.data, args.cache, args.baseline, args.output, canonical=artifacts)


if __name__ == "__main__":
    main()
