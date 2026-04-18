from __future__ import annotations

import asyncio

from cachetools import TTLCache
from fastapi import APIRouter, HTTPException, Request

from .. import governance as gov
from ..deps import get_network_or_404, get_rpc
from ._common import ctx

router = APIRouter()

UPTIME_WINDOW = 10000
RECENT_WINDOW = 2000

# Per (net_id, gov_realm) cache of the pending-candidate address set — this
# render otherwise fires on every /validators hit.
_PENDING_CACHE: TTLCache = TTLCache(maxsize=32, ttl=60)


async def _active_pending_candidates(rpc, gov_realm: str) -> set:
    """Scan active (not yet executed) GovDAO proposals whose title mentions
    adding validator addresses; return the set of mentioned addresses.

    We look at the proposal list render — proposals with status ACTIVE (or
    anything not ACCEPTED/REJECTED/EXECUTED) that contain g1... addresses
    in their title qualify as "pending approval".
    """
    cache_key = (rpc.network.id, gov_realm)
    cached = _PENDING_CACHE.get(cache_key)
    if cached is not None:
        return cached
    try:
        md = await rpc.vm_render(gov_realm, "")
    except Exception:
        _PENDING_CACHE[cache_key] = set()
        return set()
    out: set = set()
    for p in gov.parse_proposal_list(md):
        status = (p.status or "").upper()
        if status and status not in ("ACTIVE", "OPEN", "PENDING"):
            continue
        title = (p.title or "").lower()
        if "add" not in title and "validator" not in title:
            continue
        for a in gov.addresses_in_text(p.title):
            out.add(a)
    _PENDING_CACHE[cache_key] = out
    return out


async def _uptime_map(db, net_id: str, window: int) -> dict:
    if db is None:
        return {}
    rows = await db.fetch_all(
        """
        WITH latest AS (
          SELECT MAX(height) AS h FROM blocks WHERE network_id = %s
        )
        SELECT address,
               COUNT(*) FILTER (WHERE signed) AS signed,
               COUNT(*)                       AS checked
          FROM validator_signatures vs, latest
         WHERE vs.network_id = %s
           AND vs.height > latest.h - %s
         GROUP BY address
        """,
        (net_id, net_id, window),
    )
    return {r["address"]: r for r in rows}


@router.get("/{net_id}/validators", name="validators_list")
async def list_validators(net_id: str, request: Request):
    net = get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    db = request.app.state.db
    data, valoper_md, pending_addrs, status = await asyncio.gather(
        rpc.validators(),
        rpc.vm_render(net.valopers_realm, ""),
        _active_pending_candidates(rpc, net.gov_realm),
        rpc.status(),
        return_exceptions=True,
    )
    if isinstance(data, Exception):
        raise HTTPException(502, f"validators RPC failed: {data}")

    active_raw = (data.get("validators", []) or []) if isinstance(data, dict) else []
    total_power = sum(int(v.get("voting_power", 0) or 0) for v in active_raw)
    active_raw.sort(key=lambda v: int(v.get("voting_power", 0) or 0), reverse=True)

    proposer = ""
    if isinstance(status, dict):
        proposer = status.get("validator_info", {}).get("address", "")

    valopers = gov.parse_valoper_list(valoper_md) if isinstance(valoper_md, str) else []
    valoper_by_addr = {p.address: p for p in valopers}
    if not isinstance(pending_addrs, set):
        pending_addrs = set()

    uptimes = await _uptime_map(db, net_id, UPTIME_WINDOW)

    monikers: dict = {}
    stored_rows: list = []
    if db is not None:
        mon_rows = await db.fetch_all(
            "SELECT address, moniker FROM validators WHERE network_id = %s AND moniker IS NOT NULL",
            (net_id,),
        )
        monikers = {r["address"]: r["moniker"] for r in mon_rows}
        stored_rows = await db.fetch_all(
            """
            SELECT address, pub_key_type, pub_key_value, voting_power,
                   first_seen_height, last_seen_height, moniker
              FROM validators
             WHERE network_id = %s
            """,
            (net_id,),
        )

    active_set = {v["address"] for v in active_raw}
    stored_set = {r["address"] for r in stored_rows}

    def _attach_uptime(addr: str) -> dict:
        u = uptimes.get(addr)
        if u:
            signed = int(u["signed"]); checked = int(u["checked"])
            return {
                "_uptime_pct": (signed / checked * 100) if checked else None,
                "_signed": signed, "_checked": checked,
            }
        return {"_uptime_pct": None, "_signed": 0, "_checked": 0}

    def _moniker_for(addr: str) -> str | None:
        v = valoper_by_addr.get(addr)
        if v and v.moniker:
            return v.moniker
        return monikers.get(addr)

    # 1. Active
    active = []
    for v in active_raw:
        v = dict(v)
        v["_moniker"] = _moniker_for(v["address"])
        v.update(_attach_uptime(v["address"]))
        active.append(v)

    # 2. Pending: addresses referenced in active GovDAO add-validator proposals
    #    that are not yet in the active set.
    pending = []
    for addr in sorted(pending_addrs - active_set):
        pending.append({
            "address": addr,
            "_moniker": _moniker_for(addr),
            "server_type": "",
        })

    # 3. Candidates: valoper profiles that are not active and not pending.
    candidates = []
    for p in valopers:
        if p.address in active_set or p.address in pending_addrs:
            continue
        candidates.append({
            "address": p.address,
            "_moniker": p.moniker,
            "owner": p.owner,
        })

    # 4. Removed / Inactive: DB rows that we've indexed as active in the past
    #    and no longer are. Include valoper monikers if present.
    inactive = []
    for r in stored_rows:
        if r["address"] in active_set:
            continue
        up = _attach_uptime(r["address"])
        inactive.append({
            "address": r["address"],
            "voting_power": r["voting_power"],
            "pub_key": {"@type": r["pub_key_type"], "value": r["pub_key_value"]} if r["pub_key_type"] else None,
            "_moniker": _moniker_for(r["address"]),
            "first_seen_height": r["first_seen_height"],
            "last_seen_height": r["last_seen_height"],
            **up,
        })
    inactive.sort(key=lambda x: (x.get("last_seen_height") or 0), reverse=True)

    return request.app.state.templates.TemplateResponse(
        "validators.html",
        ctx(
            request, net,
            active=active,
            pending=pending,
            candidates=candidates,
            inactive=inactive,
            total_power=total_power,
            height=int(data.get("block_height") or 0),
            proposer=proposer,
            uptime_window=UPTIME_WINDOW,
            valopers_realm=net.valopers_realm,
            gov_realm=net.gov_realm,
        ),
    )


