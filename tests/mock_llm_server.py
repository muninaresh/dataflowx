"""A STAND-IN for an AI provider (OpenAI-compatible), for tests. It does not understand language: it answers the exact
requests of tests/api_smoke_builder.py with prepared plans, so everything after the model can be tested for real.

  python3 tests/mock_llm_server.py 8099
  DFX_AI_PROVIDER=openai DFX_AI_MODEL=scripted DFX_AI_BASE_URL=http://127.0.0.1:8099/v1   (on the backend)
"""
import copy
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE = json.loads((Path(__file__).parent.parent / "samples" / "m45_ai_builder_plan.json").read_text(encoding="utf-8"))


def answer(system, messages):
    plan = json.loads(system.rsplit("CURRENT PLAN\n", 1)[1]) or {}
    plan = {k: plan.get(k) or [] for k in ("mappings", "sessions", "workflows")}
    said = [m["content"] for m in messages if m["role"] == "user"][-1].lower()
    out = {"reply": "Here is the design.", "questions": [], "unsupported": [], "plan": plan}
    if "oracle" in said:
        out.update(reply="DataFlowX has no Oracle connector.", unsupported=["Oracle source"], plan=None)
    elif "customer records" in said:
        plan["mappings"] = [copy.deepcopy(BASE)]
    elif said.startswith(("use db_", "db_")):
        pass
    elif "sorter" in said:
        steps = plan["mappings"][0]["steps"]
        target = next(s for s in steps if s["type"] == "target")
        steps.insert(-1, {"id": "srt", "type": "sorter", "inputs": target["inputs"], "config": {"keys": [{"field": "CUSTOMER_ID", "order": "asc", "nulls": "last"}]}})
        target["inputs"] = ["srt"]
        out["reply"] = "A Sorter is added before the target."
    elif "session" in said and "workflow" not in said:
        plan["sessions"] = [{"key": f"s{i}", "name": n, "mapping": BASE["name"]} for i, n in ((1, "s_customer_load"), (2, "s_customer_reload"))]
    elif "workflow" in said:
        plan["workflows"] = [{"key": "w1", "name": "wf_customer", "stages": [["s_customer_load"], ["s_customer_reload"]]}]
    else:
        out.update(reply="This scripted test provider does not know that request.", plan=None)
    return json.dumps(out)


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        system, messages = body["messages"][0]["content"], body["messages"][1:]
        data = json.dumps({"choices": [{"message": {"content": answer(system, messages)}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer((sys.argv[2] if len(sys.argv) > 2 else "127.0.0.1", int(sys.argv[1]) if len(sys.argv) > 1 else 8099), Handler).serve_forever()
