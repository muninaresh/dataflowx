# DataFlowX (working name)

IICS-inspired visual ETL platform. Runs on Linux (free). Design document: see `docs/`.

## Version M17: Deduplicate and Row Existence

Two transformations, built on the existing node contract, expression engine, designer and run statistics. Nothing else changes
behaviour: the only edits to shared code are a `blocking_split` runner shape (several outputs, rows that can only leave at the end),
a `join_ports` attribute so a two-input node can name its inputs (the Joiner keeps `left` / `right`), and the designer's routed-output
handling, which now works for any node with a second output through one descriptor (`route` in `model.js`): Remove Null Rows, Data Validation and
Deduplicate all use it, with the same toasts and warnings as before.

**Deduplicate** (`deduplicate`, outputs `out` and `duplicates`): one row per distinct key.

| Setting | Values |
|---|---|
| `scope` | `columns` (default; several fields = a composite key) or `all` (every field, minus `exclude`) |
| `keep` | `first` (streams), `last`, `min` / `max` of `value_column`, `sorted_first` / `sorted_last` of `sort` (several `{field, order, nulls}`) |
| `null_handling` | `equal` (default: NULLs are duplicates of each other) or `distinct` (a row with a NULL key is never a duplicate) |
| `trim`, `case_sensitive` | compare text without surrounding blanks / without case |
| `duplicate_rows` | `discard` (counted as filtered) or `route` (to the `duplicates` output, which must then be linked) |
| `output_columns` | optional subset and order of the fields that leave (both outputs) |

Results are deterministic: ties are broken by arrival order (`min`, `max` and `sorted_first` keep the earliest of equal rows, `sorted_last` the
latest), and kept rows leave in the order they arrived. NULL is never the smallest or largest value. Memory: one entry per distinct key
(one held row per key for every rule except `first`); more than `max_buffered_rows` keys stops the run with a message.

**Row Existence** (`row_existence`, inputs `primary` and `reference`): a semi-join / anti-join. Each qualifying primary row comes out once,
however many reference rows match, and no reference field is added.

| Setting | Values |
|---|---|
| `mode` | `exists` (default) or `not_exists` |
| `conditions` | `[{primary, reference, operator}]`, operator `=` (default) `<>` `<` `<=` `>` `>=`; `logic` `and` (default) or `or` |
| `expression` | optional advanced condition; primary fields by name, reference fields with `reference_prefix` (default `REF_`); with conditions, both must hold |
| `null_handling` | `no_match` (default, like SQL: a NULL matches nothing, so `not_exists` passes such rows) or `match` (NULL matches NULL with `=`) |
| `trim`, `case_sensitive`, `output_columns` | as above; only primary fields can leave |

Execution strategy is chosen from the settings and reported in the run statistics as `strategy`: `hash_set` (only `=` conditions with AND: one
entry per distinct reference key, never the rows), `hash_bucket` (an `=` condition plus others or an expression: only reference rows with the same key
are examined), `multi_hash` (`=` conditions with OR), and `scan` (no `=` to hash on: every primary row against every reference row, slow for large
inputs). An empty reference passes nothing in `exists` and everything in `not_exists`. Matching a number against text (or a date against a
timestamp) can never succeed, so such rows are rejected with `TYPE_MISMATCH` instead of silently not matching, and the designer warns about it
before the run. Database pushdown is not implemented: both inputs stream through the engine like every other node.

Sample: `samples/customer_dedup_exists.json` (with `customer_contacts.csv` and `blocked_customers.csv`; also a template in the designer).

