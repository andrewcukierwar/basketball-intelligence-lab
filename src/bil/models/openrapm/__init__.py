"""Source-pinned OpenRAPM research components for the BIL warehouse."""

from pathlib import Path

_source_root = Path(__file__).resolve().parents[4]
REPO_ROOT = next(
    (
        path
        for path in (_source_root, Path.cwd(), *Path.cwd().parents)
        if (path / "docs/research/expanded-rapm-cohort-v1.json").is_file()
    ),
    _source_root,
)
RESEARCH = REPO_ROOT / "docs/research"

UPSTREAM_REVISION = "06f3845590f87897cc3d2535ccaf6880ec9bfc4d"
