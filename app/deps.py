from __future__ import annotations

import asyncio
from typing import Dict

from fastapi import HTTPException, Request

from .config import AppConfig, Network, get_config
from .rpc import GnoRPC


def get_app_config() -> AppConfig:
    return get_config()


def get_network_or_404(net_id: str) -> Network:
    cfg = get_config()
    n = cfg.get(net_id)
    if n is None:
        raise HTTPException(status_code=404, detail=f"network {net_id!r} not configured")
    return n


_rpc_lock = asyncio.Lock()


async def get_rpc(request: Request, net_id: str) -> GnoRPC:
    net = get_network_or_404(net_id)
    clients: Dict[str, GnoRPC] = request.app.state.rpc_clients
    client = clients.get(net.id)
    if client is not None:
        return client
    # Two concurrent cold requests race here — take a global lock so we
    # only ever build one httpx client per network.
    async with _rpc_lock:
        client = clients.get(net.id)
        if client is None:
            client = GnoRPC(net)
            clients[net.id] = client
    return client
