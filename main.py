"""Server FastAPI per la dashboard SIOPE.

Endpoints:
  GET  /                      -> dashboard HTML
  GET  /api/comuni?q=...      -> lista comuni (autocomplete)
  GET  /api/anni              -> anni disponibili
  POST /api/analisi           -> {cod_ente, anni} -> tutte le 7 analisi
  GET  /api/analisi/{cod_ente}?anni=2023,2024  -> GET equivalente
  GET  /api/health
"""
from __future__ import annotations
import os
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from sources import SiopeSource
import analyzers

app = FastAPI(title="SIOPE Dashboard", version="1.0.0")

STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

source = SiopeSource()
_cache_comuni = None


def _get_comuni_df():
    global _cache_comuni
    if _cache_comuni is None:
        _cache_comuni = source.list_comuni()
    return _cache_comuni


@app.get("/api/health")
async def health():
    return {"status": "ok", "source": source.name}


@app.get("/api/anni")
async def anni():
    return {"anni": source.years}


@app.get("/api/comuni")
async def comuni(q: str = Query("", description="filtro testo (descrizione o provincia)"),
                 limit: int = Query(50, le=500)):
    df = _get_comuni_df()
    if q:
        mask = (
            df["descrizione"].str.contains(q, case=False, na=False) |
            df["provincia"].fillna("").str.contains(q, case=False, na=False) |
            df["regione"].fillna("").str.contains(q, case=False, na=False)
        )
        df = df[mask]
    df = df.head(limit)
    return {
        "n": len(df),
        "comuni": df.to_dict(orient="records"),
    }


@app.get("/api/comune/{cod_ente}")
async def comune_info(cod_ente: str):
    df = _get_comuni_df()
    row = df[df["cod_ente"] == cod_ente]
    if row.empty:
        raise HTTPException(404, "Comune non trovato")
    return row.iloc[0].to_dict()


@app.get("/api/analisi/{cod_ente}")
async def analisi(cod_ente: str,
                 anni: Optional[str] = Query(None, description="lista anni separati da virgola")):
    df = _get_comuni_df()
    row = df[df["cod_ente"] == cod_ente]
    if row.empty:
        raise HTTPException(404, "Comune non trovato")
    info = row.iloc[0]
    anni_list = [int(a) for a in anni.split(",")] if anni else source.years
    mov = source.get_movimenti(cod_ente, anni_list)
    if mov.empty:
        raise HTTPException(404, f"Nessun movimento per {cod_ente} negli anni {anni_list}")
    codici = source.get_codici_gestionali()
    pop = int(info["popolazione"])
    result = analyzers.run_all(mov, pop, codici)
    return JSONResponse({
        "comune": {
            "cod_ente": cod_ente,
            "descrizione": info["descrizione"],
            "popolazione": pop,
            "provincia": info.get("provincia"),
            "regione": info.get("regione"),
        },
        "anni": anni_list,
        "n_movimenti": int(len(mov)),
        "analisi": result,
    })


@app.get("/", response_class=HTMLResponse)
async def index():
    return (STATIC_DIR / "index.html").read_text(encoding="utf-8")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))