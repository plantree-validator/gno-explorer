from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Dict

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import __version__
from .config import get_config
from .db import build_and_open
from .deps import get_app_config
from .formatters import (
    b64_hex,
    fmt_amount,
    fmt_time_iso,
    highlight_gno,
    rel_time,
    short_addr,
    short_hash,
)
from .markdown import render as md_render
from .routers import accounts, api, blocks, consensus, governance, home, mempool, params, realms, richlist, search, stats, tokens, transactions, validators
from .rpc import GnoRPC

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.filters["b64_hex"] = b64_hex
templates.env.filters["short_hash"] = short_hash
templates.env.filters["short_addr"] = short_addr
templates.env.filters["fmt_time"] = fmt_time_iso
templates.env.filters["rel_time"] = rel_time
templates.env.filters["fmt_amount"] = fmt_amount
templates.env.filters["md"] = lambda text, net_id="": md_render(text, net_id)
templates.env.filters["gno_src"] = highlight_gno


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.rpc_clients: Dict[str, GnoRPC] = {}
    app.state.config = get_config()
    if os.environ.get("DISABLE_DB") == "1":
        app.state.db = None
    else:
      try:
          app.state.db = await build_and_open(min_size=1, max_size=8)
          await app.state.db.migrate()
      except Exception as e:
          import logging
          logging.getLogger("gno-explorer").warning("DB unavailable, running RPC-only: %s", e)
          app.state.db = None
    try:
        yield
    finally:
        await asyncio.gather(
            *(c.aclose() for c in app.state.rpc_clients.values()),
            return_exceptions=True,
        )
        if getattr(app.state, "db", None) is not None:
            await app.state.db.close()


app = FastAPI(
    title="Gno Explorer",
    version=__version__,
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url=None,
)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

app.state.templates = templates


# ---- Security headers ----
# Strict CSP because we only serve our own JS/CSS; inline scripts are used on
# the dashboard so 'unsafe-inline' is allowed for scripts but not eval. Images
# include data: because on-chain markdown embeds tier-chip SVGs as data URIs.
_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: https:; "
    "connect-src 'self' https: wss:; "
    "font-src 'self' data:; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self';"
)


@app.middleware("http")
async def _security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("Content-Security-Policy", _CSP)
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


@app.get("/", include_in_schema=False)
async def root():
    cfg = get_config()
    return RedirectResponse(url=f"/{cfg.default_network().id}/", status_code=302)


@app.get("/healthz", include_in_schema=False)
async def healthz():
    return {"status": "ok", "version": __version__}


@app.exception_handler(HTTPException)
async def http_exc_handler(request: Request, exc: HTTPException):
    if request.url.path.startswith("/api/"):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
    return templates.TemplateResponse(
        "error.html",
        {
            "request": request,
            "status": exc.status_code,
            "message": exc.detail,
            "cfg": get_config(),
            "net": None,
        },
        status_code=exc.status_code,
    )


# Routers
app.include_router(home.router)
app.include_router(blocks.router)
app.include_router(transactions.router)
app.include_router(validators.router)
app.include_router(accounts.router)
app.include_router(realms.router)
app.include_router(stats.router)
app.include_router(governance.router)
app.include_router(tokens.router)
app.include_router(mempool.router)
app.include_router(params.router)
app.include_router(richlist.router)
app.include_router(consensus.router)
app.include_router(search.router)
app.include_router(api.router)
