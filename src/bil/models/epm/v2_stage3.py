"""Stage 3: the isolated #218 cold-replacement toggle on the stage-2 candidate (#438, §5.3).

At each daily origin the candidate is fitted exactly as in stage 2. Only the priors of
treated players change, and context, deviations and the residual intercept are reused:

- **treated:** no box history and no positive unweighted possession count in either role
  within the arm's own fit support at the cutoff;
- **peers (per role):** box-history players with 1–249 unweighted possessions in that role
  within the same support. Their equal-player mean of the date's role priors replaces the
  treated prior. With fewer than 20 peers in either role, the arm's cold pair stays and the
  support failure is recorded.

The same role pair is the as-of export's cold value (the M11 absent-player fallback).
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.models.epm.v2_inputs import DEV_SEASONS, SeasonUniverse
from bil.models.epm.v2_run import Arm, OriginForecast, fit_origin, run_stage
from bil.models.epm.v2_select import (
    K0_HARM,
    PLAYOFF_HARM,
    build_surrogate,
    k0_guardrail,
    load_stage2,
    opening_ratings,
    paired,
)
from bil.models.expected_impact import as_of_ratings, cold_prior
from bil.models.impact_shrinkage import MIN_PEERS_PER_ROLE, PEER_EXPOSURE_LIMIT
from bil.models.rapm.final_history import WINDOWS
from bil.models.spm_build import checked_file, read_json

FloatArray = NDArray[np.float64]


def proxy_origin(
    universe: SeasonUniverse, cutoff: date, scored: NDArray[np.int64], arms: Sequence[Arm]
) -> OriginForecast:
    """The stage-2 fit of one arm, with the cold-replacement proxy applied after fitting."""
    if len(arms) != 1:
        raise ValueError("stage 3 runs exactly one configuration")
    (arm,) = arms
    base = fit_origin(universe, cutoff, scored, arms)
    analysis = base.analysis
    prep = base.prepared[arm.prior]
    fit = base.fits[arm.name]
    design = analysis.design
    size = design.size
    index, weights = analysis.window(cutoff, WINDOWS[arm.window])
    if not index.size or not (weights > 0).all():
        raise ValueError(f"{arm.name} has no positive fit support at {cutoff}")
    role_exposure = np.asarray(design.on_court[index].sum(axis=0)).reshape(2, size).T
    has_box = np.asarray(prep.box_history[:size], dtype=bool)
    peers = has_box[:, None] & (role_exposure > 0) & (role_exposure < PEER_EXPOSURE_LIMIT)
    peer_counts = (int(peers[:, 0].sum()), int(peers[:, 1].sum()))
    cold = cold_prior(prep.spm)
    supported = min(peer_counts) >= MIN_PEERS_PER_ROLE
    if supported:
        proxy = np.asarray([prep.priors[:size, r][peers[:, r]].mean() for r in (0, 1)])
        treated = ~has_box & ~role_exposure.any(axis=1)
    else:
        proxy = cold
        treated = np.zeros(size, dtype=bool)
    delta = np.zeros((size, 2), dtype=np.float64)
    delta[treated] = proxy - prep.priors[:size][treated]
    players = np.asarray(design.player_ids, dtype=np.int64)
    slots = np.column_stack(
        [
            treated[np.searchsorted(players, side[scored])].sum(axis=1)
            for side in (analysis.rows.offense, analysis.rows.defense)
        ]
    ).astype(np.int64)
    stage2 = base.predictions[:, 0]
    predictions = stage2.copy()
    hit = slots.sum(axis=1) > 0
    if hit.any():
        predictions[hit] += design.players[scored[hit]] @ delta.T.ravel()
    # Negative control (§5.3): possessions without a treated slot are untouched.
    if not np.array_equal(predictions[~hit], stage2[~hit]):
        raise AssertionError("the cold proxy moved an untreated possession")
    rating = as_of_ratings(
        prep,
        fit,
        design,
        {"cutoff": cutoff.isoformat(), "arm": arm.name, "spm": prep.spm.fit_id, "cold": "proxy"},
        cold=proxy,
    )
    audit = {
        **base.audit,
        "cold_proxy": {
            "supported": supported,
            "peer_counts": list(peer_counts),
            "treated_players": int(treated.sum()),
            "treated_possessions": int(hit.sum()),
            "proxy": proxy.tolist(),
            "cold": cold.tolist(),
        },
    }
    return OriginForecast(
        predictions[:, None],
        {arm.name: rating},
        base.solver,
        audit,
        extra={"treated_slots": slots, "stage2_prediction": stage2},
    )


def run_stage3(data: Path, output: Path, candidate: str, skills_manifest: str | None) -> str:
    return run_stage(
        data,
        output,
        "stage3",
        [Arm.parse(candidate)],
        skills_manifest=skills_manifest,
        fitter=proxy_origin,
    )


def score_stage3(
    data: Path,
    stage2_result: Mapping[str, Any],
    stage2: Path,
    stage2_sha256: str,
    stage3: Path,
    stage3_sha256: str,
    candidate: str,
    temp: Path,
) -> dict[str, Any]:
    """Toggle against the stage-2 candidate: negative control, paired gate, guardrails."""
    if (
        stage2_result["decision"] != "promote"
        or stage2_result["candidate"] != candidate
        or stage2_result["index_sha256"] != stage2_sha256
    ):
        raise ValueError("stage 3 runs only on the promoted stage-2 candidate of this archive")
    index2, seasons2 = load_stage2(stage2, stage2_sha256)
    index3, seasons3 = load_stage2(stage3, stage3_sha256, stage="stage3")
    if index3["arms"] != [candidate] or candidate not in index2["arms"]:
        raise ValueError("stage 3 must toggle the stage-2 candidate")
    col = index2["arms"].index(candidate)
    result: dict[str, Any] = {
        "stage": "stage3",
        "stage2_index_sha256": stage2_sha256,
        "index_sha256": stage3_sha256,
        "code_commit": index3["verification"]["protocol"]["head_commit"],
        "candidate": candidate,
    }
    pooled: dict[str, dict[str, list[Any]]] = {
        r: {k: [] for k in ("y", "toggle", "base", "game", "day")} for r in ("regular", "playoffs")
    }
    per_season, control, treated = {}, {}, {}
    for s in seasons2:
        a, b = seasons2[s], seasons3[s]
        if not all(np.array_equal(a[k], b[k]) for k in ("game", "seq", "day", "role")):
            raise ValueError(f"{s}: stage-3 keys differ from stage 2")
        if not np.array_equal(a["y"], b["y"]):
            raise ValueError(f"{s}: stage-3 outcomes differ from stage 2")
        base, toggle = a["prediction"][:, col], b["prediction"][:, 0]
        untreated = b["treated_slots"].sum(axis=1) == 0
        control[s] = {
            "untreated_possessions": int(untreated.sum()),
            "exact": bool(np.array_equal(toggle[untreated], base[untreated])),
            "stored_stage2_matches_archive": bool(np.array_equal(b["stage2_prediction"], base)),
        }
        treated[s] = {
            "treated_possessions": int((~untreated).sum()),
            "treated_slots": int(b["treated_slots"].sum()),
        }
        for role in ("regular", "playoffs"):
            m = a["role"] == role
            for k, v in (
                ("y", a["y"]),
                ("toggle", toggle),
                ("base", base),
                ("game", a["game"]),
                ("day", a["day"]),
            ):
                pooled[role][k].append(v[m])
        m = a["role"] == "regular"
        d = (toggle[m] - a["y"][m]) ** 2 - (base[m] - a["y"][m]) ** 2
        per_season[s] = float(d.mean())
    if not all(c["exact"] and c["stored_stage2_matches_archive"] for c in control.values()):
        result["negative_control"] = control
        result["decision"] = "invalid_negative_control"
        return result
    joined = {r: {k: np.concatenate(v) for k, v in p.items()} for r, p in pooled.items()}
    reg = paired(*(joined["regular"][k] for k in ("y", "toggle", "base", "game", "day")))
    play = paired(*(joined["playoffs"][k] for k in ("y", "toggle", "base", "game", "day")))

    errors, players, surrogates = {}, {}, {}
    for season in DEV_SEASONS:
        s = str(season)
        sur = build_surrogate(data, season, temp)
        path = temp / f"k0-{season}.npz"
        np.savez_compressed(path, player_id=sur["players"], target=sur["target"])
        digest = sha256_file(path)
        if digest != stage2_result["k0_surrogates"][s]["surrogate_sha256"]:
            raise ValueError(f"the {season} K0 surrogate differs from stage 2's")
        surrogates[s] = {"surrogate_sha256": digest, "cohort": int(sur["players"].size)}
        with np.load(checked_file(path, digest)) as frozen:
            cohort, target = frozen["player_id"], frozen["target"]
        opening = f"{season}-10-01"
        e2 = next(e for e in index2["seasons"][s] if e["cutoff"] == opening)
        e3 = next(e for e in index3["seasons"][s] if e["cutoff"] == opening)
        errors[s] = {
            "toggle": opening_ratings(
                stage3 / s / "opening-ratings.npz",
                e3["files"]["opening-ratings.npz"],
                candidate,
                cohort,
            )
            - target,
            "base": opening_ratings(
                stage2 / s / "opening-ratings.npz",
                e2["files"]["opening-ratings.npz"],
                candidate,
                cohort,
            )
            - target,
        }
        players[s] = cohort
    k0 = k0_guardrail(errors, players, "toggle", "base")
    checks = {
        "regular_upper_bounds_below_zero": reg["ci95_game"][1] < 0 and reg["ci95_week"][1] < 0,
        "negative_each_season": all(d < 0 for d in per_season.values()),
        "c_playoff_week_lower_bound_at_most_0.25": play["ci95_week"][0] <= PLAYOFF_HARM,
        "d_k0_player_lower_bound_at_most_0.01": k0["ci95_player"][0] <= K0_HARM,
    }
    support = [e["audit"]["cold_proxy"] for es in index3["seasons"].values() for e in es]
    result.update(
        {
            "negative_control": control,
            "treated": treated,
            "peer_support_failures": sum(not c["supported"] for c in support),
            "origins": len(support),
            "regular_vs_stage2": reg,
            "regular_vs_stage2_by_season": per_season,
            "playoffs_vs_stage2": play,
            "k0_surrogates": surrogates,
            "k0_vs_stage2": k0,
            "gate": {"checks": checks, "passed": all(checks.values())},
            "decision": "promote_toggle" if all(checks.values()) else "keep_stage2_cold_pair",
            "data_informed_departures": (
                "#218's 0.25 minimum improvement and 100-treated-games floor are dropped (§5.3)"
            ),
        }
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("data", type=Path)
    run.add_argument("output", type=Path)
    run.add_argument("candidate")
    run.add_argument("--skills-manifest", default=None)
    score = sub.add_parser("score")
    score.add_argument("data", type=Path)
    score.add_argument("stage2_result", type=Path)
    score.add_argument("stage2_result_sha256")
    score.add_argument("stage2", type=Path)
    score.add_argument("stage2_sha256")
    score.add_argument("stage3", type=Path)
    score.add_argument("stage3_sha256")
    score.add_argument("candidate")
    score.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.command == "run":
        digest = run_stage3(args.data, args.output, args.candidate, args.skills_manifest)
        print(json.dumps({"index_sha256": digest}))
        return
    if args.output.exists():
        raise FileExistsError(args.output)
    with TemporaryDirectory(prefix="bil-epm-v2-stage3-") as temp:
        record = score_stage3(
            args.data,
            read_json(checked_file(args.stage2_result, args.stage2_result_sha256)),
            args.stage2,
            args.stage2_sha256,
            args.stage3,
            args.stage3_sha256,
            args.candidate,
            Path(temp),
        )
    write_json(args.output, record)
    print(json.dumps({"decision": record["decision"]}))


if __name__ == "__main__":
    main()
