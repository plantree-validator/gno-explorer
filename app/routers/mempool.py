from __future__ import annotations

from fastapi import APIRouter, Request

from ..amino import inspect_tx
from ..deps import get_network_or_404, get_rpc
from ..rpc import tx_hash_from_b64
from ._common import ctx

router = APIRouter()


@router.get("/{net_id}/mempool", name="mempool")
async def mempool(net_id: str, request: Request, limit: int = 100):
    net = get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    limit = max(1, min(int(limit), 500))

    pending = []
    count = 0
    try:
        res = await rpc.unconfirmed_txs(limit=limit)
        raw_txs = res.get("txs") or []
        count = int(res.get("n_txs") or len(raw_txs) or 0)
        for tx_b64 in raw_txs:
            h = tx_hash_from_b64(tx_b64)
            parsed = inspect_tx(tx_b64, h)
            m = parsed.messages[0] if parsed.messages else None
            pending.append({
                "hash": h,
                "size": parsed.size,
                "caller": m.caller if m else "",
                "pkg_path": m.pkg_path if m else "",
                "func": m.func if m else "",
                "type_url": m.type_url if m else "",
            })
    except Exception as e:
        return request.app.state.templates.TemplateResponse(
            "mempool.html",
            ctx(request, net, pending=[], error=str(e), count=0),
        )

    return request.app.state.templates.TemplateResponse(
        "mempool.html",
        ctx(request, net, pending=pending, count=count, error=None),
    )


@router.get("/api/{net_id}/mempool")
async def api_mempool(net_id: str, request: Request, limit: int = 100):
    net = get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    res = await rpc.unconfirmed_txs(limit=limit)
    raw_txs = res.get("txs") or []
    out = []
    for tx_b64 in raw_txs:
        h = tx_hash_from_b64(tx_b64)
        parsed = inspect_tx(tx_b64, h)
        m = parsed.messages[0] if parsed.messages else None
        out.append({
            "hash": h, "size": parsed.size,
            "caller": m.caller if m else "",
            "pkg_path": m.pkg_path if m else "",
            "func": m.func if m else "",
            "type_url": m.type_url if m else "",
        })
    return {"count": int(res.get("n_txs") or len(raw_txs) or 0), "txs": out}