Tests: `tests/test_dedup_exists.py` (53: retention rules, composite keys, NULLs, routing, empty inputs, multiple matches, validation messages,
all four strategies checked against a brute-force nested loop on random data, 400,000-row and 1,000,000-row inputs, both nodes after Data Validation's invalid output), a canvas-to-engine test in
`tests/test_ui_model_with_engine.py`, 13 more UI tests, and `tests/api_smoke_dedup_exists.py` (needs the running stack).
Totals: 210 UI tests (`cd tests/ui && node --test`) and 449 Python tests.

## Version M16: Data Validation

A data quality transformation (palette group "Transformations", `data_validation`). It checks every record against a list of rules and
separates valid from invalid records, with the reason for every failure. It plugs into the existing designer, expression engine,
runner and node form framework; every other transformation behaves exactly as before. Try `samples/customer_validation.json` or the
"validation" template in the designer.

**Outputs.** `out` = valid records, `invalid` = invalid records (drag from the lower dot). Invalid records keep every original field
unchanged and add the *validation columns*. Each of the two outputs has its own field list, so a node after `invalid` can use
`VALIDATION_STATUS` and a node after `out` cannot.

**Rule types** (`config.rules`, one object each; every rule has `name`, `type`, `column`, and optionally `description`, `enabled`, `mandatory`, `message`, `sensitive`)
| Category | `type` | Settings |
|---|---|---|
| Data type | `data_type` | `expected` (string, integer, decimal, float, boolean, date, timestamp), `check`: `convertible` (default; text "12" is an integer) or `strict` (the value already has that datatype), `format` for date / timestamp layouts |
| Null and empty | `null_check` | `expect`: `present` (required) or `absent`; `missing`: any of `null`, `empty` (zero characters), `blank` (spaces only), so the three can be told apart |
| Range and numeric | `range` | `min`, `max`, `min_inclusive`, `max_inclusive`, `value_type` (`number`, `date`, `timestamp`) |
| | `comparison` | `operator` (`>` `>=` `<` `<=` `=` `<>`), `value`, `value_type` |
| | `numeric_precision` | `precision` (total digits), `scale` (digits after the point), `ignore_trailing_zeros` |
| Format and pattern | `format` | `format`: email, phone, postal_code (`country`), url, uuid, ip_address, alpha, alphanumeric, digits, date, timestamp (`date_format`) |
| | `regex` | `pattern`, `match` (`full` / `contains`), `case_sensitive`, `negate` |
| | `length`, `allowed_values` | `min_length`, `max_length`, `trim`; `values`, `case_sensitive`, `negate` |
| Business rule | `expression` | `expression`: any DataFlowX expression over one or several columns (`start <= end`, `qty > 0 AND salary >= 0`, `id IS NOT NULL`), `$parameters` allowed |

NULL: every rule except `null_check` and `expression` ignores a NULL value by default (`on_null: "pass"`), which is what makes a column optional; use a
`null_check` to require it, or set `on_null: "fail"`. An expression whose answer is unknown because of a NULL fails by default (`on_null: "pass"` accepts it).
A rule that cannot be evaluated for a record (for example comparing text with a number) fails that record; it does not stop the run.

**When a record is invalid** (`invalid_when`): `any_mandatory` (default: a mandatory rule fails; optional rules only give the status `WARNING`), `any`
(any rule fails, optional too), `all_mandatory`, or `combination` (`invalid_groups`: every rule of at least one group fails, e.g. `[["qty_positive","salary_ok"]]`).
Every enabled rule is evaluated for every record, so the answer never depends on the order of the rules or the batch size.

**What happens to invalid records** (`invalid_rows`): `route` (default; link the `invalid` output), `discard` (counted as Filtered), `reject` (rejected rows of the run,
code `VALIDATION_FAILED`: reject file, error policy and error limit apply) or `flag` (nothing is separated: all records leave through `out` with the validation columns).

**Validation columns** (`metadata`: key → field name; always added in this order): `status` (VALID / WARNING / INVALID), `error_count` (failed rules), `failed_rules`,
`failed_columns`, `expected` (the condition or format), `actual_values`, `messages`, `details` (JSON list of rule, column, category, severity, expected, message).
Default: status, error_count, failed_rules, failed_columns, messages. `{}` adds none. `valid_metadata: true` adds the same columns to valid records.

**Data protection.** By default no message, detail or log line contains a data value (`actual_value: "none"`); `masked` or `full` (cut at 100 characters) must be chosen,
and a rule marked `sensitive` never shows its value. Messages can use `{column} {rule} {expected} {reason} {value}`. The records themselves are never altered.
`reject` mode writes the whole record to the reject file, like every other rejected row.

**Regular expressions are allowed here, with guards.** The expression language still has no regex (a bad pattern can hang Python's regex engine and Python cannot interrupt it).
In this node a pattern is checked when the mapping is validated: patterns that can backtrack forever are refused (a repeated group containing a variable repeat such as `(a+)+`,
alternatives starting with the same character such as `(a|ab)+`), as are back references and look-ahead / look-behind; at most two open-ended repeats (one with `match: contains`);
at most 300 characters; values longer than 512 characters fail the rule instead of being matched. The built-in formats do not use patterns from users at all.

Other checks while validating the mapping: every rule problem is reported at once, naming the node and the rule (`[dv_1] rule 'age_range': min 'x' is not a valid number`); unknown settings are refused;
rule names must be unique; disabled rules are skipped and not checked; `config_version` (currently 1) is saved with the node so later versions can migrate it.

Statistics (run results and node form): records checked, valid, valid with warnings, invalid, sent to the invalid output, rule failures, and how many records failed each rule.

**Engine change behind it**: an output port may now have its own field list (`Op.extra_fields`, `Plan.port_fields`; the API's `validate` and `analyze` answers carry `port_fields` keyed `node.port`).
Nothing changes for other nodes: a port without its own list gets the node's fields, as before.

**Designer**: the properties panel has a rule editor (add, edit, delete, duplicate, move, enable / disable, mandatory / optional, per-rule message and description) with quick hints under each rule and the engine's own message
for it after every edit; an expression editor with the function list and column chips for business rules; the combination builder; the validation-column checklist. New file: `frontend/js/validation_form.js`.

Tests: 395 Python tests (`tests/test_data_validation.py`: 86, including a 100,000-row speed check, about 60,000 records per second with 8 rules on a laptop-class machine) and 197 UI tests
(`tests/ui/validation.test.js` and the new tests at the end of `tests/ui/render.test.js`). With the stack running: `python3 tests/api_smoke_validation.py`.

## Version M15: MySQL connector

MySQL (and MariaDB) as a second database connection type, with a Source and a Target node. It uses the same connection
framework as PostgreSQL (secret references, workspace-scoped connections, audit, `DATAFLOWX_ALLOWED_DB_HOSTS`), the same
node contract and the same error framework. Full details, file list and test results: **`docs/MYSQL_CONNECTOR.md`**.

| Node | Config | Notes |
|---|---|---|
| `mysql_source` | `connection`, and exactly one of `object` (`database.table`) or `query` (a SELECT) | Read-only session, streamed in batches. In MySQL a schema is a database. |
| `mysql_target` | `connection`, `object`, `strategy` (`append`, `truncate_load`, `upsert`), `keys`, `fields` | One transaction per run on InnoDB. Bad rows are rejected row by row (duplicate key, NULL, too long, wrong type). |

Differences from PostgreSQL that the connector handles for you: `truncate_load` uses `DELETE FROM` (MySQL's `TRUNCATE` commits
implicitly and cannot be rolled back); `upsert` is `ON DUPLICATE KEY UPDATE`, so the keys must match a PRIMARY or UNIQUE index (checked
before the run); non-InnoDB tables are refused; the target session runs in strict mode so values are rejected instead of silently cut.

Connections page: choose the type (default port 3306), **Test connection** works before saving, **Edit** changes host/port/database/user/SSL/password
reference (name and type stay fixed). New endpoints: `POST /api/v1/connections/test`, `PUT /api/v1/connections/{id}`; the browse and preview
endpoints now work for both types. Needs migration `008_mysql_connection_type` (`./db/migrate.sh`) and the `pymysql` + `cryptography` packages (in `backend/requirements.txt`).

Try it: `docker compose --profile mysql up -d mysql` (loads `db/demo/mysql_setup_demo.sql`), create a connection `demo_mysql`
(host `mysql`, database `dfx_mysql_demo`, user `dfx_demo_user`, password reference `env:DFX_SECRET_DEMO_MYSQL`), then run
`samples/mysql_customer_load.json` (CSV to MySQL) or `samples/mysql_to_csv.json`, or use the "CSV to MySQL load" template.
From the command line: `python -m engine.cli run samples/mysql_customer_load.json --connections samples/mysql_connections.example.json` (with `DFX_SECRET_DEMO_MYSQL` set).

## Version M14: Pivot and Unpivot

Two reshaping transformations (palette group "Transformations"), built on the existing Aggregator helpers, the port and field
framework and the reject accounting. Try `samples/orders_pivot.json` or the "pivot" template in the designer.

**Pivot** (`pivot`): rows into columns. The new columns are fixed by `pivot_values`, so the output schema never depends on the data.
| Setting | Meaning |
|---|---|
| `group_by` | Zero or more fields; one output row per combination (empty = one total row). |
| `pivot_key`, `value`, `function` | The field whose values become columns, the field to calculate, and `sum`, `count`, `count_all`, `min`, `max`, `avg`, `first`, `last` or `single` (a duplicate is an error). |
| `pivot_values` | `[{value, column?}]`: the values to turn into columns and their names (default: the value, `V_` in front when it starts with a digit). `value: null` is a column for empty keys. |
| `unexpected` | A key that is not listed: `reject` (code `PIVOT_VALUE_UNEXPECTED`), `ignore` (counted as filtered) or `other` (summed into `other_column`). |
| `missing` | A group without a row for a pivot value: `null` (default) or `zero` (sum / count only). |
| `case_sensitive`, `trim` | How keys are matched. Keys match by value (2024 equals "2024"). |

**Unpivot** (`unpivot`): columns into rows.
| Setting | Meaning |
|---|---|
| `columns` | The columns to turn into rows. |
| `id_columns` | Optional; fields to keep (default: every other field). |
| `name_column`, `value_column`, `labels` | Output field names (defaults `ATTRIBUTE`, `VALUE`) and optional labels per old column. |
| `value_type`, `convert_errors` | `auto` keeps the values and rejects a row whose columns hold different kinds of values; or convert to a datatype, a failed conversion rejects the row (`reject`) or becomes NULL (`null`). |
| `include_nulls` | Keep rows for NULL values (default: dropped and counted in the details). |

Validation errors name the node and the setting. Both nodes report balanced statistics and details (groups, pivoted rows, unexpected
keys / values written, nulls skipped). Performance (this machine): pivot of 500,000 rows 1.5 s, unpivot of 200,000 x 5 columns 1.7 s.
Pivot holds one small state per group x column; the `settings.max_buffered_rows` limit applies.

Tests: `tests/test_reshape.py` (engine, validation, schema propagation, round trips, large input, sample), UI tests in
`tests/ui`, and `tests/api_smoke_reshape.py` (needs the running stack; written but not run where this was built).
Tests: 158 UI tests (`cd tests/ui && node --test`) and 233 Python tests.

## Version M13: Hash Key, Surrogate Key and Remove Null Rows

Three new transformations (palette group "Transformations"). They plug into the existing designer, the expression engine,
the runner and the node form framework; existing mappings behave exactly as before.

**Hash Key** (`hash_key`): a deterministic fingerprint (SHA-256 by default; SHA-384 and SHA-512 are available).
| Setting | Meaning |
|---|---|
| `output`, `type` | The new field and its datatype: `string` (hex text, optionally cut with `length` 8 to 128) or `integer` (the first 63 bits, never negative). |
| `scope: "columns"` | Hash only the fields in `columns`, **in the order you list them**: a repeatable business key. |
| `scope: "row"` | Hash **every** incoming field (minus `exclude`), in field-name order, so reordering the fields does not change the hash: a row-level hash for change detection. |
| `null_handling` | `marker` (default: NULL is different from empty text) or `empty` (NULL counts as empty text). |
| `trim`, `case_sensitive`, `salt`, `algorithm` | Optional normalisation, a salt put in front of the values, and the algorithm. |

The same values always give the same hash in every run. Rules (engine/hashing.py): values are compared by their canonical text,
not their Python type, so 1, 1.0, 1.00 and the text "1" give the same hash; numbers have no trailing zeros; dates are
`2024-03-31`, timestamps ISO in UTC; booleans `true`/`false`; each value is length-prefixed so ("ab","c") never equals ("a","bc").
Text that only looks like a number (`"1.50"`) is not reformatted: convert it upstream. The expression function
`HASH_KEY(a, b, ...)` gives exactly the same key as this node with default options.

**Surrogate Key** (`surrogate_key`): a running number, kept separate from the hash key on purpose. `output`, `type` (`integer`, or `string`
with `prefix` and zero-padded `width`), `start` (default 1) and `step` (default 1, not 0). Rows get the next number in arrival order with no
gaps; numbering restarts every run, so it is **not** repeatable: use Hash Key when the same row must always get the same key.

**Remove Null Rows** (`remove_null_rows`): `columns` to check, `remove_when` `any` (default) or `all` of them NULL, and
`blank_as_null` to treat empty or blank text as NULL. What happens to removed rows is `rejected_rows`:
- `discard` (default): dropped and counted as Filtered.
- `route`: sent out of the node's second output, **rejected** (drag from the lower dot; the form switches to this mode when you link it). Any node can follow, for example a target file.
- `reject`: counted as rejected rows of the run (code `NULL_ROW`): they appear in the reject file and follow the error policy and error limit.

Statistics: the run results show a "Transformation statistics" table (rows checked, kept, removed, routed, and NULL values per checked
column); the canvas node reads `in 7 · out 6 · removed 1`. Validation messages name the node: unknown or repeated fields, no fields chosen,
`route` without a link on the rejected output, or a linked rejected output while rows are not routed.

Engine change behind it: an operator may now have several named outputs (`output_ports`, `Batch.ports`, the runner's `SplitFanout`;
links are written `node.rejected` in the spec). Try `samples/customer_keys.json` or the "keys" template in the designer.

Tests: 154 UI tests (`cd tests/ui && node --test`) and 191 Python tests.

## Version M12: Expression UI clean-up (UI only)

The engine, the functions and the expression checks are unchanged.

- **Compact port notes.** Pass-through and input-only ports show a short note ("pass-through", "input only"); the longer explanation is a tooltip.
- **Expression tab only when needed.** Ports that take no expression are greyed out in the port list, and the Expression tab is disabled until some port is calculated (an output or variable with its own formula).
- **Original datatypes.** Input and pass-through ports show the incoming datatype instead of "(keep as calculated)". The expression editor lists the datatype of every port a formula uses. Types come from the CSV schema, PostgreSQL table metadata and the engine's own rules (join, aggregate and so on). They are display only and never saved. A PostgreSQL SQL override has no known types and shows "unknown".
- **Reordering.** Up and Down move a port exactly one place; the first port cannot go up and the last cannot go down. Formulas and drafts move with their port, and the engine's own message flags a formula that now uses a port defined later.
- **One output list.** Only "Fields leaving this node" remains, listing every output port.
- **Badge colours, not row colours.** IN blue, OUT orange, IN/OUT teal, VAR purple, used everywhere in the Expression UI. The canvas summary reads "N OUT · M VAR".

Tests: 139 UI tests (`cd tests/ui && node --test`) and 135 Python tests.

## Version M10: expression ports (M8) on the M9 designer layout

M10 is M8 (Expression node ports, 99 functions, port table, helper) combined with M9 (Mapping Explorer and sources,
transformations and targets in the left pane, canvas on top, resizable properties panel below). M8's port table
and helper now appear in the bottom panel, using the full width. The engine, API, database and node forms are exactly M8's;
M10 only merges the files both versions had changed (`README.md`, `frontend/css/app.css`, `tests/ui/render.test.js`).

### M10 addition: the Expression tab (bottom pane)

Select an Expression node and the bottom pane has two sub-tabs.

**Ports** is the table of ports: type (input, output, variable, pass-through), name, the I / O / V flags, datatype, a preview
of the expression, and a **Checks** column. The check text is the designer's own rule (as in M8) or, when that finds
nothing, what the engine last said about that port while you edited. Click a preview or **Expression…** to open that port's
Expression tab.

**Expression** shows every port in a list on the left (so you can jump between ports), then for the selected port its name,
type, checks and the **formula** area, and on the right three lists you insert from:

| List | Contents |
|---|---|
| Functions | all functions by category, with a search box; hover or click for signature, description and an example; operators and syntax below |
| Ports | input, output and variable ports (a calculated port can only use ports above it; the others are greyed out) |
| System variables | `$RUN_START` and `$RUN_DATE` (listed by the backend from the engine's own list), plus the mapping's `$parameters` |

Everything is inserted **at the cursor** (a selected piece of text is replaced; the rest of the expression stays).
Workflow: select a port, edit the formula, **Validate**, then **OK**.
- **Validate** asks the engine to check the whole draft mapping (nothing is saved) with only this port's expression replaced, and shows the
  engine's message for this port. If it fails, the editor stays open and your text is kept.
- **OK** is enabled only after the current text has been validated. It writes the expression to the port, marks the mapping unsaved and returns to the Ports tab. Save the mapping as usual.
- **Cancel** discards this port's draft (after asking) and returns.
- Drafts are kept per port: switching ports, tabs or even nodes never loses or overwrites them (marked with a pencil). Only OK changes the port.
- Opening the Expression tab raises the panel to at least half the workspace if it was smaller (your own divider position is not overwritten).

What changed in the code: new `frontend/js/expr_editor.js` (ports helpers, the single function list, the Expression tab); `forms.js` uses it
(the Filter and older-layout Expression helper keep their own list, built by the same function); `designer.js` supplies Validate (the existing analyze call).
Engine: only a documentation list `SYSTEM_VARIABLE_DOCS` in `engine/expression.py`, returned by `GET /functions` as `system_variables`
(a test keeps it equal to the engine's reserved names). **Rebuild the backend** (`docker compose up -d --build backend`) so the System variables list appears.
Tests: 121 UI tests, 135 Python tests.

## Version M9: Mapping Designer layout (UI only)

The designer is now three sections. Nothing in the engine, the API, the database, the node forms or the expression
handling changed; the existing properties code is reused as it was.

| Section | Where | What it holds |
|---|---|---|
| Left pane | left | **Mapping Explorer** on top, and below it **Add to canvas**: all Sources, Transformations and Targets. (The pane scrolls if the window is short.) The explorer part: The open mapping is highlighted and its folder is open. Click a mapping to switch to it, use the filter box to find one, or go back to the full mapping list. If you have unsaved changes you are asked before leaving. |
| Mapping canvas | top right | The canvas only: nothing sits above it, so it gets the full width. |
| Properties panel | bottom right | Everything that used to be on the right: Properties, Mapping and Results tabs, the node form, errors, field list and Delete. Selecting another node updates it; with nothing selected it shows the usual hint. |

The **divider** between canvas and properties can be dragged. It also works from the keyboard (focus it, then Up/Down,
Home for the largest panel, End for the smallest) and a double-click resets it. The panel keeps its share of the window height,
so it follows window resizing, never gets smaller than 15% or larger than 80%, and your choice is remembered in this browser.
In the wide bottom panel, short fields flow into columns; long editors (rows, expression helper) use the full width.

New files: `frontend/js/explorer.js`, `frontend/js/layout.js`. Changed: `frontend/js/designer.js`, `frontend/css/app.css`.
Tests: 17 new UI tests (`tests/ui/render.test.js`, `tests/ui/layout.test.js`); run them with `cd tests/ui && node --test`.
Python tests are unchanged (81 pass). The layout was also checked in a real Chromium window (drag, keyboard, small window).
One small fix on the way: the designer now reads the mapping id from the router's parameter list explicitly.

## Status: M2b written; first browser UI written

| Part | State |
|---|---|
| `engine/` expressions, validator, CSV and PostgreSQL source/target, reject accounting, atomic targets | Built; 45 Python tests |
| Migrations 001 to 004, auth, projects, connections API, PostgreSQL operators on a real database | **Verified** on your machine |
| `005_mappings.sql` and the mappings API (revisions, validate, publish, run, history) | Written; verify with `tests/api_smoke_mappings.py` |
| `006_mapping_folders.sql`: mappings inside folders; project mapping counts; project-level run history | Verified in a real browser (Explore, project areas, folders) |
| `007_sessions.sql` and the sessions API: pinned version, parameter values, error overrides, run, history | Verified in a real browser |
| Engine: Joiner (inner, left, right, full), Aggregator, Sorter, Union; branching; pull-based execution | Built; 77 Python tests (a deliberate-breakage check confirmed the tests catch regressions). Needs a real-browser look |
| Designer: new nodes, named input ports (left/right), forms, orders sample | Verified in a real browser |
| Designer: column pickers, target field-mapping grid, field and function helper, live field lists, run times (finished, duration) | Verified in a real browser |
| Expression node as a port table (Input / Output / Variable), older layout still runs and can be converted | Written; 88 JavaScript and 133 Python tests. **Not yet seen in a real browser** |
| Function library: 100 functions in ten groups, every documented example checked by the tests | Written |
| Browser UI: Explore (projects), project work areas with a left panel, folders, canvas designer, connections, run history | Login, designer and run history **verified in a real browser**; the new navigation is written and tested against a simulated browser only (create organisation, project, mapping; save, validate, publish, run; run history). Connections page not yet exercised. 35 automated page tests. |

## Open the web UI

    docker compose up -d --build backend      # after updates that touch backend files
    # then open  http://localhost:8000/   in your browser

How it is organised (like IICS Explore):
- After login you land on **Explore**: the projects of your organisation. **New** (top right) creates a project.
- Click a project. Its **left panel** has Mappings, Sessions, Workflows, Connections and Run history. Each area is a list with its own **New** button.
- **Mappings** shows folders and mappings. New offers *New mapping* and *New folder*; click a folder to go inside it.
- **Sessions** run a published mapping with their own parameter values, a pinned version (or always the latest) and error-handling overrides. Open one to edit it, run it and see its history. Sessions live in the same folders as mappings.
- **Workflows** are listed but not built yet.
- **Connections** belong to the workspace and are shared by all its projects. They are also in the Explore left panel.
- Open a mapping to get the canvas designer: Save, Validate, Run draft, Publish, Run published.

If a page misbehaves, press F12, open the Console tab, and send me what it says; errors also show in a red bar at the top of the page.
The UI is plain JavaScript in `frontend/`; editing files there takes effect on browser refresh.

To try PostgreSQL: run `./db/setup_demo.sh`, add a connection (Connections > New: name `demo_pg`, host `postgres`, port 5432,
database `dfx_demo`, user `dfx_demo_user`, password reference `env:DFX_SECRET_DEMO_PG`), then create a mapping from the PostgreSQL sample.

## The Expression node: ports

Every field in an Expression node is a **port**, flagged Input, Output and/or Variable:

| Ticked | Kind | Meaning |
|---|---|---|
| Input + Output | pass-through | the incoming value goes straight through |
| Input only | input | expressions can read it; it does not leave the node |
| Output (with an expression) | output | a calculated field that leaves the node |
| Variable (with an expression) | variable | an internal helper for the ports below it; it never leaves the node |

Rules: ports are worked out **from top to bottom**. An expression can use any input port and any port **above** it.
Only output ports leave the node, so the next node can never use a variable directly: expose it through an output port.
A variable is recalculated for every row (it does not remember the previous row; running totals and "previous value"
tricks are not supported yet). Each port shows its kind, its name, its flags, its datatype (the conversion applied to
a calculated result) and its expression. *Add all incoming fields* creates the pass-through ports, and each port can
be moved up or down. Mistakes are explained next to the port.

Mappings built before this change keep running exactly as they did (every incoming field passes through and the listed
fields are added). The designer shows an **older layout** notice with a *Convert to port table* button.

## Functions (100)

The designer lists every function by group with its signature, a description and a worked example; click one to insert
it. The groups: String, Number, Math, Date and time, Conversion, Checks, Conditional, Empty values, Encoding, Errors.
Highlights: `DECODE`, `IN`, `BETWEEN`, `NVL`/`NVL2`, `SPLIT_PART`, `INSTR`, `LIKE`, `ADD_MONTHS`, `ADD_TO_DATE`,
`DATE_DIFF`, `TRUNC_DATE`, `TO_DATE`/`TO_TIMESTAMP`/`TO_CHAR` with format codes (`YYYY YY MM MON MONTH DD DY DAY HH24
HH12 MI SS AM`), `CAST`, `IS_DATE`, `MD5`, `SHA256`, `HASH_KEY`, `BASE64_ENCODE`. `ERROR('message')` rejects the current row with your
message; `ABORT('message')` stops the whole run and rolls the targets back. `NOW()` / `$RUN_START` and `CURRENT_DATE()` /
`$RUN_DATE` are the time the run started (UTC) and are the same for every row; those two names cannot be used as parameter names.

Not included, on purpose: regular expressions (Python cannot interrupt a bad pattern, so one could freeze the server;
they return when runs execute in isolated workers with time limits), `LOOKUP` (its own transformation, coming), aggregate
functions (use the Aggregator), and functions that keep state between rows.

## Designer help while you build

- **Column lists:** the designer asks the server to work out the field names at every node from your *unsaved* mapping,
  a moment after you stop editing (nothing is saved). Join conditions, group by, sort keys, aggregate fields and
  target mapping choose from drop-downs of the columns that really arrive at that input. If the columns are not known
  yet (an input is not connected, or something upstream is incomplete) you get a plain text box instead.
- **Join condition:** pick a left column and a right column for each condition.
- **Target field mapping:** a grid of target columns and the incoming field that feeds each one. *Map by name* fills it
  in; for a PostgreSQL target it loads the table's own columns (Load table columns), maps them by name, and lists
  incoming fields that are not loaded and table columns that receive nothing. Rows missing one side are not sent.
- **Expression and Filter:** incoming fields, outgoing fields, every built-in function grouped by kind (String, Number,
  Date and time, Conversion, Conditional, Empty values) with its signature, description and an example, and the
  operators. Click anything to insert it where you were typing.
- **Run history:** every list and detail page shows when a run started and finished and how long it took. Times
  are shown in your own time zone.

## Transformations

| Node | What it does | Memory |
|---|---|---|
| Filter, Expression | per-row work | streams, nothing held |
| Joiner | inner, left, right or full join on one or more equal fields; NULL keys never match; text never matches a number | holds the RIGHT input in memory: put the smaller input on the right |
| Aggregator | group by fields; sum, count, count rows, smallest, largest, average; empty values are ignored; NULL is its own group | one small state per group |
| Sorter | several keys, ascending or descending, empty values first or last; equal keys keep their order | holds every row |
| Union | stacks two or more inputs with the same field names (order may differ) | streams |

A node feeding several branches is buffered while one branch waits (for example a sort). Each of these steps
stops with a clear message when it would hold more than `settings.max_buffered_rows` rows (default 5,000,000).
Set it in the mapping's settings. Run results show the rows in and out of every node, plus join, group and sort details.
Try the sample: create a mapping from "Sample: orders report with join, aggregate and sort".

## Verify the latest update (Docker running)

No database changes this time; the backend image contains the engine, so rebuild it:

    docker compose up -d --build backend
    python3 tests/api_smoke_designer.py      # expect ALL DESIGNER CHECKS PASSED
    python3 tests/api_smoke_transforms.py    # earlier checks still pass
    python3 tests/api_smoke_sessions.py
    python3 tests/api_smoke_explore.py
    python3 tests/api_smoke_mappings.py
    python3 tests/api_smoke.py

## Run all tests

    python3 -m unittest discover -s tests -t .      # Python: engine, security, utilities, canvas model against the engine
    node --test tests/ui/*.test.js                  # JavaScript: canvas model and page behaviour (needs Node 18+; optional)
    python3 tests/e2e_mysql_real.py                 # MySQL against a REAL server (needs pymysql and DFX_E2E_ADMIN_PASSWORD; see docs/MYSQL_CONNECTOR.md)

## Connections and secrets

A connection stores host, port, database and user, plus a secret REFERENCE such as
`env:DFX_SECRET_DEMO_PG`. The password itself is an environment variable of the process that
connects (see `docker-compose.yml`). Only variables starting with `DFX_SECRET_` can be referenced.
Set `DATAFLOWX_ALLOWED_DB_HOSTS=host1,host2` on any shared server to limit where connections may point.
Mappings refer to connections by name: `{"type": "pg_source", "config": {"connection": "demo_pg", "object": "public.customers_src"}}`.
Target strategies: `append`, `truncate_load` (needs `confirm_truncate: true`), `upsert` (needs `keys`).
A database target is loaded in one transaction: any database error fails the run and rolls it back.
Connection types: `postgres` and `mysql` (see Version M15).

## Run the engine (no Docker needed; Python 3.12)

    python3 -m unittest discover -s tests -t .
    python3 -m engine.cli validate samples/customer_load.json
    python3 -m engine.cli run samples/customer_load.json
    python3 -m engine.cli run samples/customer_load.json --param p_status=INACTIVE

Output appears in `samples/out/` (target file and rejected rows).

## Windows 11 setup (Linux via WSL2, free)

1. PowerShell as administrator: `wsl --install -d Ubuntu`, then restart.
2. Open "Ubuntu" from the Start menu and create a Linux user.
3. In Ubuntu: `sudo apt update && sudo apt install -y python3 python3-venv git`
4. Install Docker Desktop for Windows; Settings > Resources > WSL integration > enable Ubuntu.
5. Keep the project inside Linux (`~/dataflowx`), not under /mnt/c (much faster).
6. Unzip here, then `docker compose up --build` and open http://localhost:8000/api/v1/health


## Database checks (needs Docker)

    docker compose up -d postgres
    ./db/run_db_tests.sh

Expect PASS lines 1 to 10b and ALL FOUNDATION CHECKS DONE.
