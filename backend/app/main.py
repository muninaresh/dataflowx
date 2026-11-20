"""DataFlowX control plane (M1): health, authentication, workspaces, projects, folders, audit."""
from fastapi import FastAPI

from . import routes_assets, routes_auth

app = FastAPI(title="DataFlowX Control Plane", version="0.2.0")
app.include_router(routes_auth.router)
app.include_router(routes_assets.router)


@app.get("/api/v1/health")
def health():
    return {"status": "ok", "service": "dataflowx-control-plane", "version": app.version}
