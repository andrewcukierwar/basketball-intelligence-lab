# #170 injury report parser

Implemented a read-only parser for the existing #55 snapshot contract. It verifies the PDF and matchup crosswalk bytes, reconciles the printed publication clock, and uses PDF text coordinates to keep the exact page and row for each player status. Team states distinguish reported, explicitly empty, not submitted and invalid submissions. Unknown statuses, duplicate players and unattributed reason rows invalidate the affected team. Symmetric two-line reason wraps are recognized from their printed positions. The command prints aggregate counts and leaves the private source archive in place.

Twelve verified snapshots across November 27 and 28 parsed successfully. The parser produced 847 player status rows, matching a separate plain-text extraction count for every snapshot. It recorded 142 reported, 214 not-yet-submitted and six invalid team entries across those reports. A page-layout edge case left the six reason rows unattributed, so the parser flags the affected team for fallback. Seven synthetic tests passed, as did Ruff and mypy. The first local invocation used system Python 3.9 without the bundled PDF dependency's typing support. The project Python with the existing #55 dependency path worked.

Run a private aggregate parse with the collector's existing dependency directory on the Python module path.

```sh
bil_pdf_dependency="$HOME/Library/Application Support/Basketball Intelligence Lab/availability-55/pdf-dependency"
PYTHONPATH="src:$bil_pdf_dependency" uv run python -m bil.data.availability_report /path/to/verified/snapshot
```

The prospective benchmark still requires an authorized as-of player/team roster and transaction crosswalk, followed by registration and capture of the eight-week evaluation window. The archived matchup schedule crosswalk remains a game-level check. No forecast or evaluation outcomes were opened, and the running #44 and #55 schedules were unchanged.
