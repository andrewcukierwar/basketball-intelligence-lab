"""Hoop Impact Bench and closing-line totals for the site (#895)."""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from bil.data import market_eval_season as stored
from bil.evaluation import track_market
from bil.live import run
from bil.site import build, impact_bench, record

NOW = datetime(2026, 12, 23, 17, tzinfo=UTC)
TEAMS = ("AAA", "BBB", "CCC", "DDD")


def table(rows: list[dict[str, Any]]) -> bytes:
    out = io.StringIO()
    writer = csv.DictWriter(out, list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


def hib() -> dict[str, bytes]:
    """A small copy of HIB's files whose reference row was scored by this code."""
    rng = np.random.default_rng(3)
    games, minutes = [], []
    for i in range(36):
        home, away = (TEAMS[k] for k in rng.permutation(4)[:2])
        home = TEAMS[i % 4] if TEAMS[i % 4] != away else home
        games.append({"season": "2026-27", "game_id": f"{i:010d}", "date": f"2026-11-{1 + i // 2:02d}",
                      "home": home, "away": away, "home_pts": 100 + int(rng.integers(0, 20)),
                      "away_pts": 105, "neutral": 0})  # fmt: skip
        for team in (home, away):
            for p in range(6):
                minutes.append({"season": "2026-27", "game_id": f"{i:010d}", "team": team,
                                "nba_id": 10 * TEAMS.index(team) + p, "min": 20 + p})  # fmt: skip
    ratings = [{"season": "2026-27", "nba_id": 10 * t + p, "rating": t - 1.5 + p / 10}
               for t in range(4) for p in range(5)]  # fmt: skip
    files = {impact_bench.GAMES: table(games), impact_bench.MINUTES: table(minutes),
             impact_bench.RAPM: table(ratings)}  # fmt: skip
    for path in impact_bench.BOARDS.values():
        files[path.replace(".json", "_games.csv")] = table(games)
    # the per-game file: each side's rating by minutes, on a line through all games
    rated = {(r["nba_id"]): r["rating"] for r in ratings}
    weight = np.arange(20.0, 26.0)
    side = {t: 5 * float(weight @ [rated.get(10 * i + p, -2.0) for p in range(6)]) / weight.sum()
            for i, t in enumerate(TEAMS)}  # fmt: skip
    gap = np.array([side[g["home"]] - side[g["away"]] for g in games])
    slope, base = np.polyfit(gap, [g["home_pts"] - 105.0 for g in games], 1)
    files[impact_bench.PER_GAME] = table([
        {**g, "rapm_last_season": round(base + slope * x, 2), "consensus": 1.0, "epm": 2.0}
        for g, x in zip(games, gap.tolist(), strict=True)
    ])  # fmt: skip
    return files


def store(folder: Path, files: dict[str, bytes]) -> None:
    for name, body in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(body)


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes]:
    files = hib()
    store(tmp_path / "first", files)
    s = impact_bench.Season.read(tmp_path / "first", "daily")
    rated = {10 * t + p: t - 1.5 + p / 10 for t in range(4) for p in range(5)}
    made = impact_bench.score(s, np.array([rated.get(int(p), -2.0) for p in s.player]))
    published = {
        "season": "2026-27", "harness_sha256": impact_bench.HARNESS, "games": 36,
        "rules": {"min_minutes": 0.0, "replacement": -2.0}, "first_game": "2026-11-01",
        "scored_through": "2026-11-18", "updated_utc": "2026-12-23T15:00:00+00:00", "metrics": [],
        "reference": [{"id": "rapm_last_season", "name": "RAPM", "description": "", **made}],
    }  # fmt: skip
    monkeypatch.setattr(impact_bench, "OPENING", "2026-11-01")
    return files | {p: json.dumps({**published, "board": impact_bench.NAMES[k], "view": "full"}).encode()
                    for k, p in impact_bench.BOARDS.items()}  # fmt: skip


def test_team_ratings_weigh_players_by_minutes(tmp_path: Path) -> None:
    store(tmp_path, hib())
    s = impact_bench.Season.read(tmp_path, "daily")
    flat = impact_bench.score(s, np.full(len(s.player), 1.2))
    assert flat["offset"] == pytest.approx(6.0)  # five players of 1.2
    assert flat["tests"]["margin_r2"]["value"] == 0  # the same for every team explains nothing
    strong = impact_bench.score(s, np.where(s.team == 0, 1.2, 0.0))
    shifted = impact_bench.score(s, np.where(s.team == 0, 2.2, 1.0))
    assert strong["tests"]["net_rmse"] != shifted["tests"]["net_rmse"]
    assert strong["tests"]["net_rmse_centered"] == shifted["tests"]["net_rmse_centered"]


