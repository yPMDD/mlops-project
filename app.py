"""API de lecture des observations et prévisions publiées."""
import json
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent
STATE = Path(os.getenv("FIBRE_STATE", str(ROOT / "state")))
SEED = ROOT / "seed.json"
DIST = ROOT / "frontend" / "dist"
app = FastAPI(title="Fibre Maroc", version="1.0.0")

def publication():
    try:
        entry = STATE / "active.json"
        path = entry if entry.is_file() else SEED
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not payload["series"] or payload["forecast"]["value"] < 0:
            raise ValueError("Publication vide ou invalide")
        return payload
    except (OSError, ValueError, KeyError) as error:
        raise HTTPException(503, "Prévision temporairement indisponible") from error

@app.get("/live")
def live():
    return {"status": "ok"}

@app.get("/ready")
def ready():
    publication()
    return {"status": "ready"}

@app.get("/api/v1/observatoire")
def observatoire():
    return publication()

if (DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

@app.get("/", include_in_schema=False)
def dashboard():
    if not (DIST / "index.html").is_file():
        raise HTTPException(503, "Interface indisponible. Utilisez le serveur Vite en développement.")
    return FileResponse(DIST / "index.html")
