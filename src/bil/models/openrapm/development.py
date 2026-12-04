"""Pre-2023 OpenRAPM box-prior adapter for a retrospective raw-points development build."""

from __future__ import annotations

import argparse
import importlib
import json
import math
import resource
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType
from typing import Any

import duckdb
import numpy as np

from bil.data.pilot_sources import sha256_file
from bil.features.box import COUNT_FIELDS, Appearance
from bil.models.openrapm import UPSTREAM_REVISION
from bil.models.openrapm.coverage import _pinned_table
from bil.models.rapm.multiseason import SeasonLoad, load_season
from bil.models.spm_build import checked_logs

DEVELOPMENT_SEASONS = (2018, 2019, 2020, 2021, 2022)
FEATURE_SET = "hustle_no_three_pct_self_creation"
ROSTER_MANIFEST_SHA256 = "e520603f540cfa53aead812abb0f2fc94cef70e23f8617db4a403762e4299164"


def _source(upstream: Path) -> dict[str, ModuleType]:
    root = upstream.resolve()
    revision = subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "HEAD"], text=True
    ).strip()
    tracked = subprocess.check_output(
        ["git", "-C", str(root), "status", "--porcelain", "--", "src/openrapm", "params"], text=True
    )
    if revision != UPSTREAM_REVISION or tracked:
        raise ValueError(
            "OpenRAPM requires a clean source and parameter tree at the pinned revision"
        )
    sys.path.insert(0, str(root / "src"))
    modules = {}
    for name in (
        "pandas",
        "openrapm.design",
        "openrapm.rapm",
        "openrapm.settings",
        "openrapm.box_rates",
        "openrapm.box_prior",
        "openrapm.features",
    ):
        module = importlib.import_module(name)
        if name.startswith("openrapm.") and not Path(
            module.__file__ or ""
        ).resolve().is_relative_to(root):
            raise ValueError(f"{name} loaded outside the pinned checkout")
        modules[name.rsplit(".", 1)[-1]] = module
    return modules


def _box_record(row: Appearance, season: int) -> dict[str, Any]:
    record: dict[str, Any] = {
        "game_id": row.game_id,
        "player_id": int(row.player_id),
        "season": season,
        "phase": "RS" if row.season_type == "regular" else "PO",
    }
    for name in (
        "fgm",
        "fga",
        "fg3m",
        "fg3a",
        "ftm",
        "fta",
        "oreb",
        "dreb",
        "ast",
        "tov",
        "stl",
        "blk",
        "pf",
    ):
        if getattr(row, name) is None:
            raise ValueError(f"Missing box component {name} for {row.key}")
    fg, attempts, threes, three_attempts, ft, ft_attempts = (
        int(getattr(row, name)) for name in ("fgm", "fga", "fg3m", "fg3a", "ftm", "fta")
    )
    record.update(
        fg3m=threes,
        fg3_miss=three_attempts - threes,
        fg2m=fg - threes,
        fg2_miss=attempts - three_attempts - fg + threes,
        ftm=ft,
        ft_miss=ft_attempts - ft,
        orb=row.oreb,
        drb=row.dreb,
    )
    record.update(
        {
            name: getattr(row, name)
            for name in COUNT_FIELDS
            if name in {"ast", "tov", "stl", "blk", "pf"}
        }
    )
    return record


def _adapt(
    loaded: SeasonLoad, boxes: list[Appearance], mods: dict[str, ModuleType]
) -> tuple[Any, Any]:
    """Map one admitted possession to an upstream stint-side row in the raw-points arm."""
    data = loaded.data
    season = loaded.season + 1
    phase = np.where(data["season_type"] == "playoffs", "PO", "RS")
    game = np.asarray(data["game_id"]).astype(str)
    home_offense = np.asarray(data["offense_home"], dtype=bool)
    margin = data["home_before"] - data["away_before"]
    period = np.asarray(data["period"])
    elapsed = np.asarray(data["elapsed_before_ms"])
    late_q4 = (period == 4) & (elapsed >= 42 * 60_000)
    garbage = ((period == 4) & (np.abs(margin) >= 20)) | (late_q4 & (np.abs(margin) >= 15))
    columns = {
        "game_id": game,
        "season": season,
        "phase": phase,
        "game_date": data["game_date"],
        "series_id": np.where(phase == "PO", game, ""),
        "period": period,
        "poss_h": home_offense.astype(float),
        "poss_a": (~home_offense).astype(float),
        "pts_h": np.where(home_offense, data["model_points"], 0.0),
        "pts_a": np.where(home_offense, 0.0, data["model_points"]),
        "margin_h": margin,
        "frac_rem": np.maximum(0.0, 1 - elapsed / (48 * 60_000)),
        "is_gt": garbage,
        "neutral": data["neutral"],
    }
    # The raw-points pilot's playoff groups do not enter fitting; a game is the only
    # defensible group without a reconciled series identifier.
    for i in range(1, 6):
        columns[f"h{i}"] = np.where(home_offense, data[f"o{i}"], data[f"d{i}"])
        columns[f"a{i}"] = np.where(home_offense, data[f"d{i}"], data[f"o{i}"])
    pd = mods["pandas"]
    stints = pd.DataFrame(columns)
    known = set(game.tolist())
    matched = [row for row in boxes if row.game_id in known]
    if {row.game_id for row in matched} != known:
        raise ValueError("Canonical possession games lack a box parent")
    box = pd.DataFrame([_box_record(row, season) for row in matched])
    return stints, box


