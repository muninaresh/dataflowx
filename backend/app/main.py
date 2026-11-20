"""DataFlowX control plane (M1-M2a): health, authentication, workspaces, projects, folders, audit, connections."""
from fastapi import FastAPI

from . import routes_assets, routes_auth, routes_connections

app = FastAPI(title="DataFlowX Control Plane", version="0.3.0")
app.include_router(routes_auth.router)
app.include_router(routes_assets.router)
app.include_router(routes_connections.router)


@app.get("/api/v1/health")
def health():
    return {"status": "ok", "service": "dataflowx-control-plane", "version": app.version}
