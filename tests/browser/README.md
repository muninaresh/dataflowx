# M34 manual checks (not part of the automated suites)

These scripts were used to verify Transaction Control against a REAL browser and REAL databases. They need things the normal test run does not:
PostgreSQL (and MariaDB/MySQL), the backend running, and a headless Chromium. No dependency was added to the project; install them in a scratch folder:

    npm i puppeteer-core @sparticuz/chromium      # a Chromium that needs no system install

| File | What it does |
|---|---|
| `m34_pg_scenarios.py`, `m34_mysql_scenarios.py` | The 6 transaction scenarios at batch sizes 1000/3/1 straight through `run_spec` (the MySQL one also covers database errors and killed connections) |
| `m34_api_check.py` | Through the REAL backend: register, stored connection, save, reload, `/analyze` of invalid expressions, `/validate`, draft runs |
| `m34_ui.mjs` | 76 checks in the browser: palette, panel, constants, fields, validation, long expression layout, canvas connect / rename / delete, save + reload, regression over every palette entry |
| `m34_baseline_compare.mjs` | Adds every palette entry on two servers (untouched M33 vs M34) and prints console errors / overflow side by side |

Paths inside the scripts assume the layout used during M34 (`/tmp/br`, `/tmp/ids.json`, `/tmp/sess.json`, backend on port 8765). Adjust them to your machine.
The connection must be called `db_...` (standard naming) when created through the API; the shipped sample names `demo_pg` like the other PostgreSQL samples.
