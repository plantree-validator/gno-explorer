from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request

from ..deps import get_network_or_404, get_rpc
from ..formatters import b64_hex
from ..rpc import GnoRPC
from ._common import ctx

router = APIRouter()


async def _db_recent_blocks(db, net_id: str, limit: int):
    if db is None:
        return []
    return await db.fetch_all(
        """
        SELECT height, block_time, num_txs, proposer, hash
          FROM blocks
         WHERE network_id = %s
         ORDER BY height DESC
         LIMIT %s
        """,
        (net_id, limit),
    )


async def _db_recent_txs(db, net_id: str, limit: int):
    if db is None:
        return []
    return await db.fetch_all(
        """
        SELECT hash, height, caller, pkg_path, func, msg_type, success, block_time
          FROM txs
         WHERE network_id = %s
         ORDER BY height DESC, idx DESC
         LIMIT %s
        """,
        (net_id, limit),
    )


@router.get("/{net_id}/", name="home")
async def home(net_id: str, request: Request):
    net = get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    cfg = request.app.state.config
    db = request.app.state.db

    status, validators, net_info = await asyncio.gather(
        rpc.status(), rpc.validators(), rpc.net_info(),
        return_exceptions=True,
    )

    latest_height = 0
    catching_up = False
    chain_id = net.chain_id
    node_version = ""
    block_time = ""
    last_app_hash_hex = ""

    if not isinstance(status, Exception):
        sync = status.get("sync_info", {})
        ni = status.get("node_info", {})
        latest_height = int(sync.get("latest_block_height") or 0)
        catching_up = bool(sync.get("catching_up"))
        chain_id = ni.get("network") or chain_id
        node_version = ni.get("version", "")
        block_time = sync.get("latest_block_time", "")
        last_app_hash_hex = b64_hex(sync.get("latest_app_hash"))

    vals = []
    if not isinstance(validators, Exception):
        vals = validators.get("validators", []) or []

    peer_count = 0
    if not isinstance(net_info, Exception):
        peer_count = int(net_info.get("n_peers") or 0)

    recent_blocks = await _db_recent_blocks(db, net_id, cfg.ui.recent_blocks)
    recent_txs = await _db_recent_txs(db, net_id, 8)

    monikers: dict = {}
    if db is not None:
        rows = await db.fetch_all(
            "SELECT address, moniker FROM validators WHERE network_id = %s AND moniker IS NOT NULL",
            (net_id,),
        )
        monikers = {r["address"]: r["moniker"] for r in rows}
    for b in recent_blocks:
        prop = b.get("proposer") if isinstance(b, dict) else None
        if prop and prop in monikers:
            b["_proposer_moniker"] = monikers[prop]

    if not recent_blocks and latest_height:
        lo = max(1, latest_height - cfg.ui.recent_blocks + 1)
        try:
            chain = await rpc.blockchain(lo, latest_height)
            metas = chain.get("block_metas", []) or []
            metas.sort(key=lambda m: int(m["header"]["height"]), reverse=True)
            recent_blocks = [
                {
                    "height": int(m["header"]["height"]),
                    "block_time": m["header"]["time"],
                    "num_txs": int(m["header"]["num_txs"]),
                    "proposer": m["header"]["proposer_address"],
                    "hash": b64_hex(m["block_id"]["hash"]),
                }
                for m in metas
            ]
        except Exception:
            recent_blocks = []

    indexer_indexed = None
    indexer_tip = None
    if db is not None:
        st = await db.fetch_one(
            "SELECT indexed_height, tip_height FROM network_state WHERE network_id = %s",
            (net_id,),
        )
        if st:
            indexer_indexed = int(st["indexed_height"])
            indexer_tip = int(st["tip_height"])

    return request.app.state.templates.TemplateResponse(
        "home.html",
        ctx(
            request, net,
            latest_height=latest_height,
            catching_up=catching_up,
            chain_id=chain_id,
            node_version=node_version,
            block_time=block_time,
            last_app_hash_hex=last_app_hash_hex,
            validator_count=len(vals),
            peer_count=peer_count,
            recent_blocks=recent_blocks,
            recent_txs=recent_txs,
            indexer_indexed=indexer_indexed,
            indexer_tip=indexer_tip,
        ),
    )
