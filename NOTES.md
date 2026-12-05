# DataFlowX – implementation notes

## Version M28: Data Lineage (column-level, end-to-end, static)

**Baseline:** the M27 project. Nothing in M27 was changed except the additions below (nav item, one route, one designer hook, new icons/CSS); no unrelated designer change.
**What it is:** a dedicated page `#/lineage` (left nav, directly below *Run history*). Pick Folder → Mapping → Target instance → Target column (searchable, with datatype) and press **View Lineage**. The server traces that column backwards through the saved mapping (links + transformation metadata). Nothing is executed and nothing is hardcoded: every node, port and edge comes from the mapping spec.

### Components
- `engine/lineage/` (pure Python, no DB):
  - `resolver.py` – `Index` (links, static field lists) and `Builder` (recursive backward trace with memo, cycle stack, depth cap 2500; recursion limit raised during a trace). Handles Source/Target endpoints in table, file and query (override SQL) modes, parameters/variables, several sources/targets/branches.
  - `analyzers.py` – one analyzer per transformation type (source, target, expression incl. variables and legacy outputs, filter, sorter, union, router, remove_null_rows, deduplicate, row_existence, data_validation, surrogate_key, hash_key, aggregator, window, pivot, unpivot, flatten, joiner, lookup) and a `generic` fallback for any other/future type (marked as an assumption, so the result is *partial*, never invented).
  - `expr_deps.py` – expression dependency parser (uses the engine's own expression parser; token scan fallback marked approximate) and display tokens.
  - `sql_deps.py` – SQL dependency parser for override queries: aliases, joins, WHERE/GROUP BY/HAVING, CTEs, subqueries, UNION (positional), CASE/CAST/window/aggregates, `*`; unparsable or ambiguous parts are reported as unresolved.
  - `graph.py` – builds the lineage graph, propagates datatypes, computes status bottom-up, separates *value* from *context* dependencies (join keys, filters, group-by…), layers (longest path), steps, source columns, problems.
  - `explain.py` – plain-language explanation. `__init__.py` – `trace_column(...)`, `targets_of(...)`, LRU cache (128) keyed by a SHA-256 fingerprint of the spec + known schemas; the response carries `cache:{hit,key,version}`.
- `backend/app/routes_lineage.py` (registered in `main.py`).
- `frontend/js/lineage_logic.js` (pure: indexes, up/downstream highlight, layout, zoom maths, expression tokens, detailed rows/CSV, selection validation), `lineage_graph.js` (SVG renderer: pan, wheel/button zoom, fit, expand/collapse, port-level highlighting, double-click opens the designer), `lineage.js` (the page). CSS: `lin-*` / `lg-*` classes appended to `theme.css` (no inline styles). `components.js`: `lineage`, `download` icons. `app.js`: route + nav item. `designer.js`: `#/mapping/<id>?node=<node>` selects that node.

### API (permission `asset.read`)
- `GET /api/v1/lineage/catalog?workspace_id=` → `{places:[{key,project_id,project_name,folder_id,name,path,depth,mappings:[{id,name,latest_revision}]}]}` (folders with their hierarchy).
- `GET /api/v1/mappings/{id}/lineage/targets?revision=&live=` → `{mapping, targets:[{node,type,type_label,columns:[{name,source,datatype}],...}], live}`.
- `POST /api/v1/mappings/{id}/lineage` `{target_node,target_column,revision?,live}` → lineage object + `mapping`, `live`. Invalid metadata (unknown target/column) → 422. `live:true` additionally uses the engine's analysis of the connections' column lists and needs `asset.write`.

### Data structures (lineage object)
`version, status (resolved|partial|unresolved), target{node,column,datatype,...}, nodes[{id,kind(source|sql|table|lookup_source|transformation|target|parameter|system|unresolved),type,name,designer_node,props,status,layer,context_only,ports[{id "o:<out>:<col>" / "i:<in>:<col>",dir,name,datatype,kind(direct|renamed|derived|calculated|conditional|aggregated|lookup|joined|constant|system|…),expression,deps[{port,role}],origin,status,assumed,unresolved,on_value_path,selected,physical}]}], edges[{id,from_node,from_port,to_node,to_port,role,context}], steps[], source_columns[], problems[], assumptions[], warnings[], stats, explanation[], cache`.
Status rule: an assumption caps a port at *partial*; any unresolved dependency on the value path makes the result *unresolved* or *partial* (only what is truly unknown is reported as such).

### UI
Top selection strip (as in the reference), *Column Lineage* card with Graph / Detailed lineage switch (selection is kept), *Show context* toggle (filters, join keys…), zoom in/out, Fit to Screen, Expand/Collapse All; below: **Lineage Steps**, **Transformation Details** (Overview / Expression with syntax + dependency highlighting / Configuration / Dependencies) and **Selected Column Summary** (origin, status, source columns involved, logic explanation). Detailed view: Step, Instance, Type, Input, Output, Expression/condition, Upstream, Source/target info; filter, order toggle, CSV export.

### Tests
- `tests/test_lineage.py` – 44 tests on real spec JSON (all transformation types, SQL override cases, cycles, 600-deep chain, cache invalidation, samples).
- `tests/ui/m28.test.js` (+ `tests/ui/fixtures/lineage_orders.json`, real engine output) – logic, graph and page tests with a fake API.
- Results here: `python3 -m unittest discover -s tests -t .` 964 run, 1 failure, 3 skipped – the failure is the same pre-existing `test_sample_paths` one as in M27 (`samples/orders_json.csv`). `node --test` in `tests/ui`: 388 pass. A real-browser (Playwright) render of the page with a stubbed API was checked visually.
- **Not run here:** `routes_lineage.py` (FastAPI/Postgres are not installed in the build environment; it is only syntax-checked) – run the API against a real server before release. No `api_smoke_lineage.py` was written for the same reason.

### Limitations / assumptions
- Static only: column lists of files/tables come from the mapping (schemas, target fields); without them (e.g. a Joiner whose inputs have unknown columns) the engine **assumes** a side and marks the result *partial* with the reason. `live` mode narrows this.
- Override SQL: a hand-written parser (no external SQL library); dialect-specific syntax it cannot parse is reported unresolved, not guessed. Stored procedures / custom SQL steps use the generic fallback.
- Sample check: 24 of 26 target columns in `samples/*.json` resolve fully; the 2 in `orders_report.json` (Joiner without column lists) are *partial* by design.
- Graph shows only the relevant path by default; "+N more columns" expands a card. Very wide mappings are fit-to-screen (zoom to read).
- The lineage cache is per process (not shared between workers). Version string of the app (`0.6.0`) is unchanged; M-versions are tracked in README/NOTES as before.

## Version M27: transformation icons, alphabetical palette, Source properties redesign

**Baseline:** the uploaded project (`dataflowx-main`, referred to as M26). M27 was built in a separate copy (`dataflowx-m27`); the M26 folder was not modified.
**Scope:** browser UI only (`frontend/`) and its tests. No change to `engine/`, `backend/`, `db/`, the API or the spec format, so saved mappings, execution and API contracts are exactly as in M26.

> Housekeeping: the uploaded project had no `NOTES.md` (this file is new), and the README's newest version section is M24. M25 and M26 are therefore not described anywhere in the upload, and nothing is claimed about them here.

### 1. Transformation icons
- New `frontend/js/node_icons.js` is the single place that says what each node type looks like (`NODE_LOOK`: colour + icon name), with `lookOf()` and `nodeIcon()`.
- 15 new glyphs were added to the existing hand-drawn icon table in `components.js` (no icon library, no new dependency): `target, fx, layers, union, split, appWindow, pivot, unpivot, braces, book, searchCheck, emptySet, hash, key, shieldCheck`. `hasIcon()` was added for tests. (`layers` is drawn but not used by any node yet.)
- Every offered transformation has its own icon (20 of 20, none shared): Source (database), Target (bullseye), Aggregator (Σ), Data Validation (shield + check), Deduplicate (two copies), Expression (f x), Filter (funnel), Flatten / Explode ({ }), Hash Key (#), Joiner (overlapping circles), Lookup (book), Pivot / Unpivot (elbow arrows, opposite directions), Remove Null Rows (∅), Router (split arrows), Row Existence (magnifier + check), Sorter (arrows), Surrogate Key (key), Union (∪), Window (app window).
- Legacy nodes that still open in old mappings (`csv_/pg_/mysql_` source/target) use the Source / Target look. Unknown future types fall back to their group's look.
- Where it appears: palette (left pane, before each name), canvas nodes, the Properties header, and the Data Preview header. All use the same tinted 24 px tile (30 px in the Properties header) via `.nodeicon` in `theme.css`.
- Canvas nodes previously used `TYPE_LOOK` inside `designer.js` (several types shared an icon, Flatten had none); that table was removed in favour of `node_icons.js`.

### 2. Alphabetical palette
- `paletteTypes(group)` in `model.js` returns the offered types of a group sorted A–Z by displayed name (case-insensitive, numeric-aware, ties broken by type id). The designer builds the palette from it, so a transformation added to `NODE_TYPES` later sorts itself in.
- Only the order changed: names, groups, ids, defaults, ports and execution are the same objects as before. Legacy nodes are still hidden.
- Palette entries are click-to-add buttons (`data-add`) – that behaviour is unchanged. M26 has no drag-and-drop from the palette and no palette search box, so there was nothing to preserve there and none was added.

### 3. Source properties
- New `frontend/js/source_ui.js`, used only for the standard **Source** node. Target and the Lookup source keep the existing block (`endpointSection`), unchanged.
- Layout: a one-line intro with a **Configured / Needs configuration** status, then
  - **Connection settings** card: Connection (drop-down) + **Test**; for files: File (read-only box + *Select / Change file…*), File format, Delimiter, Header row; for databases: Table or SQL query (read-only box + *Select / Change table or query…*).
  - **Column types** card (files only, marked *optional*): the existing column-type editor.
  - Missing items are still listed in the existing red problem list.
- Same behaviour as before: choosing a connection opens the same file / table / query selection window; file browsing, preview columns, query validation, and the saved config keys (`connection, path, object, query, delimiter, schema`) are unchanged. A test asserts no new keys appear in a saved Source.
- `endpoint_ui.js`: the connection list, drop-down, selection-window opener, description rows and problem list were extracted into `endpointControls()` and are shared by `endpointSection()` (unchanged output) and the new layout, so there is one implementation.
- `forms.js`: the delimiter drop-down and column-types editor of the CSV source were extracted into `csvSourceParts()`; the legacy CSV form and the new Source layout both use it.
- **Test** uses the existing `POST /connections/{id}/test` and shows the result in place; it does not change the mapping.
- Responsive: two cards side by side when there is room, one column below ~760 px, labels stack above fields below 520 px.

**Deliberately not added.** The reference image shows Load Mode, Target Rows, Skip Empty Rows, a Header Row switch and a selectable File Format. M26 supports none of these (the engine always reads the first row as the header, only CSV exists, there is no load-mode setting for sources), so adding them would be controls that do nothing. *File format* and *Header row* are shown read-only ("CSV", "Yes") so the information is visible without implying a setting. An "Advanced Options" section was omitted because there are no advanced options to put in it.

### Files changed
`frontend/js/`: `components.js`, `designer.js`, `endpoint_ui.js`, `forms.js`, `model.js`, `preview.js` (modified); `node_icons.js`, `source_ui.js` (new). `frontend/css/theme.css` (M27 sections appended). `tests/ui/render.test.js` (modified), `tests/ui/m27.test.js` (new). `README.md` (pointer), `NOTES.md` (new).
`tests/ui/render.test.js`: two assertions in the existing Source test were changed because they checked the old layout's text ("Connection none selected", "Connection type …"); they now check the drop-down value, the status badge and the format row. Nothing else in existing tests was altered.

### Tests run
- `node --test tests/ui/*.test.js`: **377 pass, 0 fail** (M26: 361; 16 new – icon coverage and uniqueness, fallbacks, A–Z order incl. a type added later, palette icons before names, header icon, canvas glyphs, Source file/database/empty layouts, delimiter and column-type saving, Test button, older saved Source opening, Target unchanged).
- `python3 -m unittest discover -s tests -t .`: 920 run, 1 failure, 3 skipped – **identical to the M26 baseline**. The failure is `test_sample_paths.test_no_sample_file_is_left_outside_the_two_folders`: `samples/orders_json.csv` exists next to `samples/source_files/orders_json.csv`. It predates M27 and was left alone.
- Visual check in headless Chromium against a mocked API: all 20 transformations drawn on the canvas, palette order and icons, Source panel for file / database table / database query / no connection, at 1400, 820 and 420 px wide; no console errors.

### Known limitations / not done
- Not run: the Docker-backed `api_smoke_*.py` scripts and the real MySQL end-to-end test (they need Docker / a live server). The Source panel was exercised only against mocked API responses, not a live backend.
- Icons are judged for recognisability at 16 px by eye in one browser; Pivot / Unpivot / Router glyphs are the most abstract.
- Target properties were not redesigned (out of scope); they still use the older block, so Source and Target now look different.
- The unused `.dot` palette CSS from M26 was left in `app.css` rather than refactoring unrelated styles.
