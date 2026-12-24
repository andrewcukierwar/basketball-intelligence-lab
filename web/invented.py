"""Invented players, teams and games in the shape of the real files, for tests and design work."""

import sys
from datetime import date, timedelta
from functools import cache
from math import sin
from pathlib import Path
from random import Random
from typing import Any

sys.path.append(str(Path(__file__).parents[1] / "src"))
from bil.site import explore, inplay, movers, props  # noqa: E402
from bil.site.roster import worth  # noqa: E402

FIRST = ("Ash", "Bo", "Cy", "Dee", "Eli", "Fox", "Gus", "Hal", "Ike")
PEOPLE = (
    ("Ellis Cole", "NYK", "G", 4.3, 1.1, 2.1),
    ("Miles Wells", "BOS", "F", 3.2, 1.7, 5.5),
    ("Leon West", "DEN", "C", 1.3, 2.8, 0.4),
    ("Kai Reid", "OKC", "G", 3.9, -0.5, 4.6),
    ("Jules Price", "DET", "F", 1.2, 1.5, 3.2),
    ("Jesse Gray", "SAS", "C", -1.5, 3.2, -1.3),
    ("Riley Nash", "NYK", "G", 2.4, -1.1, 0.9),
    ("Nico Hill", "MIA", "F", -0.4, 0.7, 2.6),
    ("Ari Parks", "PHX", "G", 0.6, -1.4, -2.2),
    ("Max Wade", "DAL", "F", -1.4, 0.2, 1.7),
    ("Toby Moss", "BOS", "C", -2.4, 0.6, -0.7),
    ("Sam Lane", "DEN", "G", -0.8, -1.7, None),
)


TYPES = (
    dict(name="Lead guard", about="Runs the offense and shoots off the dribble", share=0.7),
    dict(name="Stretch big", about="Spaces the floor from the frontcourt", share=0.3),
)


def explained(i: int, offense: float, defense: float) -> dict[str, object]:
    """The rest of a profile. Player 4 has too few minutes for most of it."""
    parts = {
        side: dict(
            scoring=round(v * 0.6, 2), threes=0.3, playmaking=-0.4, on_court=round(v * 0.4 + 0.1, 2)
        )
        for side, v in (("offense", offense), ("defense", defense))
    }
    parts["defense"] = dict(role=round(round(defense, 1) - 0.3, 1), on_court=0.3)
    factors = {
        side: dict(
            shooting=round(round(v, 1) - 0.4, 1), turnovers=0.3, rebounding=-0.1, free_throws=0.2
        )
        for side, v in (("offense", offense), ("defense", defense))
    }
    thin: dict[str, object] = dict(parts=parts, factors=None if i == 4 else factors, on_court=round(offense * 0.4 + 0.4, 2), skills=[], regular_minutes=300, types=[], similar=[], play_types={},
                matchups=None, happened=None)  # fmt: skip
    if i == 4:
        return thin
    sides = {
        s: round(v * 1.2, 2)
        for s, v in dict(offense=offense, defense=defense, net=offense + defense).items()
    }
    plays = [
        dict(name="Isolation", share=0.4, possessions=120, points=0.98, percentile=71),
        dict(name="Cut", share=0.05, possessions=15, points=1.2, percentile=None),
    ]
    return thin | dict(
        skills=[dict(name="Points per 75", value=24.1, percentile=88),
                dict(name="Turnovers per 75", value=2.2, percentile=40),
                dict(name="True shooting %", value=54.0 + i, percentile=5 * i),
                dict(name="Three-point tries per 75", value=3.0 + i % 5, percentile=50),
                dict(name="Three-point %", value=33.0 + i % 4, percentile=60)],
        types=[*TYPES],
        similar=[dict(id=100 + n, name=f"Past Player {n}", season=2018 + n, age=25, similarity=90 - 4 * n,
                      net=2.0 - n) for n in range(5)],
        play_types=dict(offense=plays, defense=plays[:1]),
        matchups=dict(possessions=800, faced=1.2, percentile=80, positions=dict(G=0.5, F=0.3, C=0.2),
                      most=[dict(id=1, possessions=60, points=14), dict(id=999, possessions=41, points=9)]),
        happened=dict(
            possessions=1500, sd=1.4, points=40.0,
            war=dict(raw=2.4, adjusted=2.35), raw=sides,
            luck=dict(offense=0.2, defense=-0.1, net=0.1),
            adjusted={s: round(v - 0.1, 2) for s, v in sides.items()},
            credit=dict(games=2, wpa=0.31, points=12.5,
                        parts=[dict(name="Shot quality", points=9.0, wpa=0.2),
                               dict(name="Turnovers", points=-3.5, wpa=-0.1)],
                        log=[dict(game_id=str(n), date=f"2026-12-{18 + n}", opponent="DEN", where=w,
                                  margin=m, points=6.2, wpa=0.15)
                             for n, (w, m) in enumerate((("home", 7), ("away", -4)))]),
        ),
    )  # fmt: skip


