from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from ..deps import get_network_or_404, get_rpc
from ..formatters import is_hex_hash, is_int, is_valid_bech32
from ._common import ctx

router = APIRouter()


MAX_SEARCH_LEN = 256


@router.get("/{net_id}/search", name="search")
async def search(net_id: str, request: Request, q: str = ""):
    net = get_network_or_404(net_id)
    term = q.strip()[:MAX_SEARCH_LEN]

    if not term:
        return RedirectResponse(f"/{net.id}/", status_code=302)

    # Integer -> block height
    if is_int(term):
        return RedirectResponse(f"/{net.id}/blocks/{int(term)}", status_code=302)

    # Bech32 address
    if is_valid_bech32(term, prefix=net.bech32_prefix):
        return RedirectResponse(f"/{net.id}/accounts/{term}", status_code=302)

    # Hex hash -> try tx
    if is_hex_hash(term):
        return RedirectResponse(f"/{net.id}/tx/{term.removeprefix('0x').upper()}", status_code=302)

    # Realm path heuristic
    if term.startswith("gno.land/") or term.startswith("/r/") or term.startswith("/p/"):
        path = term.lstrip("/")
        if path.startswith("r/") or path.startswith("p/"):
            path = "gno.land/" + path
        return RedirectResponse(f"/{net.id}/realms/{path}", status_code=302)

    return request.app.state.templates.TemplateResponse(
        "search.html",
        ctx(request, net, q=term),
        status_code=404,
    )
