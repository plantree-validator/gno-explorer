from __future__ import annotations

import asyncio

from cachetools import TTLCache
from fastapi import APIRouter, HTTPException, Request

from .. import governance as gov
from ..deps import get_network_or_404, get_rpc
from ..formatters import go_string_literal, is_safe_username
from ._common import ctx

router = APIRouter()

# (net_id, username) -> address, good for 10 minutes.
_NAME_CACHE: TTLCache = TTLCache(maxsize=4096, ttl=600)


async def _resolve_one(rpc, users_realm: str, name: str) -> str:
    # Reject obviously-malicious names before we build a Gno expression.
    if not is_safe_username(name):
        return ""
    try:
        out = await rpc.vm_eval(f"{users_realm}.ResolveName({go_string_literal(name)})")
    except Exception:
        return ""
    return gov.extract_userdata_address(out)


async def _resolve_usernames(rpc, users_realm: str, net_id: str, names: list[str]) -> dict:
    want = [n for n in names if (net_id, n) not in _NAME_CACHE]
    if want:
        results = await asyncio.gather(*(_resolve_one(rpc, users_realm, n) for n in want))
        for n, addr in zip(want, results):
            _NAME_CACHE[(net_id, n)] = addr
    return {n: _NAME_CACHE.get((net_id, n), "") for n in names}


@router.get("/{net_id}/proposals", name="proposals_list")
async def list_proposals(net_id: str, request: Request):
    net = get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    try:
        md = await rpc.vm_render(net.gov_realm, "")
    except Exception as e:
        raise HTTPException(502, f"gov realm render failed: {e}")
    proposals = gov.parse_proposal_list(md) if md else []
    return request.app.state.templates.TemplateResponse(
        "proposals.html",
        ctx(request, net, proposals=proposals, gov_realm=net.gov_realm, raw=md),
    )


@router.get("/{net_id}/proposals/{pid}", name="proposal_detail")
async def proposal_detail(net_id: str, pid: int, request: Request):
    net = get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    detail_md, votes_md, members_md = await asyncio.gather(
        rpc.vm_render(net.gov_realm, str(pid)),
        rpc.vm_render(net.gov_realm, f"{pid}/votes"),
        rpc.vm_render(net.gov_memberstore_realm, "members"),
        return_exceptions=True,
    )

    if isinstance(detail_md, Exception) or not detail_md:
        raise HTTPException(404, f"proposal #{pid} not found on {net.gov_realm}")

    proposal = gov.parse_proposal_detail(detail_md)
    if proposal is None:
        raise HTTPException(404, f"proposal #{pid} has no parseable render")

    voters = []
    if isinstance(votes_md, str) and votes_md:
        voters = gov.parse_votes(votes_md)

    # tally
    tallies = {"YES": 0, "NO": 0, "ABSTAIN": 0}
    for v in voters:
        tallies[v.option] = tallies.get(v.option, 0) + 1

    # group by option for the UI column layout
    grouped = {"YES": [], "NO": [], "ABSTAIN": []}
    for v in voters:
        grouped.setdefault(v.option, []).append(v)

    # parse members list to power the voting gate
    members = gov.parse_members(members_md) if isinstance(members_md, str) else []
    member_tier = {m.address: m.tier for m in members}

    # resolve any voter that only carried a @username into a g1 address
    pending = sorted({v.username for v in voters if not v.address and v.username})
    if pending:
        resolved = await _resolve_usernames(rpc, net.users_realm, net_id, pending)
        for v in voters:
            if not v.address and v.username:
                v.address = resolved.get(v.username, "")
        # rebuild grouped with the new addresses
        grouped = {"YES": [], "NO": [], "ABSTAIN": []}
        for v in voters:
            grouped.setdefault(v.option, []).append(v)

    # attach monikers for any voter that is a known validator
    monikers: dict = {}
    db = request.app.state.db
    if db is not None and voters:
        addresses = list({v.address for v in voters if v.address})
        if addresses:
            rows = await db.fetch_all(
                "SELECT address, moniker FROM validators "
                "WHERE network_id = %s AND address = ANY(%s) AND moniker IS NOT NULL",
                (net_id, addresses),
            )
            monikers = {r["address"]: r["moniker"] for r in rows}

    # (Timeline card removed from the UI; see commit history. The data
    # lives in the txs table now — query on demand if we bring it back.)

    return request.app.state.templates.TemplateResponse(
        "proposal.html",
        ctx(
            request, net,
            proposal=proposal,
            voters=voters,
            grouped_votes=grouped,
            tallies=tallies,
            monikers=monikers,
            raw_detail=detail_md,
            raw_votes=votes_md if isinstance(votes_md, str) else "",
            gov_realm=net.gov_realm,
            gov_vote_func=net.gov_vote_func,
            gov_memberstore_realm=net.gov_memberstore_realm,
            members=members,
            member_tiers=member_tier,
        ),
    )


@router.get("/api/{net_id}/govdao/members")
async def api_govdao_members(net_id: str, request: Request):
    net = get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    md = await rpc.vm_render(net.gov_memberstore_realm, "members")
    members = gov.parse_members(md) if md else []
    return {
        "memberstore": net.gov_memberstore_realm,
        "members": [m.__dict__ for m in members],
    }


@router.get("/api/{net_id}/proposals")
async def api_proposals(net_id: str, request: Request):
    net = get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    md = await rpc.vm_render(net.gov_realm, "")
    props = gov.parse_proposal_list(md) if md else []
    return {
        "gov_realm": net.gov_realm,
        "proposals": [p.__dict__ for p in props],
    }


@router.get("/api/{net_id}/proposals/{pid}")
async def api_proposal(net_id: str, pid: int, request: Request):
    net = get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    detail_md, votes_md = await asyncio.gather(
        rpc.vm_render(net.gov_realm, str(pid)),
        rpc.vm_render(net.gov_realm, f"{pid}/votes"),
        return_exceptions=True,
    )
    if isinstance(detail_md, Exception) or not detail_md:
        raise HTTPException(404, f"proposal #{pid} not found")
    p = gov.parse_proposal_detail(detail_md)
    voters = gov.parse_votes(votes_md) if isinstance(votes_md, str) else []
    return {
        "proposal": p.__dict__ if p else None,
        "voters": [v.__dict__ for v in voters],
    }
