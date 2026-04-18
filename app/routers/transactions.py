from __future__ import annotations

import datetime as _dt
from typing import Any, List, Optional

from fastapi import APIRouter, HTTPException, Request

from ..amino import inspect_tx
from ..deps import get_network_or_404, get_rpc
from ..formatters import b64_hex
from ..rpc import tx_hash_from_b64
from ._common import ctx

router = APIRouter()


def _parse_date(s: Optional[str]) -> Optional[_dt.date]:
    if not s:
        return None
    try:
        return _dt.date.fromisoformat(s)
    except ValueError:
        return None


@router.get("/{net_id}/txs", name="txs_list")
async def list_txs(
    net_id: str,
    request: Request,
    limit: int = 50,
    caller: Optional[str] = None,
    pkg_path: Optional[str] = None,
    func: Optional[str] = None,
    status: Optional[str] = None,       # "ok" | "fail"
    from_date: Optional[str] = None,    # YYYY-MM-DD
    to_date: Optional[str] = None,      # YYYY-MM-DD
    min_gas: Optional[int] = None,
    max_gas: Optional[int] = None,
):
    net = get_network_or_404(net_id)
    db = request.app.state.db
    limit = max(1, min(limit, 200))

    dfrom = _parse_date(from_date)
    dto = _parse_date(to_date)
    wants_filter = any([caller, pkg_path, func, status, dfrom, dto, min_gas, max_gas])

    txs: List[dict] = []
    source = "db"

    if db is not None:
        wheres: List[str] = ["network_id = %s"]
        params: List[Any] = [net_id]
        if caller:
            wheres.append("caller = %s"); params.append(caller)
        if pkg_path:
            wheres.append("pkg_path = %s"); params.append(pkg_path)
        if func:
            wheres.append("func = %s"); params.append(func)
        if status == "ok":
            wheres.append("success = TRUE")
        elif status == "fail":
            wheres.append("success = FALSE")
        if dfrom:
            wheres.append("block_time >= %s")
            params.append(_dt.datetime.combine(dfrom, _dt.time.min, tzinfo=_dt.timezone.utc))
        if dto:
            # inclusive of end date — add a day
            params.append(_dt.datetime.combine(dto + _dt.timedelta(days=1), _dt.time.min, tzinfo=_dt.timezone.utc))
            wheres.append("block_time < %s")
        if min_gas is not None:
            wheres.append("gas_used >= %s"); params.append(int(min_gas))
        if max_gas is not None:
            wheres.append("gas_used <= %s"); params.append(int(max_gas))

        sql = (
            "SELECT hash, height, caller, pkg_path, func, msg_type, success, "
            "       gas_used, gas_wanted, block_time "
            "  FROM txs "
            " WHERE " + " AND ".join(wheres) +
            " ORDER BY height DESC, idx DESC "
            " LIMIT %s"
        )
        params.append(limit)
        txs = await db.fetch_all(sql, tuple(params))

    if not txs and not wants_filter:
        source = "rpc-scan"
        rpc = await get_rpc(request, net_id)
        refs = await rpc.recent_txs(limit=limit, max_scan_blocks=2000)
        txs = [
            {"hash": r.hash_hex, "height": r.height, "caller": None,
             "pkg_path": None, "func": None, "msg_type": None,
             "success": True, "gas_used": 0, "gas_wanted": 0, "block_time": None}
            for r in refs
        ]

    tip = 0
    try:
        rpc = await get_rpc(request, net_id)
        tip = await rpc.latest_height()
    except Exception:
        pass

    return request.app.state.templates.TemplateResponse(
        "txs.html",
        ctx(
            request, net,
            txs=txs, limit=limit, latest=tip,
            caller=caller, pkg_path=pkg_path, func=func, status=status,
            from_date=from_date, to_date=to_date,
            min_gas=min_gas, max_gas=max_gas,
            source=source,
        ),
    )


@router.get("/{net_id}/tx/{tx_hash}", name="tx_detail")
async def tx_detail(net_id: str, tx_hash: str, request: Request):
    net = get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    h = tx_hash.strip().removeprefix("0x")
    try:
        res = await rpc.tx(h)
    except Exception as e:
        raise HTTPException(404, f"tx not found: {e}")

    tx_b64 = res.get("tx") or ""
    height = int(res.get("height") or 0)
    index = int(res.get("index") or 0)
    tx_result = res.get("tx_result", {}) or {}
    rb = tx_result.get("ResponseBase", {}) or {}
    gas_wanted = tx_result.get("GasWanted", "0")
    gas_used = tx_result.get("GasUsed", "0")
    events = rb.get("Events") or []
    log = rb.get("Log") or ""
    err = rb.get("Error")

    parsed = inspect_tx(tx_b64, tx_hash_from_b64(tx_b64)) if tx_b64 else None
    computed_hash = tx_hash_from_b64(tx_b64) if tx_b64 else h.upper()

    block_time = ""
    if height:
        try:
            block = await rpc.block(height)
            block_time = block["block"]["header"].get("time", "")
        except Exception:
            pass

    return request.app.state.templates.TemplateResponse(
        "tx.html",
        ctx(
            request, net,
            tx_hash=computed_hash,
            height=height,
            index=index,
            success=err is None,
            gas_wanted=gas_wanted,
            gas_used=gas_used,
            events=events,
            log=log,
            parsed=parsed,
            tx_b64=tx_b64,
            block_time=block_time,
        ),
    )
