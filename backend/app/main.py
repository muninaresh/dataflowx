"""DataFlowX control plane, milestone M0: health check and a development-only run endpoint.

NOT YET TESTED: written without a network connection, so FastAPI was not installed when this
file was authored. The engine it calls is tested (python -m unittest discover -s tests -t .).
"""
import os

from fastapi import FastAPI
from pydantic import BaseModel, Field

from engine.runner import run_spec

DATA_ROOT = os.environ.get("DATAFLOWX_DATA_ROOT", "/data")

app = FastAPI(title="DataFlowX Control Plane", version="0.1.0")


@app.get("/api/v1/health")
def health():
    return {"status": "ok", "service": "dataflowx-control-plane", "version": app.version}


class RunRequest(BaseModel):
    spec: dict
    params: dict = Field(default_factory=dict)


@app.post("/api/v1/dev/run")
def dev_run(req: RunRequest):
    """Development only: run a spec against files under DATAFLOWX_DATA_ROOT.
    Replaced by authenticated, tenant-scoped runs in milestone M1/M5."""
    return run_spec(req.spec, req.params, DATA_ROOT)
