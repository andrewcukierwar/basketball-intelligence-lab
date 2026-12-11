import importlib.util
import sys
from pathlib import Path

import duckdb

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def test_luck_rates_separate_pool_selection_from_same_day_and_late_observations(monkeypatch):
    monkeypatch.syspath_prepend(str(_SCRIPTS))
    spec = importlib.util.spec_from_file_location(
        "stint_split_validate", _SCRIPTS / "stint_split_validate.py"
    )
    assert spec is not None and spec.loader is not None
    validator = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, validator)
    spec.loader.exec_module(validator)
    with duckdb.connect() as db:
        db.execute("""
            CREATE TABLE attempts AS SELECT * FROM (VALUES
                (1,DATE '2022-01-01',DATE '2022-01-01','a','fg3',3,3,true),
                (2,DATE '2022-01-01',DATE '2022-01-01','a','fg3',0,3,false),
                (3,DATE '2022-01-02',DATE '2022-01-03','a','fg3',0,3,true),
                (4,DATE '2022-01-03',DATE '2022-01-03','a','fg3',0,3,true),
                (5,DATE '2022-01-03',DATE '2022-01-03','b','fg3',0,3,true),
                (6,DATE '2022-01-04',DATE '2022-01-04','a','fg3',0,3,true)
            ) a(id,day,known_day,shooter,shot,points,value,admitted)
        """)
        validator.prior_shooter_rates(db)
        results = db.sql("""
            SELECT id,pool,prior_tries,raw_swing FROM rated_luck
            WHERE id>=4 ORDER BY id,pool
        """).fetchall()
    assert results == [
        (4, "admitted", 1, 3),
        (4, "recorded", 2, 1.5),
        (5, "admitted", 0, 3),
        (5, "recorded", 0, 1.5),
        (6, "admitted", 3, 1),
        (6, "recorded", 4, 0.75),
    ]