def _body(raw: Path, season: int) -> Any:
    src = raw / f"player-identity-2026-11-29/sportsdataverse-rosters/rosters_{season}.parquet"
    manifest = src.parents[1] / "manifest.json"
    if sha256_file(manifest) != ROSTER_MANIFEST_SHA256:
        raise ValueError(f"Unexpected roster manifest revision at {manifest}")
    assets = json.loads(manifest.read_text())["assets"]
    pin = next(item for item in assets if item["path"] == str(src.relative_to(manifest.parent)))
    if sha256_file(src) != pin["sha256"]:
        raise ValueError(f"Unexpected roster revision at {src}")
    with duckdb.connect() as db:
        return (
            db.execute(
                """
            SELECT player_id, median(CAST(split_part(height,'-',1) AS INTEGER) * 12
                    + CAST(split_part(height,'-',2) AS INTEGER)) AS height_in,
                median(try_cast(weight AS DOUBLE)) AS weight_lb
            FROM read_parquet(?)
            WHERE player_id IS NOT NULL AND regexp_full_match(height, '[5-7]-[0-9]+')
            GROUP BY player_id
            """,
                [str(src)],
            )
            .fetchdf()
            .set_index("player_id")
        )


def _starting_lineups(loaded: SeasonLoad, processed: Path) -> list[tuple[Any, ...]]:
    pilot = processed / loaded.pin.label / loaded.pin.pilot_build
    stints_path = _pinned_table(pilot, loaded.pin.pilot_manifest_sha256, "stint.parquet")
    lineups_path = _pinned_table(pilot, loaded.pin.pilot_manifest_sha256, "lineup.parquet")
    with duckdb.connect() as db:
        return db.execute(
            """SELECT s.game_id, s.stream_revision, l.team_id, l.player_ids
            FROM read_parquet(?) s JOIN read_parquet(?) l
              ON s.game_id=l.game_id AND s.stream_revision=l.stream_revision
              AND l.lineup_id IN (s.home_lineup_id,s.away_lineup_id)
            WHERE s.period=1 AND s.start_elapsed_ms=0 AND s.stint_seq=1""",
            [str(stints_path), str(lineups_path)],
        ).fetchall()


def _roles(
    loaded: SeasonLoad,
    boxes: list[Appearance],
    prefix_games: set[str],
    processed: Path,
    pd: ModuleType,
    starting_lineups: list[tuple[Any, ...]] | None = None,
) -> Any:
    data = loaded.data
    keep = np.isin(data["game_id"], list(prefix_games))
    opponents = {(a.game_id, a.team_id): a.opp_team_id for a in boxes}
    offense_ids = data["offense_team_id"][keep]
    defense_ids = [
        opponents[str(gid), str(team)]
        for gid, team in zip(data["game_id"][keep], offense_ids, strict=True)
    ]
    player_team = {
        side: pd.DataFrame(
            {
                "player_id": np.column_stack(
                    [data[f"{side}{i}"][keep] for i in range(1, 6)]
                ).ravel(),
                "team": np.repeat(team_ids, 5),
            }
        )
        for side, team_ids in (("o", offense_ids), ("d", defense_ids))
    }
    playing = pd.concat(list(player_team.values()), ignore_index=True)
    totals = playing.groupby("team").size() / 5
    by_team = playing.groupby(["player_id", "team"]).size().reset_index(name="poss")
    by_team["team_total"] = by_team.team.map(totals)
    share = (
        by_team.groupby("player_id").poss.sum() / by_team.groupby("player_id").team_total.mean()
    ).clip(upper=0.9)
    lineups = _starting_lineups(loaded, processed) if starting_lineups is None else starting_lineups
    revisions = dict(zip(data["game_id"][keep], data["stream_revision"][keep], strict=True))
    starting = {
        (gid, str(team)): frozenset(ids)
        for gid, revision, team, ids in lineups
        if revisions.get(gid) == revision
    }
    stamped = [
        (int(a.player_id), a.player_id in starting[(a.game_id, a.team_id)])
        for a in boxes
        if a.minutes_ms > 0 and (a.game_id, a.team_id) in starting
    ]
    starts = (
        pd.DataFrame(stamped, columns=["player_id", "started"]).groupby("player_id").started.mean()
    )
    return pd.DataFrame({"team_possession_share": share, "games_started_share": starts})


