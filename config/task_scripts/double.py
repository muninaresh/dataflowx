# Approved sample script: doubles inputs["value"] (or the first argument).
import sys

value = int(inputs.get("value") or (sys.argv[1] if len(sys.argv) > 1 else 0))  # noqa: F821  (inputs is provided by the task)
print(f"doubling {value}")
result = {"value": value, "doubled": value * 2}
