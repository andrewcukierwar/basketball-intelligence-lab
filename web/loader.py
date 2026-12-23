"""The site's only data source: the JSON folder that ``python -m bil.site.build`` writes.

``BILL_LIVE`` is the nightly runner's output folder. ``BILL_LIVE=synthetic`` serves made-up data
for tests and design work, and every page then says so. Missing or broken data is an error. It is
never replaced by made-up data.
"""

import json
import os
import re
from datetime import date, timedelta
from math import sin
from pathlib import Path

SCHEMA = "1"
FOLDER = re.compile(r"\d{8}T\d{6}Z")


class NoData(Exception):
    pass


def page(name: str, edition: str | None = None) -> object:
    """A page of the newest edition, or of the one that the reader's other pages came from."""
    source = os.environ.get("BILL_LIVE")
    if not source:
        raise NoData("Set BILL_LIVE to the nightly runner's output folder")
    if source == "synthetic":
        pages = synthetic()
        if name not in pages:
            raise KeyError(name)
        return pages[name]
    site = Path(source) / "site"
    try:
        chosen = edition or json.loads((site / "latest.json").read_text())["folder"]
        if not FOLDER.fullmatch(chosen):
            raise ValueError(chosen)
        folder = site / chosen
        schema = json.loads((folder / "edition.json").read_text())["schema"]
    except (OSError, ValueError, KeyError) as error:
        raise NoData("No site data yet: run python -m bil.site.build") from error
    if schema.split(".")[0] != SCHEMA:
        raise NoData(f"Site data has schema {schema}: rebuild it")
    path = folder / f"{name}.json"
    if not path.is_file():
        raise KeyError(name)
    return json.loads(path.read_text())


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


def synthetic() -> dict[str, object]:
    """Invented players and results in the real files' shape."""
    today = date(2026, 12, 21)
    days = [(today - timedelta(days=d)).isoformat() for d in reversed(range(30))]
    pages: dict[str, object] = {}
    players = []
    for i, (name, team, position, offense, defense, projection) in enumerate(PEOPLE):
        net = round(offense + defense, 2)
        start = net if projection is None else projection
        spark = [
            round(net + (start - net) * d / 30 + 0.45 * sin(d * (i + 2) / 9), 2)
            for d in reversed(range(30))
        ]
        players.append(
            dict(
                id=i, name=name, team=team, position=position, games=28, minutes=900 - 60 * i,
                offense=offense, defense=defense, net=net, net_sd=1.5, projection=projection,
                spark=spark,
            )
        )  # fmt: skip
        pages[f"players/{i}"] = dict(
            id=i, age=25, height="6-6", experience="3",
            projection=None if projection is None else dict(
                offense=round(projection - 0.5, 2), defense=0.5, net=projection
            ),
            history=[
                dict(day=d, offense=round(v - defense, 2), defense=defense, net=v, net_sd=1.5)
                for d, v in zip(days, spark, strict=True)
            ],
        )  # fmt: skip
    arms = {"jalen": (11.4, 0.61), "elo": (12.2, 0.64), "home": (13.1, 0.69)}
    pages |= {
        "edition": dict(
            id="", schema="1.0", synthetic=True, label="Synthetic", season="2026-27",
            opening="2026-10-20", day=today.isoformat(), as_of="2026-12-21T17:00:00+00:00",
            written_at="2026-12-21T17:10:00+00:00", data_through="2026-12-20", clock_given=False,
            model="Invented numbers", version="none", export="none", manifest_sha256="",
            sources="None. Every name and number is made up.",
        ),
        "players": dict(days=days, players=players),
        "record": dict(
            season=2026, games=42, played=42, sealed=0, first=days[0], last=days[-2],
            rows=[dict(key=k, rmse=r, mae=r - 2, log_loss=p, brier=0.21, winners=0.6)
                  for k, (r, p) in arms.items()],
            sealed_rows=[],
            calibration=[
                {"from": 0.2, "to": 0.5, "games": 20, "forecast": 0.4, "actual": 0.45,
                 "low": 0.26, "high": 0.66},
                {"from": 0.5, "to": 0.8, "games": 22, "forecast": 0.65, "actual": 0.64,
                 "low": 0.43, "high": 0.8},
            ],
            running=[dict(day=d, games=2 * n + 2, rmse={k: r + 6 / (n + 2) for k, (r, _) in arms.items()},
                          log_loss={k: p for k, (_, p) in arms.items()})
                     for n, d in enumerate(days[:-1])],
            log=[dict(game_id="0", date=days[-2], home="NYK", away="DEN", margin=3.5, chance=0.61,
                      actual=7, sealed=False)],
        ),
    }  # fmt: skip
    return pages
