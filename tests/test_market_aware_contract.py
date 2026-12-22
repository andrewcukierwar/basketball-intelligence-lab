"""Leakage tests for the proposed Market-Aware contract (#784). Synthetic rows only."""

from __future__ import annotations

import ast
import json
import sys
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from bil.market_aware import contract as c

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "bil" / "market_aware"
DAY = date(2030, 1, 10)
REFRESH = datetime(2030, 1, 10, 6, tzinfo=c.ET)


def _game(game_id: str, day: date, margin: float | None = 5.0) -> c.Game:
    tip = datetime(day.year, day.month, day.day, 19, 30, tzinfo=c.ET)
    return c.Game(game_id, day, tip, tip + timedelta(hours=2, minutes=30), margin)


def _line(game: c.Game, spread: float = -3.0, **changes: object) -> c.Line:
    line = c.Line(
        game.game_id,
        spread,
        "synthetic",
        "close",
        game.tip_at - timedelta(minutes=5),
        game.tip_at + timedelta(hours=4),
        "a" * 64,
    )
    return replace(line, **changes)  # type: ignore[arg-type]


OLD = _game("old", DAY - timedelta(days=1))
TODAY = replace(_game("today", DAY), final_at=None, margin=None)
GAMES = {g.game_id: g for g in (OLD, TODAY)}


def _run(*lines: c.Line, games: dict[str, c.Game] = GAMES, tier: str = "witnessed", **kw: object):
    args = {"target_day": DAY, "refresh_at": REFRESH, "tier": tier, **kw}
    return c.eligible_lines(lines, games, **args)  # type: ignore[arg-type]


@pytest.mark.parametrize("tier", c.TIERS)
def test_only_the_registered_source_and_snapshot_are_approved(tier: str) -> None:
    assert c.APPROVED_SOURCES == {"oddsapi_consensus"}
    assert len(c.REGISTERED_PURE) == 1
    out = _run(_line(OLD, source_id="sbr_xlsx"), tier=tier)
    assert (dict(out.lines), out.rejected) == ({}, {"source_not_approved": 1})
    with pytest.raises(TypeError):
        _run(_line(OLD), approved={"sbr_xlsx"})


def test_a_finished_earlier_game_is_eligible() -> None:
    assert set(_run(_line(OLD)).lines) == {"old"}


@pytest.mark.parametrize("tier", c.TIERS)
@pytest.mark.parametrize(
    ("line", "games", "reason"),
    [
        (_line(TODAY, received_at=REFRESH - timedelta(hours=1)), GAMES, "same_day_or_later"),
        (_line(_game("later", DAY + timedelta(days=1))), GAMES, "unknown_game"),
        (
            _line(TODAY),
            {"today": replace(_game("today", DAY), tip_at=_game("x", DAY).tip_at)},
            "same_day_or_later",
        ),
        (_line(OLD), {"old": replace(OLD, final_at=None)}, "not_completed"),
        (_line(OLD), {"old": replace(OLD, margin=None)}, "not_completed"),
        (_line(OLD), {"old": replace(OLD, final_at=REFRESH)}, "not_completed"),
        (
            _line(OLD),
            {"old": replace(OLD, tip_at=OLD.tip_at.replace(tzinfo=None))},
            "ambiguous_time",
        ),
        (
            _line(OLD),
            {"old": replace(OLD, tip_at=OLD.tip_at - timedelta(days=1))},
            "ambiguous_time",
        ),
        (_line(OLD, phase="open"), GAMES, "not_a_closing_line"),
        (_line(OLD, phase="t30"), GAMES, "not_a_closing_line"),
        (_line(OLD, phase=""), GAMES, "not_a_closing_line"),
        (_line(OLD, quoted_at=None), GAMES, "no_quote_clock"),
        (_line(OLD, quoted_at=OLD.tip_at.replace(tzinfo=None)), GAMES, "no_quote_clock"),
        (_line(OLD, quoted_at=OLD.tip_at), GAMES, "quoted_after_tip"),
        (_line(OLD, received_at=OLD.tip_at - timedelta(days=1)), GAMES, "ambiguous_time"),
        (_line(OLD, float("nan")), GAMES, "invalid_value"),
        (_line(OLD, -40.0), GAMES, "invalid_value"),
    ],
)
def test_doubtful_lines_fail_closed(
    line: c.Line, games: dict[str, c.Game], reason: str, tier: str
) -> None:
    out = _run(line, games=games, tier=tier)
    assert (out.lines, out.rejected) == ({}, {reason: 1})


def test_late_revision_cannot_change_a_witnessed_replay() -> None:
    late = _line(OLD, -9.0, received_at=REFRESH, raw_sha256="b" * 64)
    out = _run(_line(OLD), late)
    assert out.rejected == {"received_after_refresh": 1}
    assert out.digest == _run(_line(OLD)).digest


