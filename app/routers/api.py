from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from ..deps import get_network_or_404, get_rpc

router = APIRouter(prefix="/api", tags=["api"])


@router.get("/networks")
async def api_networks(request: Request):
    cfg = request.app.state.config
    return {
        "networks": [
            {
                "id": n.id,
                "name": n.name,
                "chain_id": n.chain_id,
                "rpc_url": n.rpc_url,
                "default": n.default,
                "display_denom": n.display_denom,
            }
            for n in cfg.networks
        ],
        "default": cfg.default_network().id,
    }


@router.get("/{net_id}/status")
async def api_status(net_id: str, request: Request):
    get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    return await rpc.status()


@router.get("/{net_id}/blocks/{height}")
async def api_block(net_id: str, height: int, request: Request):
    get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    try:
        return await rpc.block(height)
    except Exception as e:
        raise HTTPException(404, f"block not found: {e}")


@router.get("/{net_id}/tx/{tx_hash}")
async def api_tx(net_id: str, tx_hash: str, request: Request):
    get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    return await rpc.tx(tx_hash)


@router.get("/{net_id}/validators")
async def api_validators(net_id: str, request: Request):
    get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    return await rpc.validators()


@router.get("/{net_id}/accounts/{addr}")
async def api_account(net_id: str, addr: str, request: Request):
    get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    return {
        "address": addr,
        "account": await rpc.account(addr),
        "balances": await rpc.balances(addr),
    }


@router.get("/{net_id}/realms")
async def api_realms(net_id: str, request: Request, prefix: str = "gno.land/r"):
    get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    return {"prefix": prefix, "paths": await rpc.vm_paths(prefix)}


@router.get("/{net_id}/realms/render")
async def api_realm_render(net_id: str, request: Request, pkg_path: str, path: str = ""):
    get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    return {"pkg_path": pkg_path, "path": path, "output": await rpc.vm_render(pkg_path, path)}


@router.get("/{net_id}/recent_txs")
async def api_recent_txs(net_id: str, request: Request, limit: int = 25):
    get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    txs = await rpc.recent_txs(limit=max(1, min(limit, 100)))
    return {"txs": [t.__dict__ for t in txs]}
