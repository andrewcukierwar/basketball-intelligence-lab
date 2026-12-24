# BILL on Render (#874)

The Mac mini makes the numbers. Render only shows them, behind a password. This is a private preview: opening it to the public still needs the launch approval in #49.

## How it works

1. `bil.site.publish` packs the built pages, the server and the newest site edition into one folder of about 65 MB. It copies only files it names. Salaries, raw data and model files stay on the Mac ([ADR-0113](DECISIONS.md)).
2. `--push` replaces the one commit of a **private** GitHub repository, so its branch shows only the newest data. GitHub may keep replaced commits for a while.
3. Render deploys that repository after each push. `render.yaml` in the folder tells it how.

`web/hosted.py` does not start without `BILL_PASSWORD` (12 characters or more). Only `/healthz` is open; it says whether there is data and how old it is. Search engines are told to stay out.

## Set up once

1. Create an empty private repository, for example `bill-preview`.
2. Pack and push:

   ```sh
   (cd web && npm ci && npm run build)
   uv run python -m bil.site.publish --live /path/to/live-output --web web --out /tmp/bill --push git@github.com:<owner>/bill-preview.git
   ```

3. On [Render](https://dashboard.render.com), choose **New > Blueprint**, pick that repository and enter a password when asked.

## Update

Run step 2 again with a new `--out`. It is not scheduled yet, so the preview is as old as the last push. The free plan sleeps after 15 minutes without visitors; the next visit then takes up to a minute.
