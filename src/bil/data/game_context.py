"""Build pregame team context from pinned schedules and witnessed metadata (#488)."""

from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime
from itertools import groupby
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import duckdb
import pandas as pd  # type: ignore[import-untyped]

from bil.data.mirror_capture import sha256_path
from bil.features.lagged_tracking import checked_asset, checked_assets
from bil.models.lebron.luck import _quote

EAST = {
    1610612737,
    1610612738,
    1610612751,
    1610612766,
    1610612741,
    1610612739,
    1610612765,
    1610612754,
    1610612748,
    1610612749,
    1610612752,
    1610612753,
    1610612755,
    1610612761,
    1610612764,
}
ALIASES = {
    "madison square garden": "madison square garden (iv)",
    "arena cdmx": "mexico city arena",
    "arena ciudad de mexico": "mexico city arena",
    "accor arena": "accorhotels arena",
    "o2 arena": "the o2 arena",
    "wells fargo center (pa)": "wells fargo center",
    "toyota center (houston)": "toyota center",
    "state farm arena (atlanta)": "state farm arena",
    "oracle arena": "oakland arena",
    "bmo harris bradley center": "bradley center",
    "sleep train arena": "arco arena",
    "izod center": "meadowlands arena",
    "keyarena": "climate pledge arena",
    "uw–milwaukee panther arena": "uw-milwaukee panther arena",
    "phx arena": "footprint center",
    "talking stick resort arena": "footprint center",
    "o2 arena (eng)": "the o2 arena",
    "the o2": "the o2 arena",
    "bercy arena": "accorhotels arena",
    "pepsi center": "ball arena",
    "quicken loans arena": "rocket arena",
    "rose garden": "moda center",
    "verizon center": "capital one arena",
    "air canada centre": "scotiabank arena",
    "conseco fieldhouse": "gainbridge fieldhouse",
    "spectrum center (nc)": "spectrum center",
    "time warner cable arena": "spectrum center",
    "philips arena": "state farm arena",
    "new orleans arena": "smoothie king center",
}
TZ_STATES = {
    **dict.fromkeys(("CA", "OR", "NV", "WA"), "America/Los_Angeles"),
    **dict.fromkeys(("CO", "UT"), "America/Denver"),
    **dict.fromkeys(("TX", "OK", "MN", "IL", "WI", "LA", "MO", "TN"), "America/Chicago"),
    **dict.fromkeys(
        ("NY", "NJ", "PA", "MA", "MI", "IN", "OH", "FL", "NC", "GA", "DC", "MD"), "America/New_York"
    ),
    "AZ": "America/Phoenix",
    "ON": "America/Toronto",
}
CITY_TIMEZONES = {
    "toronto": "America/Toronto",
    "vancouver": "America/Vancouver",
    "paris": "Europe/Paris",
    "london": "Europe/London",
    "mexico city": "America/Mexico_City",
    "berlin": "Europe/Berlin",
    "abu dhabi": "Asia/Dubai",
    "tokyo": "Asia/Tokyo",
    "saitama": "Asia/Tokyo",
    "indianapolis": "America/Indiana/Indianapolis",
}
VENUE_OVERRIDES = Path("docs/research/game-context-venue-overrides.csv")
VENUE_COORDINATES = Path("docs/research/game-context-venue-coordinates.csv")
ALTITUDE = {"denver": 5280, "salt lake city": 4327}
# Eight clubs omitted from the June 26, 2020 seeding schedule.
BUBBLE_NONINVITEES = {
    1610612737,
    1610612766,
    1610612741,
    1610612739,
    1610612765,
    1610612744,
    1610612750,
    1610612752,
}


