"""Shared helpers for the M12 tests (Window, Router, Lookup)."""
import csv
import shutil
import tempfile
import unittest
from pathlib import Path

from engine.runner import run_spec


def src(nid, path, schema=None, **extra):
    return {"id": nid, "type": "csv_source", "config": {"path": path, **({"schema": schema} if schema else {}), **extra}}


def tgt(nid, path="out.csv", fields=None):
    return {"id": nid, "type": "csv_target", "config": {"path": path, "strategy": "truncate_load", "confirm_truncate": True, **({"fields": fields} if fields else {})}}


def node(nid, kind, **config):
    return {"id": nid, "type": kind, "config": config}


def link(a, b, port="in", out="out"):
    return {"from": f"{a}.{out}", "to": f"{b}.{port}"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def files(self, **named):
        for name, text in named.items():
            (self.tmp / name).write_text(text)

    def run_it(self, nodes, edges, settings=None, **kw):
        spec = {"spec_version": "1.0", "nodes": nodes, "edges": edges, **({"settings": settings} if settings else {})}
        return run_spec(spec, None, str(self.tmp), **kw)

    def read(self, path="out.csv"):
        with open(self.tmp / path, newline="") as fh:
            return list(csv.DictReader(fh))

    def ok(self, res):
        self.assertIn(res["status"], ("succeeded", "succeeded_with_warnings"), res)
        self.assertTrue(res["balanced"], res)
        return res
