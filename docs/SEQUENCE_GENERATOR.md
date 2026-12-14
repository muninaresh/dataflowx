# Sequence Generator transformation (M37)

Gives every incoming record a unique, sequential whole number. Node type `sequence_generator`, one input, one output, streaming (nothing is buffered).

```
ORDER_ID   ->   ORDER_ID  NEXTVAL  CURRVAL        Start value 1000, Increment by 10
5001            5001      1000     1000
5002            5002      1010     1010
5003            5003      1020     1020
```

Code: `engine/ops_sequence.py` (operator, validation), `engine/sequence_state.py` (allocation and stored state), `frontend/js/sequence_logic.js` and `sequence_ui.js` (designer).
It is **not** the Surrogate Key (`surrogate_key`, M13): that one has no end value, cycle, datatypes, ports or persistence and is unchanged.

## Settings

| Setting (`config` key) | Default | Meaning |
|---|---|---|
| Start value (`start_value`) | `1` | First value. Whole number. |
| Increment by (`increment_by`) | `1` | Step. Negative counts down. **Cannot be 0.** |
| End value (`end_value`) | none | Last value of the sequence, in the direction of the increment. Without it the sequence ends at the limit of its datatype. |
| Cycle (`cycle`) | `false` | Off: reaching the end is an error. On: the sequence goes back to the Start value (values repeat). **Needs an End value.** |
| Data type (`data_type`) | `bigint` | `smallint` (16 bit), `integer` (32 bit), `bigint` (64 bit), `decimal` (+ `precision` 1 to 38, no decimal places, default 18). Floating point is refused: it cannot count exactly. |
| Scope (`scope`) | `execution` | `execution` or `persistent`, see below. |
| Block size (`block_size`) | `1000` | Persistent scope only: values reserved from the stored sequence at a time. |
| Sequence name (`sequence_name`) | the node id | Names the sequence in messages and logs; names the stored state of a persistent sequence. Letters, digits, `_ . -`, starts with a letter, 64 characters at most. |
| Description (`description`) | none | Free text. |
| NEXTVAL name (`nextval_field`) | `NEXTVAL` | Name of the output column that advances the sequence. |
| CURRVAL name (`currval_field`) | `CURRVAL` | Name of the current-value column; `""` = do not produce it. |

Defaults for data type, scope, cycle and the two output names are not stored in the mapping (the panel shows them); Start value and Increment by are always stored so a saved mapping reads clearly. Mappings saved by M36 contain no Sequence Generator and are unaffected.

## Ports

Input: every incoming column passes through unchanged. Output: the incoming columns, then `NEXTVAL`, then `CURRVAL`. Both have the sequence datatype
(`integer` for SMALLINT / INTEGER / BIGINT, `decimal` for DECIMAL). Names, order and datatypes are known at design time, so later transformations and
targets see them before a run. An output with the same name as an incoming column is refused (it would silently replace the column).

**NEXTVAL** advances the sequence: each record gets the next value.
**CURRVAL** is the *current* value of the sequence at that record: the value last handed out, which is the record's own NEXTVAL. It never advances the sequence;
producing or using it consumes nothing. In one record both hold the same number. This is the Oracle / PostgreSQL meaning. It is **not** the Informatica meaning
(where CURRVAL = NEXTVAL + Increment). The *runtime* difference is visible in the Sequence information block: current value (last generated) versus next value.

## Scope, reset and state

| | `execution` (default) | `persistent` |
|---|---|---|
| Starts at | the Start value in **every** run and every Data Preview | the Start value the first time; afterwards where the stored sequence is |
| Internal batches of one run | continue (never reset) | continue |
| Several runs | independent, nothing shared | share the named sequence, uniqueness guaranteed between them |
| Stored | nowhere | `<data root>/.dfx_sequences/<name>.json` (lower-cased name) |
| Data Preview | starts at the Start value | starts at the stored position and **writes nothing** |

