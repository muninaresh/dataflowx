# SQL Transformation (M31)

A transformation that runs the user's own `SELECT` inside a mapping: node type `sql_transform`, one input port (`in`), one output port (`out`).
It is a normal node of the mapping graph (palette, canvas, links, save/load, validation, preview, run, lineage).

## Execution modes

| Mode | Where the SQL runs | Dialect | Incoming rows |
|---|---|---|---|
| `database` (default) | on the selected DataFlowX connection (PostgreSQL or MySQL connector) | the connection's own; never translated | staged in a session-private TEMPORARY table named `INPUT` (when the SQL names it), or not available (`input_mode: none`) |
| `managed` | DataFlowX's built-in SQLite engine (standard library, no extra dependency) | SQLite | the table `INPUT` |

Other connection types (files) have no SQL support and are refused with a clear message. Adding a database connector = one session class in
`engine/sql_exec.py` (`DATABASE_SESSIONS`) plus its entry in `DIALECTS`.

## Settings (`config`)

`sql`, `execution_mode`, `connection`, `input_mode` (`auto` default / `staged` / `none`), `input_table` (default `INPUT`),
`parameters` (`[{name, type, value | mapping_parameter}]`), `timeout_seconds` (default 60), `preview_limit` (default 100, max 1000),
`output_columns` (saved copy of the output schema), `description`.

## Rules

* One read-only statement: `SELECT`, `WITH`, `VALUES`, `TABLE`. Words that write (`INSERT UPDATE DELETE DROP CREATE INTO ...`) and locking clauses are refused
  before anything runs. The session is read-only as well (PostgreSQL `SET TRANSACTION READ ONLY`, MySQL `SET SESSION TRANSACTION READ ONLY`, SQLite `query_only` + an authorizer).
* Values travel as bound parameters (`:name` in the SQL, `%s` / `?` to the driver). They are never pasted into the SQL text.
* Messages: `SQL validation: ...` (found by reading the text and settings), `database error during SQL check (category): ...` (the database refused it when checked),
  `SQL execution failed (category): ...` (it failed while running). Categories: connection, permission, object, syntax, timeout, execution. Passwords never appear.
* The output columns are asked of the database (`SELECT * FROM (<sql>) LIMIT 0`, nothing fetched) and are exactly what the SQL returns. Types are the database's; where it cannot say
  (managed engine) they stay "unknown" until saved (Save detected data types) - they are never guessed.
* PostgreSQL folds unquoted names to lower case: `FROM INPUT` finds the staging table; a column that arrives as `CUSTOMER_ID` must be written `"CUSTOMER_ID"`.
* The managed engine calculates decimals in floating point (use `ROUND`, or database mode, where exact decimals matter).

## Running the test mapping

`samples/sql_transform_customers.json` (also offered as the starter template *Sample: SQL Transformation on customers*) reads `samples/source_files/sql_customers.csv`,
runs the SQL in the managed engine and writes `target_files/sql_customers_out.csv`.

```
python -m engine.cli validate samples/sql_transform_customers.json
python -m engine.cli run samples/sql_transform_customers.json --data-root samples
python -m engine.cli run samples/sql_transform_customers.json --data-root samples --param p_min_salary=65000
python -m unittest tests.test_sql_transform_samples_m31
```

Expected `target_files/sql_customers_out.csv` (default parameter 50000):

| CUSTOMER_ID | FIRST_NAME | LAST_NAME | CITY | SALARY | REVISED_SALARY | SALARY_CATEGORY |
|---|---|---|---|---|---|---|
| 101 | JOHN | SMITH | London | 50000 | 55000.0 | LOW |
| 102 | DAVID | BROWN | New York | 60000 | 66000.0 | MEDIUM |
| 103 | SARAH | WILSON | London | 70000 | 77000.0 | HIGH |
| 104 | MICHAEL | TAYLOR | Singapore | 80000 | 88000.0 | HIGH |
| 105 | EMMA | THOMAS | London | 55000 | 60500.0 | MEDIUM |

In the designer: create a mapping from the template, select `SQL_TRANSFORMATION`, press **Test SQL / Preview results**.

### Database-side variant (needs PostgreSQL)

`samples/pg_sql_transform_customers.json` + `db/demo/sql_transform_demo.sql` (run after `db/setup_demo.sh`): same transformation executed by PostgreSQL with exact decimals
(`revised_salary` 55000.000 ...), on the `demo_pg` connection. It was **not executed** in the environment M31 was built in (no database server); only its structure is tested.
