"""Post-freeze descriptive #225 agreement for EPM v2 (#438, protocol §9, addendum 2 §8).

Diagnostic only (ADR-0001): it runs after the outer validation report exists, reads the
pinned 2024-25 Expected EPM capture and selects, tunes or calibrates nothing. No model or
feature module may import it.
"""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.data.pilot_sources import write_json
from bil.models.epm.v2_outer import MODELS, check_freeze
from bil.models.epm.v2_validate import REPORT, RESEARCH, _quote, verify_exports
from bil.models.epm_agreement import PINS, agreement, load_capture, load_ei, top_overlap

OUTPUT = RESEARCH / "epm-v2-external-diagnostic.json"


def diagnostic(data: Path, exports: Path) -> dict[str, Any]:
    check_freeze()
    if not REPORT.is_file():
        raise ValueError("the §9 diagnostic runs only after the outer validation report")
    verify_exports(exports)
    pin = PINS[2024]
    epm, capture = load_capture(data / "raw", 2024)
    ei_tables, ei_inputs = load_ei(data / "processed")
    ei = ei_tables[pin.ei_run, pin.ei_as_of]
    terminal = date(2025, 7, 1)
    tables: dict[str, dict[int, tuple[float, float]]] = {
        "ei_v1_original": {p: r.rating for p, r in ei.items()}
    }
    with duckdb.connect() as db:
        for model in MODELS:
            rows = db.execute(
                f"SELECT player_id, o_impact, d_impact FROM "
                f"read_parquet('{_quote(exports / f'{model}.parquet')}') "
                "WHERE season = 2024 AND as_of_date = ?",
                [terminal],
            ).fetchall()
            if not rows:
                raise ValueError(f"{model} has no 2025-07-01 snapshot")
            tables[model] = {int(p): (float(o), float(d)) for p, o, d in rows}
    cohort = sorted(
        p
        for p in epm
        if p in ei
        and ei[p].window_possessions >= 1000
        and all(p in table for table in tables.values())
    )
    target = np.asarray([[epm[p].offense, epm[p].defense, epm[p].total] for p in cohort])
    out = {}
    for name, table in tables.items():
        values = np.asarray([[*table[p], sum(table[p])] for p in cohort])
        out[name] = {
            **agreement(values, target),
            "top25_overlap": top_overlap(values[:, 2], target[:, 2], 25),
            "top50_overlap": top_overlap(values[:, 2], target[:, 2], 50),
        }
    return {
        "evidence": "Post-freeze descriptive external agreement (ADR-0001). Selects nothing.",
        "capture": capture,
        "ei_inputs": ei_inputs,
        "ei_snapshot": {"run": pin.ei_run, "as_of": pin.ei_as_of},
        "v2_snapshot": terminal.isoformat(),
        "cohort": {"players": len(cohort), "rule": "matched in every table; EI window >= 1,000"},
        "agreement": out,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument(
        "--exports", type=Path, default=Path("data/processed/epm_v2/outer-v1/combined")
    )
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    write_json(args.output, diagnostic(args.data, args.exports))


if __name__ == "__main__":
    main()
