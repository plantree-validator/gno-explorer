from __future__ import annotations

import asyncio

from cachetools import TTLCache
from fastapi import APIRouter, HTTPException, Request

from .. import governance as gov
from ..deps import get_network_or_404, get_rpc
from ..formatters import go_string_literal, is_valid_bech32
from ._common import ctx

router = APIRouter()

# (net_id, address) -> username (empty string if unregistered), 10 min TTL.
_ADDR_USERNAME_CACHE: TTLCache = TTLCache(maxsize=8192, ttl=600)


async def resolve_username_for_address(rpc, users_realm: str, net_id: str, address: str) -> str:
    key = (net_id, address)
    if key in _ADDR_USERNAME_CACHE:
        return _ADDR_USERNAME_CACHE[key]
    # `address` is bech32-validated on the caller path; belt-and-suspenders escape.
    if not is_valid_bech32(address):
        return ""
    try:
        out = await rpc.vm_eval(f"{users_realm}.ResolveAddress({go_string_literal(address)})")
    except Exception:
        out = ""
    name = gov.extract_userdata_name(out)
    _ADDR_USERNAME_CACHE[key] = name
    return name


@router.get("/{net_id}/accounts/{addr}", name="account_detail")
async def account_detail(net_id: str, addr: str, request: Request):
    net = get_network_or_404(net_id)
    if not is_valid_bech32(addr, prefix=net.bech32_prefix):
        raise HTTPException(400, f"invalid {net.bech32_prefix}1... address")
    rpc = await get_rpc(request, net_id)
    account, balances, paths, username = await asyncio.gather(
        rpc.account(addr), rpc.balances(addr), rpc.vm_paths(f"@{addr}"),
        resolve_username_for_address(rpc, net.users_realm, net_id, addr),
        return_exceptions=True,
    )

    if isinstance(account, Exception):
        account = None
    if isinstance(balances, Exception):
        balances = ""
    if isinstance(paths, Exception):
        paths = []
    if isinstance(username, Exception):
        username = ""

    # Also check validators table for a moniker
    moniker = None
    db = request.app.state.db
    if db is not None:
        row = await db.fetch_one(
            "SELECT moniker FROM validators WHERE network_id = %s AND address = %s AND moniker IS NOT NULL",
            (net_id, addr),
        )
        if row:
            moniker = row["moniker"]

    # Prefer the indexed txs table (O(log n) lookup with the caller index);
    # fall back to a bounded block scan only when the DB has nothing.
    txs: list = []
    if db is not None:
        rows = await db.fetch_all(
            """
            SELECT hash, height, func, pkg_path, success, block_time
              FROM txs
             WHERE network_id = %s AND caller = %s
             ORDER BY height DESC, idx DESC
             LIMIT 50
            """,
            (net_id, addr),
        )
        for r in rows:
            txs.append({
                "hash_hex": r["hash"],
                "height": int(r["height"]),
                "func": r.get("func"),
                "pkg_path": r.get("pkg_path"),
                "success": r.get("success"),
                "block_time": r.get("block_time"),
            })
    if not txs:
        try:
            recent = await rpc.recent_txs(limit=50, max_scan_blocks=200)
            for t in recent:
                try:
                    import base64 as _b64
                    if addr.encode() in _b64.b64decode(t.raw_b64):
                        txs.append({"hash_hex": t.hash_hex, "height": t.height,
                                    "func": None, "pkg_path": None,
                                    "success": None, "block_time": None})
                except Exception:
                    continue
        except Exception:
            pass

    return request.app.state.templates.TemplateResponse(
        "account.html",
        ctx(
            request, net,
            address=addr,
            account=account,
            balances=balances,
            realms=paths,
            txs=txs[:50],
            username=username,
            moniker=moniker,
        ),
    )