def test_an_opening_line_neither_replaces_nor_conflicts_with_the_close(tmp_path: Path) -> None:
    opening = _line(OLD, -9.0, phase="open", raw_sha256="b" * 64)
    out = _run(_line(OLD), opening)
    assert out.lines["old"].home_spread == -3.0
    assert out.rejected == {"not_a_closing_line": 1}
    assert out.digest == _run(_line(OLD)).digest
    # The join checks again, so a hand-built set cannot carry one either.
    forged = replace(out, lines={"old": opening})
    with pytest.raises(c.ContractError, match="not_a_closing_line"):
        c.matured_rows(_pure(tmp_path, _pure_row(OLD)), forged, GAMES)


def test_the_join_checks_the_refresh_again(tmp_path: Path) -> None:
    late = replace(OLD, final_at=REFRESH + timedelta(hours=1))
    games = {"old": late, "today": TODAY}
    forged = replace(_run(_line(OLD)), refresh_at=TODAY.tip_at + timedelta(hours=1))
    with pytest.raises(c.ContractError, match="first tip"):
        c.matured_rows(_pure(tmp_path, _pure_row(OLD)), forged, games)


def test_conflicting_revisions_reject_the_game_and_copies_collapse() -> None:
    other = _line(OLD, -3.5, raw_sha256="b" * 64)
    assert _run(_line(OLD), other).lines == {}
    assert _run(_line(OLD), other, tier="retrospective").lines == {}
    copy = _line(OLD, raw_sha256="b" * 64)
    assert len(_run(_line(OLD), copy).lines) == 1
    assert _run(_line(OLD), copy).digest == _run(copy, _line(OLD)).digest


@pytest.mark.parametrize(
    "refresh",
    [
        REFRESH.replace(tzinfo=None),
        REFRESH - timedelta(days=1),
        TODAY.tip_at,  # a refresh at or after the first tip
    ],
)
def test_refresh_must_sit_between_midnight_and_the_first_tip(refresh: datetime) -> None:
    with pytest.raises(c.ContractError):
        _run(_line(OLD), refresh_at=refresh)


def _pure_row(game: c.Game, margin: float = 4.0) -> dict[str, object]:
    return {
        "game_id": game.game_id,
        "game_date": game.game_date.isoformat(),
        "origin": (game.tip_at - timedelta(minutes=30)).isoformat(),
        "margin": margin,
        "probability": 0.6,
    }


def _pure(tmp_path: Path, *rows: dict[str, object]) -> c.PureSnapshot:
    path = tmp_path / f"pure-{len(list(tmp_path.iterdir()))}.json"
    return c.load_pure(path, c.seal_pure(path, rows, model=c.SYNTHETIC))


def test_pure_snapshot_is_immutable_registered_and_carries_no_market_field(tmp_path: Path) -> None:
    path = tmp_path / "pure.json"
    digest = c.seal_pure(path, [_pure_row(OLD)], model=c.SYNTHETIC)
    assert set(c.load_pure(path, digest).rows) == {"old"}
    with pytest.raises(FileExistsError):
        c.seal_pure(path, [_pure_row(OLD, 9.0)], model=c.SYNTHETIC)
    with pytest.raises(c.ContractError, match="digest"):
        c.load_pure(path, "0" * 64)
    with pytest.raises(c.ContractError, match="five forecast fields"):
        c.seal_pure(tmp_path / "x", [{**_pure_row(OLD), "home_spread": -3.0}], model="v10")


def test_market_output_cannot_come_back_as_pure(tmp_path: Path) -> None:
    root, pure = tmp_path / "market-aware", _pure(tmp_path, _pure_row(OLD))
    kw = {"eligible": _run(_line(OLD)), "pure": pure, "games": GAMES, "code_sha256": "q"}
    path, digest = c.write_output(root, "out.json", [_pure_row(TODAY)], **kw)
    body = json.loads(path.read_text())
    assert body["lineage"] == c.MARKET and body["prospective_claim"] is False
    assert (body["games_trained_on"], body["finished_games_without_a_line"]) == (1, 0)
    with pytest.raises(c.ContractError, match="not a Pure snapshot"):
        c.load_pure(path, digest)
    # Resealing the rows under a real model's name still fails: the hash was never registered.
    resealed = tmp_path / "resealed.json"
    with pytest.raises(c.ContractError, match="not registered"):
        c.load_pure(resealed, c.seal_pure(resealed, body["rows"], model="v10"))
    for bad_root, name in ((tmp_path / "pure", "out.json"), (root, "../out.json")):
        with pytest.raises(c.ContractError, match="market-aware root"):
            c.write_output(bad_root, name, [], **kw)


