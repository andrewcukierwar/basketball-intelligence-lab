"""xPM stack build driver (#354): fit, forecast, write.

Usage:
    python -m bil.models.xpm.stack_run <data_root> <out> [--npos box|canonical]
        [--possessions D] [--rapm D] [--prior D] [--rolling D] [--substitutions gt-weight,foul-wide]

Reads the private #352/#353 builds (``xpm-possessions-v2``, ``xpm-rapm-v2``, ``xpm-prior-v3``,
``xpm-rolling-v2``), tunes every stack on target games dated before 2023-07-01 and writes
daily as-of ratings (M11 canonical interchange), team-game forecasts, parameters and a
manifest to a new output directory. No metric is computed on any outcome dated 2023-07-01 or
later: the tuning samples are asserted to stop before it, and the forecast tables carry no
outcomes.
"""

from __future__ import annotations

import argparse
import json
import platform
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

import bil.models.xpm.features as features
import bil.models.xpm.forecast as fc
import bil.models.xpm.rapm as rapm
import bil.models.xpm.stack as st
import bil.models.xpm.stack_data as sd
from bil.models.lebron.luck import _sha256
from bil.models.xpm.features import COL
from bil.models.xpm.stack_build import (
    MARGIN_ARMS,
    OUTPUT_ARMS,
    STACK_POSS,
    STATIC,
    RateBook,
    RatingSink,
    TeamFeatures,
    code_hashes,
    config_hash,
    family_json,
    fit_overlap,
    fit_stack_family,
    forecast_rows,
    model_id,
    output_days,
    penalty_features,
    poss_grams,
    residuals,
    season_grams,
    team_features,
    total_gram,
    tree_state,
)

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

TARGET_SEASONS = tuple(range(st.FIRST_TARGET, st.LAST_TARGET + 1))
OUTPUT_SEASONS = tuple(range(st.FIRST_OUTPUT, 2026))
UPSTREAM_FILES = {
    "possessions": ("manifest.json",),
    "rapm": ("manifest.json", "selection.json"),
    "prior": ("manifest.json", "parents.json", "prior_ahead.parquet"),
    "rolling": ("manifest.json", "box_rolling.parquet"),
}
# The #354 v2 inputs; #428 passes the v3/v4 builds explicitly.
DEFAULT_UPSTREAM = {
    "possessions": "xpm-possessions-v2",
    "rapm": "xpm-rapm-v2",
    "prior": "xpm-prior-v3",
    "rolling": "xpm-rolling-v2",
}
# Fixed-weight substitution sensitivities (spec §7, #428): the arm's own R and M60 enter the
# frozen `xpm` stack. Weights, h, b-hat, gamma and gamma' are xpm's; nothing is refit.
SUBSTITUTION_OF = {"gt-weight": "xpm", "foul-wide": "xpm"}


@dataclass
class ArmState:
    """Everything one arm's stack needs: dated snapshots, features and Grams."""

    tables: sd.ArmTables
    omega: Any = None
    ahead: dict[int, fc.Snapshot] = field(default_factory=dict)  # centered at the opener
    ahead_cache: dict[tuple[int, int], fc.Snapshot | None] = field(default_factory=dict)
    inseason: dict[tuple[int, int], fc.Snapshot] = field(default_factory=dict)
    feats_ahead: TeamFeatures | None = None
    feats_ins: TeamFeatures | None = None
    grams_ahead: dict[int, st.Gram] = field(default_factory=dict)
    grams_ins: dict[int, st.Gram] = field(default_factory=dict)

    def ahead_at(self, season: int, day: int) -> fc.Snapshot | None:
        """The frozen season-ahead components re-centered at ``day`` (spec §3.7: per cutoff)."""
        key = (season, day)
        if key not in self.ahead_cache:
            self.ahead_cache[key] = sd.ahead_snapshot(self.tables, season, self.omega, day)
        return self.ahead_cache[key]


