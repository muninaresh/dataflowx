"""M47: Shell / Command and Python workflow tasks.

  policy.py    the server-side allowlist (execution environments) and the checks shared by design time and run time
  commands.py  splitting command lines into argument lists (no shell is involved)
  executor.py  runs one task: sandboxed process, timeout, output capture, secret masking
  sandbox.py   the launcher that restricts itself (Landlock, seccomp, limits, user) and then starts the program
  pyrunner.py  the small wrapper that gives a Python script its inputs and collects its outputs
"""
