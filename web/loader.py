"""Only boundary for nightly artifacts; synthetic snapshot until #865 lands."""

from math import sin


def snapshot() -> dict[str, object]:
    players = []
    for i, (name, team, position, offense, defense, projection) in enumerate(
        [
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
            ("Sam Lane", "DEN", "G", -0.8, -1.7, -3.1),
        ]
    ):
        impact = round(offense + defense, 1)
        history = [
            round(impact + (projection - impact) * day / 30 + 0.45 * sin(day * (i + 2) / 9), 2)
            for day in reversed(range(30))
        ]
        players.append(
            dict(
                id=i,
                name=name,
                team=team,
                position=position,
                offense=offense,
                defense=defense,
                impact=impact,
                projection=projection,
                history=history,
            )
        )
    return dict(
        source="Synthetic fixtures",
        version="JALEN demo v1",
        updated="2026-12-21T12:00:00Z",
        players=players,
        forecasts=[dict(home="NYK", away="DEN", margin=3.5, probability=0.61)],
        record=dict(
            games=42,
            rows=[
                dict(model="JALEN", rmse=11.4, loss=0.61, expected=58, observed=57),
                dict(model="Home +2", rmse=13.1, loss=0.69, expected=55, observed=57),
            ],
        ),
    )
