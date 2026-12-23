# BILL local preview (#873)

From `web/` with uv and Node 22.12+ (tested with Python 3.14 and Node 26):

```sh
[ -d .venv ] || uv venv
uv pip install --python .venv/bin/python -r requirements.txt
npm ci
```

If `.venv/bin/python` is missing from an existing environment, move `.venv` aside and repeat setup. Do not replace a working environment.

For subsequent starts, skip setup and run from `web/`:

```sh
.venv/bin/uvicorn api:app --port 8873
```

In another terminal from `web/`, run `npm run dev` and open the printed localhost URL. Vite proxies `/api/edition` to FastAPI. Both servers are local only.

All players, histories, matchups and Track Record numbers are synthetic. The comparison is a layout example, not evidence of forecast performance. No licensed imagery or nightly data included. `loader.py` is the sole snapshot adapter. When #865 lands, map its exports there, validate provenance, timestamps and pre-tip seals before scoring, and replace demo disclosures only for verified data. Do not silently substitute fixtures for missing exports.

Checks (stop the dev servers first; Playwright starts both on 5873/8873):

```sh
source .venv/bin/activate
python -m pytest -q test_api.py
ruff check *.py
mypy *.py
npm run build
npx playwright install chromium --only-shell
npm test
```
