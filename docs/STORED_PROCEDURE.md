# Stored Procedure transformation (M38)

Calls a database stored procedure (or function) once for every incoming record and puts what comes back into the record. Node type `stored_procedure`, one input, one output.

```
CUSTOMER_ID  NAME  TYPE  BALANCE        sp_process_customer_account(IN id, IN name, IN type, IN balance,        + OUT_PROCESS_STATUS
1003         Chitra PREMIUM 25000   ->                              OUT status, OUT message, OUT reference)  ->  + OUT_PROCESS_MESSAGE
                                       one call per record, values bound as parameters                          + OUT_ACCOUNT_REFERENCE
```

Code: `engine/ops_storedproc.py` (operator, validation, run), `engine/sp_exec.py` (database adapters, metadata, transactions), `engine/sp_meta.py` (types, value conversion, redaction);
`frontend/js/sp_logic.js` and `sp_ui.js` (designer). Backend: three metadata routes on the existing connections (see "API"). The SQL Transformation (M31) is unchanged: it runs read-only SELECTs;
this one runs routines that may change data.

## Supported databases (what is implemented AND tested)

| Database | Status | Tested against |
|---|---|---|
| PostgreSQL 11+ (procedures: `CALL`; functions: `SELECT * FROM f(...)`) | implemented, tested | PostgreSQL 16 |
| MySQL / MariaDB (procedures: `CALL`; functions: `SELECT f(...)`) | implemented, tested | **MariaDB 10.11** through the MySQL connector. MySQL 8 itself was not available for the tests: it uses the same protocol, driver and `information_schema` views, but has not been run. |
| Oracle, SQL Server | **not supported**: DataFlowX has no connector for them (only files, PostgreSQL and MySQL). Nothing was implemented or claimed. A new adapter would be a new class next to the two in `engine/sp_exec.py` plus a connector. |

The databases really differ, so there is one adapter per database (not one generic syntax):

| | PostgreSQL | MySQL / MariaDB |
|---|---|---|
| Procedure call | `CALL "s"."p"(%s::type, NULL::type, ...)` | `CALL `s`.`p`(%s, @dfx_o2, ...)` |
| IN values | bound by the server (psycopg 3) | bound by the driver (PyMySQL escapes them on the client; they are never pasted into the statement by DataFlowX) |
| OUT / INOUT | OUT arguments are `NULL` placeholders; the values come back as ONE row of the `CALL` | session variables `@dfx_oN` (`SET` for INOUT), read back with `SELECT @dfx_oN` in the same session |
| Return value | a function that returns a scalar: its one value | a function: `SELECT f(...)` |
| Result sets | a **function** returning `TABLE` / `SETOF` (one set). A procedure cannot return rows | procedures return any number of sets, in order; one is read (`result_set_index`) |
| Metadata | `pg_catalog`: names, modes, types, TABLE columns | `information_schema.ROUTINES` / `PARAMETERS`; result-set columns are **not** published: use "Detect result set" (below) or declare them |
| Binding by name | yes (`p => %s`) | no (refused at validation) |

### PostgreSQL function shapes (all discovered from `pg_catalog` and called with `SELECT * FROM f(...)`)

| Declared as | Becomes |
|---|---|
| `RETURNS int` (scalar) | a RETURN parameter (one output field) |
| `RETURNS void` | nothing |
| `OUT a int, OUT b text` (no SETOF) | OUT parameters: one row of values |
| `INOUT x int` | INOUT parameter |
| `RETURNS TABLE (id int, name text)` | result columns `id`, `name` (rows) |
| `RETURNS SETOF some_table` | result columns = the table's columns (names, types incl. precision), rows |
| `RETURNS some_table` (one composite row) | result columns = the table's columns, one row (a missing row keeps the record with NULLs) |
| `RETURNS SETOF record` with `OUT a, OUT b` | result columns `a`, `b` (the OUT parameters are the **columns** of every returned row), rows |
| `RETURNS SETOF int` | one result column named after the function, rows |
| overloaded name | asks which signature (`signature` setting), then calls it |
| `DEFAULT` arguments | marked as having a database default: left unmapped they are passed as `DEFAULT` |

