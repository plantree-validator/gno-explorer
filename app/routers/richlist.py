from __future__ import annotations

from fastapi import APIRouter, Request

from ..deps import get_network_or_404
from ._common import ctx

router = APIRouter()


@router.get("/{net_id}/rich-list", name="rich_list")
async def rich_list(net_id: str, request: Request, limit: int = 100):
    net = get_network_or_404(net_id)
    db = request.app.state.db
    limit = max(1, min(int(limit), 500))

    rows = []
    total = 0
    newest = None
    if db is not None:
        rows = await db.fetch_all(
            """
            SELECT b.address, b.ugnot, b.raw, b.updated_at,
                   v.moniker AS validator_moniker
              FROM balances b
         LEFT JOIN validators v ON v.network_id = b.network_id AND v.address = b.address
             WHERE b.network_id = %s
             ORDER BY b.ugnot DESC, b.updated_at DESC
             LIMIT %s
            """,
            (net_id, limit),
        )
        agg = await db.fetch_one(
            "SELECT COUNT(*) AS tracked, "
            "       COUNT(*) FILTER (WHERE ugnot > 0) AS nonzero, "
            "       COALESCE(SUM(ugnot),0) AS total, "
            "       MAX(updated_at) AS newest "
            "  FROM balances WHERE network_id = %s",
            (net_id,),
        )
        if agg:
            total = int(agg["total"] or 0)
            newest = agg["newest"]

    tracked = int(agg["tracked"]) if db is not None and agg else len(rows)
    nonzero = int(agg["nonzero"]) if db is not None and agg else sum(1 for r in rows if r["ugnot"])
    return request.app.state.templates.TemplateResponse(
        "richlist.html",
        ctx(request, net, rows=rows, limit=limit, total=total, newest=newest,
            tracked=tracked, nonzero=nonzero),
    )
