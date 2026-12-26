# AI Agent: Builder (M45)

**AI Agent** in the sidebar has three modules. **Builder** is active. **Analyser** and **Fixer** are shown as "Coming soon" and have no functions.

## Configure the AI provider (server side only)
Put these in the `.env` file next to `docker-compose.yml`, then `docker compose up -d --build backend`:

    DFX_AI_PROVIDER=anthropic          # or: openai  (any OpenAI-compatible /chat/completions service)
    DFX_AI_MODEL=claude-sonnet-5-6
    DFX_AI_API_KEY=...                 # never sent to the browser
    DFX_AI_BASE_URL=                   # only for a self-hosted or proxy service, e.g. http://ollama:11434/v1

Without them the page says it is not configured; it does not imitate language understanding.

**What is sent to the provider:** your messages; names of connections, tables, files, columns and their types; names of saved mappings, sessions and
workflows; and the definition of an asset you ask to change (including its expressions and filter values). Never data rows, hosts, users or passwords.

## How it works
message -> metadata discovery -> the model returns a JSON **plan** -> whitelist and compile (`engine/builder`) -> engine validation ->
preview -> **Build** -> the plan is recompiled and revalidated on the server -> saved through the ordinary mapping / session / workflow routes.

- Nothing is saved before Build. Changing a saved asset, or a target that empties / updates / deletes data, needs a confirmation tick.
- Several connections of one type and none named: the Builder asks. A connection is never created by the Builder.
- An asset edited in a designer is reloaded before the next change, so manual edits are not overwritten.
- Publishing (needed for sessions to run) is a tick box in the preview.
- The model cannot add SQL Transformation, Stored Procedure, Web Service or Transaction Control steps, SQL source queries or Lookup overrides.
  Such steps already in a mapping are kept unchanged.

## Limits
- Connectors are PostgreSQL, MySQL and delimited files. There is no Oracle, Snowflake, SQL Server, Teradata, Excel, Parquet or JSON-file connector.
- DataFlowX has no workflow scheduling, e-mail, pre/post-session commands, parameter files, or session commit / parallelism settings, so the Builder cannot set them.
- Saved mappings and workflows cannot be renamed, and a session cannot move to another mapping.
- A build of several assets is not one transaction: it stops at the first failure and lists what was saved; Build again continues.
- The conversation is kept in the browser tab (per project); it is gone when the tab closes. Saved assets are unaffected.
- Columns are read for tables the request mentions or the model asks for; at most 150 tables per connection are listed.

## Test mapping `M45_AI_BUILDER_CUSTOMER_LOAD`
Test data: `db/demo/m45_mysql_setup.sql` and `db/demo/m45_postgres_setup.sql` (instructions at the top of each). Its plan is
`samples/m45_ai_builder_plan.json`. `tests/api_smoke_builder.py` builds it through the Builder's API, runs it (4 rows expected), then adds sessions,
a workflow and a Sorter. For a repeatable run it uses `tests/mock_llm_server.py`, a scripted stand-in that does **not** understand language.
It was not verified against a real AI model.

    python3 tests/mock_llm_server.py 8099 &      # backend: DFX_AI_PROVIDER=openai DFX_AI_MODEL=scripted DFX_AI_BASE_URL=http://<host>:8099/v1
    python3 tests/api_smoke_builder.py
