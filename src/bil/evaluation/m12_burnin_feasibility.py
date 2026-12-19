"""Read-only upper bound for the Dec 16–30 #704 gate. Never authorizes enrollment."""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any

from bil.evaluation import m12_live_burnin as burnin
from bil.evaluation import m12_preregistration_v2 as prereg
from bil.models.availability_170_daily import DEFAULT_TIMESTAMP_SLA

START = date(2026, 12, 16)
END = date(2026, 12, 30)


def assess(
    rows: Sequence[Mapping[str, Any]],
    sealer_root: Path,
    cutoff: datetime,
    *,
    verify_fn: burnin.VerifyFn | None = None,
) -> dict[str, Any]:
    """Rebuild #704 evidence from disk. Every scheduled game stays in the denominator."""
    if cutoff.utcoffset() is None:
        raise ValueError("cutoff must have a timezone")
    if not sealer_root.is_dir():
        raise ValueError(f"missing sealer root {sealer_root}")
    missed_deadlines: list[datetime] = []
    seen: set[str] = set()
    days: list[dict[str, str | int]] = []
    for offset in range((END - START).days + 1):
        day = START + timedelta(days=offset)
        report = burnin.build_day_report(
            day=day,
            schedule_rows=rows,
            sealer_root=sealer_root,
            lean_payload={},  # Gate uses seals only. No capture or lean stores needed.
            verify_fn=verify_fn,
            now=cutoff,
        )
        verified = remaining = awaiting_receipt = unresolved = missed = 0
        for game in report["games"]:
            game_id = game["game_id"]
            if game_id in seen:
                raise ValueError(f"duplicate game in burn-in window {game_id}")
            seen.add(game_id)
            tip = datetime.fromisoformat(game["scheduled_tip"])
            deadline = tip - burnin.ORIGIN_LEAD + burnin.FREEZE_WINDOW
            receipt = game["receipt"]
            if game["sealed_on_time_with_verified_receipt"]:
                if datetime.fromisoformat(receipt["signed_at"]) > cutoff:
                    raise ValueError(f"receipt after observation cutoff for {game_id}")
                verified += 1
                continue
            # A stale 'pending' funnel cannot keep an elapsed window alive.
            # The freeze deadline itself is inclusive, as in #678.
            if cutoff <= deadline:
                remaining += 1
                continue
            # A pre-existing on-time seal may still obtain its first receipt.
            # #678 never replaces an existing token or backfills a missing seal.
            directory = sealer_root / day.isoformat() / game_id
            if receipt["binding"]["ok"]:
                if (directory / "forecast.tsr").exists() or receipt["ok"]:
                    # A verifier outage or stale funnel is not proof of a permanent
                    # miss. Preserve an optimistic bound without crediting a seal.
                    unresolved += 1
                    continue
                payload = json.loads((directory / "forecast.json").read_text())
                deadline = burnin._aware(payload["frozen_at"], "frozen_at") + DEFAULT_TIMESTAMP_SLA
                if cutoff <= deadline:
                    awaiting_receipt += 1
                    continue
            missed += 1
            missed_deadlines.append(deadline)
        days.append(
            {
                "date": day.isoformat(),
                "scheduled": len(report["games"]),
                "verified": verified,
                "missed": missed,
                "remaining": remaining,
                "awaiting_receipt": awaiting_receipt,
                "unresolved": unresolved,
            }
        )

    total = len(seen)
    if not total:
        raise ValueError("empty burn-in schedule")
    required = math.ceil(Fraction(str(burnin.GATE_FRACTION)) * total)
    budget = total - required
    maximum = total - len(missed_deadlines)
    return {
        "start_et": START.isoformat(),
        "end_et": END.isoformat(),
        "cutoff_et": cutoff.astimezone(burnin.ET).isoformat(),
        "scheduled": total,
        "verified": sum(int(d["verified"]) for d in days),
        "remaining": sum(int(d["remaining"]) for d in days),
        "awaiting_receipt": sum(int(d["awaiting_receipt"]) for d in days),
        "unresolved": sum(int(d["unresolved"]) for d in days),
        "missed": len(missed_deadlines),
        "maximum_achievable": maximum,
        "maximum_fraction": maximum / total,
        "gate_threshold": burnin.GATE_FRACTION,
        "required": required,
        "miss_budget": budget,
        "gate_reachable": maximum >= required,
        "unreachable_after_et": (
            sorted(missed_deadlines)[budget].astimezone(burnin.ET).isoformat()
            if maximum < required
            else None
        ),
        "days": days,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--denominator-dir", type=Path, required=True, help="Dec 14 #680 pin")
    parser.add_argument("--sealer-root", type=Path, default=burnin.DEFAULT_SEALER_ROOT)
    args = parser.parse_args(argv)
    try:
        schedule = args.denominator_dir / "schedule.parquet"
        pin = args.denominator_dir / "pin.json"
        if prereg.sha256_file(pin) != prereg.DENOMINATOR_PIN_2026_12_14_SHA256:
            raise ValueError("expected the original Dec 14 denominator pin")
        proof = prereg.summarize_denominator(schedule, pin, label="burn-in", pin_kind="baseline")
        if proof["signed_at"] is None:
            raise ValueError("missing signed denominator receipt")
        result = assess(prereg.load_schedule_rows(schedule), args.sealer_root, datetime.now(UTC))
        result["pin_sha256"] = proof["pin_sha256"]
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result["gate_reachable"] else 3
    except Exception as exc:
        print(f"burn-in feasibility failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