def _pieces(stints: Any, box: Any, mods: dict[str, ModuleType]) -> list[Any]:
    d = mods["design"]
    return [
        d.piece_from_frames(rs, box[box.phase == phase], int(rs.season.iloc[0]), phase, d.FEATURES)
        for phase, rs in stints.groupby("phase", sort=False)
        if len(rs)
    ]


def _panel(
    rated: Any,
    raw: Path,
    loaded: SeasonLoad,
    boxes: list[Appearance],
    prefix: set[str],
    processed: Path,
    share: float,
    mods: dict[str, ModuleType],
    *,
    starting_lineups: list[tuple[Any, ...]] | None = None,
    roster: Any = None,
) -> dict[str, Any]:
    f, b = mods["features"], mods["box_rates"]
    rates = b.box_rates(
        rated, pad_target="poss_conditional", pad_k_around="target", pad_bin_target="league"
    )
    pd = mods["pandas"]
    roles = _roles(loaded, boxes, prefix, processed, pd, starting_lineups)
    body = _body(raw, loaded.season + 1) if roster is None else roster
    body = body.reindex(roles.index).fillna(body.median())
    panel = {}
    for side in ("O", "D"):
        names = f.FEATURE_SETS[FEATURE_SET][side]
        base = b.rate_table(rates, side, f.BOX_RATES)
        base["player_id"] = rated.spec.players.player_id.to_numpy()
        base["season"] = loaded.season + 1
        base["possessions"] = (rates.offence if side == "O" else rates.defence).possessions
        base = base.set_index("player_id").join(roles).join(body).reset_index()
        for name in names:
            if name.endswith("_vs_league_avg"):
                base[name] = np.nan
        base = f.add_features(base, names).assign(season_share=share)
        if not set(names) <= set(base.columns):
            raise ValueError(f"Missing upstream inputs for {side}")
        panel[side] = base[base.possessions > 0]
    return panel


def _assert_bags(model: Any, train: Any) -> None:
    """Verify the upstream bag's actual bootstrap isolation against this exact row order."""
    original = train.index.unique().to_numpy()
    for draw, bag in enumerate(model.members):
        bag_players = set(np.random.default_rng([draw, 1093]).choice(original, size=original.size))
        fold_players = set().union(*bag.held_out_players)
        if bag_players != fold_players or sum(map(len, bag.held_out_players)) != len(fold_players):
            raise ValueError(f"bag {draw} has overlapping or misplaced held-out players")


