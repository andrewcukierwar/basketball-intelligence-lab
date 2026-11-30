"""Freeze the retrospective #249 opening and held-out lineup forecasts."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import numpy as np

from bil.data.pilot_sources import sha256_file, write_json
from bil.features.box import Accumulator, Appearance
from bil.models.rapm.baseline import _peak_memory_mib
from bil.models.rapm.final_history_forecast import KEYS, _forecast_keys
from bil.models.rapm.multiseason import (
    REPO_ROOT,
    Rows,
    SeasonLoad,
    assemble,
    fit_context,
    load_season,
)
from bil.models.rapm.targets import AUTHORIZED_SEASONS, TARGET_PINS, verify_protocol
from bil.models.spm import (
    DEFENSE,
    completed_history,
    dated_histories,
    feature_matrix,
    fit_prior,
    signed_lineup_sum,
)
from bil.models.spm_build import Labels, checked_logs, load_labels, target_inputs, verify_row_dates
from bil.models.spm_evaluation import PriorPair
from bil.models.tracking_shrinkage import HALF_LIVES, PSEUDO_EXPOSURE, estimate_tracking_rates
from bil.models.tracking_shrinkage_fit import (
    SCORE_MODELS,
    TRACKING_MANIFEST,
    fit_tracking_models,
    predict_tracking_models,
    tracking_reference,
)
from bil.models.tracking_spm import (
    REFERENCE,
    SEASONS,
    TRACK,
    TrackingGame,
    checked_tracking,
    model_record,
    predict_court,
    spm_reference,
)

PROTOCOL = "docs/research/defensive-tracking-shrinkage-protocol.md"
PROTOCOL_SHA256 = "fbca3f5f72a3812e7b0bc219c06c21e037dd5525b0025920edf4b6fe923ab405"
REGULAR = "shrunk_regular_only"


def _training(
    labels: Labels,
    seasons: Sequence[int],
    logs: Mapping[int, list[Appearance]],
    tracking: Mapping[int, list[TrackingGame]],
    cutoff: date,
) -> dict[str, Any]:
    rows: dict[str, list[Any]] = {
        name: []
        for name in (
            "box",
            "keys",
            "raw",
            "shrunk",
            "recent",
            "regular",
            "labels",
            "exposure",
            "forward",
        )
    }
    for year in seasons:
        if any(g.game_date >= cutoff for g in logs[year]) or any(
            g.day >= cutoff for g in tracking[year]
        ):
            raise ValueError("a tracking training season overlaps the fit cutoff")
        history = completed_history(logs[year], cutoff)
        players = sorted(
            p for (y, p), label in labels.items() if y == year and label.enough() and p in history
        )
        rows["keys"].append(np.column_stack([np.full(len(players), year), players]))
        rows["box"].append(feature_matrix(history, players)[0])
        totals = estimate_tracking_rates(tracking[year], players, cutoff)
        recent = estimate_tracking_rates(tracking[year], players, cutoff, recency=True)
        regular = estimate_tracking_rates(tracking[year], players, cutoff, regular_only=True)
        rows["raw"].append(totals.raw)
        for name, rated in (("shrunk", totals), ("recent", recent), ("regular", regular)):
            rows[name].append(rated.shrunk)
            rows.setdefault(name + "_raw_rates", []).append(rated.raw)
            rows.setdefault(name + "_exposure", []).append(rated.exposure)
            rows.setdefault(name + "_numerator", []).append(rated.numerator)
            rows.setdefault(name + "_league_rate", []).append(rated.league_rate[None, :])
        rows.setdefault("league_rate_year", []).append(np.asarray([year]))
        rows["labels"].append(np.asarray([labels[year, p].values for p in players]))
        rows["exposure"].append(np.asarray([labels[year, p].exposure for p in players]))
        rows["forward"].append(np.asarray([labels[year, p].forward for p in players]))
    return {name: np.concatenate(values) for name, values in rows.items()}


def _snapshot(
    players: list[int],
    history: Mapping[int, Accumulator],
    tracking: Sequence[TrackingGame],
    time: date,
    models: Mapping[str, PriorPair],
) -> tuple[dict[str, Any], dict[str, Any]]:
    box, minutes = feature_matrix(history, players)
    totals = estimate_tracking_rates(tracking, players, time)
    recent = estimate_tracking_rates(tracking, players, time, recency=True)
    regular = estimate_tracking_rates(tracking, players, time, regular_only=True)
    forecast, complete = predict_tracking_models(
        models, box, totals.raw, totals.shrunk, recent.shrunk
    )
    regular_complete = np.isfinite(regular.shrunk).all(axis=1)
    defense = forecast["box"][:, 1].copy()
    if regular_complete.any():
        defense[regular_complete] = models[REGULAR][1].predict(
            np.column_stack([box[regular_complete], regular.shrunk[regular_complete]])
        )
    forecast[REGULAR] = np.column_stack([forecast["box"][:, 0], defense])
    support = {
        "minutes": minutes,
        "exposure": totals.exposure,
        "numerator": totals.numerator,
        "regular_exposure": regular.exposure,
        "regular_numerator": regular.numerator,
        "recency_exposure": recent.exposure,
        "recency_numerator": recent.numerator,
        "league_rate": totals.league_rate,
        "regular_league_rate": regular.league_rate,
        "recency_league_rate": recent.league_rate,
        "observed_games": totals.observed_games,
        "invalid_games": totals.invalid_games,
        "unlinked_games": totals.unlinked_games,
        "raw_rates": totals.raw,
        "shrunk_rates": totals.shrunk,
        "recency_rates": recent.shrunk,
        "regular_rates": regular.shrunk,
        "tracking_complete": complete,
    }
    return forecast, support


def _held_out(
    rows: Rows,
    context: Any,
    logs: tuple[list[Appearance], list[Appearance]],
    tracking: Sequence[TrackingGame],
    models: Mapping[str, PriorPair],
) -> tuple[dict[str, Any], Any, dict[str, Any]]:
    values = {name: np.empty(len(rows)) for name in (*SCORE_MODELS, REGULAR)}
    tracked = np.empty(len(rows), dtype=np.int64)
    dated: dict[str, list[Any]] = {"day": [], "player": [], "prior_date": []}
    days = [date.fromordinal(day) for day in np.unique(rows.day).tolist()]
    for day, box in dated_histories(*logs, days):
        keep = rows.day == day.toordinal()
        off, deff = rows.offense[keep], rows.defense[keep]
        players = np.unique(np.concatenate([off.ravel(), deff.ravel()]))
        offense, defense = np.searchsorted(players, off), np.searchsorted(players, deff)
        priors, support = _snapshot(players.tolist(), box, tracking, day, models)
        tracked[keep] = support["tracking_complete"][defense].sum(axis=1)
        dated["day"].append(np.full(players.size, day.toordinal()))
        dated["player"].append(players)
        dated["prior_date"].append(np.asarray([day.toordinal()]))
        for field, array in support.items():
            dated.setdefault(field, []).append(
                array[None, :] if field.endswith("league_rate") else array
            )
        for name, forecast in priors.items():
            attack, stop = signed_lineup_sum(forecast, offense, defense)
            values[name][keep] = context[keep] + attack + stop
    if any(not np.isfinite(values).all() for values in values.values()):
        raise ValueError("tracking projected nonfinite held-out forecasts")
    return values, tracked, {field: np.concatenate(arrays) for field, arrays in dated.items()}


def _load(processed: Path, season: int, temp: Path, *, earlier: bool) -> SeasonLoad:
    return load_season(
        processed,
        season,
        AUTHORIZED_SEASONS,
        temp,
        TARGET_PINS,
        include_stream_revision=True,
        include_game_revision=True,
        include_model_points=earlier,
    )


def fit_tracking_trial(data: Path, output: Path) -> str:
    if output.exists():
        raise FileExistsError(output)
    started = perf_counter()
    protocol = verify_protocol(REPO_ROOT / PROTOCOL, PROTOCOL_SHA256, REPO_ROOT)
    processed, raw = data / "processed", data / "raw"
    original, anchor_manifest = tracking_reference(processed)
    spm_dir, _ = spm_reference(processed)
    target_dir, registered, frozen, calendar, target_pins = target_inputs(processed)
    training = load_labels(target_dir / "targets.csv", evaluation=False)
    logs, tracking, sources = {}, {}, {}
    for year in SEASONS:
        logs[year], logs_pin = checked_logs(raw, year)
        tracking[year], tracking_pin = checked_tracking(raw, year, logs[year], keep_unusable=True)
        if (
            logs_pin != anchor_manifest["inputs"]["box_logs"][str(year)]
            or tracking_pin["sha256"] != anchor_manifest["inputs"]["tracking"][str(year)]["sha256"]
        ):
            raise ValueError("tracking sources differ from the frozen #38 revisions")
        sources[str(year)] = {"box": logs_pin, "tracking": tracking_pin}
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".bil-tracking-shrinkage-", dir=output.parent) as temp:
        stage = Path(temp) / "results"
        stage.mkdir(mode=0o700)
        evidence = {}
        for fold in registered[REFERENCE]["folds"]:
            year = fold["evaluation_season"]
            earlier = year - 1
            origin = fold["training_target_set"]
            record = frozen[origin]
            cutoff = date.fromisoformat(record["cutoff"])
            opening = calendar[year][0]
            if (
                cutoff > opening
                or record["closes_season"] != earlier
                or record["seasons"] != fold["training_seasons"]
            ):
                raise ValueError("tracking calibration overlaps the held-out season")
            panel = _training(training[origin], record["seasons"], logs, tracking, cutoff)
            models, common = fit_tracking_models(
                panel["box"],
                panel["raw"],
                panel["shrunk"],
                panel["recent"],
                panel["labels"],
                panel["exposure"],
                panel["forward"],
                year=year,
                spm_dir=spm_dir,
                original_dir=original,
            )
            use_regular = common & np.isfinite(panel["regular"]).all(axis=1)
            if not use_regular.any():
                raise ValueError(f"{year} has no support for the regular-only rate sensitivity")
            regular_design = np.column_stack([panel["box"], panel["regular"]])
            n = panel["exposure"][use_regular, 1]
            regular_defense = fit_prior(
                regular_design[use_regular],
                panel["labels"][use_regular, 1],
                n / (n + 1000),
                DEFENSE + TRACK,
            )
            models[REGULAR] = (models["box"][0], regular_defense)

            previous = _load(processed, earlier, Path(temp), earlier=True)
            history = assemble([previous])
            if np.any(history.day >= opening.toordinal()):
                raise ValueError("team context used outcomes at or after the held-out opening")
            intercept, slopes = fit_context(history.context, history.y, np.ones(len(history)))
            prospective = _load(processed, year, Path(temp), earlier=False)
            if "model_points" in prospective.data:
                raise ValueError("held-out tracking forecast received outcomes")
            view = replace(
                prospective,
                data={
                    **prospective.data,
                    "model_points": np.full(len(prospective.data["game_id"]), np.nan),
                },
            )
            rows = assemble([view])
            verify_row_dates(rows, year, calendar)
            context = intercept + rows.context @ slopes
            prior_history = completed_history(logs[earlier], opening)
            players = sorted(prior_history)
            opening_priors, support = _snapshot(
                players, prior_history, tracking[earlier], opening, models
            )
            values, tracked, dated = _held_out(
                rows,
                context,
                (logs[earlier], logs[year]),
                tracking[earlier] + tracking[year],
                models,
            )

            # Reproduce archived #38 box and original tracking forecasts on the same frozen keys.
            original_models = {"full": models["box"], "full_tracking": models["reference_tracking"]}
            original_values = _original_predictions(
                rows,
                context,
                logs[earlier],
                logs[year],
                tracking[earlier],
                tracking[year],
                original_models,
            )
            name = f"contiguous-{year}"
            with np.load(original / name / "court_predictions.npz", allow_pickle=False) as ref:
                if (
                    not np.array_equal(
                        ref["game_ids"][ref["game"]], np.asarray(rows.game_ids)[rows.game]
                    )
                    or not np.array_equal(ref["possession_seq"], rows.possession_seq)
                    or not np.allclose(
                        ref["points_per_100"][:, 1:3], original_values, rtol=0, atol=1e-9
                    )
                ):
                    raise ValueError(
                        f"{year} does not reproduce the two pinned #38 prediction anchors"
                    )
                max_anchor_gap = float(
                    np.abs(ref["points_per_100"][:, 1:3] - original_values).max()
                )
            folder = stage / name
            folder.mkdir(mode=0o700)
            training_support = {
                field: values
                for field, values in panel.items()
                if field not in ("box", "labels", "forward")
            }
            np.savez_compressed(
                folder / "training.npz",
                **training_support,
                complete=common,
                regular_complete=use_regular,
            )
            np.savez_compressed(
                folder / "opening.npz",
                players=players,
                **opening_priors,
                **support,
                cold=[float(m.intercept) for m in models["box"]],
            )
            court: dict[str, Any] = _forecast_keys(
                {key: prospective.data[key] for key in KEYS}, opening
            )
            np.savez_compressed(folder / "court.npz", **court, **values, tracked=tracked)
            np.savez_compressed(folder / "dated-support.npz", **dated)
            write_json(
                folder / "fits.json",
                model_record(
                    models,
                    origin,
                    {
                        "fit_rows": int(common.sum()),
                        "available_box_labels": len(common),
                        "regular_fit_rows": int(use_regular.sum()),
                    },
                ),
            )
            evidence[str(year)] = {
                "cutoff": cutoff.isoformat(),
                "opening": opening.isoformat(),
                "origin": origin,
                "rows": len(rows),
                "row_manifest": prospective.pin.row_manifest_sha256,
                "model_row_sha256": next(
                    a["sha256"]
                    for a in prospective.row_manifest["output_artifacts"]
                    if a["filename"] == "model_row.parquet"
                ),
                "anchor_max_abs_prediction_gap": max_anchor_gap,
                "context_slopes": slopes.tolist(),
                "inputs_sha256": {
                    file.name: sha256_file(file) for file in sorted(folder.iterdir())
                },
            }
        write_json(
            stage / "index.json",
            {
                "protocol": protocol,
                "evidence_tier": "retrospective",
                "target_pins": target_pins,
                "tracking_reference_sha256": TRACKING_MANIFEST,
                "source_receipts": sources,
                "pseudo_exposure": PSEUDO_EXPOSURE.tolist(),
                "recency_half_life_days": HALF_LIVES.tolist(),
                "folds": evidence,
                "seconds": perf_counter() - started,
                "peak_rss_mib": _peak_memory_mib(),
            },
        )
        stage.rename(output)
    return sha256_file(output / "index.json")


def _original_predictions(
    rows: Rows,
    context: Any,
    previous: list[Appearance],
    current: list[Appearance],
    previous_tracking: list[TrackingGame],
    current_tracking: list[TrackingGame],
    models: dict[str, PriorPair],
) -> Any:
    # Supply the duplicate regular-only anchor slot expected by the original #38 court code.
    models["full_tracking_regular_only"] = models["full"]
    original_tracking = (
        [game for game in previous_tracking if game.failure is None],
        [game for game in current_tracking if game.failure is None],
    )
    return predict_court(rows, context, (previous, current), original_tracking, models).values[
        :, 1:3
    ]