def teams(players: list[dict[str, Any]], days: list[str]) -> dict[str, Any]:
    out = []
    for n, (short, name) in enumerate((("NYK", "New York"), ("DEN", "Denver"), ("BOS", "Boston"))):
        squad = [p for p in players if p["team"] == short] or players[:2]
        out.append(dict(
            id=n, abbreviation=short, name=name, wins=18 - 3 * n, losses=10 + 3 * n,
            margin=5.1 - 4 * n, strength=6.0 - 3 * n, rotation=9.1, rotation_recent=9.6,
            order_cost=1.2, order_cost_recent=1.0 + 0.3 * n,
            players=[dict(id=p["id"], name=p["name"], net=p["net"], games=28, minutes=31.5, recent=29.0)
                     for p in squad] + [dict(id=999, name=None, net=None, games=2, minutes=3.0, recent=0.6)],
            lineups=[dict(players=[1, 2, 3, 4, 5], names=[p["name"] for p in players[:5]], possessions=310,
                          offense=118.2, defense=109.9, net=8.3, expected=4.4)] if n < 2 else [],
            games=[dict(game_id=str(k), date=days[-2 - k], opponent="DEN", where="home", margin=7 - 3 * k)
                   for k in range(4)],
        ))  # fmt: skip
    return dict(teams=out, possession_games=373, games=435)


def slate() -> dict[str, object]:
    """Two games. Player 100 + n plays for the home team, 200 + n for the away team."""
    pages: dict[str, object] = {}
    listed = []
    for n, (home, away) in enumerate((("NYK", "BOS"), ("DEN", "OKC"))):
        i = f"002260050{n}"
        squads: dict[str, Any] = {}
        for side, start, name in (("home", 100, "North"), ("away", 200, "South")):
            squad = []
            for k, who in enumerate(FIRST):
                weight = 34.0 - 3 * k
                hurt = k == 8
                squad.append(
                    dict(
                        id=start + k,
                        name=f"{who} {name}",
                        status="out" if hurt else "none",
                        options=dict(
                            none=[weight, 0.0],
                            available=[weight, 0.0],
                            probable=[weight * 0.9, weight * 0.1],
                            questionable=[weight * 0.5, weight * 0.5],
                            doubtful=[weight * 0.1, weight * 0.9],
                            out=[0.0, weight],
                        ),
                        usual=weight,
                        long_out=0.0,
                        height=75.0 + k,
                        new=False,
                        offense=2.5 - 0.6 * k,
                        defense=0.8 - 0.2 * k,
                        rated=True,
                        weekly_offense=2.0 - 0.5 * k,
                        weekly_defense=0.5,
                        net_sd=1.5,
                        typical=weight,
                        recent=weight,
                    )
                )
            squads[side] = dict(
                id=start,
                reported=side == "home" or not n,
                offense=0.4 * (side == "home"),
                defense=0.0,
                absent_others=0.0,
                players=squad,
            )
        slopes = dict(
            net=0.9,
            net_pace=0.0,
            net_reported=0.0,
            lost=0.5,
            largest=0.2,
            tilt=0.0,
            long_out=0.1,
            home_lost=0.0,
            tired_lost=0.0,
            new=0.0,
            net_early=0.0,
            home_dog=0.0,
            product=0.0,
        )
        kernel = dict(
            game_id=int(i),
            **squads,
            slopes=slopes,
            rest=2.0,
            stakes=0.0,
            fixed=dict(
                scale=1.0,
                home=1.0,
                pace=0.0,
                early=0.1,
                b2b_home=0.0,
                b2b_away=0.0,
                home_lost_center=55.0,
            ),
            chance=dict(start=0.0, slope=0.14, lost=0.0, other=0.0, clip=0.5),
            total=dict(
                pace=99.0,
                home_edge=2.5,
                rest=226.0,
                slopes=dict(offence=0.6, defence=0.5, mismatch=0.0, missing_minutes=-1.0),
            ),
        )
        row: dict[str, Any] = dict(
            id=i,
            tip=f"2026-12-22T0{n}:30:00+00:00",
            home=home,
            away=away,
            neutral=False,
            margin=2.4,
            chance=0.58,
            total=226.4,
            home_points=114.4,
            away_points=112.0,
            blowout=0.12,
            overtime=0.05,
            pace=99.0,
            made="before",
            report=dict(
                published="2026-12-21T22:00:00+00:00",
                cutoff=f"2026-12-22T0{n}:00:00+00:00",
                home_in=True,
                away_in=not n,
                current=True,
            ),
        )
        spread = {
            k: 4.0 * j for j, k in enumerate(("p05", "p10", "p25", "p50", "p75", "p90", "p95"), -3)
        }
        stat = dict(mean=12.3, p10=5, p25=8, p50=12, p75=16, p90=21)
        listed.append(row)
        page, pages[f"props/{i}.bin"] = drawn(home, away)
        pages[f"props/{i}"] = page | dict(id=i)
        pages[f"games/{i}"] = row | dict(
            ranges={
                k: {q: round(row[k] + v, 1) for q, v in spread.items()}
                for k in ("margin", "total", "home_points", "away_points")
            },
            reports=[],
            players=[
                dict(
                    id=p["id"],
                    name=p["name"],
                    team=s,
                    status=None,
                    minutes=p["usual"],
                    if_active=p["usual"],
                    active=1.0,
                    combined={},
                    stats=dict.fromkeys(
                        ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov", "pf"), stat
                    ),
                )
                for s, t in squads.items()
                for p in t["players"]
                if p["status"] != "out"
            ],
            whatif=dict(margin_errors=[-25.0, -10.0, 0.0, 10.0, 25.0], game=kernel),
        )
    return pages | {"games": dict(day="2026-12-21", games=listed)}


