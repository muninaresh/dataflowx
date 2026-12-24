"""M41 workflow orchestration: component catalogue, validation and a durable execution runtime.

  catalog.py   what the components are (the designer reads this through the API)
  model.py     the saved workflow definition: ports, edges, loop / handler regions
  validate.py  design-time validation
  runtime.py   the state machine that executes a run (no threads, no database, injectable clock)
  driver.py    runs a runtime with real concurrency (thread pool), suspends on timers
  sources.py   the collections a For Each loop can iterate over
  values.py    variable typing, templates and JSON persistence
"""
from .model import Definition, WorkflowError
from .runtime import ActivityError, Runtime
from .validate import validate

__all__ = ["Definition", "WorkflowError", "Runtime", "ActivityError", "validate"]