@router.get("/{net_id}/validators/{addr}", name="validator_detail")
async def validator_detail(net_id: str, addr: str, request: Request):
    net = get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    db = request.app.state.db

    data = await rpc.validators()
    vals = data.get("validators", []) or []
    match = next((v for v in vals if v.get("address") == addr), None)

    is_active = match is not None
    total_power = sum(int(v.get("voting_power", 0) or 0) for v in vals)

    # Stored details (may exist even if validator has rotated out of active set)
    stored = None
    if db is not None:
        stored = await db.fetch_one(
            """
            SELECT address, pub_key_type, pub_key_value, voting_power, proposer_priority,
                   first_seen_height, last_seen_height, moniker, description, moniker_updated_at
              FROM validators
             WHERE network_id = %s AND address = %s
            """,
            (net_id, addr),
        )
    if match is None and stored is None:
        raise HTTPException(404, f"validator {addr} unknown")
    if match is None:
        match = {
            "address": stored["address"],
            "pub_key": {"@type": stored["pub_key_type"], "value": stored["pub_key_value"]} if stored["pub_key_type"] else None,
            "voting_power": stored["voting_power"],
            "proposer_priority": stored["proposer_priority"],
        }

    uptime = {"signed": 0, "checked": 0, "pct": None, "window": UPTIME_WINDOW}
    proposed_total = 0
    proposed_recent: list = []
    recent_sigs: list = []

    if db is not None:
        urow = await db.fetch_one(
            """
            WITH latest AS (
              SELECT MAX(height) AS h FROM blocks WHERE network_id = %s
            )
            SELECT COUNT(*) FILTER (WHERE signed) AS signed,
                   COUNT(*)                       AS checked
              FROM validator_signatures vs, latest
             WHERE vs.network_id = %s
               AND vs.address = %s
               AND vs.height > latest.h - %s
            """,
            (net_id, net_id, addr, UPTIME_WINDOW),
        )
        if urow:
            s = int(urow["signed"] or 0); c = int(urow["checked"] or 0)
            uptime = {"signed": s, "checked": c, "pct": (s / c * 100) if c else None, "window": UPTIME_WINDOW}

        prow = await db.fetch_one(
            "SELECT COUNT(*) AS n FROM blocks WHERE network_id = %s AND proposer = %s",
            (net_id, addr),
        )
        proposed_total = int(prow["n"]) if prow else 0

        proposed_recent = await db.fetch_all(
            """
            SELECT height, block_time, num_txs
              FROM blocks
             WHERE network_id = %s AND proposer = %s
             ORDER BY height DESC
             LIMIT 20
            """,
            (net_id, addr),
        )

        recent_sigs = await db.fetch_all(
            """
            SELECT height, signed
              FROM validator_signatures
             WHERE network_id = %s AND address = %s
             ORDER BY height DESC
             LIMIT 100
            """,
            (net_id, addr),
        )

    moniker = (stored or {}).get("moniker") if stored else None
    description = (stored or {}).get("description") if stored else None

    return request.app.state.templates.TemplateResponse(
        "validator.html",
        ctx(
            request, net,
            validator=match,
            is_active=is_active,
            stored=stored,
            moniker=moniker,
            description=description,
            total_power=total_power,
            uptime=uptime,
            proposed_total=proposed_total,
            proposed_recent=proposed_recent,
            recent_sigs=recent_sigs,
            height=int(data.get("block_height") or 0),
        ),
    )
