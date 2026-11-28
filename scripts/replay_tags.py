"""Tag every commit cited in docs/ that squash merges left off ``origin/main``.

Archived experiments bind receipts to exact commits (for example a scorer's ``head_commit``).
After a squash merge those commits survive only on feature branches, so deleting a branch would
break replay. This script finds backticked commit hashes in ``docs/``, keeps those that resolve
to a commit not reachable from ``origin/main``, and creates lightweight tags
``replay/<12-hex>``. It prints the plan by default; ``--create`` makes local tags, and pushing
them is a separate, explicit ``git push origin 'refs/tags/replay/*'``.
"""

from __future__ import annotations

import argparse
import re
import subprocess
from pathlib import Path

CITED = re.compile(r"`([0-9a-f]{7,40})`")


def _git(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=check)


def off_main_commits(docs: Path, base: str) -> dict[str, list[str]]:
    """Map each cited off-base commit to the doc files citing it."""
    cited: dict[str, set[str]] = {}
    for path in sorted(docs.rglob("*.md")):
        for match in CITED.findall(path.read_text(encoding="utf-8")):
            cited.setdefault(match, set()).add(str(path))
    result: dict[str, set[str]] = {}
    for short, files in cited.items():
        resolved = _git("rev-parse", "-q", "--verify", f"{short}^{{commit}}", check=False)
        if resolved.returncode:
            continue
        full = resolved.stdout.strip()
        if _git("merge-base", "--is-ancestor", full, base, check=False).returncode == 0:
            continue
        result.setdefault(full, set()).update(files)
    return {commit: sorted(files) for commit, files in sorted(result.items())}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docs", type=Path, default=Path("docs"))
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--create", action="store_true", help="create missing local tags")
    args = parser.parse_args()
    if _git("rev-parse", "-q", "--verify", f"{args.base}^{{commit}}", check=False).returncode:
        raise SystemExit(f"base ref {args.base} does not resolve; fetch it first")
    if not args.docs.is_dir():
        raise SystemExit(f"docs directory not found: {args.docs}; run from the repository root")
    existing = set(_git("tag", "-l", "replay/*").stdout.split())
    for commit, files in off_main_commits(args.docs, args.base).items():
        tag = f"replay/{commit[:12]}"
        state = "exists" if tag in existing else ("created" if args.create else "missing")
        if args.create and tag not in existing:
            _git("tag", tag, commit)
        print(f"{tag}\t{state}\t{', '.join(files)}")


if __name__ == "__main__":
    main()