def test_a_row_needs_hibs_own_numbers_and_ratings_for_every_day(bench: dict[str, bytes], tmp_path: Path) -> None:  # noqa: E501  # fmt: skip
    folder = tmp_path / "hib"
    store(folder, bench)
    days = {f"2026-11-{d:02d}" for d in range(1, 19)}
    ratings = {(d, 10 * t + p): float(t) for d in days for t in range(4) for p in range(3)}
    made = impact_bench.board(folder, "daily", ratings)
    assert made["why"] is None and made["jalen"]["coverage"] == pytest.approx(63 / 135, abs=1e-4)
    fixed = impact_bench.board(folder, "preseason", {k: v for k, v in ratings.items() if k[0] == "2026-11-01"})  # noqa: E501  # fmt: skip
    assert fixed["jalen"] == made["jalen"]  # these ratings never change
    late = {k: v for k, v in ratings.items() if k[0] != "2026-11-18"}
    assert "no ratings for 2026-11-18" in impact_bench.board(folder, "daily", late)["why"]
    path = folder / impact_bench.BOARDS["daily"]
    published = json.loads(path.read_text())
    published["reference"][0]["tests"]["net_rmse"]["interval"][1] += 0.001
    path.write_text(json.dumps(published))
    refused = impact_bench.board(folder, "daily", ratings)
    assert refused["jalen"] is None and "own numbers" in refused["why"]
    path.write_text(json.dumps({**published, "games": 37}))
    assert "different updates" in impact_bench.board(folder, "daily", ratings)["why"]
    path.write_text(json.dumps({**published, "harness_sha256": "new"}))
    with pytest.raises(impact_bench.BenchError):
        impact_bench.board(folder, "daily", ratings)


def test_ratings_from_after_a_game_never_score_it(bench: dict[str, bytes], tmp_path: Path) -> None:
    ratings = {(f"2026-11-{d:02d}", p): p / 10 for d in range(1, 19) for p in range(40)}
    late = {k: v for k, v in ratings.items() if k[0] != "2026-11-01"}
    moved = bench[impact_bench.GAMES].replace(b"2026-11-03", b"2026-11-04")
    store(tmp_path, bench)
    # without ratings from before opening night, the next day's do not stand in for them
    assert "no ratings for 2026-11-01" in impact_bench.board(tmp_path, "preseason", late)["why"]
    store(tmp_path, {impact_bench.GAMES: moved})
    refused = impact_bench.board(tmp_path, "daily", ratings)
    assert refused["jalen"] is None and "disagree on a game" in refused["why"]
    daily, preseason = impact_bench.BOARDS.values()
    store(tmp_path, {**bench, daily: bench[preseason]})
    with pytest.raises(impact_bench.BenchError, match="another board"):
        impact_bench.board(tmp_path, "daily", ratings)


