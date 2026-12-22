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
| `m36_api_check.py` | 30 checks through the real backend: save / reload / list / validate of the Normalizer test mapping, engine validation messages through `/analyze`, preview, run, output files and reject file compared with the expected rows |
| `m36_ui.mjs` | 78 checks in the browser (headless Chromium): palette, drag and drop, ports and links, panel sections and controls, discovery, validation messages, downstream Expression fields, save + reload, sample nodes, Data Preview, validate / run from the UI, regression over every palette entry, console errors. Run at 1912 x 927 (`W` / `H` change the viewport) |
| `m40_ui.mjs` | 53 checks of the redesigned Normalizer panel with real mouse and keyboard input, four viewport sizes; creates its own project from the M40 sample (needs `/tmp/sess.json` from `m36_api_check.py`) |
| `m37_api_check.py` | 42 checks through the real backend: save / reload / list / validate of the Sequence Generator test mapping, engine validation messages through `/analyze`, preview, run, the eight target files compared with hand-written values, exhaustion run fails and rolls back, a persistent sequence continues across runs (needs `tests/fixtures/m37_sequence_exhaustion_test.json`); writes `/tmp/ids37.json` and `/tmp/sess.json` |
| `m37_ui.py` | 95 checks in the browser (headless Chromium through **Playwright for Python**, not puppeteer): palette, drag and drop, ports and links, panel sections and every control, validation messages, downstream Expression fields, save + reload, Data Preview, Validate / Run draft from the UI, runtime block after a run, regression over every palette entry, console errors. `W` / `H` set the viewport (default 1912 x 927). Needs a UTF-8 PostgreSQL database |
| `m38_api_check.py` | 68 checks through the real backend and BOTH test databases (PostgreSQL, MySQL / MariaDB; `tests/sp_db.py`): creates the connections, browses procedures, reads parameter metadata, runs the probe, saves / reloads / validates / analyzes / previews / runs the Stored Procedure sample mappings, compares the target files and the audit tables with hand-written values, and checks the failure cases. Needs `DATAFLOWX_SECRET_KEY` on the server (passwords typed into connections); writes `/tmp/ids38.json` and `/tmp/sess.json` |
| `m38_ui.py` | 143 checks in the browser (Playwright for Python): toolbox, panel sections, browsing and metadata refresh, the parameter grid, result set, execution / advanced settings, save + reload, downstream metadata, preview, run, errors and timeout, rejected records, layout and overflow, regression over every palette entry. `W` / `H` set the viewport (default 1912 x 927). Run `m38_api_check.py` first (the tokens expire after a few minutes) |

Paths inside the scripts assume the layout used during M34 (`/tmp/br`, `/tmp/ids.json`, `/tmp/sess.json`, backend on port 8765). Adjust them to your machine.
The connection must be called `db_...` (standard naming) when created through the API; the shipped sample names `demo_pg` like the other PostgreSQL samples.
