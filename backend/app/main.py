"""DataFlowX control plane: health, authentication, workspaces, projects, folders, audit,
connections, mappings (revisions, publish) and runs."""
from fastapi import FastAPI

from . import routes_assets, routes_auth, routes_connections, routes_mappings

app = FastAPI(title="DataFlowX Control Plane", version="0.4.0")
app.include_router(routes_auth.router)
app.include_router(routes_assets.router)
app.include_router(routes_connections.router)
app.include_router(routes_mappings.router)


@app.get("/api/v1/health")
def health():
    return {"status": "ok", "service": "dataflowx-control-plane", "version": app.version}
