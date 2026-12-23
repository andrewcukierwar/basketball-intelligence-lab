# BILL, local (#873)

The pages read real model output. [docs/site.md](../docs/site.md) explains the data and how to make it.

## Set up once

From `web/`, with uv and Node 22.12 or newer:

```sh
uv venv
uv pip install --python .venv/bin/python -r requirements.txt
npm ci
```

## Start

```sh
BILL_LIVE=/path/to/live-output .venv/bin/python -m uvicorn api:app --port 8873
```

In a second terminal, run `npm run dev` and open the address it prints. After a new `bil.site.build`, reload the page.
Use `BILL_LIVE=synthetic` to work on the design without private data. Every page then says that its numbers are invented.

If the API runs on another port, set `BILL_API=http://127.0.0.1:<port>` for `npm run dev`.

## Files

- `loader.py` finds the newest site data. `api.py` serves it, read-only.
- `main.jsx` is the frame: masthead, menu, notices and footer. `players.jsx` and `record.jsx` are pages. `charts.jsx` and `lib.jsx` are shared.
- Orange (`--pick`) marks only what the reader selected.

## Check

```sh
.venv/bin/python -m pytest -q test_api.py
.venv/bin/mypy --strict api.py loader.py invented.py
npx prettier --check "*.jsx" "*.js" style.css
npx playwright install chromium --only-shell
npm test
```

The page tests start their own servers on ports 8899 and 5899 with invented data. CI runs all of this.
