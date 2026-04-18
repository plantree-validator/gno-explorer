from __future__ import annotations

import asyncio
from typing import Optional

from fastapi import APIRouter, HTTPException, Request

from ..amino import inspect_tx
from ..deps import get_network_or_404, get_rpc
from ..formatters import b64_hex
from ..rpc import tx_hash_from_b64
from ._common import ctx

router = APIRouter()


@router.get("/{net_id}/blocks", name="blocks_list")
async def list_blocks(
    net_id: str,
    request: Request,
    height: Optional[int] = None,
    page_size: int = 25,
):
    net = get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    db = request.app.state.db

    latest = await rpc.latest_height()
    page_size = max(1, min(page_size, 100))
    end = height if height else latest
    end = min(end, latest)
    start = max(1, end - page_size + 1)

    blocks = []
    if db is not None:
        rows = await db.fetch_all(
            """
            SELECT height, block_time, num_txs, proposer, hash
              FROM blocks
             WHERE network_id = %s AND height BETWEEN %s AND %s
             ORDER BY height DESC
            """,
            (net_id, start, end),
        )
        blocks = rows

    if not blocks:
        chain = await rpc.blockchain(start, end)
        metas = chain.get("block_metas", []) or []
        metas.sort(key=lambda m: int(m["header"]["height"]), reverse=True)
        blocks = [
            {
                "height": int(m["header"]["height"]),
                "block_time": m["header"]["time"],
                "num_txs": int(m["header"]["num_txs"]),
                "proposer": m["header"]["proposer_address"],
                "hash": b64_hex(m["block_id"]["hash"]),
            }
            for m in metas
        ]

    if db is not None and blocks:
        mon_rows = await db.fetch_all(
            "SELECT address, moniker FROM validators WHERE network_id = %s AND moniker IS NOT NULL",
            (net_id,),
        )
        monikers = {r["address"]: r["moniker"] for r in mon_rows}
        for b in blocks:
            if isinstance(b, dict) and b.get("proposer") in monikers:
                b["_proposer_moniker"] = monikers[b["proposer"]]

    prev_end = end - page_size
    next_end = end + page_size
    if next_end > latest:
        next_end = None

    return request.app.state.templates.TemplateResponse(
        "blocks.html",
        ctx(
            request, net,
            blocks=blocks,
            latest=latest,
            end=end,
            start=start,
            page_size=page_size,
            prev_end=prev_end if prev_end >= 1 else None,
            next_end=next_end,
        ),
    )


@router.get("/{net_id}/blocks/{height}", name="block_detail")
async def block_detail(net_id: str, height: int, request: Request):
    net = get_network_or_404(net_id)
    if height < 1:
        raise HTTPException(400, "height must be >= 1")
    rpc = await get_rpc(request, net_id)

    block, results = await asyncio.gather(
        rpc.block(height), rpc.block_results(height),
        return_exceptions=True,
    )
    if isinstance(block, Exception):
        raise HTTPException(404, f"block {height} not found")

    blk = block["block"]
    header = blk["header"]
    txs_b64 = blk["data"].get("txs") or []
    tx_summaries = []
    deliver_results = []
    if not isinstance(results, Exception):
        deliver_results = (results.get("results", {}) or {}).get("deliver_tx") or []

    for i, tx_b64 in enumerate(txs_b64):
        tx_hash_hex = tx_hash_from_b64(tx_b64)
        parsed = inspect_tx(tx_b64, tx_hash_hex)
        r = deliver_results[i] if i < len(deliver_results) else {}
        rb = (r or {}).get("ResponseBase", {}) if isinstance(r, dict) else {}
        err = rb.get("Error")
        tx_summaries.append({
            "index": i,
            "hash": tx_hash_hex,
            "size": parsed.size,
            "msg_type": parsed.messages[0].type_url if parsed.messages else "",
            "caller": parsed.messages[0].caller if parsed.messages else "",
            "pkg_path": parsed.messages[0].pkg_path if parsed.messages else "",
            "func": parsed.messages[0].func if parsed.messages else "",
            "success": err is None,
            "log": rb.get("Log", ""),
        })

    latest = await rpc.latest_height()
    prev_h = height - 1 if height > 1 else None
    next_h = height + 1 if height < latest else None

    return request.app.state.templates.TemplateResponse(
        "block.html",
        ctx(
            request, net,
            block=blk,
            header=header,
            txs=tx_summaries,
            num_txs=len(tx_summaries),
            prev_h=prev_h,
            next_h=next_h,
            latest=latest,
        ),
    )
