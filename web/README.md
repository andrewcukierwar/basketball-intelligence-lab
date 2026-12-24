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

## Connect an AI assistant (#891)

`mcp_server.py` gives an assistant on this machine read-only tools: find and compare players, read a profile, redo a forecast, try a trade, ask for chances and read
the track record. It uses the same `BILL_LIVE` folder and needs no web server. For Claude Code:

```sh
claude mcp add bill --env BILL_LIVE=/path/to/live-output -- "$PWD/.venv/bin/python" "$PWD/mcp_server.py"
```

Other assistants take the same command in their settings:

```json
{"mcpServers": {"bill": {
  "command": "/path/to/web/.venv/bin/python",
  "args": ["/path/to/web/mcp_server.py"],
  "env": {"BILL_LIVE": "/path/to/live-output"}
}}}
```

With `--http` it answers at `http://127.0.0.1:8875/mcp`, on this machine only. Whatever a tool returns goes to the assistant's company. Payrolls are therefore left out, whether they come from the private salary file or from `BILL_CONTRACTS`. Setting `BILL_SHARE_PAYROLLS=1` shares them; the salary file is for private use only ([ADR-0113](../docs/DECISIONS.md)).

Without tools, an assistant can read `/llms.txt` (what the numbers mean and every address) and `/api/openapi.json`, or take what a **Copy for AI** button copies.

## Files

- `mcp_server.py` holds the assistant's tools; each one calls a function of `api.py`. `llms.md` explains the numbers for `/llms.txt` and the OpenAPI file. `ai.js` writes the copied text.

- `loader.py` finds the newest site data. `api.py` serves it, read-only.
- `main.jsx` is the frame: masthead, menu, notices and footer. `players.jsx` and `record.jsx` are pages. `charts.jsx` and `lib.jsx` are shared. `search.jsx` is the masthead's finder. `front.jsx` holds the front page's smaller stories, and `stories.js` writes every front-page headline from the edition, each with the condition under which it runs. `emblem.js` turns a player's skill percentiles into the drawing that stands in for a photo, because there is no licensed source of those.
- Orange (`--pick`) marks only what the reader selected.

## Check

```sh
.venv/bin/python -m pytest -q test_api.py test_mcp.py test_hosted.py
.venv/bin/mypy --strict api.py loader.py invented.py mcp_server.py hosted.py
npx prettier --check "*.jsx" "*.js" style.css
npx playwright install chromium --only-shell
npm test
```

The page tests start their own servers on ports 8899 and 5899 with invented data. CI runs all of this.
