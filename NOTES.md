# DataFlowX – implementation notes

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