A *new execution* is a new call of the runner (Run draft, Run published, a session run, the CLI, the API). An *internal batch* is a slice of the same record stream inside one run (`batch_size`); the operator keeps one counter for the whole run, so a batch boundary can never reset it.
There is no workflow engine in DataFlowX yet (the Workflows area is "soon"), so "new workflow execution" is not a separate case: a session run is one execution of one mapping. With a **persistent** sequence, runs of different mappings or sessions can share one sequence by using the same name.

Persistent sequences in detail:
- The position is reserved in blocks under a lock (thread lock plus an exclusive file lock), the new position is written to a temporary file and moved into place. Concurrent runs, in threads or in separate processes, never receive the same block.
- When a run ends, the unused tail of its last block is given back **if nobody reserved after it**. In the normal serial case consecutive runs therefore continue without gaps (1000..1110, then 1120..).
- Values given to rows of a run that **fails** are not given out again. A restart continues behind them: gaps are possible, repeats are not.
- A stored sequence keeps its definition (start, increment, end, cycle, datatype, precision). Running with different settings under the same name is refused with a message that names the differing settings. To start over, delete the state with `SequenceStore(data_root).reset(name)` (or remove the file). There is no reset button in the designer yet.
- The designer shows the stored position read-only (Sequence information, "Stored sequence"); validation, empty input and Data Preview never create or change the state.

## End value, cycle, exhaustion

- Positive increment: values stop at `end_value` (or at the datatype maximum). Negative increment: at `end_value` (or the datatype minimum). An End value that the increment does not hit exactly is simply not exceeded (`1, 5, 9` for start 1, step 4, end 10).
- **Cycle off:** the next record after the last value fails the run with `SEQUENCE_EXHAUSTED`, naming the sequence, the End value (or the datatype limit) and how many values were issued. The target of that run is rolled back. No value is repeated and none is invented. Using the very last value is not an error.
- **Cycle on:** after the End value the sequence continues at the Start value. Values then repeat **by design** (the run result carries a warning and the node's "Cycles completed"). Uniqueness is not guaranteed with Cycle on.
- Checked before any run: increment 0; Start / End / increment outside the datatype; End value in the wrong direction (messages say which way to change it); Cycle without an End value; datatype or precision invalid; names invalid or clashing.

## Parallel execution and order

The engine runs a mapping as **one stream**: there are no partitions yet, and a mapping's branches run in one thread. Within one run the values are therefore both unique and strictly ordered by record order.
The allocator is nevertheless built for parallel use, and tested that way (threads sharing one counter; threads and separate processes sharing one persistent sequence):
**uniqueness** holds always (until a deliberate cycle); **order** holds for one user of a sequence. Several concurrent users (partitions, runs) each receive whole blocks, so their values interleave in blocks: each user's values are ordered, the union is not globally ordered. A per-partition local counter is not used because it would produce duplicates.

## Runtime information and statistics

Run result (`nodes.<id>.details`): `sequence_name, scope, data_type, start_value, increment_by, end_value, cycle, values_generated, first_value, last_value, next_value, status, cycles_completed` (+ `blocks_reserved, block_size` for persistent). `status`: `not_started` (no records), `completed`, `end_value_reached` (the last value was issued; the next record would fail), `failed_exhausted`.
Whole numbers beyond what a browser holds exactly (2^53) are reported as text. The panel shows these values only as "Last run (runtime, not a setting)", and only after a run: before one it says so instead of showing numbers.
Logging uses the standard `logging` logger `dataflowx.sequence` (INFO start / end, WARNING cycle, ERROR exhaustion).

## Designer limits

The designer accepts whole numbers up to ±9,007,199,254,740,991 (browser exactness); the engine and the API accept the full BIGINT / DECIMAL(38) range. There is no copy / paste or duplicate for nodes in the designer at all (not specific to this transformation).

## Tests

`tests/test_sequence_m37.py` (engine), `tests/ui/m37.test.js` (browser code against the engine), `tests/browser/m37_api_check.py` and `m37_ui.py` (real backend + PostgreSQL, real headless Chromium). Sample mapping `samples/m37_sequence_generator_test.json` (`M37_Sequence_Generator_Test`); the deliberately failing exhaustion case is `tests/fixtures/m37_sequence_exhaustion_test.json`.