Procedures (`CREATE PROCEDURE`) are discovered separately (`prokind = 'p'`) and called with `CALL`; functions (`prokind = 'f'`) with `SELECT`. Both come out of one catalog query on
`pg_proc` joined to `pg_namespace` (schema), `pg_type` (return type) and `pg_attribute` (columns of a table / composite return type); argument names, modes (`i`, `o`, `b`, `v`, `t`) and types
come from `proargnames`, `proargmodes` and `proallargtypes`. `RETURNS record` without declared columns, `refcursor` results and `RETURNS TABLE` mixed with other OUT parameters (PostgreSQL itself forbids the last) are not supported.
| Statement timeout | `statement_timeout` (the session survives) | socket read timeout (the connection is lost; see Timeout) |

## Configuration (`config`)

| Key | Default | Meaning |
|---|---|---|
| `connection` | required | name of a PostgreSQL or MySQL connection (the existing connection framework; no credentials in the mapping) |
| `schema` | `public` / the connection's database | schema (PostgreSQL) or database (MySQL) |
| `procedure` | required | routine name: a plain name (letters, digits, `_`, `$`, at most 63 characters; quoted / special names are refused). `schema.name` is accepted and split (a different `schema` setting is a validation error); the designer moves the schema into the Schema field |
| `routine_type` | `procedure` | `procedure` or `function` (read from the database by "Refresh metadata") |
| `signature` | none | which overload (PostgreSQL), as the database spells it; asked for when a name is overloaded |
| `parameters` | `[]` | the grid, in call order (below) |
| `result_handling` | `off` | `rows`: expose one result set as output columns |
| `result_columns` | `[]` | `[{name, type, output_field}]` of the set that is read; `output_field` defaults to `name` |
| `result_set_index` | `1` | which result set (MySQL 1..n; PostgreSQL always 1) |
| `empty_result` | `keep` | when the set is empty: `keep` the record (result columns NULL) or `drop` it (counted as filtered) |
| `timeout_seconds` | `60` | 1 to 3600 |
| `on_error` | `fail` | `fail` stops the run; `reject` rejects the record and continues |
| `transaction` | `commit_each_call` | see "Transactions" |
| `retries`, `retry_delay_seconds` | `0`, `1` | 0 to 5 retries, 0 to 60 s: for deadlocks / serialization failures only |
| `parameter_logging` | `off` | `off`, `metadata`, `values` (see Logging) |
| `execution_mode` | `auto` | `auto` (procedure: CALL, function: SELECT), `call`, `select` |
| `binding_mode` | `position` | `position` or `name` (PostgreSQL only) |
| `metadata_check` | `fail` | before the first call compare the routine with the saved parameters: `fail`, `warn` or `off` |
| `preview_execution` | `rollback` | Data Preview runs the procedure in a rolled-back transaction, or `skip` |
| `connection_type` | set by the designer | a UI hint (datatype mapping before the connection is resolved); the engine takes the type from the connection |

