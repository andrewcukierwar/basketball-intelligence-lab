from dataclasses import dataclass
from datetime import date
from pathlib import Path

CONTEXT = Path("season/data/processed/game-context-v3-release/game_context.parquet")
RAW = Path("season/data/raw/2026-27/issue-861-v3r4")
V4 = Path("data/processed/game-context-v4-coach-two-column-r3/game_context.parquet")


@dataclass(frozen=True)
class BuildConfig:
    root: Path
    refresh: Path
    out: Path
    snapshots: Path
    panels: Path
    ft_dir: Path
    day: date
    standins: frozenset[str]

    @property
    def context(self) -> Path:
        return self.out / "game_context.parquet"
