# Migration Studio: handoff (M52)

## Background
Goal: a general framework that converts Informatica PowerCenter exports into native DataFlowX mappings and workflows, flagging anything it cannot convert. The samples (9 XML exports, parameter files) are design evidence and tests. The DB2 connector is to be built later, separately.

## Code
- `engine/migration/`: powercenter.py (parser), params.py, mapplets.py, convert.py, workflows.py, gaps.py (scanner), ddl.py (PostgreSQL test tables)
- `backend/app/routes_migration.py` (analyze, convert), `frontend/js/migration_page.js`, `tests/test_migration_m51.py`

## History
1. Parser and simple conversion (Source, Source Qualifier, Expression, Filter, Target).
2. Gap inventory of 832 unique objects; PostgreSQL DDL and sample data (412 tables).
3. `$$` parameters, built-in dates, comments, parameter file scoping, mapplets, connected Lookup.
4. Studio page and API, save to Designer, report download, CSV reconcile, browser history.
5. Linear workflows, per-session parameter values, Sorter, simple Aggregator, all blockers per mapping.
6. SQL override as an extract-file source, fields that skip steps, side-by-side lookups, separate uploads with NA.

## Current result on the samples
102 of 440 mapping definitions convert (earlier: 0, then 25). With stand-in parameter values, 80 of the 102 pass engine validation and 22 do not (16 have a branch with no target, 5 a file with no header, 1 a variable port order error). None has been compared with Informatica output.

## Pending
- Joiner, Union, Router, Update Strategy, Normalizer, Rank, Sequence Generator, Java and other custom, Stored Procedure, SQL, Transaction Control
- Source Qualifier filter/join/distinct without a SQL override; Lookup SQL override, source filter, dynamic and unconnected lookups
- The 22 invalid conversions above; validate specs during analysis so they are not offered as convertible
- Mapping variables that change between runs; field name clashes; variable ports where fields skip steps
- Branching and conditional workflows, worklets, command/email/timer/decision tasks, session overrides, schedules
- Shell script and stored procedure conversion; target version and mode options; automated logic comparison
- DB2 connector and running SQL overrides on the source; connection mapping; datatype conversion
- Object tree, side-by-side comparison, browser and API tests, full sample repository from the M51 brief

## First blocker per unsupported mapping definition
Only the first blocker hit is counted, so fixing one can reveal another.

| Blocker | Definitions |
|---|---|
| Source Qualifier SQL/filter/distinct/sort settings | 161 |
| not connected | 48 |
| an output would overwrite a field still needed | 31 |
| Update Strategy is not converted yet | 26 |
| a renamed port would overwrite a field still needed | 18 |
| variable ports in a flow where fields skip steps | 13 |
| joins separate data flows (Joiner or Union needed) | 10 |
| Lookup Sql Override | 9 |
| renamed ports into Source Qualifier | 6 |
| function GET_DATE_PART has no DataFlowX equivalent | 4 |
| Lookup Source Filter | 4 |
| loop in the data flow | 3 |
| aggregate expression  on port SALES_CHANNEL_INST_ID_bt_bace | 2 |
| function REPLACESTR has no DataFlowX equivalent | 1 |
| lookup table name  is empty or parameterised | 1 |
| undeclared parameter or session variable $PMFolderName | 1 |

## Full scanner inventory of constructs in the samples
Taken before conversion work; some are now handled.

| Scenario | Objects affected |
|---|---|
| transformation: Lookup Procedure | 370 |
| transformation: Input Transformation | 290 |
| transformation: Mapplet | 290 |
| transformation: Output Transformation | 290 |
| session setting: Recovery Strategy | 222 |
| session setting: Commit Interval | 209 |
| session setting: Table Name Prefix | 192 |
| session setting: Parameter Filename | 134 |
| Source Qualifier: Sql Query | 122 |
| mapping parameter/variable declared | 111 |
| session setting: Output filename | 110 |
| session setting: Output file directory | 109 |
| session setting: Target Table Name | 107 |
| command task: shell command | 104 |
| task: Command | 90 |
| SQL: mapping parameter ($$) | 85 |
| function missing: SYSTIMESTAMP | 79 |
| built-in variable: SYSTIMESTAMP | 79 |
| transformation: Update Strategy | 74 |
| built-in variable: SYSDATE | 69 |
| Source Qualifier: Source Filter | 68 |
| expression: mapping parameter/variable ($$) | 61 |
| session setting: Truncate target table option | 55 |
| Lookup Procedure: Lookup Source Filter | 54 |
| Lookup Procedure: Lookup Sql Override | 50 |
| expression: comments | 48 |
| Router: group conditions | 48 |
| transformation: Router | 48 |
| built-in variable: SESSSTARTTIME | 35 |
| workflow: conditional link | 34 |
| session setting: Source Table Name | 33 |
| session setting: Sql Query | 28 |
| session component: Pre-session variable assignment | 28 |
| session component: Post-session success variable assignment | 28 |
| session component: Post-session failure variable assignment | 28 |
| session setting: Lookup table name | 26 |
| session setting: Source Filter | 25 |
| expression: unconnected lookup call (:LKP) | 22 |
| transformation: Aggregator | 22 |
| transformation: Custom: Union Transformation | 21 |
| transformation: Joiner | 17 |
| Source Qualifier: User Defined Join | 14 |
| shortcut reference | 10 |
| session setting: Post SQL | 10 |
| session setting: Source file directory | 8 |
| session setting: Source filetype | 8 |
| session setting: Source filename | 8 |
| function missing: GET_DATE_PART | 7 |
| session setting: Lookup Source Filter | 7 |
| transformation: Sorter | 7 |
| session setting: On Pre-Post SQL error | 5 |
| session setting: Lookup Sql Override | 4 |
| transformation: Custom: Java Transformation | 2 |
| transformation: Sequence | 1 |
| transformation: Rank | 1 |
| function missing: REPLACESTR | 1 |
| session setting: Lookup source filename | 1 |
| session setting: Lookup source filetype | 1 |
| session setting: Lookup source file directory | 1 |
| transformation: Normalizer | 1 |
| function missing: REPLACECHR | 1 |
| expression: built-in session variable | 1 |