def distance_miles(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat_a, lon_a, lat_b, lon_b = map(math.radians, (*a, *b))
    q = (
        math.sin((lat_b - lat_a) / 2) ** 2
        + math.cos(lat_a) * math.cos(lat_b) * math.sin((lon_b - lon_a) / 2) ** 2
    )
    return 3958.7613 * 2 * math.asin(math.sqrt(min(1, q)))


def timezone_hours(zone: str, day: date) -> float:
    offset = (
        datetime(day.year, day.month, day.day, 12, tzinfo=UTC)
        .astimezone(ZoneInfo(zone))
        .utcoffset()
    )
    assert offset is not None
    return offset.total_seconds() / 3600


@dataclass(frozen=True)
class VenueOverride:
    season: int
    home_team_id: int
    venue: str
    city: str
    state: str
    neutral_site: bool
    source_url: str

    @property
    def home_season(self) -> tuple[int, int]:
        return self.season, self.home_team_id


def fill_missing_venues(games: list[dict[str, Any]], path: Path) -> None:
    """Fill source gaps with exact games or a documented home arena for that season."""
    by_game: dict[str, VenueOverride] = {}
    by_home_season: dict[tuple[int, int], VenueOverride] = {}
    with path.open(newline="") as handle:
        for row in csv.DictReader(handle):
            game_id = row["game_id"]
            neutral = row["neutral_site"]
            if (
                neutral not in {"true", "false"}
                or (neutral == "true" and not game_id)
                or not row["venue"].strip()
                or not row["city"].strip()
                or not row["source_url"].startswith("https://")
            ):
                raise ValueError(f"Incomplete venue override in {path}: {row}")
            override = VenueOverride(
                int(row["season"]),
                int(row["home_team_id"]),
                row["venue"],
                row["city"],
                row["state"],
                neutral == "true",
                row["source_url"],
            )
            if game_id:
                if game_id in by_game or len(game_id) != 10 or not game_id.isdigit():
                    raise ValueError(f"Invalid or duplicate venue override game: {game_id}")
                by_game[game_id] = override
            else:
                if override.home_season in by_home_season:
                    raise ValueError(
                        f"Duplicate venue override home season: {override.home_season}"
                    )
                by_home_season[override.home_season] = override
    for game in games:
        home_season = (game["season"], game["home_team_id"])
        exact = by_game.get(game["game_id"])
        if exact and exact.home_season != home_season:
            raise ValueError(f"Venue override conflicts with the schedule for {game['game_id']}")
        match = exact
        if match is None and game["espn_neutral"] is not True:
            match = by_home_season.get(home_season)
        if not game["venue"] and match:
            game.update(
                venue=match.venue,
                city=match.city,
                state=match.state,
                espn_neutral=match.neutral_site,
                venue_source=match.source_url,
            )


def conference(team: int, season: int) -> str:
    # Charlotte Hornets relocated to New Orleans in 2002 and moved West in 2004.
    return "east" if team in EAST or (team == 1610612740 and season < 2004) else "west"


def _one(eligible: list[dict[str, Any]]) -> dict[str, Any] | None:
    if len(eligible) > 1:
        raise ValueError("Overlapping verified head-coach appointments")
    return eligible[0] if eligible else None


def _acting(appointment: dict[str, Any], day: date) -> dict[str, Any] | None:
    acting: dict[str, Any] | None = appointment.get("acting_coaches", {}).get(day.isoformat())
    return acting


def pregame_coach(events: list[dict[str, Any]], day: date) -> tuple[dict[str, Any], str] | None:
    """Coach expected as of the day before the game.

    An appointment counts once it was public before the game date. One that ends on the
    game date still counts, because ends are dated by their announcement. A documented
    absence switches to the acting coach only if that assignment was public before the
    game date. Otherwise the appointed coach was still the expected coach.
    """
    appointment = _one(
        [
            e
            for e in events
            if date.fromisoformat(e["effective_from"])
            <= day
            < date.fromisoformat(e["effective_until"])
            and date.fromisoformat(e["known_on"]) < day
        ]
    ) or _one(
        [
            e
            for e in events
            if date.fromisoformat(e["effective_until"]) == day
            and date.fromisoformat(e["known_on"]) < day
        ]
    )
    if appointment is None:
        return None
    acting = _acting(appointment, day)
    if (
        acting is not None
        and day.isoformat() in appointment.get("excluded_dates", {})
        and date.fromisoformat(acting["known_on"]) < day
    ):
        return acting, "acting"
    return appointment, "appointed"


def game_night_coach(
    events: list[dict[str, Any]], day: date
) -> tuple[dict[str, Any] | None, str] | None:
    """Coach who actually coached, from postgame evidence. Not a pregame feature."""
    appointment = _one(
        [
            e
            for e in events
            if date.fromisoformat(e["effective_from"])
            <= day
            < date.fromisoformat(e["effective_until"])
        ]
    )
    if appointment is None:
        return None
    if day.isoformat() in appointment.get("excluded_dates", {}):
        return _acting(appointment, day), "acting"
    return appointment, "appointed"


def _coach_id(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or str(int(value)) != value or int(value) <= 0:
        raise ValueError("Coach IDs must be positive numeric strings")
    return str(value)


def _valid_identity(entry: dict[str, Any]) -> bool:
    """An identity is a coach ID with the season file that verifies it, or neither."""
    coach = _coach_id(entry["head_coach_id"])
    year = entry["identity_season_end_year"]
    return (coach is None) == (year is None) and (year is None or type(year) is int)


def _valid_acting(acting: Any, exceptions: dict[str, Any]) -> bool:
    if not isinstance(acting, dict) or not set(acting) <= set(exceptions):
        return False
    for day, entry in acting.items():
        if (
            not isinstance(entry.get("coach_name"), str)
            or not entry["coach_name"].strip()
            or not isinstance(entry.get("source"), str)
            or not entry["source"].strip()
            or not _valid_identity(entry)
            or date.fromisoformat(entry["known_on"]) > date.fromisoformat(day)
        ):
            return False
    return True


def load_coaches(path: Path) -> dict[int, list[dict[str, Any]]]:
    """Validate a dated appointment ledger before it is joined to games."""
    rows = json.loads(path.read_bytes())
    if not isinstance(rows, list):
        raise ValueError(f"{path}: coaching ledger must be a JSON array")
    teams: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        try:
            team = int(row["team_id"])
            coach = _coach_id(row["head_coach_id"])
            first = date.fromisoformat(row["effective_from"])
            until = date.fromisoformat(row["effective_until"])
            known = date.fromisoformat(row["known_on"])
            tenure = date.fromisoformat(row.get("tenure_from", first.isoformat()))
            exceptions = row.get("excluded_dates", {})
            gap = row.get("identity_gap")
            valid = (
                str(team) == str(row["team_id"])
                and team > 0
                # A missing coach ID needs a stated identity gap and the coach's name.
                and (
                    coach is not None
                    or (
                        isinstance(gap, str)
                        and bool(gap.strip())
                        and isinstance(row.get("coach_name"), str)
                        and bool(row["coach_name"].strip())
                    )
                )
                and _valid_identity(row)
                and first < until
                and known < until
                and tenure <= first
                and isinstance(row["source"], str)
                and bool(row["source"].strip())
                and all(
                    type(row[flag]) is bool for flag in ("midseason", "offseason_change", "interim")
                )
                and not (row["midseason"] and row["offseason_change"])
                and isinstance(exceptions, dict)
                and all(
                    first <= date.fromisoformat(day) < until
                    and day == date.fromisoformat(day).isoformat()
                    and isinstance(source, str)
                    and bool(source.strip())
                    for day, source in exceptions.items()
                )
                and _valid_acting(row.get("acting_coaches", {}), exceptions)
            )
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{path}: invalid coaching appointment {row!r}") from exc
        if not valid:
            raise ValueError(f"{path}: invalid coaching appointment for team {team}")
        teams[team].append(
            {
                **row,
                "head_coach_id": coach,
                "effective_from": first.isoformat(),
                "effective_until": until.isoformat(),
                "known_on": known.isoformat(),
                "tenure_from": tenure.isoformat(),
            }
        )
    for team, appointments in teams.items():
        appointments.sort(key=lambda row: row["effective_from"])
        previous = None
        for row in appointments:
            if previous and row["effective_from"] < previous["effective_until"]:
                raise ValueError(f"{path}: overlapping coaching appointments for team {team}")
            same_coach = previous is not None and (
                row["head_coach_id"] == previous["head_coach_id"]
                if row["head_coach_id"] is not None
                else row.get("coach_name") == previous.get("coach_name")
                and previous["head_coach_id"] is None
            )
            if row["tenure_from"] != row["effective_from"] and not (
                previous
                and row["effective_from"] == previous["effective_until"]
                and same_coach
                and row["tenure_from"] == previous["tenure_from"]
            ):
                raise ValueError(f"{path}: unverified continuous coaching tenure for team {team}")
            previous = row
    return teams


def _seed(
    counts: dict[int, list[int]],
    group: list[int],
    team: int,
    cutoff: int,
    schedule_limit: int,
    alternate_limits: dict[int, int] | None = None,
) -> dict[str, Any]:
    wins, losses = counts[team]
    played = wins + losses
    records = [(t, *counts[t]) for t in group]
    if played == 0:
        return {
            "win_pct": None,
            "conference_seed": None,
            "games_back_cutoff": None,
            "eliminated_by_wins_bound": None,
        }
    better = sum(w0 + l0 > 0 and w0 * played > wins * (w0 + l0) for _, w0, l0 in records)
    active = sorted(
        [(w0, l0) for _, w0, l0 in records if w0 + l0 > 0],
        key=lambda x: x[0] / (x[0] + x[1]),
        reverse=True,
    )
    reference = active[cutoff - 1] if len(active) >= cutoff else None
    ceiling = schedule_limit - losses
    certain_ahead = sum(
        w0 > ceiling
        if alternate_limits is None
        else w0 * schedule_limit > ceiling * alternate_limits[t]
        for t, w0, _ in records
        if t != team
    )
    return {
        "win_pct": wins / played,
        "conference_seed": 1 + better,
        "games_back_cutoff": None
        if reference is None
        else ((reference[0] - wins) + (losses - reference[1])) / 2,
        # A strict wins inequality leaves tiebreak-dependent cases unresolved.
        "eliminated_by_wins_bound": None if reference is None else certain_ahead >= cutoff,
    }


def ledger(
    games: list[dict[str, Any]],
    coordinates: dict[str, tuple[float, float]],
    coaches: dict[int, list[dict[str, Any]]],
) -> pd.DataFrame:
    out = []
    games = sorted(games, key=lambda x: (x["season"], x["game_date"], x["game_id"]))
    for season, games_by_year in groupby(games, key=lambda x: x["season"]):
        year = list(games_by_year)
        counts: dict[int, list[int]] = {
            t: [0, 0] for g in year for t in (g["home_team_id"], g["away_team_id"])
        }
        conferences = {
            conf: [t for t in counts if conference(t, season) == conf] for conf in ("east", "west")
        }
        history: dict[int, list[dict[str, Any]]] = defaultdict(list)
        standings_through = None
        bubble_limits: dict[int, int] = {}
        for day, slate in groupby(year, key=lambda row: row["game_date"]):
            played_today = []
            for game in slate:
                venue = (game["venue"] or "").strip().lower()
                city = (game["city"] or "").strip().lower()
                neutral = game["espn_neutral"]
                bubble = season == 2019 and day >= date(2020, 7, 30)
                if bubble and not bubble_limits:
                    bubble_limits = {
                        team: sum(record) + 8
                        for team, record in counts.items()
                        if team not in BUBBLE_NONINVITEES
                    }
                canonical_venue = ALIASES.get(venue, venue)
                if (
                    bubble
                    or canonical_venue
                    in {
                        "the o2 arena",
                        "arena cdmx",
                        "mexico city arena",
                        "arena ciudad de mexico",
                        "accor arena",
                        "accorhotels arena",
                        "uber arena",
                    }
                    or (venue == "t-mobile arena" and game["game_id"].startswith(("002", "006")))
                ):
                    neutral = True
                if season == 2020 and venue == "amalie arena":
                    # Toronto's temporary home had designated home games.
                    neutral = game["espn_neutral"]
                xy = coordinates.get(canonical_venue)
                zone = CITY_TIMEZONES.get(city) or TZ_STATES.get(game["state"] or "")
                empty = (game["attendance"] == 0) if game["attendance"] is not None else None
                regular = game["game_id"].startswith("002")
                for side, opponent_side in (("home", "away"), ("away", "home")):
                    team = game[f"{side}_team_id"]
                    opponent = game[f"{opponent_side}_team_id"]
                    previous = history[team][-1] if history[team] else None
                    gap = (day - previous["game_date"]).days if previous else None
                    mode = "neutral" if neutral else side if neutral is not None else None
                    trip = 1 if mode in {"home", "away"} else None
                    if trip and previous:
                        prior_role = previous["venue_role"]
                        if prior_role is None:
                            trip = None
                        elif prior_role == mode:
                            prior_length = previous["trip_game"]
                            trip = None if prior_length is None else trip + prior_length
                    conf = conference(team, season)
                    schedule_limit = bubble_limits.get(team, {2011: 66, 2020: 72}.get(season, 82))
                    cutoff = 10 if season >= 2020 else 8
                    # In the Bubble ninth could only qualify via a conditional play-in.
                    # A ninth-place wins bound is sufficient for elimination, not necessary.
                    elimination_cutoff = 9 if bubble else cutoff
                    seed = _seed(counts, conferences[conf], team, cutoff, schedule_limit)
                    if elimination_cutoff != cutoff:
                        seed["eliminated_by_wins_bound"] = _seed(
                            counts,
                            [member for member in conferences[conf] if member in bubble_limits],
                            team,
                            elimination_cutoff,
                            schedule_limit,
                            bubble_limits,
                        )["eliminated_by_wins_bound"]
                    expected = pregame_coach(coaches.get(team, []), day)
                    coach, coach_role = expected if expected else (None, None)
                    acting = coach_role == "acting"
                    night = game_night_coach(coaches.get(team, []), day)
                    night_coach, night_role = night if night else (None, None)
                    win_pct = seed["win_pct"]
                    lottery_rank = (
                        None
                        if win_pct is None
                        else 1
                        + sum(
                            won + lost > 0 and won / (won + lost) < win_pct
                            for won, lost in counts.values()
                        )
                    )
                    row = {
                        "game_id": game["game_id"],
                        "game_date": day,
                        "season": season,
                        "team_id": team,
                        "opponent_id": opponent,
                        "designated_home": side == "home",
                        "neutral_site": neutral,
                        "bubble": bubble,
                        "covid_era": season == 2020,
                        "postgame_attendance": game["attendance"],
                        "postgame_empty_reported": empty,
                        "venue": game["venue"],
                        "venue_source": game.get("venue_source"),
                        "city": game["city"],
                        "venue_id": game["venue_id"],
                        "venue_role": mode,
                        "trip_game": trip,
                        "latitude": xy[0] if xy else None,
                        "longitude": xy[1] if xy else None,
                        "timezone": zone,
                        "venue_elevation_city_ft": ALTITUDE.get(city),
                        "denver_or_salt_lake": city in ALTITUDE if city else None,
                        "previous_game_date": previous["game_date"] if previous else None,
                        "rest_days": gap - 1 if gap is not None else None,
                        "b2b": gap == 1,
                        "three_in_four": sum(
                            (day - p["game_date"]).days <= 3 for p in history[team][-2:]
                        )
                        == 2,
                        "four_in_six": sum(
                            (day - p["game_date"]).days <= 5 for p in history[team][-3:]
                        )
                        == 3,
                        "travel_miles": distance_miles(previous["coordinates"], xy)
                        if previous and previous["coordinates"] and xy
                        else None,
                        "timezone_change_hours": timezone_hours(zone, day)
                        - timezone_hours(previous["timezone"], previous["game_date"])
                        if previous and previous["timezone"] and zone
                        else None,
                        "conference": conf,
                        "standings_through": standings_through,
                        "pregame_wins": counts[team][0],
                        "pregame_losses": counts[team][1],
                        "lottery_record_rank": lottery_rank,
                        "playoff_cutoff_seed": cutoff,
                        "schedule_wins_bound": schedule_limit,
                        "elimination_cutoff_seed": elimination_cutoff,
                        **seed,
                        "head_coach_id": coach["head_coach_id"] if coach else None,
                        "coach_source": coach["source"] if coach else None,
                        "coach_tenure_days": (
                            day
                            - date.fromisoformat(coach.get("tenure_from", coach["effective_from"]))
                        ).days
                        if coach and not acting
                        else None,
                        "midseason_coaching_change": coach["midseason"]
                        if coach and not acting
                        else None,
                        "interim_coach": (True if acting else coach["interim"]) if coach else None,
                        "offseason_coach_change": coach["offseason_change"]
                        if coach and not acting
                        else None,
                        "coach_role": coach_role,
                        # Postgame evidence of who coached; never a pregame feature.
                        "game_night_coach_id": night_coach["head_coach_id"]
                        if night_coach
                        else None,
                        "game_night_coach_name": night_coach.get("coach_name")
                        if night_coach
                        else None,
                        "game_night_coach_source": night_coach["source"] if night_coach else None,
                        "game_night_coach_role": night_role,
                    }
                    out.append(row)
                    points = game[f"{side}_pts"]
                    opp_points = game[f"{opponent_side}_pts"]
                    if points is not None and opp_points is not None and points != opp_points:
                        played_today.append((row, xy, regular, int(points > opp_points)))
            if len({row["team_id"] for row, *_ in played_today}) != len(played_today):
                raise ValueError(
                    f"Team plays two completed games on {day}; sort by verified tip first"
                )
            for row, xy, regular, won in played_today:
                team = row["team_id"]
                history[team].append({**row, "coordinates": xy})
                if regular:
                    counts[team][int(not won)] += 1
                    standings_through = day
    return pd.DataFrame(out)


def schedules(raw: Path) -> tuple[list[dict[str, Any]], dict[str, str]]:
    specs = (
        (raw, "nba_stats_schedules", "nba_schedule"),
        (raw / "espn", "espn_nba_schedules", "espn"),
        (raw / "crosswalk", "nba_crosswalk", "crosswalk"),
    )
    pins = {}
    with duckdb.connect() as db:
        for root, tag, view in specs:
            assets = checked_assets(root, (tag,))
            paths = []
            for name, item in sorted(assets.items()):
                paths.append(str(checked_asset(root, assets, name)))
                pins[f"{tag}/{name}"] = item["sha256"]
            db.read_parquet(paths, union_by_name=True).create_view(view)
        rows = db.sql("""
            WITH xwalk AS (
                SELECT nba_game_id, min(espn_game_id) AS espn_game_id
                FROM crosswalk
                WHERE nba_game_id IS NOT NULL AND match_confidence = 1
                GROUP BY 1 HAVING count(DISTINCT espn_game_id) = 1
            ), venue AS (
                SELECT DISTINCT game_id::VARCHAR AS id, venue_id::VARCHAR AS venue_id,
                       venue_full_name AS venue, venue_address_city AS city, venue_address_state AS state,
                       neutral_site AS espn_neutral, try_cast(attendance AS BIGINT) AS attendance
                FROM espn
            )
            SELECT DISTINCT g.game_id, g.season::INTEGER - 1 AS season, g.game_date::DATE AS game_date,
                   g.home_team_id,g.away_team_id,try_cast(g.home_pts AS INTEGER) AS home_pts,
                   try_cast(g.away_pts AS INTEGER) AS away_pts,v.* EXCLUDE (id)
            FROM nba_schedule g LEFT JOIN xwalk x ON g.game_id=x.nba_game_id
            LEFT JOIN venue v ON v.id=x.espn_game_id
            WHERE g.season >= 2002 AND left(g.game_id,3) IN ('002','004','005','006')
              AND g.home_team_id IS NOT NULL AND g.away_team_id IS NOT NULL
            ORDER BY 2,3,1
        """)
        keys = rows.columns
        records = [dict(zip(keys, row, strict=True)) for row in rows.fetchall()]
    if len({row["game_id"] for row in records}) != len(records):
        raise ValueError("Ambiguous schedule or venue match")
    return records, pins


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=Path("data/raw/m12-sdv"))
    parser.add_argument("--coordinates", type=Path, required=True)
    parser.add_argument(
        "--additional-coordinates", type=Path, nargs="*", default=[VENUE_COORDINATES]
    )
    parser.add_argument("--venue-overrides", type=Path, default=VENUE_OVERRIDES)
    parser.add_argument("--coaches", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    games, pins = schedules(args.raw)
    fill_missing_venues(games, args.venue_overrides)
    coords: dict[str, tuple[float, float]] = {}
    for path in (args.coordinates, *args.additional_coordinates):
        with path.open() as handle:
            for row in csv.DictReader(handle):
                if row["latitude"] and row["longitude"]:
                    key = row["arena_name"].strip().lower()
                    point = float(row["latitude"]), float(row["longitude"])
                    if coords.setdefault(key, point) != point:
                        raise ValueError(f"Conflicting coordinates for {key}")
    coaches = load_coaches(args.coaches) if args.coaches else {}
    completed = [
        row
        for row in games
        if row["home_pts"] is not None
        and row["away_pts"] is not None
        and row["home_pts"] != row["away_pts"]
    ]
    frame = ledger(completed, coords, coaches)
    args.output.mkdir(parents=True, exist_ok=False)
    with duckdb.connect() as db:
        db.register("ledger", frame)
        path = args.output / "game_context.parquet"
        db.execute(f"""
            COPY (SELECT * REPLACE (
                venue_source::VARCHAR AS venue_source,
                head_coach_id::VARCHAR AS head_coach_id, coach_source::VARCHAR AS coach_source,
                coach_tenure_days::BIGINT AS coach_tenure_days,
                midseason_coaching_change::BOOLEAN AS midseason_coaching_change,
                interim_coach::BOOLEAN AS interim_coach,
                offseason_coach_change::BOOLEAN AS offseason_coach_change,
                coach_role::VARCHAR AS coach_role,
                game_night_coach_id::VARCHAR AS game_night_coach_id,
                game_night_coach_name::VARCHAR AS game_night_coach_name,
                game_night_coach_source::VARCHAR AS game_night_coach_source,
                game_night_coach_role::VARCHAR AS game_night_coach_role
            ) FROM ledger ORDER BY season,game_date,game_id,team_id)
            TO {_quote(str(path))}
        """)
    (args.output / "manifest.json").write_text(
        json.dumps(
            {
                "version": "game-context-v3",
                "tier": "retrospective",
                "input_sha256": pins,
                "coordinates_sha256": {
                    str(path): sha256_path(path)
                    for path in (args.coordinates, *args.additional_coordinates)
                },
                "venue_overrides_sha256": sha256_path(args.venue_overrides),
                "coach_sha256": sha256_path(args.coaches) if args.coaches else None,
                "rows": len(frame),
                "future_or_unplayed_excluded": len(games) - len(completed),
                "output_sha256": sha256_path(path),
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