def test_missing_lines_and_forecasts_are_counted(tmp_path: Path) -> None:
    other = _game("other", DAY - timedelta(days=2))
    games = {**GAMES, "other": other}
    assert _run(_line(OLD), games=games).uncovered == 1
    path, _ = c.write_output(
        tmp_path / "market-aware", "out.json", [], games=games, code_sha256="q",
        eligible=_run(_line(OLD), _line(other), games=games), pure=_pure(tmp_path, _pure_row(OLD)),
    )  # fmt: skip
    body = json.loads(path.read_text())
    assert (body["lines_eligible"], body["games_trained_on"]) == (2, 1)


def test_join_uses_only_pregame_forecasts_of_finished_games(tmp_path: Path) -> None:
    good, lines = _pure(tmp_path, _pure_row(OLD), _pure_row(TODAY)), _run(_line(OLD))
    out = c.matured_rows(good, lines, GAMES)
    assert [r["game_id"] for r in out] == ["old"]
    assert (out[0]["pure_error"], out[0]["market_error"], out[0]["pure_minus_market"]) == (1, 2, 1)
    refit = _pure(tmp_path, {**_pure_row(OLD), "origin": REFRESH.isoformat()})
    with pytest.raises(c.ContractError, match="before tip"):
        c.matured_rows(refit, lines, GAMES)
    for forged in (
        {"today": _line(TODAY)},
        {"old": _line(TODAY)},  # today's price filed under yesterday's game
        {"old": _line(OLD, source_id="real_book")},
        {"old": _line(OLD, received_at=REFRESH)},
    ):
        with pytest.raises(c.ContractError, match="not usable"):
            c.matured_rows(good, replace(lines, lines=forged), GAMES)
    with pytest.raises(TypeError):
        lines.lines["old"] = _line(TODAY)  # type: ignore[index]


def test_changing_todays_result_or_price_changes_nothing(tmp_path: Path) -> None:
    pure = _pure(tmp_path, _pure_row(OLD), _pure_row(TODAY))
    base = _run(_line(OLD))
    done = replace(TODAY, final_at=TODAY.tip_at + timedelta(hours=3), margin=40.0)
    played = {**GAMES, "today": done}
    peeked = _run(_line(OLD), _line(TODAY, -20.0), games=played)
    assert peeked.digest == base.digest
    assert c.matured_rows(pure, peeked, played) == c.matured_rows(pure, base, GAMES)


def test_cache_key_moves_with_every_input(tmp_path: Path) -> None:
    pure, base = _pure(tmp_path, _pure_row(OLD)), _run(_line(OLD))
    variants = [
        base,
        _run(_line(OLD), refresh_at=REFRESH + timedelta(hours=1)),
        _run(_line(OLD), tier="retrospective"),
        _run(_line(OLD, -4.0)),
        _run(),
    ]
    keys = {c.cache_key(e, pure, c.matured_rows(pure, e, GAMES), "q") for e in variants}
    rows = c.matured_rows(pure, base, GAMES)
    corrected = {**GAMES, "old": replace(OLD, margin=6.0)}
    keys |= {
        c.cache_key(base, _pure(tmp_path, _pure_row(OLD, 5.0)), rows, "q"),
        c.cache_key(base, pure, rows, "q2"),
        c.cache_key(base, pure, c.matured_rows(pure, base, corrected), "q"),
    }
    assert len(keys) == 8


def test_repeated_and_skipped_clock_hours() -> None:
    day = date(2030, 11, 3)  # clocks go back at 02:00 Eastern
    old, today = _game("old", day - timedelta(days=1)), _game("today", day)
    games = {"old": old, "today": replace(today, final_at=None, margin=None)}
    refresh = datetime(2030, 11, 3, 1, 30, fold=0, tzinfo=c.ET)
    late = _line(old, received_at=datetime(2030, 11, 3, 1, 15, fold=1, tzinfo=c.ET))
    out = _run(late, games=games, target_day=day, refresh_at=refresh)
    assert out.rejected == {"received_after_refresh": 1}
    skipped = datetime(2030, 3, 10, 2, 30, tzinfo=c.ET)  # this wall time never happens
    with pytest.raises(c.ContractError):
        _run(refresh_at=skipped, target_day=skipped.date())


def test_no_other_module_can_reach_the_package_or_its_store() -> None:
    offenders = [
        path.relative_to(ROOT).as_posix()
        for path in sorted((ROOT / "src" / "bil").rglob("*.py"))
        if PACKAGE not in path.parents
        and any(
            name in path.read_text(encoding="utf-8") for name in ("market_aware", "market-aware")
        )
    ]
    assert offenders == []


def test_the_package_imports_no_other_project_module() -> None:
    """The contract stays standard library only; the studies may add numpy, duckdb and sklearn."""
    for path in PACKAGE.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(text)):
            names = (
                [a.name for a in node.names] if isinstance(node, ast.Import)
                else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            )  # fmt: skip
            for name in names:
                own = name.startswith("bil.market_aware")
                extra = set() if path.name == "contract.py" else {"numpy", "duckdb", "sklearn"}
                allowed = sys.stdlib_module_names | extra
                assert own or name.split(".")[0] in allowed, f"{path}: {name}"