def build_arm(
    tables: sd.ArmTables,
    games: sd.Games,
    proj: sd.Projections,
    omega: Any,
    cutoffs: Mapping[int, IntArray],
    seasons: Sequence[int],
) -> ArmState:
    state = ArmState(tables, omega)
    for s in seasons:
        snap = sd.ahead_snapshot(tables, s, omega)
        if snap is not None:
            state.ahead[s] = snap
        if len(cutoffs.get(s, ())) > 1:
            for c in cutoffs[s]:
                one = sd.inseason_snapshot(tables, s, int(c), omega)
                if one is not None:
                    state.inseason[s, int(c)] = one
    in_season = {s for s in seasons if len(cutoffs.get(s, ())) > 1}
    in_mask = np.isin(games.season, sorted(in_season))
    all_mask = np.isin(games.season, list(seasons))

    def ahead_for(season: int, day: int) -> fc.Snapshot | None:
        return state.ahead_at(season, day)

    def ins_for(season: int, day: int) -> fc.Snapshot | None:
        c = sd.rating_cutoff(cutoffs[season], day)
        return state.inseason.get((season, c)) if c is not None else None

    state.feats_ahead = team_features(games, proj, ahead_for, 2, all_mask)
    state.feats_ins = team_features(games, proj, ins_for, 4, in_mask)
    state.grams_ahead = season_grams(games, state.feats_ahead, TARGET_SEASONS)
    state.grams_ins = season_grams(games, state.feats_ins, TARGET_SEASONS)
    return state


def canonical_ratio(games: sd.Games, canonical: Mapping[str, float], season: int) -> float:
    m = np.flatnonzero(games.season == season)
    vals = [
        canonical[g] / b
        for g, b in zip(games.game[m], games.npos_box[m], strict=True)
        if g in canonical
    ]
    return float(np.mean(vals)) if vals else float("nan")


def with_game_layer(
    parents: Mapping[int, st.StackFit], margin_grams: Mapping[int, st.Gram]
) -> dict[int, st.StackFit]:
    """stack-poss parents with (h, b-hat) least-squares fitted on the pre-2023 margin sample
    with the possession-tuned weights held fixed (spec §3.6)."""
    out: dict[int, st.StackFit] = {}
    for t, p in parents.items():
        if not any(s <= t for s in margin_grams):
            continue
        free = st.free_given_weights(total_gram(margin_grams, t), 2, p.weights)
        out[t] = st.StackFit(free, p.weights, p.n, p.mse, p.ridge, p.seasons)
    return out


def inner_fold_report(
    xs: ArmState,
    fam_xpm: Mapping[str, Any],
    pfam: Mapping[str, Any],
    pgrams: Mapping[str, Mapping[int, st.Gram]],
    poss_game_parents: Mapping[str, Mapping[int, st.StackFit]],
    poss_game_ridge: Mapping[str, Mapping[int, st.StackFit]] | None = None,
) -> dict[str, Any]:
    """Pre-2023 inner folds: the parent dated t-1 scored on target season t, both objectives on
    both metrics (margin MSE; possession MSE, per-100 squared), plus each objective's weight
    stability. Every target season is before 2023-07-01. ``poss_game_parents`` must be the
    unregularized possession parents (#426); the ridge ones are reported separately."""
    out: dict[str, Any] = {}
    for kind, margin_grams in (("ahead", xs.grams_ahead), ("ins", xs.grams_ins)):
        mfam, pf, grams = fam_xpm[kind], pfam[kind], pgrams[kind]
        rows: dict[str, Any] = {}
        for t in st.INNER_FOLDS:
            if t not in margin_grams or (t - 1) not in mfam["plain"] or (t - 1) not in pf["plain"]:
                continue
            w_m = mfam["plain"][t - 1].weights
            row: dict[str, Any] = {
                "margin_mse_margin_tuned": margin_grams[t].mse(mfam["plain"][t - 1].beta),
                "margin_mse_poss_tuned": margin_grams[t].mse(poss_game_parents[kind][t - 1].beta),
            }
            if mfam["ridge"] is not None and (t - 1) in mfam["ridge"]:
                row["margin_mse_margin_ridge"] = margin_grams[t].mse(mfam["ridge"][t - 1].beta)
            if pf["ridge"] is not None and poss_game_ridge is not None:
                ridge_parent = poss_game_ridge[kind].get(t - 1)
                if ridge_parent is not None:
                    row["margin_mse_poss_ridge"] = margin_grams[t].mse(ridge_parent.beta)
            if t in grams and any(s <= t - 1 for s in grams):
                level_m = st.free_given_weights(total_gram(grams, t - 1), 1, w_m)
                row["poss_mse_poss_tuned"] = grams[t].mse(pf["plain"][t - 1].beta)
                row["poss_mse_margin_tuned"] = grams[t].mse(np.concatenate([level_m, w_m]))
            rows[str(t)] = row
        out[kind] = {
            "folds": rows,
            "pooled": pooled_folds(rows, margin_grams, grams),
            "margin_stability": mfam.get("stability"),
            "poss_stability": pf.get("stability"),
        }
    return out


