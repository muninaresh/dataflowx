"""Command line: validate or run a DataFlowX mapping specification.

  python -m engine.cli validate samples/customer_load.json
  python -m engine.cli run samples/customer_load.json --param p_status=ACTIVE
"""
import argparse
import json
import sys
from pathlib import Path

from .connectors.registry import resolver_from_file
from .runner import run_spec
from .spec import build_plan
from .ops import SpecError


def main(argv=None):
    ap = argparse.ArgumentParser(prog="dataflowx")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("validate", "run"):
        p = sub.add_parser(name)
        p.add_argument("spec")
        p.add_argument("--data-root", default=None, help="folder that all file paths must stay inside (default: the spec's folder)")
        p.add_argument("--param", action="append", default=[], metavar="NAME=VALUE")
        p.add_argument("--connections", default=None, help="JSON file: name -> connection settings with secret_ref (env:DFX_SECRET_...)")
        if name == "run":
            p.add_argument("--batch-size", type=int, default=1000)
    args = ap.parse_args(argv)

    spec_path = Path(args.spec)
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    data_root = args.data_root or str(spec_path.parent)
    params = dict(p.split("=", 1) for p in args.param)
    conns = resolver_from_file(args.connections) if args.connections else None

    if args.cmd == "validate":
        try:
            plan = build_plan(spec, data_root, params, conns)
        except SpecError as exc:
            print(json.dumps({"valid": False, "errors": exc.messages}, indent=2))
            return 1
        print(json.dumps({"valid": True, "fields": plan.fields}, indent=2))
        return 0

    result = run_spec(spec, params, data_root, args.batch_size, conns)
    print(json.dumps(result, indent=2, default=str))
    return 1 if result["status"] == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
