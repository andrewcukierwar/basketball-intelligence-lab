"""Historical evaluation-only scorer on synthetic outcomes."""

import runpy
from pathlib import Path

import pandas as pd
import pytest

compare = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/m15_market_audit.py"))[
    "compare"
]


def test_missing_quote_and_pass_are_not_losses():
    df = pd.DataFrame(
        dict(
            game_id_str=["0042200101", "0042200102", "0042200103", "0042200104"],
            actual_margin=[3, 5, -2, 1],
            spread=[3, 4, -2, None],
            h2_margin=[4, 5, -2, 2],
            h2_win_prob=[0.6] * 4,
            apex_po_ens_margin=[3] * 4,
            apex_po_ens_prob=[0.6] * 4,
            moneyline=[0.5, None, 0.5, None],
            actual_total=[219] * 4,
            total=[216] * 4,
            apex_total=[218] * 4,
        )
    )
    r = compare(df, True)
    assert (r["eligible"], r["margin_n"], r["prob_n"], r["total"]["n"]) == (4, 3, 2, 4)
    assert r["margin"]["clusters"] == 1
    assert r["margin"]["h2"]["picks"] == dict(win=1, loss=0, push=1, **{"pass": 1})
    with pytest.raises(ValueError, match="Duplicated"):
        compare(pd.concat([df, df]), True)
    df["spread"] = None
    assert compare(df, True)["total"]["n"] == 4


def test_selected_line_source_sign_and_duplicates(tmp_path):
    import duckdb

    run = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/m15_market_audit.py"))[
        "run"
    ]
    db = duckdb.connect()
    db.execute(
        """copy (select '0022100001' game_id_str,yr season_end,false is_playoffs,
       date '2022-01-01' game_date,false is_standin,4 actual_margin,220 actual_total,
       3 h2_margin, .6 h2_win_prob,3 v1_margin,.6 v1_prob,3 apex_ens_v1_margin,.6 apex_ens_v1_prob,
       219 apex_total,NULL apex_po_ens_margin,NULL apex_po_ens_prob from (values (2021),(2022)) v(yr))
       to ? (format parquet)""",
        [str(tmp_path / "f.parquet")],
    )
    db.execute("""create table prices as select '0022100001' game_id, '2021-22' season,
       'close' phase,'spread' market,-3.0 as value,'sbr_xlsx' source_id,'source_label_only' clock_basis,
       false espn_derived,NULL::timestamp quote_clock_utc,NULL::timestamp reference_clock_utc""")
    for name in ("quotes", "lines"):
        db.execute("copy prices to ? (format parquet)", [str(tmp_path / f"{name}.parquet")])
    result = run(tmp_path / "f.parquet", tmp_path)
    assert result["close_RS_all"]["margin"]["market"]["bias"] == -1
    assert result["close_RS_all"]["selected_sources"][0]["source"] == "sbr_xlsx"
    assert result["open_RS_all"]["margin_n"] == 0
    db.execute("insert into prices select * from prices")
    db.execute("copy prices to ? (format parquet)", [str(tmp_path / "lines.parquet")])
    with pytest.raises(ValueError, match="duplicate market"):
        run(tmp_path / "f.parquet", tmp_path)