def season() -> dict[str, object]:
    """Three teams with made-up endings."""
    rows = []
    for k, (team, name) in enumerate((("NYK", "New York Knicks"), ("BOS", "Boston Celtics"),
                                      ("LAL", "Los Angeles Lakers"))):  # fmt: skip
        good = 1 - 0.45 * k
        seeds = [round(max(0.0, 0.2 - abs(i - 14 * (1 - good)) * 0.04), 2) for i in range(15)]
        seeds = [round(v / sum(seeds), 4) for v in seeds]
        rows.append(dict(
            id=team, name=name, conference="West" if k == 2 else "East", won=20 - 5 * k, lost=8 + 5 * k,
            strength=6.0 - 5 * k, wins=dict(mean=56.0 - 14 * k, p10=50 - 14 * k, p50=56 - 14 * k, p90=62 - 14 * k),
            win_spread={"from": 46 - 14 * k, "chances": [0.01, 0.04, *[0.05] * 18, 0.04, 0.01]},
            seeds=seeds, top_six=round(sum(seeds[:6]), 4), play_in=round(sum(seeds[6:10]), 4),
            reached=[round(good * v, 4) for v in (0.999, 0.7, 0.45, 0.3, 0.2)],
            picks=[0.0] * 16 if k == 0 else [round(0.05 * k, 3)] * 16,
        ))  # fmt: skip
    people = [dict(id=i + 1, name=p[0], team=p[1] or "NYK", chance=round(0.5 / (i + 1), 3), games=26 - 6 * i,
                   eligible=round(0.95 - 0.3 * i, 2)) for i, p in enumerate(PEOPLE[:3])]  # fmt: skip
    return dict(
        draws=10000,
        games_left=820,
        teams=rows,
        awards=dict(mvp=people, dpoy=people[1:], roy=people[:1]),
    )


def roster(players: list[dict[str, Any]]) -> dict[str, Any]:
    """Made-up worth, and a schedule with one back-to-back."""
    teams = ["NYK", "DEN", "LAL", "BOS"]
    rows = [
        dict(id=p["id"], name=p["name"], team=i % 3, minutes=34.0 - 2 * i, share=0.85, experience=2 + 4 * i,
             offense=[4.0 - i - 0.3 * y for y in range(6)], defense=[1.0 - 0.2 * y for y in range(6)],
             net=[5.0 - i - 0.5 * y for y in range(6)], sd=[1.2 + 0.4 * y for y in range(6)])
        for i, p in enumerate(players)
    ]  # fmt: skip
    games = [
        {"date": f"2026-12-{d}", "home": h, "away": a, "edge": e, "spread": 13.0}
        for d, h, a, e in ((22, 0, 1, 1.0), (23, 2, 0, 0.0), (26, 0, 3, 12.0), (28, 3, 0, -2.0))
    ]  # fmt: skip
    points = {str(y): [round(60 / (n + 1) ** 0.6 + 8 * y, 1) for n in range(30)] for y in range(1, 5)}  # fmt: skip
    return dict(
        day="2026-12-21", scales=[0.93, 0.85], spare=-1.335, move=0.66, move_sd=0.22, win_per_point=0.03, teams=teams,
        picks={"drafted": 600, "from": 2003, "to": 2022, "points": points}, players=rows, games=games,
    )  # fmt: skip


