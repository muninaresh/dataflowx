"""DataFlowX control plane: health, authentication, workspaces, projects, folders, audit,
connections, mappings (revisions, publish), runs, and the browser UI."""
import contextlib
import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import routes_agent, routes_assets, routes_auth, routes_connections, routes_docs, routes_file_watchers, routes_files, routes_lineage, routes_mappings, routes_mapplets, routes_migration, routes_sessions, routes_sql, routes_workflows, watcher_service, workflow_service

@contextlib.asynccontextmanager
async def lifespan(_app):
    workflow_service.start_scheduler()      # M41: resumes waiting workflow runs and recovers interrupted ones
    watcher_service.start_monitor()         # M48: File Watcher steps
    yield
    watcher_service.stop_monitor()
    workflow_service.stop_scheduler()


app = FastAPI(title="DataFlowX Control Plane", version="0.7.0", lifespan=lifespan)

_API_PREFIXES = ("/api", "/docs", "/redoc", "/openapi.json")
_CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if not request.url.path.startswith(_API_PREFIXES):  # the web pages (the API docs page needs inline scripts)
        response.headers.setdefault("Content-Security-Policy", _CSP)
        response.headers.setdefault("Cache-Control", "no-cache")  # always revalidate, so updates show immediately
    return response


@app.exception_handler(RequestValidationError)
async def validation_errors(request: Request, exc: RequestValidationError):
    """Same shape as FastAPI's default 422, minus the submitted values: a refused request must never echo back what
    was sent (a connection password, for example, would otherwise appear in the error of an unrelated field)."""
    errors = [{"type": e.get("type"), "loc": list(e.get("loc", [])), "msg": e.get("msg")} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": errors})


app.include_router(routes_auth.router)
app.include_router(routes_assets.router)
app.include_router(routes_connections.router)
app.include_router(routes_mappings.router)
app.include_router(routes_mapplets.router)
app.include_router(routes_migration.router)
app.include_router(routes_lineage.router)
app.include_router(routes_sessions.router)
app.include_router(routes_workflows.router)
app.include_router(routes_docs.router)
app.include_router(routes_agent.router)
app.include_router(routes_sql.router)
app.include_router(routes_files.router)
app.include_router(routes_file_watchers.router)


@app.get("/api/v1/health")
def health():
    return {"status": "ok", "service": "dataflowx-control-plane", "version": app.version}


# The UI is mounted last, so it can never shadow an API route.
_UI_DIR = Path(os.environ.get("DATAFLOWX_UI_DIR", Path(__file__).resolve().parents[2] / "frontend"))
if _UI_DIR.is_dir():
    app.mount("/", StaticFiles(directory=_UI_DIR, html=True), name="ui")
