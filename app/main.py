from __future__ import annotations

import re
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from .analyzer import run_analysis

app = FastAPI(title="GEO Analyzer API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET"],
    allow_headers=["*"],
)

URL_RE = re.compile(r"^https?://", re.IGNORECASE)


@app.get("/api/analyze")
async def analyze(url: str = Query(..., description="URL del sito o della sitemap.xml da analizzare")):
    if not URL_RE.match(url):
        url = "https://" + url
    parsed = urlparse(url)
    if not parsed.netloc:
        raise HTTPException(status_code=400, detail="URL non valido")
    try:
        result = await run_analysis(url)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Analisi fallita: {exc}")
    return result


@app.get("/api/health")
async def health():
    return {"status": "ok"}


app.mount("/static", StaticFiles(directory="app/static"), name="static")


@app.get("/")
async def index():
    return FileResponse("app/static/index.html")
