# Normalizer transformation (M36)

Turns **repeating columns** (`SKILL_1, SKILL_2, SKILL_3`) or **repeating groups of columns** into **rows**. Fields that do not repeat are copied to every output row of their record. One input and one output port; streaming (one input record gives at most as many rows as it has repeating columns; nothing is buffered). Code: `engine/ops_normalizer.py`; panel: `frontend/js/normalizer_ui.js`, `normalizer_logic.js`.

```
EMP_ID EMP_NAME SKILL_1 SKILL_2 SKILL_3          EMP_ID EMP_NAME SKILL  OCCURRENCE
101    John     Java    Python  SQL        ->    101    John     Java   1
                                                 101    John     Python 2
                                                 101    John     SQL    3
```

## Properties panel (redesigned in M40)
Header with Delete (asks first) above the tabs; collapsible General, Input fields, Repeating groups, Output fields and Processing options; each problem is shown in its section. Moving a column row keeps its occurrence number, and **the output order follows the numbers, not the rows** (use *Number by row order* to make them match). Sample mappings: `samples/m36_normalizer_test_mapping.json`, `samples/m40_normalizer_test_mapping.json`.

## Configuration (`config`)
| Setting | Meaning | Default |
|---|---|---|
| `groups` | List of repeating groups: `name`, `output` (field that receives the values; default = name), `type` (`auto` or a datatype), `enabled`, `group_id` (text for the group field; default = name), `columns: [{column, occurrence, enabled}]` | none (a new node asks for a group) |
| `keep` | Fields carried over. Absent = every field that is not a repeating column | absent |
| `group_field` / `source_field` | Optional output fields: the group identifier / the **name of the input column** the value came from (`PHONE_2`). Sequential mode only | none |
| `occurrence_field` | Integer output field with the occurrence number; empty text = none | `OCCURRENCE` |
| `occurrence_numbering` | `position` = the occurrence number configured for the column (stays 3 when column 1 was skipped); `sequence` = 1, 2, 3 ... over the values actually written | `position` (`sequence` for aligned groups) |
| `multi_group` | `sequential` or `align` (below) | `sequential` |
| `null_handling` | `skip` (no row) or `emit` (row with NULL) | `skip` |
| `empty_handling` | Empty text: `skip`, `keep` (row with the text) or `null` (row with NULL) | `skip` |
| `blank_handling` | Text of spaces only: `as_empty` or `as_value` | `as_empty` |
| `empty_record` | An input record that produced no row: `drop` or `keep_one` (one row, values NULL) | `drop` |
| `missing_columns` | A repeating column that does not exist upstream: `error` (design error) or `ignore` | `error` |
| `on_error` | A value that cannot be converted to the chosen output datatype: `reject` (input record rejected, code `NORMALIZER_ERROR`) or `null` | `reject` |

Occurrence numbers are whole numbers >= 1, unique inside a group; without a number the position in the list is used. Values leave in occurrence order. Nothing is tied to `PHONE` or `SKILL`: names are chosen by the user (the panel's *Find repeating columns* only proposes groups from a shared name stem and a trailing number).

## Several groups (never a Cartesian product)
* **sequential** (default): every group is expanded on its own, one after the other. Rows of one group have NULL in the output fields of the other groups. Rows = sum over the groups. Groups may share one output field (SKILL and CERT both into `ITEM`, told apart by `group_field`) when their datatypes agree.
* **align**: groups are zipped; row *k* holds the *k*-th written value of every group, a shorter group gives NULL. Rows = the longest group. Output fields must differ; `group_field` / `source_field` are not available (one row belongs to several groups); the occurrence is the row number.
* Every value of one group with every value of another (a product) is **not offered**.

## Output
Order: kept fields (input order), output fields (group order), group field, source field, occurrence field. Datatypes: kept fields keep theirs; an output field has the chosen datatype, or with `auto` the common datatype of its columns (integer < decimal < float; any other mix is a design error until a datatype is chosen); occurrence = integer, group / source = string. The fields and datatypes are known at design time, so later transformations and targets can use them before any run.

## Validation (design time, before any run; shown in the panel and by `/analyze`, `/validate`)
No group; group without columns; unknown input column; column listed twice or in two groups; duplicate group name; invalid group / output / generated field name; occurrence not a whole number >= 1 or not unique; names used twice in the output (case-insensitive); incompatible datatypes with `auto`; shared output with different datatypes; aligned groups with the same output field, a group / source field, or `position` numbering; unknown option values; unknown / overlapping `keep` fields; every group disabled.

## Run behaviour and statistics
A record whose value cannot be converted is rejected as a whole (reject file, code `NORMALIZER_ERROR`; nothing is written for it). Statistics `details`: `values_written`, `values_skipped`, `records_without_output`. Rows in = records processed + rejected; rows out = rows emitted (checked as "balanced"). Data Preview and run use the same operator, so they give the same rows.

## Not supported (on purpose or not yet)
Switching a transformation off (the engine has no such option); hierarchical / nested repeating structures (use Flatten / Explode); a product of groups; repeating columns chosen by pattern at run time (the columns are fixed at design time).
