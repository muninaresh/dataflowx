"""Can this server isolate script tasks?   docker compose exec backend python -m engine.tasks.check"""
import sys

from . import policy, sandbox
from .executor import run_task


def main():
    abi = sandbox.landlock_abi()
    print(f"Landlock (filesystem isolation): {'ABI ' + str(abi) if abi else 'NOT AVAILABLE'}")
    print(f"seccomp (network isolation):     {'supported' if sandbox.seccomp_supported() else 'NOT SUPPORTED'}")
    try:
        environments = policy.load_policy()
    except policy.PolicyError as exc:
        print(exc)
        return 1
    if not environments:
        print(f"{policy.POLICY_ENV} is not set: script tasks are disabled.")
        return 1
    failed = 0
    for name, env in environments.items():
        interpreter = next(iter(env["interpreters"]), None)
        if interpreter and env["allow_inline_python"]:
            r = run_task("python_task", {"environment": name, "interpreter": interpreter, "code": "print('ok')", "timeout_seconds": 30}, environments)
            print(f"environment {name!r}: {r['status']} {r['error_message'] or ''} {r['stderr'][-300:]}")
            failed += r["status"] != "succeeded"
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
