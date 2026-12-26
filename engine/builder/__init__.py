"""M45 AI Agent / Builder: the pure planning core (no web, no database imports).

The language model only ever produces a PLAN (JSON). Nothing it writes is executed: the plan is checked against a
whitelist, compiled into the ordinary DataFlowX mapping / workflow documents, validated by the engine, shown to the
user, and saved through the same routes the designers use.

  llm.py       talks to the configured AI provider
  prompt.py    what the model is told, and reading its answer
  compiler.py  plan -> mapping spec (ports, field mappings, layout), and back
  workflow.py  plan -> workflow spec
"""
