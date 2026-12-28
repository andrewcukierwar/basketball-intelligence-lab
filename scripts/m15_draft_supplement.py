"""Build a private, opt-in 2026 draft supplement. No writes to frozen APEX inputs."""

import argparse
import hashlib
import io
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.data.draft_history import verify_manifest

MIRROR = "3285763943a582df4755bfb8e9d60a61d1a49f384a5cd332f6c6a5addd957e9b"
OFFICIAL = "0c7cba4e82c1516a31ffbb4cd52418861fdac75ab91390298756c1cf13032579"
COLUMNS = "person_id player_name season round_number round_pick overall_pick draft_type team_id team_city team_name team_abbreviation organization organization_type player_profile_flag".split()


def reconcile(mirror: list[tuple[Any, ...]], official: dict[str, Any]) -> None:
    (table,) = [t for t in official["resultSets"] if t["name"] == "DraftHistory"]
    if [h.lower() for h in table["headers"]] != COLUMNS:
        raise ValueError("unexpected draft schema")
    expected = [tuple(r) for r in table["rowSet"] if str(r[2]) == "2026"]
    if len(mirror) != 60 or len(expected) != 60 or len({r[0] for r in mirror}) != 60:
        raise ValueError("expected 60 distinct draftees")
    normalized = []
    for i, row in enumerate(mirror, 1):
        if (
            row[0] <= 0
            or row[2] != 2027
            or row[3:6] != ((i - 1) // 30 + 1, (i - 1) % 30 + 1, i)
            or row[6] != "Draft"
            or row[7] <= 0
        ):
            raise ValueError("invalid draft position or identity")
        normalized.append((*row[:2], "2026", *row[3:]))
    if set(normalized) != set(expected):
        raise ValueError("official and mirror draft rows disagree")


def build(capture: Path, official: Path, output: Path) -> None:
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    mirror = capture / "draft_2027.parquet"
    if verify_manifest(capture).get(str(mirror)) != MIRROR:
        raise ValueError("unrecognized draft vintage")
    payload = official.read_bytes()
    if hashlib.sha256(payload).hexdigest() != OFFICIAL:
        raise ValueError("unrecognized official vintage")
    with duckdb.connect() as db:
        db.execute(
            "create temp table draft as select " + ",".join(COLUMNS) + " from read_parquet(?)",
            [str(mirror)],
        )
        reconcile(db.execute("from draft order by overall_pick").fetchall(), json.loads(payload))
        built = datetime.now(UTC)
        db.execute(
            """create temp table supplement as select season-1 as draft_year,
          person_id as player_id,player_name,round_number,round_pick,overall_pick,draft_type,
          team_id,team_abbreviation as team_abbr,organization,organization_type,
          ? as available_at,? as mirror_sha256,? as official_sha256
          from draft order by overall_pick""",
            [built, MIRROR, OFFICIAL],
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive creation prevents replacing an existing research vintage.

        buf = io.BytesIO()
        pq.write_table(db.table("supplement").to_arrow_table(), buf)
        with output.open("xb") as dest:
            dest.write(buf.getvalue())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("official", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.capture, args.official, args.output)
