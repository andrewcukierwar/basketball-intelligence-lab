"""Diagnostic rebuild of descriptive `bpm2` with box-estimated possessions (#433).

Usage:
    uv run python scripts/bpm_possession_variant.py DATA_ROOT OUT_DIR --seasons 2003 ... 2025

This rebuilds the `bpm2` arm at the season (descriptive) clock with the frozen `bpm-rating-v4`
SQL. Only the possession columns change. The NBA `poss` columns of the pinned box logs are
replaced by Basketball-Reference's box estimate (Documented, B-Ref glossary):

    Poss = 0.5 * (FGA + 0.4 FTA - 1.07 * ORB / (ORB + Opp DRB) * (FGA - FG) + TOV
                  + the same for the opponent)

computed per game. Player on-court possessions are Poss x MP / (team MP / 5). The team target,
per-100 rates, shares and stint weights all use the estimate. B stays the pinned `pts-fit`
value, and the L-bar lead input (PBP) is unchanged.

The output is a private scratch build in the same file layout as `bpm-rating-v4`, so
`scripts/bpm_manual_audit.py` can read it. It is an agreement diagnostic only: published values
never select or tune the possession definition, B or any arm. `bil.models.bpm.rating` is
imported and never edited, so the binding freeze (`bpm-freeze-v3` since #505) stays intact.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

import duckdb

from bil.models.bpm import rating
from bil.models.bpm.spec import ARMS
from bil.models.lebron.luck import _box_paths

BPM2 = tuple(a for a in ARMS if a.name == "bpm2")
REGULAR = "substr(lpad(game_id::VARCHAR, 10, '0'), 1, 3) = '002'"

# Per-game estimate, identical for both teams in a game; team MP is the logs' per-slot minutes.
ESTIMATE_SQL = """
CREATE OR REPLACE TEMP TABLE est AS
WITH t AS (
  SELECT lpad(game_id::VARCHAR, 10, '0') AS g, team_id::BIGINT AS team,
    opp_team_id::BIGINT AS opp, fga::DOUBLE fga, fgm::DOUBLE fgm, fta::DOUBLE fta,
    oreb::DOUBLE orb, dreb::DOUBLE drb, tov::DOUBLE tov, min::DOUBLE tm_min
  FROM read_parquet({team_box}) WHERE {regular}
), side AS (
  SELECT a.g, a.team, a.tm_min,
    a.fga + 0.4 * a.fta - 1.07 * a.orb / nullif(a.orb + b.drb, 0) * (a.fga - a.fgm) + a.tov AS p
  FROM t a JOIN t b ON a.g = b.g AND b.team = a.opp
)
SELECT s.g, s.team, s.tm_min, 0.5 * (s.p + o.p) AS poss
FROM side s JOIN side o ON o.g = s.g AND o.team <> s.team;
UPDATE tg SET poss = e.poss, opp_poss = e.poss FROM est e WHERE e.g = tg.g AND e.team = tg.team;
UPDATE bd SET poss = e.poss * bd.min / e.tm_min FROM est e WHERE e.g = bd.g AND e.team = bd.team;
"""


def build(data_root: Path, out: Path, seasons: list[int]) -> dict[str, object]:
    if out.exists():
        raise FileExistsError(f"{out} exists; each build uses a new output directory")
    digests: dict[str, str] = {}
    b_fit = rating.fit_baseline(data_root, digests)
    sources = {s.year: s for s in rating.season_sources()}
    staging = out.with_name(out.name + ".partial")
    staging.mkdir(parents=True)
    (staging / "duckdb-temp").mkdir()
    db = duckdb.connect(str(staging / "work.duckdb"))
    db.execute(f"SET temp_directory = '{staging / 'duckdb-temp'}'")
    db.execute("SET memory_limit = '6GB'")
    db.execute(rating.GLOBAL_SQL)
    files: dict[str, str] = {}
    unmatched: dict[str, int] = {}
    for year in seasons:
        player_box, team_box = _box_paths(data_root / "raw", year)
        quoted = (rating._quote(str(player_box)), rating._quote(str(team_box)))
        db.execute(rating.BOX_SQL.format(player_box=quoted[0], team_box=quoted[1]))
        db.execute(ESTIMATE_SQL.format(team_box=quoted[1], regular=REGULAR))
        unmatched[str(year)] = int(
            db.execute(
                "SELECT count(*) FROM bd LEFT JOIN est e ON e.g = bd.g AND e.team = bd.team "
                "WHERE e.g IS NULL"
            ).fetchall()[0][0]
        )
        source = sources.get(year)
        if source is None:
            rating.load_lead(db, None, None, None)
        else:
            model_row = rating._model_row(data_root, source, digests)
            possession, score = rating._pilot_tables(data_root, source, digests)
            rating.load_lead(db, possession, score, model_row)
        roster = rating.roster_path(data_root, year, "season")
        rating.load_roster(db, roster if roster.exists() else None)
        db.execute(
            f"CREATE OR REPLACE TEMP TABLE cutoffs AS SELECT DATE '{rating.DESCRIPTIVE}' AS cutoff"
        )
        info = rating.run_clock(db, year, "season", b_fit, arms=BPM2)
        worst = max(info["invariant_violation"].values(), default=0.0)
        if worst > rating.INVARIANT_TOL:
            raise ValueError(f"{year}: team invariant violated by {worst}")
        rating.check_complete(db, "season", arms=BPM2)
        name, digest = rating._write(db, staging, year, "season")
        files[name] = digest
        name, digest = rating._write_stint(db, staging, year, "season")
        files[name] = digest
        print("built", year, flush=True)
    db.close()
    (staging / "work.duckdb").unlink()
    (staging / "duckdb-temp").rmdir()
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
        cwd=Path(__file__).resolve().parent,
    ).stdout.strip()
    manifest = {
        "contract": "bpm-possession-variant-issue-433-v1",
        "base_contract": rating.CONTRACT,
        "possessions": "B-Ref box estimate per game; player = Poss x MP / team MP (per slot)",
        "b_fit": b_fit,
        "arms": ["bpm2"],
        "clock": "season",
        "seasons": seasons,
        "player_rows_without_estimate": unmatched,
        "git_commit": commit,
        "outputs": files,
    }
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    staging.rename(out)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data_root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--seasons", type=int, nargs="+", required=True)
    args = parser.parse_args()
    build(args.data_root, args.out, sorted(args.seasons))


if __name__ == "__main__":
    main()