Parameter row: `name`, `direction` (`in`, `out`, `inout`, `return`), `data_type` (the database's name, e.g. `integer`, `numeric(12,2)`, `varchar(100)`), `precision`, `scale`, `nullable`,
`source` (`field` | `expression` | `constant`) with `value`, `default_value`, `output_field`, `sensitive`. Datatype names are checked (letters, digits, underscore, spaces, optional `(p,s)`); a PostgreSQL value is
cast with that checked name (`%s::numeric(12,2)`), which is the only place a name from the mapping becomes part of a statement.

How a record's values are made: the mapped value (an incoming field, a DataFlowX expression, or a constant) is converted to the parameter's type; a NULL (and, for non-text types, empty text) falls back to
`default_value`; a parameter with no mapping and a database default is left to the database (`DEFAULT`, PostgreSQL); `nullable: false` with no value is an error before the database is asked. A value that
cannot be converted is a parameter error (the message names the parameter, never the value).

## Ports

Input: every incoming field passes through unchanged. Output: the incoming fields, then every OUT / INOUT / RETURN value (`output_field`), then the result columns (`output_field`). Names, order and datatypes are
known at design time from the saved parameters and result columns (engine datatypes: string, integer, decimal, float, boolean, date, timestamp), so later transformations see them before a run. Duplicate names
are refused with a message that says which two collide.

## Transactions (and how they relate to the rest of the engine)

The procedure runs on **its own connection**. It does not share a transaction with the targets, and it is not part of Transaction Control (which only feeds database targets directly; a Stored Procedure between them is
already refused by the M34 rule). Every call runs inside a savepoint, so a failed call is undone alone.

| `transaction` | Each call | At the end of the run |
|---|---|---|
| `commit_each_call` (default) | committed when it succeeded; a failed call is rolled back to its savepoint | nothing pending |
| `commit_at_end` | stays in one transaction | committed **after** the targets committed; rolled back when the run fails |
| `rollback_at_end` | runs | always rolled back (dry run; the outputs are real) |
| `autocommit` | the procedure manages its own transactions (needed for a PostgreSQL procedure that runs `COMMIT`); no savepoint | DataFlowX issues no commit or rollback and **cannot undo anything**; retries are refused |

The runner calls an operator's optional `finish_run(success)` once after the targets decided (the only core change). Known window: if the final `commit_at_end` commit fails after the targets already committed,
the run is reported failed while the targets stay committed. Values written by a failed run under `commit_each_call` stay (each call was committed). Data Preview never keeps effects: it runs rolled back (or is skipped);
a procedure that commits by itself, runs DDL, or touches sequences / files / other systems cannot be undone by a rollback: set `preview_execution` to `skip` for such procedures.

## Errors

Every database error is classified: `connection`, `permission`, `object` (procedure / schema not found, wrong argument list), `parameter` (value out of range / wrong type), `timeout`, `deadlock`, `execution`
(the procedure raised an error: its message is shown), `result` (unexpected result set). `object`, `permission` and `connection` errors always stop the run (every following record would fail the same way);
the others follow `on_error` (rejected records carry a code such as `SP_ERROR_EXECUTION` and the message). Parameter errors have the code `SP_PARAMETER_ERROR`. Passwords never appear in a message or log.
Before the first call (metadata check) a missing procedure or a changed signature is reported with the difference and "refresh the procedure metadata". A missing routine says which database and user were searched and lists other schemas that contain a routine of that name (or similar names), so a wrong Schema or a connection pointing at the wrong database is easy to spot.

**Timeout.** PostgreSQL: the call is cancelled, the session survives. MySQL / MariaDB: the connection is closed after the timeout; under `commit_each_call` the next record reconnects, under the other modes nothing uncommitted can be
saved, so the run stops. **Retries** apply to deadlocks / serialization failures (and, under `commit_each_call`, to a lost connection) and stop after `retries`.

## Logging

Logger `dataflowx.storedproc` (standard `logging`): per node the mapping id, procedure, dialect, transaction, timeout, parameter metadata; one WARNING per failed call (at most 20 per node); a summary
(calls, ok, failed, retried, total ms, outcome). `parameter_logging`: `off` (default: no parameter information), `metadata` (name, direction, type, NULL or set), `values` (short values of at most 40 characters;
parameters flagged `sensitive` or named like `password`, `secret`, `token`, `api_key`, `card`, `pin`... are always `***`). The first 10 diagnostics lines also appear in the node's run `details`.

## Run result (`nodes.<id>.details`)

`procedure, dialect, routine_type, transaction, calls, succeeded, failed, retried, status, outcome, duration_ms, max_call_ms, result_sets_returned, result_rows` (+ `diagnostics`, `preview`).
`outcome`: `committed_per_call`, `committed_per_call_run_failed`, `committed`, `rolled_back`, `autocommit`, `failed`, `commit_failed`, `preview_skipped`, `not_started`. One input record can produce several output records
(one per result row): the balance check accounts for that.

## API (new routes on existing connections; same permissions as `/connections/{id}/schemas`)

| Route | Purpose |
|---|---|
| `GET /api/v1/connections/{id}/procedures?schema=` | procedures and functions of a schema: `{name, type, signature}` |
| `GET /api/v1/connections/{id}/procedure?name=&schema=&signature=` | parameters (name, direction, data_type, precision, scale, position), result columns where the catalog has them, `returns`, notes; a missing / overloaded routine is a 422 with a readable message |
| `POST /api/v1/connections/{id}/procedure/probe` | **test call** to detect result-set columns: runs the procedure once with the given sample values inside a transaction that is always rolled back; returns only the shape (columns, OUT parameter names), never a value |

`/analyze` additionally returns, for a Stored Procedure node, `meta`: `{connected, exists, routine_type, drift:[...]}` (read-only catalog check). No database schema change; no migration.

## Designer

Palette: Transformations, alphabetical between SQL Transformation and Surrogate Key. Panel cards: General; Connection configuration (connection type, connection, schema, procedure, Browse schemas, Browse procedures,
Refresh procedure metadata, overload choice, live status of the routine); Procedure parameters (the grid: add, edit, delete, reorder, direction, datatype, precision, scale, null, input mapping, default, output field);
Result set configuration (on / off, set number, when empty, columns, Refresh result set metadata, Detect result set with a warning first); Execution settings (timeout, error handling, parameter logging, transaction,
retries, last-run facts); Advanced settings (execution mode, binding mode, metadata check, preview behaviour); Ports. A refresh merges the database's parameters into the grid and keeps the user's mapping, defaults,
output names and sensitivity for parameters that still exist; a new parameter is auto-mapped to an incoming field of the same name.

## Limitations

- One call per record (no set-based or batched calls). A procedure that is slow per call is slow per record.
- PostgreSQL: a procedure cannot return a result set (use a function); at most one result set; `refcursor` results and `RETURNS record` without declared columns are not supported; precision / scale of parameters are not in the catalog;
  a VARIADIC parameter is passed as one value.
- MySQL / MariaDB: result columns need the test call or a manual declaration; the test call cannot undo DDL or other implicit commits inside a procedure.
- Routine names must be plain (no quoting); `OUT` values of types the engine does not know (JSON, binary, intervals) are returned as text / hex.
- Oracle and SQL Server are not supported (no connector exists).
- Not tested: MySQL 8 itself (MariaDB was), SSL connections, a multi-host setup, very long running procedures beyond the timeout tests.

## Tests

`tests/test_storedproc_m38.py` (no database: SQL construction, injection safety, validation, conversion, redaction, error classification, operator behavior against a fake session),
`tests/test_storedproc_db_m38.py` (real PostgreSQL and MySQL / MariaDB; skipped when `tests/sp_db.py` cannot reach them), `tests/ui/m38.test.js`, `tests/browser/m38_api_check.py` and `m38_ui.py`.
Test objects: `samples/sql/m38_stored_procedure_postgres.sql`, `m38_stored_procedure_mysql.sql`. Sample mappings: `samples/m38_stored_procedure_test_postgres.json` and `..._mysql.json`
(also starter templates), input `samples/source_files/m38_customer_accounts.csv`.

Setting up the test databases: create a database and a user, run the matching script (PostgreSQL: `psql -f samples/sql/m38_stored_procedure_postgres.sql`; MySQL: `mysql < samples/sql/m38_stored_procedure_mysql.sql`),
create the connections `db_m38_pg_sp_test` and `db_m38_mysql_sp_test`, and point the tests at them with `DFX_M38_PG` / `DFX_M38_MYSQL` (JSON: host, port, database, user, password; defaults in `tests/sp_db.py`).
The permission tests need a second user that may connect but not execute (`DFX_M38_PG_LIMITED` / `DFX_M38_MYSQL_LIMITED`); without it they are skipped.