def run(data: Path, upstream: Path, output: Path, *, held_back: bool = False) -> dict[str, Any]:
    """Exercise the upstream padding, LOO label and booster stages before the outer window."""
    start = time.perf_counter()
    mods = _source(upstream)
    pd, r, b, f = (mods[k] for k in ("pandas", "rapm", "box_prior", "features"))
    settings = mods["settings"]
    box_cfg = settings.PriorSettings()
    params_file = upstream / box_cfg.booster_file
    params = json.loads(params_file.read_text())
    raw, processed = data / "raw", data / "processed"
    labels = r.SeasonSums(min_possessions=100)
    panels: dict[str, list[Any]] = {"O": [], "D": []}
    prefixes: dict[str, list[Any]] = {"O": [], "D": []}
    rated: dict[str, Any] = {}
    input_pins = {}
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="bil-openrapm-") as tmp:
        for s in DEVELOPMENT_SEASONS:
            print(f"Building season {s + 1}", flush=True)
            loaded = load_season(
                processed, s, DEVELOPMENT_SEASONS, Path(tmp), include_stream_revision=True
            )
            boxes, box_profile = checked_logs(raw, s)
            roster = (
                raw / f"player-identity-2026-11-29/sportsdataverse-rosters/rosters_{s + 1}.parquet"
            )
            pilot = processed / loaded.pin.label / loaded.pin.pilot_build
            input_pins[str(s + 1)] = {
                "row_manifest_sha256": loaded.pin.row_manifest_sha256,
                "pilot_manifest_sha256": loaded.pin.pilot_manifest_sha256,
                "box": box_profile,
                "roster_manifest_sha256": ROSTER_MANIFEST_SHA256,
                "roster_sha256": sha256_file(roster),
                "lineup_sha256": sha256_file(pilot / "lineup.parquet"),
                "stint_sha256": sha256_file(pilot / "stint.parquet"),
            }
            stints, box = _adapt(loaded, boxes, mods)
            assembled = mods["design"].assemble(
                _pieces(stints, box, mods), {"player_unit": "player"}
            )
            full = _panel(assembled, raw, loaded, boxes, set(stints.game_id), processed, 1.0, mods)
            if s == DEVELOPMENT_SEASONS[-1]:
                rated = full
                continue
            labels.add(s + 1, assembled)
            for side, value in full.items():
                panels[side].append(value)
            reg = stints[stints.phase == "RS"][["game_id", "game_date"]].drop_duplicates()
            reg = reg.sort_values(["game_date", "game_id"])
            for share in (0.25, 0.5, 0.75):
                boundary = reg.game_date.iloc[math.ceil(len(reg) * share) - 1]
                games = set(reg.loc[reg.game_date <= boundary, "game_id"])
                played = stints[stints.game_id.isin(games)]
                sliced = mods["design"].assemble(
                    _pieces(played, box[box.game_id.isin(games)], mods), {"player_unit": "player"}
                )
                arrays = _panel(
                    sliced, raw, loaded, boxes, games, processed, len(games) / len(reg), mods
                )
                for side, value in arrays.items():
                    prefixes[side].append(value.assign(share=share))

    targets = labels.ratings(penalties=(40000, 40000, 0))
    results = {}
    models = {}
    for side, column in (("O", "offense"), ("D", "defense")):
        stats = f.FEATURE_SETS[FEATURE_SET][side]
        inputs = [*stats, *f.ROW_FEATURES]
        label = r.unshrink(targets, column, 40000) if side == "D" else targets
        train = b.training_rows(
            label,
            pd.concat(panels[side], ignore_index=True),
            column,
            stats,
            part_seasons=pd.concat(prefixes[side], ignore_index=True),
        )
        model = b.fit_prior(train, inputs, params[side]["params"], n_folds=5, bags=10)
        _assert_bags(model, train)
        models[side] = model
        table = b.rated_rows(rated[side], stats)
        prediction = np.asarray(b.predict(model, table))
        if not np.isfinite(prediction).all():
            raise ValueError(f"Invalid {side} prior")
        table["box_prior"] = prediction if side == "O" else -prediction
        artifact = output / f"development-{side}.parquet"
        with duckdb.connect() as db:
            db.register("prior_output", table[["season", "player_id", *inputs, "box_prior"]])
            db.execute("COPY prior_output TO ? (FORMAT PARQUET)", [str(artifact)])
        results[side] = {
            "training_rows": len(train),
            "training_players": train.index.nunique(),
            "boosters_with_feature_splits": sum(
                bool(booster.booster_.feature_importance(importance_type="split").any())
                for bag in model.members
                for booster in (bag.full, *bag.fold_models)
            ),
            "rated_players": len(table),
            "feature_missing": {n: int(table[n].isna().sum()) for n in inputs},
            "artifact_sha256": sha256_file(artifact),
        }
    calibration_pin = None
    if held_back:
        from bil.models.openrapm import held_back as holdback

        calibration = holdback.calibrate(
            data, output, loaded, boxes, stints, box, assembled, models, mods
        )
        path = output / "held-back.json"
        path.write_text(json.dumps(calibration, indent=2, allow_nan=False) + "\n")
        calibration_pin = {
            "artifact_sha256": sha256_file(path),
            "calibrator_sha256": sha256_file(Path(holdback.__file__)),
        }
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    receipt = {
        "mode": "retrospective-development-raw-points",
        "upstream_revision": UPSTREAM_REVISION,
        "booster_params_sha256": sha256_file(params_file),
        "adapter_sha256": sha256_file(Path(__file__)),
        "training_end_years": [s + 1 for s in DEVELOPMENT_SEASONS[:-1]],
        "rated_end_year": DEVELOPMENT_SEASONS[-1] + 1,
        "inputs": input_pins,
        "sides": results,
        "seconds": round(time.perf_counter() - start, 3),
        "peak_rss_mib": round(rss / (1024**2 if sys.platform == "darwin" else 1024), 3),
    }
    if calibration_pin is not None:
        receipt["held_back"] = calibration_pin
    (output / "manifest.json").write_text(json.dumps(receipt, indent=2) + "\n")
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--held-back", action="store_true")
    args = parser.parse_args()
    print(
        json.dumps(run(args.data, args.upstream, args.output, held_back=args.held_back), indent=2)
    )


if __name__ == "__main__":
    main()
