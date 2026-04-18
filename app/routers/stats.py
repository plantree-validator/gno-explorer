from __future__ import annotations

from fastapi import APIRouter, Request

from ..deps import get_network_or_404, get_rpc
from ._common import ctx

router = APIRouter()


async def _compute_stats(db, net_id: str) -> dict:
    if db is None:
        return {"available": False}

    state = await db.fetch_one(
        "SELECT tip_height, indexed_height, updated_at FROM network_state WHERE network_id = %s",
        (net_id,),
    )
    if state is None:
        return {"available": False}

    totals = await db.fetch_one(
        """
        SELECT
          (SELECT COUNT(*) FROM blocks WHERE network_id = %s) AS blocks_indexed,
          (SELECT COUNT(*) FROM txs    WHERE network_id = %s) AS txs_indexed,
          (SELECT COUNT(*) FROM validator_set_snapshot WHERE network_id = %s) AS active_validators,
          (SELECT COUNT(*) FROM validators WHERE network_id = %s) AS validators_seen
        """,
        (net_id, net_id, net_id, net_id),
    )

    avg_bt = await db.fetch_one(
        """
        WITH last_blocks AS (
          SELECT block_time FROM blocks
           WHERE network_id = %s
           ORDER BY height DESC
           LIMIT 1000
        )
        SELECT EXTRACT(EPOCH FROM (MAX(block_time) - MIN(block_time))) / NULLIF(COUNT(*) - 1, 0) AS avg_seconds
          FROM last_blocks
        """,
        (net_id,),
    )

    daily = await db.fetch_all(
        """
        SELECT day, blocks, txs
          FROM daily_stats
         WHERE network_id = %s
         ORDER BY day DESC
         LIMIT 30
        """,
        (net_id,),
    )
    daily = list(reversed(daily))

    top_callers = await db.fetch_all(
        """
        SELECT caller, COUNT(*) AS n
          FROM txs
         WHERE network_id = %s AND caller IS NOT NULL
         GROUP BY caller
         ORDER BY n DESC
         LIMIT 10
        """,
        (net_id,),
    )

    top_realms = await db.fetch_all(
        """
        SELECT pkg_path, COUNT(*) AS n
          FROM txs
         WHERE network_id = %s AND pkg_path IS NOT NULL
         GROUP BY pkg_path
         ORDER BY n DESC
         LIMIT 10
        """,
        (net_id,),
    )

    top_funcs = await db.fetch_all(
        """
        SELECT pkg_path, func, COUNT(*) AS n
          FROM txs
         WHERE network_id = %s AND func IS NOT NULL
         GROUP BY pkg_path, func
         ORDER BY n DESC
         LIMIT 10
        """,
        (net_id,),
    )

    return {
        "available": True,
        "state": state,
        "totals": totals,
        "avg_block_seconds": float(avg_bt["avg_seconds"]) if avg_bt and avg_bt.get("avg_seconds") is not None else None,
        "daily": daily,
        "top_callers": top_callers,
        "top_realms": top_realms,
        "top_funcs": top_funcs,
    }


@router.get("/{net_id}/stats", name="stats")
async def stats_page(net_id: str, request: Request):
    net = get_network_or_404(net_id)
    db = request.app.state.db
    s = await _compute_stats(db, net_id)
    return request.app.state.templates.TemplateResponse(
        "stats.html", ctx(request, net, stats=s),
    )


@router.get("/api/{net_id}/stats")
async def stats_json(net_id: str, request: Request):
    get_network_or_404(net_id)
    db = request.app.state.db
    s = await _compute_stats(db, net_id)
    return s
