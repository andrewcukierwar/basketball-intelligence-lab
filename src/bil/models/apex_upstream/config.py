from dataclasses import dataclass
from datetime import date
from pathlib import Path

SPLIT = Path("season/data/processed/stint-split-v1-reviewed/2026-27")
CONTEXT = Path("season/data/processed/game-context-v3-release/game_context.parquet")
RAW = Path("season/data/raw/2026-27/issue-861-v3r4")
ENRICH = Path("data/processed/nba-enrich-v2")
HUSTLE = Path("data/processed/boxscore-tracking-672/mirror-v3/player_game.parquet")
SHOTS = Path("data/processed/shot-clock-946-v1/shots.parquet")
V4 = Path("data/processed/game-context-v4-coach-two-column-r3/game_context.parquet")


@dataclass(frozen=True)
class BuildConfig:
    root: Path
    refresh: Path
    out: Path
    snapshots: Path
    panels: Path
    ft_dir: Path | None  # None makes the split from the refresh
    day: date
    standins: frozenset[str]
    games: Path | None = None  # this morning's hustle and shots, see sources.games
    newcomers: Path | None = None  # the 2026 class and other new players, see sources.newcomers

    @property
    def split(self) -> Path:
        """The FT-aware possession split, which adds free-throw credit to the reviewed one."""
        return self.ft_dir or self.out / "split/2026-27"

    @property
    def hustle(self) -> Path:
        return self.games / "hustle.parquet" if self.games else self.root / HUSTLE

    @property
    def shots(self) -> Path:
        return self.games / "shots.parquet" if self.games else self.root / SHOTS

    def with_newcomers(self, table: str, name: str, columns: str) -> str:
        """A frozen table of nba-enrich-v2, with the newcomers' rows added when they are given."""
        sql = f"SELECT {columns} FROM '{self.root / ENRICH / table}'"
        if self.newcomers:
            sql += f" UNION ALL BY NAME SELECT {columns} FROM '{self.newcomers / name}'"
        return f"({sql})"

    @property
    def context(self) -> Path:
        return self.out / "game_context.parquet"
