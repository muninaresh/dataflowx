# MySQL connector for DataFlowX

Status: implemented and tested against a **simulated** MySQL server and the real engine/UI test suites.
**Not yet run against a real MySQL server or the running Docker stack** (the build sandbox had no network, MySQL, PyMySQL, FastAPI or Docker).
Two ready-made scripts do that in a few minutes: `tests/e2e_mysql_real.py` and `tests/api_smoke_mysql.py` (see "Run it against a real MySQL").

## 1. What was built

| Area | What |
|---|---|
| Connector | `engine/connectors/mysql.py`: connect (timeout 10 s, TLS modes, autocommit off), read-only sessions, test, schema / table discovery, column metadata (name, type, nullability, precision, length, default), MySQL -> engine type mapping, password-free error messages |
| Operators | `engine/mysql_ops.py`: `mysql_source` (table or SQL query, read-only, streamed) and `mysql_target` (append / truncate_load / upsert, one transaction, row-level rejects) |
| Backend | `backend/app/routes_connections.py` made type-driven (`postgres`, `mysql`): create, **edit** (`PUT`), delete, list, **test before saving** (`POST /connections/test`), test, schemas, objects, columns, preview |
| Database | migration `008_mysql_connection_type.sql` allows the `mysql` type |
| UI | Connections page (type selector, defaults, validation, test, edit); designer nodes "MySQL table or query" / "MySQL target" with MySQL-aware column types, connection lists filtered by type, `database.table` wording; template "Sample: CSV to MySQL load" |
| Samples / infra | `samples/mysql_customer_load.json` (CSV -> filter -> expression -> MySQL), `samples/mysql_to_csv.json`, `samples/mysql_connections.example.json`, `db/demo/mysql_setup_demo.sql`, optional `mysql` service in `docker-compose.yml` (profile `mysql`), `pymysql` + `cryptography` in `backend/requirements.txt` |

It follows the existing architecture: the same connection resolver (`engine/connectors/registry.py`, unchanged), secret references (`env:DFX_SECRET_*`), `Op` contract, `Batch` / reject accounting, `error_policy` / `max_errors` / rejects file, audit log and tenant isolation. No second connection mechanism was introduced.

## 2. Design decisions (and why)

| Decision | Reason |
|---|---|
| `truncate_load` runs `DELETE FROM`, never `TRUNCATE` | `TRUNCATE` is DDL: it commits implicitly, so a failed run could not restore the old data |
| Target must be a transactional engine (InnoDB) | MyISAM cannot roll back; refused at validation with a clear message |
| `upsert` keys must equal a PRIMARY / UNIQUE index (checked before running) | `ON DUPLICATE KEY UPDATE` only fires on a unique index; otherwise it silently inserts duplicates |
| Target session uses `STRICT_ALL_TABLES` | otherwise MySQL may silently truncate or coerce bad data |
| Row-level rejects via savepoint + row-by-row replay | each batch runs under `SAVEPOINT`; if it fails on a bad row (duplicate, NULL, too long, wrong type: errors 1048, 1062, 1264, 1265, 1292, 1366, 1406 ...) it is rolled back to the savepoint and replayed one row at a time, so only the bad rows are rejected, through the normal framework. Anything else (connection lost, deadlock, privileges) fails the run and rolls back everything |
| NOT NULL columns without default that are not mapped are a validation error | the insert would fail for every row |
| Fatal DB errors are wrapped (`MySqlError`) and the configured password is scrubbed from every message | run results and API errors never carry raw driver text |
| Source query is wrapped as `SELECT * FROM (<query>\n) AS _dfx_q` | one statement only, must be a SELECT; the newline stops a trailing `-- comment` from swallowing the bracket |
| Cleanup tolerates PyMySQL's "Already closed" | a failed commit or lost connection must not make the runner's rollback step throw |
| Connection name and type are immutable on edit | mappings refer to the name; the type decides which nodes may use it |
| SSL modes for MySQL: `disable` (default), `require`, `verify-ca`, `verify-full` | `prefer` / `allow` do not exist in PyMySQL and are refused rather than faked |

Data types (`to_engine_type` in Python, `mysqlToEngineType` in the UI, same test table on both sides): `tinyint(1)` -> boolean; `tinyint/smallint/mediumint/int/bigint/year` -> integer; `decimal/numeric` -> decimal; `float/double/real` -> float; `date` -> date; `datetime/timestamp` -> timestamp; everything else (char, varchar, text, enum, set, json, time, bit, blobs) -> string. Values: `TIME` -> text, binary -> hex, `Decimal` kept exact.

Limits to know about: schema/table browsing is available through the API (`/schemas`, `/objects`, `/columns`, `/preview`) but, as for PostgreSQL, the designer takes the table name as text; a MySQL `bit(1)` arrives as hex text, not boolean; `read_timeout` is not set (long-running queries are not cut).

## 3. Files

New: `engine/connectors/mysql.py`, `engine/mysql_ops.py`, `frontend/js/connections.js`, `db/migrations/008_mysql_connection_type.sql`, `db/demo/mysql_setup_demo.sql`, `samples/mysql_customer_load.json`, `samples/mysql_to_csv.json`, `samples/mysql_connections.example.json`, `tests/test_mysql_connector.py`, `tests/ui/mysql.test.js`, `tests/e2e_mysql_real.py`, `tests/api_smoke_mysql.py`, `docs/MYSQL_CONNECTOR.md`.

