"""Emit the 2017-18 training-only split ledgers for M12 v2 (#681, parent #666).

Writes ONLY to ``<data>/processed/stint-split-v2-issue666/2017-18/`` (exclusive-create:
``build_season`` refuses an existing destination), regular-season accepted games only,
from the pinned ``issue-490-v3v2-fouls-v1`` pilot (NOT the v3r4 arm, whose archives
lack the ``shotValue`` column ``classify_v3`` needs). The split manifest written by
``build_season`` carries the pilot/row lineage pins and the SHA-256 of every emitted
parquet.-stratum is ``training_only_partial_season``; 2017 is never an eval season.

    python scripts/m12_v2_emit_2017.py --data data \
        --output data/processed/stint-split-v2-issue666 \
        --bias-out /Volumes/Mini\\ SSD/bil-m12v2-out/issue681/bias-2017.json

``--bias-out`` (optional, exclusive-create) writes the quarantined-vs-accepted
regular-season game bias check (box-score margins/totals/pace, month, home team).
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

from bil.data.stint_split import build_season
from bil.models.lebron.luck import BOX_PINS, SeasonSource, _verify

LABEL = "2017-18"
YEAR = 2017
PILOT_BUILD = "issue-490-v3v2-fouls-v1"
ROW_SET = "issue-490-v3v2-fouls-v1-rows"
PILOT_MANIFEST_SHA256 = "2cab6c95a7056dcdca0b7ccbb9385bd57649c3d7aad9b43159cc52d513ad37d8"
ROW_MANIFEST_SHA256 = "1fa6ee47ad1c8764e965e43ae73a546bb8dc0fc4ac97e77c69fceaff3e2f26a9"
COHORT = "training_only_partial_season"
OUTPUT_NAME = "stint-split-v2-issue666"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def source_2017(data: Path) -> SeasonSource:
    """The pinned v3v2 source; fails closed if either manifest pin differs on disk."""
    pilot = data / "processed" / LABEL / PILOT_BUILD / "manifest.json"
    rows = data / "processed" / LABEL / ROW_SET / "manifest.json"
    if _sha256(pilot) != PILOT_MANIFEST_SHA256:
        raise ValueError(f"{pilot} SHA-256 differs from the pinned v3v2 pilot manifest")
    if _sha256(rows) != ROW_MANIFEST_SHA256:
        raise ValueError(f"{rows} SHA-256 differs from the pinned v3v2 row manifest")
    return SeasonSource(
        YEAR, LABEL, PILOT_BUILD, PILOT_MANIFEST_SHA256, ROW_SET, ROW_MANIFEST_SHA256
    )


def _holm(pvalues: dict[str, float]) -> dict[str, float]:
    """Holm-adjusted p-values (step-down), capped at 1."""
    ordered = sorted(pvalues.items(), key=lambda kv: kv[1])
    adjusted: dict[str, float] = {}
    running = 0.0
    for rank, (name, pval) in enumerate(ordered):
        running = max(running, (len(ordered) - rank) * pval)
        adjusted[name] = min(1.0, running)
    return adjusted


def bias_check_2017(data: Path) -> dict[str, Any]:
    """Quarantined vs accepted regular games: margins, totals, pace, month, team.

    Quarantine = pilot ``game_review.accepted IS FALSE`` for regular games.
    Box scores are the SHA-pinned ``BOX_PINS[2017]`` team logs (verified on read);
    game dates/teams/finals come from the official pilot ``game`` revision.
    Pace per 48 minutes is the standard box estimate
    ``fga + 0.44*fta - oreb + tov`` averaged over the two teams.
    """
    import duckdb
    import numpy as np
    from scipy import stats

    pilot = data / "processed" / LABEL / PILOT_BUILD
    snapshot, player_sha, team_sha = BOX_PINS[YEAR]
    box_dir = data / "raw" / LABEL / snapshot
    player_path, team_path = (
        box_dir / "player_game_logs.parquet",
        box_dir / "team_game_logs.parquet",
    )
    _verify(player_path, player_sha)
    _verify(team_path, team_sha)

    con = duckdb.connect()
    con.execute("SET threads = 2")
    try:
        con.read_parquet(str(pilot / "game_review.parquet")).create_view("game_review")
        con.read_parquet(str(pilot / "game.parquet")).create_view("game")
        con.read_parquet(str(pilot / "game_stream.parquet")).create_view("game_stream")
        con.read_parquet(str(team_path)).create_view("team_logs")
        rows = con.execute(
            """
            SELECT r.game_id, r.accepted, r.reason, g.game_date,
                   g.home_team_id, g.away_team_id, g.home_final, g.away_final
            FROM game_review r
            JOIN game_stream gs ON r.game_id = gs.game_id
            JOIN game g ON (gs.game_id, gs.official_game_revision) = (g.game_id, g.revision)
            WHERE r.season_type = 'regular'
            ORDER BY r.game_id
            """
        ).fetchall()
        box = con.execute(
            """
            SELECT game_id, team_id, home, pts, min,
                   fga + 0.44 * fta - oreb + tov AS poss_est
            FROM team_logs
            """
        ).fetchall()
    finally:
        con.close()

    by_game: dict[str, dict[str, Any]] = {}
    for game_id, team_id, home, pts, minutes, poss_est in box:
        slot = by_game.setdefault(str(game_id), {})
        key = "home" if home else "away"
        if key in slot:
            raise ValueError(f"box logs duplicate {key} row for game {game_id}")
        slot[key] = {
            "team": str(team_id),
            "pts": float(pts),
            "min": float(minutes),
            "poss_est": float(poss_est),
        }

    games: list[dict[str, Any]] = []
    missing_box = 0
    for game_id, accepted, reason, game_date, home_team, away_team, home_final, away_final in rows:
        slot = by_game.get(str(game_id))
        rec: dict[str, Any] = {
            "game_id": str(game_id),
            "accepted": bool(accepted),
            "reason": None if reason is None else str(reason),
            "month": int(game_date.month),
            "home_team": str(home_team),
            "away_team": str(away_team),
        }
        if slot is None or "home" not in slot or "away" not in slot:
            missing_box += 1
            rec["box"] = None
        else:
            home_pts, away_pts = slot["home"]["pts"], slot["away"]["pts"]
            pace = np.mean([slot[s]["poss_est"] / slot[s]["min"] * 48.0 for s in ("home", "away")])
            rec["box"] = {
                "home_margin": home_pts - away_pts,
                "abs_margin": abs(home_pts - away_pts),
                "total_points": home_pts + away_pts,
                "pace48_est": float(pace),
                "home_win": bool(home_pts > away_pts),
                "official_final_agrees": bool(
                    int(home_final) == int(home_pts) and int(away_final) == int(away_pts)
                ),
            }
        games.append(rec)

    accepted = [g for g in games if g["accepted"]]
    quarantined = [g for g in games if not g["accepted"]]

    def _continuous(name: str) -> dict[str, Any]:
        a = np.array([g["box"][name] for g in accepted if g["box"]], dtype=float)
        q = np.array([g["box"][name] for g in quarantined if g["box"]], dtype=float)
        test = stats.ttest_ind(q, a, equal_var=False)
        mw = stats.mannwhitneyu(q, a, alternative="two-sided")
        se = float(np.sqrt(q.var(ddof=1) / len(q) + a.var(ddof=1) / len(a)))
        diff = float(q.mean() - a.mean())
        return {
            "accepted_mean": float(a.mean()),
            "quarantined_mean": float(q.mean()),
            "difference_q_minus_a": diff,
            "welch_95ci": [diff - 1.96 * se, diff + 1.96 * se],
            "welch_p": float(test.pvalue),
            "mannwhitney_p": float(mw.pvalue),
            "n_accepted": int(len(a)),
            "n_quarantined": int(len(q)),
        }

    def _binary(name: str) -> dict[str, Any]:
        a = np.array([g["box"][name] for g in accepted if g["box"]], dtype=bool)
        q = np.array([g["box"][name] for g in quarantined if g["box"]], dtype=bool)
        table = np.array([[q.sum(), (~q).sum()], [a.sum(), (~a).sum()]])
        chi2 = stats.chi2_contingency(table, correction=False)
        return {
            "accepted_rate": float(a.mean()),
            "quarantined_rate": float(q.mean()),
            "difference_q_minus_a": float(q.mean() - a.mean()),
            "chi2_p": float(chi2.pvalue),
            "n_accepted": int(len(a)),
            "n_quarantined": int(len(q)),
        }

    def _table(key: str) -> tuple[list[list[int]], dict[str, dict[str, int]]]:
        labels = sorted({str(g[key]) for g in games})
        counts: dict[str, dict[str, int]] = {
            lab: {
                "accepted": sum(1 for g in accepted if str(g[key]) == lab),
                "quarantined": sum(1 for g in quarantined if str(g[key]) == lab),
            }
            for lab in labels
        }
        table = [[counts[lab]["quarantined"], counts[lab]["accepted"]] for lab in labels]
        return table, counts

    month_table, month_counts = _table("month")
    month_chi2 = stats.chi2_contingency(np.array(month_table), correction=False)
    team_table, team_counts = _table("home_team")
    team_chi2 = stats.chi2_contingency(np.array(team_table), correction=False)
    team_rates = {
        lab: {
            **counts,
            "quarantine_rate": counts["quarantined"]
            / max(1, counts["quarantined"] + counts["accepted"]),
        }
        for lab, counts in team_counts.items()
    }
    continuous = {
        name: _continuous(name)
        for name in ("home_margin", "abs_margin", "total_points", "pace48_est")
    }
    home_win = _binary("home_win")
    pvalues = {name: vals["welch_p"] for name, vals in continuous.items()}
    pvalues["home_win"] = home_win["chi2_p"]
    return {
        "season": LABEL,
        "stratum": COHORT,
        "games_regular_total": len(games),
        "games_accepted": len(accepted),
        "games_quarantined": len(quarantined),
        "quarantine_reasons": dict(sorted(Counter(g["reason"] for g in quarantined).items())),
        "games_missing_box": missing_box,
        "box_snapshot": snapshot,
        "continuous_quarantined_minus_accepted": continuous,
        "home_win": home_win,
        "month_chi2_p": float(month_chi2.pvalue),
        "month_counts": month_counts,
        "home_team_chi2_p": float(team_chi2.pvalue),
        "home_team_counts": team_rates,
        "holm_adjusted_p": _holm(pvalues),
        "note": (
            "Nominal two-sided tests (Welch t / Mann-Whitney / chi-square) plus Holm "
            "adjustment over the five primary comparisons. Pace is a box-score estimate, "
            "not a count of pilot possessions. Team association uses home team only "
            "(one row per game); away-team involvement is descriptive in the pilot."
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/processed/stint-split-v2-issue666"),
        help="must be the stint-split-v2-issue666 directory (its 2017-18 child is written)",
    )
    parser.add_argument("--bias-out", type=Path, default=None)
    args = parser.parse_args()

    if args.output.name != OUTPUT_NAME:
        raise SystemExit(f"--output must end with {OUTPUT_NAME}; got {args.output}")
    destination = args.output / LABEL
    if destination.exists():
        raise SystemExit(f"refusing to overwrite existing {destination}")
    source = source_2017(args.data)
    receipt = build_season(source, args.data, args.output, season_types=("regular",), cohort=COHORT)
    print(json.dumps(receipt, indent=2))
    if args.bias_out is not None:
        report = bias_check_2017(args.data)
        with args.bias_out.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(report, indent=2) + "\n")
        print(f"bias check written to {args.bias_out}")


if __name__ == "__main__":
    main()
