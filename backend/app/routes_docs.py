"""M44: the project's own README.md and NOTES.md for the Documentation page. The files are the only source: they are read on
every request and never cached, so what the page shows is what is in the files the server runs with."""
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Response

from .deps import current_session

router = APIRouter(prefix="/api/v1")
ROOT = Path(__file__).resolve().parents[2]
FILES = {"readme": "README.md", "notes": "NOTES.md"}     # a fixed list: no path comes from the caller


@router.get("/documentation/{name}")
def documentation(name: str, response: Response, sess: dict = Depends(current_session)):
    path = ROOT / FILES[name] if name in FILES else None
    if not path or not path.is_file():
        raise HTTPException(404, "that document is not available on this server")
    response.headers["Cache-Control"] = "no-store"
    return {"name": path.name, "text": path.read_text(encoding="utf-8")}