def pooled_folds(
    rows: Mapping[str, Mapping[str, float]],
    margin_grams: Mapping[int, st.Gram],
    poss_grams_: Mapping[int, st.Gram],
) -> dict[str, float]:
    """Fold MSEs pooled with game (margin) or possession (possession) weights."""
    out: dict[str, float] = {}
    for key in {k for r in rows.values() for k in r}:
        grams = margin_grams if key.startswith("margin") else poss_grams_
        num = den = 0.0
        for t, r in rows.items():
            if key in r:
                num += r[key] * grams[int(t)].n
                den += grams[int(t)].n
        out[key] = num / den if den else float("nan")
    return dict(sorted(out.items()))


def run(
    data_root: Path,
    out: Path,
    npos: str = "box",
    log: Any = print,
    upstream: Mapping[str, str] | None = None,
    substitutions: Sequence[str] = (),
) -> dict[str, Any]:
    inputs = {**DEFAULT_UPSTREAM, **(upstream or {})}
    unknown = [a for a in substitutions if a not in SUBSTITUTION_OF]
    if unknown:
        raise ValueError(f"unknown substitution arms {unknown}")
    output_arms = (*OUTPUT_ARMS, *substitutions)
    if out.exists():
        raise FileExistsError(f"{out} exists; each build uses a new output directory")
    if npos not in ("box", "canonical"):
        raise ValueError("npos must be 'box' or 'canonical'")
    tree = tree_state()
    if tree["dirty"]:
        raise ValueError("Commit src and tests before building: the manifest binds the commit")
    started = time.perf_counter()
    staging = out.with_name(out.name + ".partial")
    staging.mkdir(parents=True)
    processed = data_root / "processed"
    poss_dir, rapm_dir = processed / inputs["possessions"], processed / inputs["rapm"]
    prior_dir, rolling_dir = processed / inputs["prior"], processed / inputs["rolling"]
    digests: dict[str, str] = {}
    canonical = sd.canonical_possession_counts(poss_dir, digests)
    neutral = sd.neutral_site_games(poss_dir)
    games = sd.load_games(data_root, digests, canonical if npos == "canonical" else None, neutral)
    pace_check = float(games.npos_box[np.isin(games.season, (2021, 2022))].mean())
    if abs(pace_check - fc.FROZEN_PACE) > 1e-6:
        raise ValueError(f"frozen #39 pace mismatch: {pace_check} vs {fc.FROZEN_PACE}")
    ratio = {str(s): canonical_ratio(games, canonical, s) for s in (2006, 2012, 2022)}
    log(f"games {len(games)}; canonical/box possession ratio {ratio}")
    box = features.load_box(data_root, digests)
    rows = rapm.load_rows(data_root, poss_dir, digests=digests)
    log(f"box {len(box)} rows, possessions {len(rows)} rows")
    proj = sd.Projections(sd.build_box_index(box))
    counts = sd.PossessionCounts(rows)
    omega_cache: dict[tuple[int, int], FloatArray] = {}
    box_pids, box_inverse = np.unique(box.player, return_inverse=True)
    box_poss_cache: dict[int, FloatArray] = {}

    def box_possessions(season: int, ids: IntArray) -> FloatArray:
        """Per-player box-log possessions of ``season`` (regular and playoff), Original fallback
        for centering weights when the season has no canonical rows."""
        if season not in box_poss_cache:
            m = box.season == season
            box_poss_cache[season] = np.bincount(
                box_inverse[m], weights=box.values[m, COL["poss"]], minlength=len(box_pids)
            )
        at = np.minimum(np.searchsorted(box_pids, ids), len(box_pids) - 1)
        return np.where(box_pids[at] == ids, box_poss_cache[season][at], 0.0)

    def omega(ids: IntArray, season: int, cutoff: int) -> FloatArray:
        key = (season, cutoff)
        if key not in omega_cache:
            omega_cache[key] = counts.before(season, cutoff)
        at = np.minimum(np.searchsorted(counts.pids, ids), len(counts.pids) - 1)
        present = counts.pids[at] == ids
        cur = np.where(present[:, None], omega_cache[key][at], 0.0)
        prev = np.where(present[:, None], counts.whole(season - 1)[at], 0.0)
        if prev.sum() <= 0.0:  # previous season has no canonical rows: box-log possessions
            prev = np.repeat(box_possessions(season - 1, ids)[:, None], 2, axis=1)
        return fc.centering_weights(cur, prev)

    openers = {int(s): int(games.day[games.season == s].min()) for s in np.unique(games.season)}
    last_regular = {
        int(s): int(games.day[games.season == s].max()) for s in np.unique(games.season)
    }
    cache: dict[str, Any] = {}
    states: dict[str, ArmState] = {}
    cutoffs: dict[int, IntArray] = {}
    seasons = tuple(range(st.FIRST_TARGET, 2026))
    for arm in MARGIN_ARMS:
        tables = sd.load_arm_tables(rapm_dir, rolling_dir, prior_dir, *sd.SOURCES[arm], cache)
        if not cutoffs:
            cutoffs = {s: t.cutoffs for s, t in tables.roll.items()}
        states[arm] = build_arm(tables, games, proj, omega, cutoffs, seasons)
        log(f"arm {arm}: {len(states[arm].inseason)} in-season snapshots, grams built")
    for arm in substitutions:  # own R and M60, xpm's prior variant; never fit
        tables = sd.load_arm_tables(rapm_dir, rolling_dir, prior_dir, arm, "demo", cache)
        states[arm] = build_arm(tables, games, proj, omega, cutoffs, seasons)
        log(f"substitution arm {arm}: {len(states[arm].inseason)} in-season snapshots")
    in_seasons = sorted(s for s in seasons if len(cutoffs.get(s, ())) > 1)
    log("penalty features")
    pen = penalty_features(games, proj, RateBook(box))

    xs = states["xpm"]
    pg_ahead = poss_grams(
        rows, counts.key, TARGET_SEASONS, xs.ahead, xs.inseason, cutoffs, "ahead", 2
    )
    pg_ins = poss_grams(rows, counts.key, TARGET_SEASONS, xs.ahead, xs.inseason, cutoffs, "ins", 4)
    log(f"stack-poss grams: ahead {sorted(pg_ahead)}, in-season {sorted(pg_ins)}")

    # The primary in-season stack's stability verdict decides the remedy for every arm alike.
    primary = fit_stack_family(xs.grams_ins, 2, openers, flagged=False)
    flagged = bool(primary.get("stability", {}).get("unstable", False))
    log(f"primary in-season stack unstable: {flagged}")
    fam: dict[str, dict[str, dict[str, Any]]] = {
        arm: {
            "ahead": fit_stack_family(states[arm].grams_ahead, 2, openers, flagged=False),
            "ins": fit_stack_family(states[arm].grams_ins, 2, openers, flagged=flagged),
        }
        for arm in MARGIN_ARMS
    }
    pfam = {
        "ahead": fit_stack_family(pg_ahead, 1, openers, flagged=False),
        "ins": fit_stack_family(pg_ins, 1, openers, flagged=flagged),
    }
    game_parents: dict[str, dict[str, Mapping[int, st.StackFit]]] = {
        arm: {k: fam[arm][k]["used"] for k in ("ahead", "ins")} for arm in MARGIN_ARMS
    }
    game_parents[STATIC] = {"ahead": fam["xpm"]["ahead"]["used"], "ins": {}}
    game_parents[STACK_POSS] = {
        "ahead": with_game_layer(pfam["ahead"]["used"], xs.grams_ahead),
        "ins": with_game_layer(pfam["ins"]["used"], xs.grams_ins),
    }
    state_of = {a: states[a] for a in MARGIN_ARMS}
    state_of[STATIC] = xs
    state_of[STACK_POSS] = xs
    for arm in substitutions:
        game_parents[arm] = game_parents[SUBSTITUTION_OF[arm]]
        state_of[arm] = states[arm]

    base = (games.season >= st.FIRST_OUTPUT) & (games.season <= st.LAST_TARGET)
    ins_games = base & np.isin(games.season, in_seasons)
    gammas: dict[str, tuple[float, float, int, float, float]] = {}
    plain_gammas: dict[str, tuple[float, float, float, float]] = {}
    plain_parents: dict[str, dict[str, Mapping[int, st.StackFit]]] = {
        arm: {k: fam[arm][k]["plain"] for k in ("ahead", "ins")} for arm in MARGIN_ARMS
    }
    plain_parents[STATIC] = {"ahead": fam["xpm"]["ahead"]["plain"], "ins": {}}
    plain_parents[STACK_POSS] = {
        "ahead": with_game_layer(pfam["ahead"]["plain"], xs.grams_ahead),
        "ins": with_game_layer(pfam["ins"]["plain"], xs.grams_ins),
    }
    for arm in substitutions:
        plain_parents[arm] = plain_parents[SUBSTITUTION_OF[arm]]
    for arm in OUTPUT_ARMS:
        for used, target in ((game_parents, gammas), (plain_parents, plain_gammas)):
            if arm == STATIC:
                feats, parents, mask = xs.feats_ahead, used[arm]["ahead"], base
            else:
                feats, parents, mask = state_of[arm].feats_ins, used[arm]["ins"], ins_games
            assert feats is not None
            idx, res, _ = residuals(games, feats, parents, mask)
            g, gc, g_ols, gc_ols = fit_overlap(games, pen, idx, res)
            if target is gammas:
                gammas[arm] = (g, gc, len(idx), g_ols, gc_ols)
                log(
                    f"gamma {arm}: load {g:.5f} (ols {g_ols:.5f}) cos {gc:.5f} "
                    f"(ols {gc_ols:.5f}) on {len(idx)} games"
                )
            else:
                plain_gammas[arm] = (g, gc, g_ols, gc_ols)

    for arm in substitutions:  # gamma and gamma' are the frozen xpm values, not refit
        gammas[arm] = gammas[SUBSTITUTION_OF[arm]]
        plain_gammas[arm] = plain_gammas[SUBSTITUTION_OF[arm]]
    table: dict[str, list[Any]] = defaultdict(list)
    out_mask = np.isin(games.season, OUTPUT_SEASONS)
    ins_out = out_mask & np.isin(games.season, in_seasons)
    for arm in output_arms:
        state = state_of[arm]
        g, gc = gammas[arm][:2]
        assert state.feats_ahead is not None and state.feats_ins is not None
        if arm == STATIC:
            forecast_rows(
                arm, games, state.feats_ahead, pen, game_parents[arm]["ahead"], g, gc,
                out_mask, "ahead", table,
            )  # fmt: skip
            continue
        forecast_rows(
            arm, games, state.feats_ins, pen, game_parents[arm]["ins"], g, gc,
            ins_out, "inseason", table,
        )  # fmt: skip
        forecast_rows(
            arm, games, state.feats_ahead, pen, game_parents[arm]["ahead"], g, gc,
            out_mask & ~ins_out, "ahead-fallback", table,
        )  # fmt: skip
    forecasts = {k: np.asarray(v) for k, v in table.items()}
    rapm.write_parquet(staging / "team_game_forecasts.parquet", forecasts)
    log(f"forecast rows {len(forecasts['game_id'])}")

    params: dict[str, Any] = {
        "contract": st.CONTRACT,
        "npos_source": npos,
        "frozen_pace": fc.FROZEN_PACE,
        "b2b_x2": fc.B2B_X2,
        "replacement": fc.REPLACEMENT,
        "dev_end": st.DEV_END.isoformat(),
        "stability_flagged": flagged,
        "canonical_over_box_possessions": ratio,
        "neutral_or_malformed_games_skipped": games.neutral_skipped,
        "neutral_site_games": int(games.neutral.sum()),
        "arms": {},
    }
    arm_params: dict[str, Any] = params["arms"]
    for arm in output_arms:
        g, gc, n_gamma, g_ols, gc_ols = gammas[arm]
        entry: dict[str, Any] = {
            "gamma_load": g,
            "gamma_cos": gc,
            "gamma_load_unconstrained": g_ols,
            "gamma_cos_unconstrained": gc_ols,
            "gamma_games": n_gamma,
            "plain_parents": {
                "gamma_load": plain_gammas[arm][0],
                "gamma_cos": plain_gammas[arm][1],
                "gamma_load_unconstrained": plain_gammas[arm][2],
                "gamma_cos_unconstrained": plain_gammas[arm][3],
            },
        }
        if arm in MARGIN_ARMS:
            entry["ahead"] = family_json(fam[arm]["ahead"], st.AHEAD_COMPONENTS)
            entry["inseason"] = family_json(fam[arm]["ins"], st.INSEASON_COMPONENTS)
        elif arm == STATIC:
            entry["ahead"] = "xpm season-ahead parents, no refit"
        elif arm in SUBSTITUTION_OF:
            entry["substitution_of"] = SUBSTITUTION_OF[arm]
            entry["rapm_arm"] = arm
            entry["ahead"] = entry["inseason"] = "xpm parents, gamma and gamma' (fixed weights)"
        else:
            entry["ahead"] = family_json(pfam["ahead"], st.AHEAD_COMPONENTS)
            entry["inseason"] = family_json(pfam["ins"], st.INSEASON_COMPONENTS)
            entry["game_layer"] = {
                kind: {
                    str(t): {"h": float(p.free[0]), "b_hat": float(p.free[1])}
                    for t, p in sorted(game_parents[arm][kind].items())
                }
                for kind in ("ahead", "ins")
            }
        arm_params[arm] = entry
    params["inner_folds"] = inner_fold_report(
        xs,
        fam["xpm"],
        pfam,
        {"ahead": pg_ahead, "ins": pg_ins},
        plain_parents[STACK_POSS],
        game_parents[STACK_POSS],
    )
    hashes = {arm: config_hash(arm_params[arm]) for arm in output_arms}
    params["config_hash"] = hashes

    rating_rows: dict[str, int] = {}
    for arm in output_arms:
        state = state_of[arm]
        sink = RatingSink()
        for s in OUTPUT_SEASONS:
            t = st.parent_key(s)
            sched = cutoffs.get(s, np.zeros(0, dtype=np.int64))
            use_ins = arm != STATIC and s in in_seasons
            # One snapshot per calendar day. In-season arms carry the latest cutoff snapshot
            # at or before the day forward (as-of safe); season-ahead ratings are re-centered
            # at the day.
            for d in output_days(openers[s], last_regular[s]):
                if use_ins:
                    c = sd.rating_cutoff(sched, d)
                    snap = state.inseason.get((s, c)) if c is not None else None
                    vec = game_parents[arm]["ins"][t].weights
                else:
                    snap = state.ahead_at(s, d)
                    vec = game_parents[arm]["ahead"][t].weights
                if snap is None:
                    raise ValueError(f"{arm}: no snapshot for season {s} day {d}")
                sink.add(s, d, snap, vec)
        rating_rows[arm] = sink.write(
            staging / f"ratings_{arm}.parquet", model_id(arm), hashes[arm]
        )
        log(f"ratings {arm}: {rating_rows[arm]} rows")

    (staging / "parameters.json").write_text(
        json.dumps(params, indent=2, sort_keys=True, default=str) + "\n"
    )
    outputs = {p.name: _sha256(p) for p in sorted(staging.glob("*.parquet"))}
    upstream_sha = {
        f"{inputs[k]}/{f}": _sha256(processed / inputs[k] / f)
        for k, files in UPSTREAM_FILES.items()
        for f in files
    }
    manifest = {
        "contract": st.CONTRACT,
        "git_commit": tree["git_commit"],
        "tree_dirty": tree["dirty"],
        "code_sha256": code_hashes(),
        "config": {
            "npos_source": npos,
            "output_seasons": [OUTPUT_SEASONS[0], OUTPUT_SEASONS[-1]],
            "parameters_sha256": _sha256(staging / "parameters.json"),
        },
        "upstream_sha256": dict(sorted(upstream_sha.items())),
        "upstream": inputs,
        "input_sha256": dict(sorted(digests.items())),
        "output_sha256": outputs,
        "parameters": params,
        "rating_rows": rating_rows,
        "forecast_rows": int(len(forecasts["game_id"])),
        "python": platform.python_version(),
        "runtime_seconds": round(time.perf_counter() - started, 1),
        "peak_rss_bytes": rapm.peak_rss_bytes(),
    }
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    staging.rename(out)
    return {"manifest": manifest, "params": params}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data_root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--npos", choices=("box", "canonical"), default="box")
    for key, default in DEFAULT_UPSTREAM.items():
        parser.add_argument(f"--{key}", default=default, help=f"build under processed/ ({key})")
    parser.add_argument(
        "--substitutions", default="", help="comma-separated fixed-weight arms (gt-weight,...)"
    )
    args = parser.parse_args()
    run(
        args.data_root,
        args.out,
        args.npos,
        upstream={k: getattr(args, k) for k in DEFAULT_UPSTREAM},
        substitutions=[a for a in args.substitutions.split(",") if a],
    )


if __name__ == "__main__":
    main()