def styles(players: list[dict[str, Any]]) -> dict[str, object]:
    """Made-up style numbers in the shape of ``bil.site.styles``: a few past seasons and this one."""
    names = ("Usage", "Threes, share of shots", "Free throw tries per 100 shots", "Assist rate",
             "Turnovers per 75", "Offensive rebound rate", "Defensive rebound rate", "Steals per 75",
             "Blocks per 75", "Fouls per 75", "Height")  # fmt: skip
    units = ("%", "%", "", "%", "", "%", "%", "", "", "", "in")
    draw = Random(892)
    rows: list[tuple[Any, ...]] = []
    for n in range(60):
        started, age, net = 2010 + n % 13, 20.5 + n % 9, draw.uniform(-3, 5)
        size, ball = draw.gauss(0, 1), draw.gauss(0, 1)
        for later in range(1 + n % 7):
            if later == 3 and n % 5 == 0:
                continue  # too few minutes that season
            at = started + later
            rows.append((100 + n, at, "NYK" if n % 2 else "DEN", age + later, 900 + 10 * n,
                         round(net - 0.4 * later, 2) if at >= 2016 else None, size, ball))  # fmt: skip
    past = {r[0]: f"Past Player {r[0] - 100}" for r in rows}
    seen = [p for p in players if p["type"]]
    rows += [
        (p["id"], 2026, p["team"], 24.0, p["minutes"], p["net"], draw.gauss(0, 1), draw.gauss(0, 1))
        for p in seen
    ]  # noqa: E501
    big, busy = (0, -1, 1, -1, 0, 1, 1, -1, 1, 1, 1), (1, -1, 1, 1, 1, 0, 0, 0, 0, 0, 0)
    z = [[round(60 * (b * r[6] + u * r[7])) + 7 * ((i * 5 + n) % 7) for n, r in enumerate(rows)]
         for i, (b, u) in enumerate(zip(big, busy, strict=True))]  # fmt: skip
    ids, seasons, teams, ages, minutes, nets, sizes, balls = (
        list(c) for c in zip(*rows, strict=True)
    )
    return dict(
        season=2026,
        style=[dict(key=n.split(",")[0].lower(), name=n, unit=u, mean=79.0 if u == "in" else 15.0, sd=3.0)
               for n, u in zip(names, units, strict=True)],
        middle=[0.0] * 11,
        axes=[dict(share=0.4, weights=[b / 3 for b in big]), dict(share=0.2, weights=[b / 2.2 for b in busy])],
        types=[dict(name=t["name"], about=t["about"], family=f, x=x, y=0.0)
               for t, f, x in zip(TYPES, ("Guards", "Bigs"), (-1.5, 1.5), strict=True)],
        families=["Guards", "Bigs"],
        names={str(i): n for i, n in past.items()} | {str(p["id"]): p["name"] for p in seen},
        rows=dict(id=ids, season=seasons, team=teams, age=ages, minutes=minutes, net=nets,
                  type=[int(s > 0) for s in sizes], z=z,
                  x=[round(sum(b / 3 * c[n] for b, c in zip(big, z, strict=True)) / 100, 3) for n in range(len(ids))],
                  y=[round(sum(b / 2.2 * c[n] for b, c in zip(busy, z, strict=True)) / 100, 3) for n in range(len(ids))]),
    )  # fmt: skip


WINDOWS = {"week": (22, "2026-12-14"), "month": (34, "2026-11-21"), "season": (42, "2026-10-20")}


