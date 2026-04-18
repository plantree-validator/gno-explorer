from __future__ import annotations

import asyncio

from cachetools import TTLCache
from fastapi import APIRouter, HTTPException, Request

from .. import tokens as tok
from ..deps import get_network_or_404, get_rpc
from ._common import ctx

router = APIRouter()

# Per-network TTL cache of parsed registry entries (fast token list pages).
_REG_CACHE: TTLCache = TTLCache(maxsize=8, ttl=120)
# Per-(net,path) cache of token info renders.
_INFO_CACHE: TTLCache = TTLCache(maxsize=256, ttl=60)


async def _registry(rpc, net_id: str, realm: str):
    if net_id in _REG_CACHE:
        return _REG_CACHE[net_id]
    try:
        md = await rpc.vm_render(realm, "")
    except Exception:
        md = ""
    refs = tok.parse_registry(md)
    _REG_CACHE[net_id] = (refs, md)
    return refs, md


async def _load_info(rpc, path: str, hint: str = ""):
    key = path
    if key in _INFO_CACHE:
        return _INFO_CACHE[key]
    # For a factory-minted token "<pkg>:<SYMBOL>", render <pkg>:<SYMBOL>.
    if ":" in path:
        pkg, sub = path.split(":", 1)
        try:
            md = await rpc.vm_render(pkg, sub)
        except Exception:
            md = ""
        info = tok.parse_token_detail(md, pkg_path=pkg, symbol_hint=hint or sub)
    else:
        try:
            md = await rpc.vm_render(path, "")
        except Exception:
            md = ""
        info = tok.parse_token_detail(md, pkg_path=path, symbol_hint=hint)
    _INFO_CACHE[key] = info
    return info


@router.get("/{net_id}/tokens", name="tokens_list")
async def list_tokens(net_id: str, request: Request):
    net = get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    refs, raw = await _registry(rpc, net_id, net.grc20_registry_realm)

    # Fetch detail for up to 20 tokens concurrently; the rest are shown
    # as bare refs. Keeps the list cheap while giving the first screen
    # full metadata.
    top = refs[:20]
    infos = await asyncio.gather(
        *(_load_info(rpc, (r.pkg_path + ":" + r.symbol) if r.is_factory else r.pkg_path, r.symbol or r.name)
          for r in top),
        return_exceptions=True,
    )
    rows = []
    for r, info in zip(top, infos):
        if isinstance(info, Exception):
            info = tok.TokenInfo(pkg_path=r.pkg_path, symbol=r.symbol or r.name, name=r.name)
        rows.append({"ref": r, "info": info})
    for r in refs[20:]:
        rows.append({"ref": r, "info": tok.TokenInfo(
            pkg_path=r.pkg_path, symbol=r.symbol, name=r.name)})

    return request.app.state.templates.TemplateResponse(
        "tokens.html",
        ctx(request, net, rows=rows, registry_realm=net.grc20_registry_realm, raw=raw),
    )


@router.get("/{net_id}/tokens/{token_path:path}", name="token_detail")
async def token_detail(net_id: str, token_path: str, request: Request):
    net = get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    info = await _load_info(rpc, token_path)
    return request.app.state.templates.TemplateResponse(
        "token.html",
        ctx(request, net, info=info, token_path=token_path,
            registry_realm=net.grc20_registry_realm),
    )


@router.get("/api/{net_id}/tokens")
async def api_tokens(net_id: str, request: Request):
    net = get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    refs, _ = await _registry(rpc, net_id, net.grc20_registry_realm)
    return {
        "registry": net.grc20_registry_realm,
        "tokens": [r.__dict__ for r in refs],
    }