Changed: `engine/spec.py` (registers the two operators), `backend/app/routes_connections.py`, `backend/requirements.txt`, `docker-compose.yml`, `frontend/js/model.js`, `types.js`, `forms.js`, `designer.js`, `pages.js`, `templates.js`, `tests/ui/render.test.js` (4 new tests appended; one palette count 15 -> 17), `README.md`.

Untouched: `engine/connectors/registry.py`, `postgres.py`, `pg_ops.py`, every other operator, `secrets.py`, runner, expression engine.

## 4. Test results (sandbox)

| Suite | Before (new base) | After |
|---|---|---|
| Python unit/integration (`unittest discover`) | 233 pass | **308 pass** (+75 MySQL) |
| UI (`node --test`) | 158 pass | **173 pass** (+11 `mysql.test.js`, +4 in `render.test.js`) |

The only existing test edited: the designer palette count (15 -> 17) because two node types were added. No other existing test was changed.

`tests/test_mysql_connector.py` runs the **real planner, runner, CSV source, filter, expression and MySQL operators** on an in-memory MySQL simulator (transactions, savepoints, PRIMARY KEY, `ON DUPLICATE KEY UPDATE`, NOT NULL / length / type errors, strict mode, read-only sessions, auth / host / port / database failures, a connection dying mid-run, PyMySQL's double-close behaviour). Verification reads the simulator's **committed** rows, not the engine's report. Covered:

* Configuration validation, identifiers, value normalisation, type mapping (30 shared cases), error messages and password scrubbing.
* Connection: arguments, timeout, TLS modes, read-only/strict sessions, test connection; invalid host, invalid port (never reaches the network), wrong user/password, missing database.
* Discovery: schemas (system schemas hidden), tables vs views, columns with types / nullability, single-connection target inspection, preview, describe.
* Source: table and query, batches, comment-safe wrapping, exactly-one-of, invalid SQL, duplicate column names, read-only enforcement, friendly failures.
* Target: sample mapping (3 of 8 rows: 2 bad CSV rows rejected, 3 filtered, 3 written, balanced), idempotent re-run, upsert updates, exact generated SQL, truncate_load via DELETE, strict session, savepoints, duplicate key / NULL / too long / wrong type rejects, `error_policy: fail`, `max_errors`, rejects file, missing table / column / unmapped NOT NULL / MyISAM / upsert key without unique index, DB lost mid-run (rolled back, DELETE undone), permission denied, failed commit, failure while starting, password never in any result.
* The shipped sample files themselves, and the CLI connection-file resolver.
* Isolation: PostgreSQL helpers and nodes unchanged, a MySQL connection is refused by `pg_*` nodes and vice versa, file-only mappings run without the driver.

## 5. NOT verified here (be aware)

* **Real MySQL behaviour**: PyMySQL calls, `information_schema` queries, SAVEPOINT / `ON DUPLICATE KEY UPDATE` semantics, TLS and MySQL 8 authentication on a real server are written to the documented behaviour but not executed.
* **Backend routes and migration**: `routes_connections.py` only compiles here (FastAPI, pydantic and psycopg were not installable); the pydantic validator, `PUT`, `POST /connections/test` and migration 008 are untested. `tests/api_smoke_mysql.py` covers them.
* **No browser run**: UI behaviour is tested with the project's DOM stub, not a real browser.
* DB-level tests (`db/run_db_tests.sh`) were not extended or run.

## 6. Run it against a real MySQL

1. Engine only (no Docker, no backend):
   `pip install pymysql cryptography` then `DFX_E2E_ADMIN_PASSWORD=... python3 tests/e2e_mysql_real.py`
   Creates its own database `dfx_e2e_test` and two users, refuses to run if the database already exists, verifies with independent SQL (sample mapping, load modes, rejects, strict mode, validation errors, read-only user, MySQL -> CSV, leftover connections) and drops everything.
2. Full stack:
   `docker compose --profile mysql up -d mysql postgres && ./db/migrate.sh && docker compose up -d --build backend && python3 tests/api_smoke_mysql.py`
   (47 checks: setting validation, test before save, create/edit/delete, negative connection cases, discovery, preview, permissions, the sample mapping, load idempotency, MySQL -> CSV, bad mappings, tenant isolation, audit).
3. Sample mapping by hand: see the README, "Version M15".

If a real-server run fails, the most likely places are the `information_schema` queries and the strict-mode `SET SESSION` statement in `engine/connectors/mysql.py`; send me the failing check and message.


## Row-level operations (Data Driven)

`mysql_target` accepts `config.operation` (Insert, Update, Upsert, Delete, Data Driven) exactly like the PostgreSQL target; see the README section "Data Driven target operations". MySQL specifics: upsert is `INSERT ... ON DUPLICATE KEY UPDATE` and its keys must equal a PRIMARY or UNIQUE index (otherwise validation fails); operation runs connect with the `FOUND_ROWS` client flag so an UPDATE that writes identical values still counts as matched; row errors are reported by error number only (MySQL quotes the offending value in its own text, which is never copied into rejects or logs); only a lock wait timeout (1205) is retried, a deadlock (1213) is fatal because MySQL has already rolled the whole transaction back.
