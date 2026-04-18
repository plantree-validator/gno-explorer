from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request

from ..deps import get_network_or_404, get_rpc
from ._common import ctx

router = APIRouter()


@router.get("/{net_id}/params", name="params")
async def params_page(net_id: str, request: Request):
    net = get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)

    status, abci, cparams, gas_price = await asyncio.gather(
        rpc.status(), rpc.abci_info(), rpc.consensus_params(), rpc.gas_price(),
        return_exceptions=True,
    )

    # GovDAO Law info (Supermajority) — best-effort
    supermajority = None
    try:
        out = await rpc.vm_eval(f"{net.gov_realm}.GetLaw()")
        # Result looks like: (&(struct{("67" float64)...}) *gno.land/r/gov/dao/v3/impl.Law)
        import re
        m = re.search(r'\(\s*"?(\d+\.?\d*)"?\s+float64\s*\)', out or "")
        if m:
            supermajority = float(m.group(1))
    except Exception:
        pass

    status = {} if isinstance(status, Exception) else status
    abci = {} if isinstance(abci, Exception) else abci
    cparams = {} if isinstance(cparams, Exception) else cparams
    gas_price = None if isinstance(gas_price, Exception) else gas_price

    return request.app.state.templates.TemplateResponse(
        "params.html",
        ctx(
            request, net,
            status=status,
            abci=abci,
            cparams=cparams,
            gas_price=gas_price,
            supermajority=supermajority,
        ),
    )