def test_a_failed_fetch_keeps_the_last_copy(bench: dict[str, bytes], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: E501  # fmt: skip
    asked: list[str] = []

    def get(url: str) -> bytes:
        asked.append(url)
        return bench[url.removeprefix(impact_bench.SITE)]

    def down(url: str) -> bytes:
        if len(asked) > 2:
            raise OSError("no route")
        return get(url)

    edition = type("E", (), {
        "open": classmethod(lambda cls, root: cls()), "manifest": {"model": "m"}, "export": tmp_path,
    })  # fmt: skip
    (tmp_path / "manifest.json").write_text("{}")
    monkeypatch.setattr(
        impact_bench, "with_pregame", lambda e, folder: impact_bench.expected(folder, ratings)
    )
    monkeypatch.setattr(impact_bench, "Edition", edition)
    ratings = {(f"2026-11-{d:02d}", p): p / 10 for d in range(1, 19) for p in range(40)}
    monkeypatch.setattr(impact_bench, "morning_ratings", lambda e: ratings)
    with pytest.raises(OSError):  # nothing to fall back on
        impact_bench.make(tmp_path, NOW, lambda url: (_ for _ in ()).throw(OSError("down")))
    first = impact_bench.make(tmp_path, NOW, get)
    assert first["margins"]["season"]["games"] == first["boards"]["daily"]["games"]
    assert first["boards"]["daily"]["jalen"] and len(asked) == len(impact_bench.FILES)
    impact_bench.make(tmp_path, NOW + timedelta(hours=1), get)
    assert len(asked) == len(impact_bench.FILES)  # still fresh
    asked.clear()
    later = impact_bench.make(tmp_path, NOW + timedelta(hours=9), down)
    assert later["fetch_failed"] == "no route" and later["boards"] == first["boards"]
    assert later["retrieved_at"] == NOW.isoformat()
    assert build.benchmark(tmp_path, "impact", "2026-27") == later
    assert build.benchmark(tmp_path, "impact", "2027-28") is None


def test_jalen_is_fitted_like_hibs_own_rows_or_not_shown(bench: dict[str, bytes], tmp_path: Path) -> None:  # noqa: E501  # fmt: skip
    path = impact_bench.BOARDS["daily"]
    bench[path] = json.dumps({**json.loads(bench[path]), "metrics": [{"id": "epm"}]}).encode()
    store(tmp_path, bench)
    ratings = {(f"2026-11-{d:02d}", 10 * t + p): t - 1.5 + p / 10
               for d in range(1, 19) for t in range(4) for p in range(5)}  # fmt: skip
    games, made = impact_bench.expected(tmp_path, ratings)
    assert made.keys() == {"jalen", "epm", "consensus"}
    theirs = {r["game_id"]: float(r["rapm_last_season"])
              for r in csv.DictReader(io.StringIO(bench[impact_bench.PER_GAME].decode()))}  # fmt: skip
    assert made["jalen"] == pytest.approx(theirs, abs=0.0051)  # the same ratings as that row
    moved = {k: 10 * v + 3 for k, v in ratings.items() if k[1] % 10 < 5}
    moved |= {(d, 10 * t + 5): -17.0 for d, _ in ratings for t in range(4)}
    assert impact_bench.expected(tmp_path, moved)[1]["jalen"] == pytest.approx(made["jalen"])  # scale is free  # noqa: E501  # fmt: skip
    for old, new in ((b"rapm_last_season", b"renamed"), (b",2.0\r\n", b",\r\n")):
        store(tmp_path, {impact_bench.PER_GAME: bench[impact_bench.PER_GAME].replace(old, new)})
        with pytest.raises(impact_bench.BenchError, match="lack a forecast"):
            impact_bench.expected(tmp_path, ratings)
    for bad in (b"nan", b"inf"):  # nothing compares with these, so no check may pass
        rapm = bench[impact_bench.RAPM].replace(b"1.5", bad, 1)
        store(tmp_path, {**bench, impact_bench.RAPM: rapm})
        with pytest.raises(impact_bench.BenchError, match="not a number"):
            impact_bench.expected(tmp_path, ratings)
    store(tmp_path, {**bench, impact_bench.RAPM: bench[impact_bench.RAPM].replace(b"1.5", b"9.5")})
    with pytest.raises(impact_bench.BenchError, match="own game forecasts"):
        impact_bench.expected(tmp_path, ratings)


def test_every_margin_row_covers_the_same_games_of_a_window() -> None:
    games = [{"game_id": str(i), "date": f"{date(2026, 11, 1) + timedelta(i)}", "home_pts": "100",
              "away_pts": "90"} for i in range(40)]  # fmt: skip
    all_ = {str(i): 10.0 + (3 if i >= 33 else 4) for i in range(40)}
    made = impact_bench.margin_windows(
        games, {"a": all_, "b": {k: 10.0 for k in all_ if k != "39"}}
    )
    week = made["week"]
    assert (week["games"], week["left_out"], week["first"], week["last"]) == (6, 1, "2026-12-04", "2026-12-09")  # noqa: E501  # fmt: skip
    assert week["rows"] == [{"id": "a", "rmse": 3.0}, {"id": "b", "rmse": 0.0}]
    assert (made["month"]["games"], made["season"]["games"]) == (29, 39)
    assert (
        impact_bench.margin_windows(games, {"a": all_}, lambda g: len(g) >= 20)["week"]["rows"]
        == []
    )


def test_rows_from_another_update_are_not_joined(tmp_path: Path) -> None:
    (tmp_path / "manifest.json").write_text("{}")
    now = build.sha256_file(tmp_path / "manifest.json")
    e: Any = type("E", (), {"root": tmp_path, "export": tmp_path})()
    s = build.Season(2026, date(2026, 10, 20), {})
    (tmp_path / "benchmarks").mkdir()

    few, many = {"games": 19, "rows": []}, {"games": 40, "rows": ["with the close"]}
    own = {k: {"games": 40, "rows": ["own"]} for k in ("week", "season")}

    def pages(
        edition: str,
        held: str | None,
        schema: int = 2,
        size: object = (0.93, 0.85),
        bench: object = (0.93, 0.85),
    ) -> Any:
        for name, page in (
            ("market", {"season": 2026, "schema": schema, "edition": edition, "windows": 1,
                        "bench": {"hib_sha256": held, "scale": bench, "windows": {"week": few, "season": many}}}),
            ("impact", {"season": "2026-27", "scale": size, "edition": now, **({"hib_sha256": "x"} if held else {}), "margins": own}),
        ):  # fmt: skip
            (tmp_path / f"benchmarks/{name}.json").write_text(json.dumps(page))
        return build.yardsticks(e, s)

    market, board = pages(now, "x")
    assert board["margins"] == {"week": own["week"], "season": many}  # 19 lines hide no rating
    assert market["windows"] == 1 and "bench" not in market
    assert pages(now, "y")[1]["margins"] == own  # other HIB files
    assert pages(now, None)[1]["margins"] == own  # a file from before the hash
    assert pages(now, "x", 1)[0]["windows"] is None
    market, board = pages("old", "x")
    assert board["margins"] == own and market["windows"] is None
    assert pages(now, "x", bench=0.86)[1]["margins"] == own  # market rows from the old scale
    assert pages(now, "x", size=0.86)[1] is None  # it scored ratings on another scale


# --- closing lines ----------------------------------------------------------------------------


def line(spread: float | None, home: float, away: float) -> dict[str, dict[str, float | None]]:
    close = {"spread": spread, "total": 220.0, "home_moneyline": home, "away_moneyline": away}
    return {"open": close, "close": close}


def finals(count: int) -> list[record.Final]:
    return [record.Final(str(i), 2026, date(2026, 11, 1) + timedelta(i // 4), "A", "B", False,
                         float((i * 7) % 23 - 11 or 1)) for i in range(count)]  # fmt: skip


def test_a_closing_line_becomes_a_margin_and_a_fair_chance() -> None:
    made = track_market.closing({"1": line(-5.5, -220, 180), "2": line(None, -110, -110)})
    assert made.keys() == {"1"} and made["1"][0] == 5.5
    assert made["1"][1] == pytest.approx((220 / 320) / (220 / 320 + 100 / 280))
    assert track_market.chance(-110, -110) == 0.5
    with pytest.raises(ValueError):
        track_market.chance(0, 150)


def test_only_totals_over_many_games_leave_the_module() -> None:
    done = finals(80)
    exact = {g.game: (g.margin, 0.9 if g.margin > 0 else 0.1) for g in done}
    flat = {g.game: (0.0, 0.5) for g in done}
    close = {k: v for k, v in flat.items() if k != "79"}
    made = track_market.totals(done, {"jalen": exact, "elo": flat}, close)
    assert (made["games"], made["without_line"]) == (79, 1)
    rows = {r["key"]: r for r in made["rows"]}
    assert rows["jalen"]["rmse"] == 0 and rows["close"] == {**rows["elo"], "key": "close"}
    assert made["gap"]["low"] < made["gap"]["rmse"] == -rows["close"]["rmse"] < made["gap"]["high"]
    assert all(b["games"] >= track_market.FEWEST_IN_A_BIN for b in made["calibration"])
    assert not {"log", "running"} & made.keys()
    few = track_market.totals(done[:49], {"jalen": exact}, close)
    assert few["rows"] == few["calibration"] == [] and few["gap"] is None


def test_windows_score_everyone_on_the_games_with_a_line() -> None:
    done = finals(160)  # four a day
    flat = {g.game: (0.0, 0.5) for g in done}
    close = {k: v for k, v in flat.items() if k not in ("159", "0")}
    made = track_market.by_window(done, {"jalen": flat}, close, track_market.Published())
    assert [(w["games"], w["without_line"]) for w in made.values()] == [(27, 1), (119, 1), (158, 2)]
    for w in made.values():
        ours, theirs = w["rows"]
        assert ours == {**theirs, "key": "jalen"}
    assert made["week"]["unpriced"] == ["159"] and made["season"]["unpriced"] == ["0", "159"]
    assert "mae" not in made["week"]["rows"][0]
    lines = {str(i): (0.0, 0.5) for i in range(141, 160)}
    few = track_market.by_window(done, {"jalen": flat}, lines, track_market.Published())
    assert few["week"]["games"] == 19 and few["week"]["rows"] == []


def test_scores_are_rounded_once() -> None:
    done = finals(33)
    made = {g.game: (g.margin + 1.23457, 0.5) for g in done}  # 1.235 to three places
    assert record.score(done, made)["rmse"] == 1.235
    page = track_market.by_window(done, {"jalen": made}, made, track_market.Published())
    assert page["season"]["rows"][0]["rmse"] == 1.23


def test_two_totals_never_differ_by_a_few_games() -> None:
    done = finals(33)  # the week holds 25 games
    flat = {g.game: (0.0, 0.5) for g in done}
    allowed = track_market.Published()
    made = track_market.by_window(done, {"jalen": flat}, flat, allowed)
    assert [len(w["rows"]) for w in made.values()] == [0, 2, 2]  # month and season are the same
    assert not allowed(set(flat) - {"0"}) and allowed(set(flat)) and allowed(set(list(flat)[:23]))


def test_a_changed_hib_file_ends_the_join(bench: dict[str, bytes], tmp_path: Path) -> None:
    def fetch(files: dict[str, bytes]) -> str:
        impact_bench.fetch(folder, NOW, lambda url: files[url.removeprefix(impact_bench.SITE)])
        return impact_bench.bundle(folder)

    folder = tmp_path / "hib"
    first = fetch(bench)
    for name in (impact_bench.BOARDS["daily"], impact_bench.MINUTES):  # the per-game file stays
        changed = {name: bench[name] + b"\n"}
        assert fetch({**bench, **changed}) != first == fetch(bench)
        store(folder, changed)
        with pytest.raises(impact_bench.BenchError, match="changed"):
            impact_bench.bundle(folder)


def test_old_lines_serve_when_new_ones_fail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: E501  # fmt: skip
    size = {"games": 2}

    def get(folder: Path, end: int) -> None:
        assert end == 2027
        folder.mkdir(parents=True)
        (folder / "capture.json").write_text(json.dumps({"retrieved_at": clock[0].isoformat()}))
        (folder / "games").write_text(str(size["games"]))

    monkeypatch.setattr(stored, "lines", lambda f: dict.fromkeys(map(str, range(int((f / "games").read_text())))))  # noqa: E501  # fmt: skip
    clock = [NOW]
    first, failed = track_market.newest_lines(tmp_path, NOW, "1", get)
    assert failed is None
    assert track_market.newest_lines(tmp_path, NOW + timedelta(hours=1), "1", get)[0] == first
    size["games"] = 1  # a file that lost games is refused
    clock[0] = NOW + timedelta(hours=9)
    kept, failed = track_market.newest_lines(tmp_path, clock[0], "1", get)
    assert (
        kept == first
        and failed
        and len(list((tmp_path / "benchmarks/market-eval-lines").iterdir())) == 1
    )
    size["games"] = 3
    for hours in (18, 27):
        clock[0] = NOW + timedelta(hours=hours)
        track_market.newest_lines(tmp_path, clock[0], "2", get)
    assert len(list((tmp_path / "benchmarks/market-eval-lines").iterdir())) == 2


def test_a_broken_capture_is_passed_over(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stored, "lines", lambda f: {"1": {}})

    def get(folder: Path, end: int) -> None:
        folder.mkdir(parents=True)
        (folder / "capture.json").write_text(json.dumps({"retrieved_at": NOW.isoformat()}))

    def cut_off(folder: Path, end: int) -> None:
        folder.mkdir(parents=True)
        (folder / "capture.json").write_text("")
        raise KeyboardInterrupt

    first, _ = track_market.newest_lines(tmp_path, NOW, "1", get)
    broken = first.with_name("20270101T000000Z")
    broken.mkdir()
    (broken / "capture.json").write_text("")
    assert track_market.newest_lines(tmp_path, NOW, "1", get) == (first, None)
    later = NOW + timedelta(hours=9)
    with pytest.raises(KeyboardInterrupt):
        track_market.newest_lines(tmp_path, later, "1", cut_off)
    assert track_market.newest_lines(tmp_path, later, "1", get)[0].name == "20261224T020000Z"


def test_the_runner_notes_a_failed_yardstick_and_goes_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: E501  # fmt: skip
    monkeypatch.setattr(run, "YARDSTICKS", ("bil.no_such_module", "platform"))
    run.yardsticks(tmp_path)
    said = (tmp_path / "live.log").read_text().splitlines()
    assert "No module named" in said[0] and len(said) == 2 and not (tmp_path / "alerts.jsonl").exists()  # noqa: E501  # fmt: skip