def windows(arms: dict[str, tuple[float, float]]) -> dict[str, object]:
    """Made-up scores for each rolling window."""
    return {k: dict(games=n, first=first, last="2026-12-20", without_line=0, unpriced=[],
                    rows=[dict(key=a, rmse=round(r + n / 100, 2), mae=r - 2, log_loss=p, brier=0.21, winners=0.5, right=n // 2)
                          for a, (r, p) in arms.items()])
            for k, (n, first) in WINDOWS.items()}  # fmt: skip


def impact() -> dict[str, object]:
    """Made-up yardsticks in the shape of ``bil.site.impact_bench``."""

    def tests(net: float) -> dict[str, object]:
        values = dict(margin_r2=0.2 - net / 50, winpct_r=0.9 - net / 20, net_rmse=net + 0.2,
                      net_rmse_centered=net)  # fmt: skip
        return {k: dict(value=round(v, 4), interval=[round(0.8 * v, 4), round(1.2 * v, 4)], rank=[1, 2])
                for k, v in values.items()}  # fmt: skip

    def board(games: int, ours: float | None) -> dict[str, object]:
        return dict(
            games=games, first_game="2026-10-20", scored_through="2026-12-20",
            updated_utc="2026-12-21T15:00:00+00:00",
            rows=[dict(id=n.lower(), name=n, maker="Nobody", url="https://example.com", label="saved",
                       record=dict(w=20, l=22), offset=0.1, tests=tests(v)) for n, v in (("Alpha", 2.5), ("Beta", 3.5))],
            reference=[dict(id="baseline_zero", name="Everyone 0 (floor)", description="No ratings.", tests=tests(4.8))],
            jalen=None if ours is None else dict(coverage=0.99, record=dict(w=25, l=17), offset=1.0, tests=tests(ours)),
            why="its files are from different updates" if ours is None else None,
        )  # fmt: skip

    return dict(
        season="2026-27", model="none", url="https://hoopimpactbench.org/",
        retrieved_at="2026-12-21T16:00:00+00:00", fetch_failed=None,
        boards=dict(daily=board(42, 3.0), preseason=board(60, None)),
        margins={k: dict(games=n, left_out=0, first=first, last="2026-12-20",
                         rows=[dict(id=i, rmse=round(r + n / 100, 2)) for i, r in
                               (("jalen", 12.1), ("alpha", 11.9), ("beta", 12.4), ("pregame", 12.6), ("close", 12.2))])
                 for k, (n, first) in WINDOWS.items()},
        margins_why=None,
    )  # fmt: skip


def fantasy(players: list[dict[str, Any]]) -> dict[str, object]:
    stats = ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov", "fgm", "fga", "ftm", "fta", "oreb")
    base = (20.0, 7.0, 5.0, 2.0, 1.2, 0.8, 2.5, 7.5, 16.0, 3.0, 4.0, 1.5)
    rows = [
        dict(
            id=p["id"], name=p["name"], position=p["position"], team=p["team"] or "NYK",
            minutes=34.0 - i, share=0.9, left=54, week=3 if i else 0, missed=0,
            rates={k: round(v * (1 + 0.3 * sin(i * 5 + j)), 2)
                   for j, (k, v) in enumerate(zip(stats, base, strict=True))},
            today=None if i % 2 else dict(minutes=33.0, active=0.95, **dict(zip(stats[:7], base[:7], strict=True))),
        )
        for i, p in enumerate(players)
    ]  # fmt: skip
    gains = [dict(id=p["id"], name=p["name"], minutes=30.0, more=5.5,
                  extra=dict(pts=3.1, reb=1.0, ast=0.8), role=dict(pts=0.7, ast=0.2)) for p in players[:2]]  # fmt: skip
    gone = [dict(id=9, name="Sam Lane", minutes=28.0)]
    return dict(
        players=rows, alerts=[dict(game_id="0022600500", team="NYK", out=gone, gains=gains)]
    )


@cache
def drawn(home: str, away: str) -> tuple[dict[str, object], bytes]:
    """Made-up draws of one game. The first two home players score together."""
    rng, n = Random(800), 1500
    points = [[rng.randint(95, 130) for _ in range(n)] for _ in range(2)]
    columns, people = list(points), []
    lift = [rng.gauss(0, 5) for _ in range(n)]
    order = [start + k for start in (100, 200) for k in range(9)]
    for i in order:
        k = i % 100
        box = [
            [max(0, round(rng.gauss(mean * (1 - k / 12), mean / 3) + (lift[j] if i < 102 and not s else 0)))
             for j in range(n)]
            for s, mean in enumerate((25, 9, 6, 3, 1, 1, 3, 2))
        ]  # fmt: skip
        columns += [[255 if i == 101 and j % 5 == 0 else v for j, v in enumerate(c)] for c in box]
    data = b"".join(bytes(c) for c in columns)
    d = props.Draws(data, order, n)
    for i in order:
        side, k = ("home", "North") if i < 200 else ("away", "South"), i % 100
        people.append(dict(id=i, name=f"{FIRST[k]} {side[1]}", side=side[0], linked=False,
                           minutes=34.0 - 2 * k, **props.summary(d, i)))  # fmt: skip
    return dict(id="", home=home, away=away, draws=n, order=order, players=people), data


def in_play(today: date) -> dict[str, object]:
    """Two finished games, and one of today's two being played."""
    fit = inplay.load()

    def played(seed: int, moments: int) -> list[list[float]]:
        """A made-up score every 24 seconds."""
        random, score, points = Random(seed), [0, 0], []
        t = inplay.Tracker()
        for n in range(moments + 1):
            if n:
                score[random.random() < 0.5 - seed / 100] += random.choice((0, 2, 2, 3))
            t.period, t.left = min(n * 24 // 720 + 1, 4), 720 - n * 24 % 720 if n < 120 else 0
            t.score, t.over = (score[0], score[1]), n == 120
            row = inplay.row(t, 4.0, 226.0, fit)
            points.append(
                [
                    24.0 * n,
                    *score,
                    round(row["win"], 4),
                    round(row["margin"], 1),
                    round(row["total"], 1),
                ]
            )
        return points

    pages: dict[str, object] = {}
    listed = []
    for n, (home, away) in enumerate((("NYK", "DEN"), ("BOS", "OKC"))):
        points = played(n + 3, 120)
        _, us, them, *_ = points[-1]
        chances = [p[3] for p in points]
        row = dict(
            id=f"002260040{n}",
            date=(today - timedelta(days=n + 1)).isoformat(),
            home=home,
            away=away,
            home_points=us,
            away_points=them,
            low=min(chances) if us > them else 1 - max(chances),
            swings=3.1 + n,
            played=2880.0,
        )
        listed.append(row)
        pages[f"replays/{row['id']}"] = row | dict(points=points)
    before = inplay.pregame(4.0, 226.0, fit)
    pages["inplay"] = dict(
        games=[
            dict(
                id=f"002260050{n}",
                home=h,
                away=a,
                tip="2026-12-22T00:00:00+00:00",
                win=0.62,
                margin=4.0,
                total=226.0,
                **before,
            )
            for n, (h, a) in enumerate((("NYK", "BOS"), ("DEN", "OKC")))
        ],
        replays=listed,
        played=3,
        seasons=[2020, 2025],
        check=dict(
            all=dict(states=960, log_loss=0.47, brier=0.158),
            parts=[
                dict(part=p, states=240, log_loss=0.6 - 0.1 * n, brier=0.2 - 0.03 * n)
                for n, p in enumerate(inplay.PARTS)
            ],
            groups=[
                dict(states=96, forecast=0.05 + n / 10, happened=0.06 + n / 10.4) for n in range(10)
            ],
        ),
    )
    # The game being played: 86 moments in, heard ten minutes ago.
    points = played(5, 86)
    t = inplay.Tracker(
        period=3, left=96.0, score=(int(points[-1][1]), int(points[-1][2])), ball=0, fouls=[5, 2]
    )
    heard = "2026-12-22T02:00:00+00:00"
    pages["live/now"] = dict(
        day=today.isoformat(),
        checked=heard,
        games={
            "0022600500": dict(
                **inplay.row(t, 4.0, 226.0, fit),
                problem=None,
                received=heard,
                happened=heard,
                made=heard,
                revision="1",
                points=points,
            )
        },
        unread={},
    )
    return pages


def sleeper(players: list[dict[str, Any]]) -> tuple[dict[str, object], dict[str, object]]:
    """A Lock-In league halfway through a week, and the tip-off times."""
    who = {str(100 + p["id"]): p for p in players}
    games = [
        ("2026-12-22", "NYK", "BOS"), ("2026-12-22", "DEN", "OKC"),
        ("2026-12-25", "NYK", "DET"), ("2026-12-25", "BOS", "DEN"), ("2026-12-25", "SAS", "DAL"),
        ("2026-12-26", "MIA", "PHX"), ("2026-12-27", "OKC", "NYK"), ("2026-12-27", "BOS", "DAL"),
        ("2026-12-29", "NYK", "BOS"), ("2026-12-30", "DEN", "DET"), ("2026-12-31", "DAL", "MIA"),
        ("2027-01-02", "DAL", "NYK"), ("2027-01-03", "BOS", "SAS"),
    ]  # fmt: skip
    slate = [
        dict(game_id=str(900 + n), date=day, week=10 if day < "2026-12-28" else 11,
             status="complete" if day < "2026-12-24" else "pre_game",
             home=dict(team=home), away=dict(team=away))
        for n, (day, home, away) in enumerate(games)
    ]  # fmt: skip

    def box(sid: str, game: str, pts: int) -> dict[str, object]:
        return dict(
            player_id=sid,
            game_id=game,
            team=who[sid]["team"],
            stats=dict(min=33.0, pts=pts, reb=4, ast=2),
        )

    def roster(number: int, held: list[int], starters: list[int]) -> dict[str, object]:
        return dict(
            roster_id=number, owner_id=f"u{number}", players=[str(100 + i) for i in held],
            starters=[str(100 + i) for i in starters], reserve=None, settings=dict(waiver_budget_used=10),
        )  # fmt: skip

    rosters = [roster(1, [0, 1, 2, 3, 4], [0, 1, 2, 3]), roster(2, [5, 6, 7, 8], [6, 7, 5, 8])]
    raw: dict[str, object] = dict(
        league=dict(name="The Invented League", season="2026", sport="nba",
                    roster_positions=["G", "F", "C", "UTIL", "BN"],
                    settings=dict(game_mode=1, waiver_budget=100),
                    scoring_settings=dict(pts=1.0, reb=1.25, ast=1.5, stl=3.0, blk=3.0, to=-1.5,
                                          fgmi=-0.5, oreb=0.25, dd=0.0)),
        week=10, users=[dict(user_id="u1", display_name="Tester"), dict(user_id="u2", display_name="Rival")],
        rosters=rosters,
        matchups=[dict(roster_id=n, matchup_id=1, starters=r["starters"]) for n, r in enumerate(rosters, 1)],
        locks=[dict(roster_id=1, starters=rosters[0]["starters"], starters_games={"102": "901"}),
               dict(roster_id=2, starters=rosters[1]["starters"], starters_games="{}")],
        players={sid: dict(full_name=p["name"], team=p["team"], injury_status="Out" if p["id"] == 3 else None,
                           fantasy_positions=dict(G=["PG", "SG"], F=["SF", "PF"], C=["C"])[p["position"]])
                 for sid, p in who.items()},
        stats=[box("100", "900", 52), box("101", "900", 9), box("102", "901", 33), box("106", "900", 20)],
        schedule=slate, trending=[dict(player_id="109", count=1234)],
    )  # fmt: skip
    tips = [dict(day=day, tip=f"{day}T23:00Z", home=home, away=away) for day, home, away in games]
    return dict(now="2026-12-24T17:00:00+00:00", raw=raw), dict(games=tips)


@cache
def synthetic() -> dict[str, object]:
    """Invented players and results in the real files' shape."""
    today = date(2026, 12, 21)
    days = [(today - timedelta(days=d)).isoformat() for d in reversed(range(31))]
    pages: dict[str, Any] = {}
    players: list[dict[str, Any]] = []
    for i, (name, team, position, offense, defense, projection) in enumerate(PEOPLE):
        net = round(offense + defense, 2)
        start = net if projection is None else projection
        spark = [
            round(net + (start - net) * d / 30 + 0.45 * sin(d * (i + 2) / 9), 2)
            for d in reversed(range(31))
        ]
        players.append(
            dict(
                id=i, name=name, team=team, position=position, games=28, minutes=900 - 60 * i,
                offense=offense, defense=defense, net=net, net_sd=1.5, projection=projection,
                spark=spark[-30:],
                debut=None if i else "2026-11-02", type=TYPES[i % 2]["name"],
            )
        )  # fmt: skip
        pages[f"players/{i}"] = dict(
            id=i, age=21.5 + i % 7, height="6-6", experience="3",
            projection=None if projection is None else dict(
                offense=round(projection - 0.5, 2), defense=0.5, net=projection
            ),
            history=[
                dict(day=d, offense=round(v - defense, 2), defense=defense, net=v, net_sd=1.5)
                for d, v in zip(days, spark, strict=True)
            ],
            **explained(i, offense, defense),
        )  # fmt: skip
    held = roster(players)
    for r in held["players"]:  # as the site build does
        full = None if r["id"] == 4 else worth(r, held)[0]
        players[r["id"]]["war"] = full and full["wins"]
        pages[f"players/{r['id']}"]["war"] = full and dict(
            full, minutes=r["minutes"], share=r["share"]
        )
    grouped = teams(players, days)
    pages["sleeper"], pages["schedule"] = sleeper(players)
    pages |= explore.pages(
        players, {p["id"]: pages[f"players/{p['id']}"] for p in players}, grouped["teams"],
        today.isoformat(),
    )  # fmt: skip
    arms = {"jalen": (11.4, 0.61), "elo": (12.2, 0.64), "home": (13.1, 0.69)}
    pages |= {
        "edition": dict(
            id="", schema="1.0", synthetic=True, label="Synthetic", season="2026-27",
            opening="2026-10-20", day=today.isoformat(), as_of="2026-12-21T17:00:00+00:00",
            written_at="2026-12-21T17:10:00+00:00", data_through="2026-12-20", clock_given=False,
            model="Invented numbers", version="none", export="none", manifest_sha256="",
            sources="None. Every name and number is made up.",
            signed=None, receipt_sha256=None,
        ),
        "players": dict(days=days[-30:], players=players, last="2025–26"),
        "teams": grouped,
        "fantasy": fantasy(players),
        "season": season(),
        "roster": held,
        **slate(),
        **in_play(today),
        "record": dict(
            season=2026, games=42, played=42, sealed=0, signed=0, first=days[0], last=days[-2],
            rows=[dict(key=k, rmse=r, mae=r - 2, log_loss=p, brier=0.21, winners=0.6)
                  for k, (r, p) in arms.items()],
            sealed_rows=[],
            windows=windows({**arms, "joint": (11.5, 0.612)}),
            calibration=[
                {"from": 0.2, "to": 0.5, "games": 20, "forecast": 0.4, "actual": 0.45,
                 "low": 0.26, "high": 0.66},
                {"from": 0.5, "to": 0.8, "games": 22, "forecast": 0.65, "actual": 0.64,
                 "low": 0.43, "high": 0.8},
            ],
            running=[dict(day=d, games=2 * n + 2, rmse={k: r + 6 / (n + 2) for k, (r, _) in arms.items()},
                          log_loss={k: p for k, (_, p) in arms.items()})
                     for n, d in enumerate(days[:-1])],
            log=[dict(game_id=str(n), date=d, home="NYK", away="DEN", margin=3.5, chance=0.61,
                      actual=7, sealed=False, signed=False) for n, d in enumerate((days[-2], "2026-11-25", "2026-10-25"))],
            market=dict(
                season=2026, retrieved_at="2026-12-21T16:00:00+00:00", fetch_failed=None, games=42,
                without_line=0, last=days[-2], gap=dict(rmse=0.3, low=-0.2, high=0.8),
                windows=windows({**arms, "joint": (11.5, 0.612), "close": (11.1, 0.6)}),
                rows=[dict(key=k, rmse=r, mae=r - 2, log_loss=p, brier=0.21, winners=0.6)
                      for k, (r, p) in {**arms, "close": (11.1, 0.6)}.items()],
                calibration=[{"from": 0.5, "to": 0.8, "games": 22, "forecast": 0.64, "actual": 0.64,
                              "low": 0.43, "high": 0.8}],
            ),
        ),
        "impact": dict(board=impact()),
        "styles": styles(players),
    }  # fmt: skip
    held_games = {k.split("/")[1]: v for k, v in pages.items() if k.startswith("games/")}
    people = {p["id"]: pages[f"players/{p['id']}"] for p in players}
    pages["movers"] = movers.page(players, people, held_games, today.isoformat())
    return pages | past(players, pages)


def past(players: list[dict[str, Any]], pages: dict[str, Any]) -> dict[str, Any]:
    """Two made-up finished seasons in the shape of ``bil.site.seasons``; only one has forecasts."""
    out: dict[str, Any] = {"seasons/index": dict(seasons=[2025, 2017], forecasts_from=2018)}
    for season in (2025, 2017):
        # The best player of this season was not the best then, and one had not started.
        listed: list[dict[str, Any]] = [
            p | dict(offense=round(p["offense"] / (3 if p["id"] == 0 else 1), 2), games=70 - p["id"],
                     minutes=2400 - 150 * p["id"], war=round(9.0 - p["id"], 2), debut=None)
            for p in players if p["id"] != 3
        ]  # fmt: skip
        for p in listed:
            p["net"] = round(p["offense"] + p["defense"], 2)
        kept = ("skills", "types", "similar", "play_types", "id", "age", "height", "history",
                "projection", "regular_minutes")  # fmt: skip
        moves: list[dict[str, Any]] = sorted(
            (p | dict(change=round(p["net"] - p["projection"], 2))
             for p in listed if p["projection"] is not None),
            key=lambda p: -p["change"],
        )  # fmt: skip
        out |= {
            f"seasons/{season}/players": dict(
                season=season, opening=f"{season}-10-21", day=f"{season + 1}-04-12", days=[],
                players=listed, last=f"{season}–{season % 100 + 1}",
            ),
            f"seasons/{season}/teams": pages["teams"],
            f"seasons/{season}/fantasy": dict(
                players=[p | dict(share=1.0, left=70, week=0, today=None)
                         for p in pages["fantasy"]["players"]], alerts=[],
            ),
            f"seasons/{season}/movers": dict(
                since=f"{season}-10-21", day=f"{season + 1}-04-12", regular=1000,
                players=len(moves), up=moves[:3], down=moves[::-1][:3],
            ),
            **{f"seasons/{season}/players/{p['id']}": {
                k: pages[f"players/{p['id']}"][k] for k in kept} for p in listed},
        }  # fmt: skip
    out["seasons/2025/record"] = pages["record"] | dict(season=2025, past=True, market=None)
    names = ("season", "player_id", "name", "impact")
    rows = [[2025, p["id"], p["name"], p["net"]] for p in out["seasons/2025/players"]["players"]]
    out["seasons/explore"] = dict(
        about=dict(name="past_seasons", about="One row per player and season", hindsight=False, rows=len(rows),
                   columns=[dict(name=n, type="text" if n == "name" else "number", about=n) for n in names],
                   sample=rows[:3]),
        table=dict(columns=list(names), values=[list(v) for v in zip(*rows, strict=True)]),
    )  # fmt: skip
    return out
