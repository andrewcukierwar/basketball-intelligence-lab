# #873 — fixture milestone

`feature/bill-873` at 1eac4d3a, isolated sibling worktree `bill-873` from main 3c8d4512. No changes to #865. React/Vite + FastAPI edition, linked Players, profile and illustrative Track Record. See web/README.md for commands. Web checks passed: pytest (1, TestClient deprecation warning), Ruff, mypy, production build, Chromium Playwright (2, 390/1280px). No full suite or CI verified. Configured OpenCode reviewer disabled; independent review outstanding. Next: validate #865 schema, provenance and pregame seals, wire real exports and metrics with no lookahead, recheck attribution and run CI before acceptance. No deployment.

PR #875 startup recovery: replacing the existing venv failed with errno 66. Moved the damaged directory aside, rebuilt it, and verified 12 rows in Chromium via Vite and FastAPI. Updated README to separate setup from repeat launches.
