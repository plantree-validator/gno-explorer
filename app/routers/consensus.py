"""Live consensus view."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Request

from ..deps import get_network_or_404, get_rpc
from ._common import ctx

router = APIRouter()

# CometBFT round step enum: 1=NewHeight, 2=NewRound, 3=Propose, 4=Prevote,
# 5=Precommit, 6=Commit (close), 7=NewHeight pending. We surface a label.
_STEP_LABELS = {
    "1": "NewHeight",
    "2": "NewRound",
    "3": "Propose",
    "4": "Prevote",
    "5": "Precommit",
    "6": "Commit",
    "7": "PrecommitWait",
    "8": "ApplyBlock",
}


# A vote line as serialized by tm2/CometBFT, e.g.:
#   "Vote{0:g1pdg6ugp4r8r9km4kqxfz7e7qvn9ssq3fv2yn5x 718991/00/SIGNED_PRECOMMIT(Precommit) 9F1B…2A48 ..."
# nil entries are written as "nil-Vote".
_VOTE_LINE_RE = re.compile(
    r"Vote\{\s*\d+\s*:\s*(?P<addr>g1[0-9a-z]{30,48})\s+\d+/\d+/SIGNED_(?P<kind>[A-Z_]+)",
)


def _parse_vote_lines(entries: Optional[List[str]]) -> Dict[str, str]:
    """Map address -> 'signed' | 'nil' for a prevote/precommit slice."""
    out: Dict[str, str] = {}
    if not entries:
        return out
    for line in entries:
        if not isinstance(line, str):
            continue
        if line == "nil-Vote" or line.startswith("nil-"):
            continue
        m = _VOTE_LINE_RE.search(line)
        if m:
            out[m.group("addr")] = "signed"
    return out


def _parse_bit_array(s: str) -> List[bool]:
    """CometBFT-style 'BA{NN:101010_____}' string -> [True, False, True, ...]."""
    if not s:
        return []
    inside = s.split("{", 1)[-1].rstrip("}")
    if ":" in inside:
        inside = inside.split(":", 1)[1]
    inside = inside.strip()
    out: List[bool] = []
    for ch in inside:
        if ch == "x" or ch == "1":
            out.append(True)
        elif ch == "_" or ch == "0":
            out.append(False)
    return out


@router.get("/{net_id}/consensus", name="consensus")
async def consensus_page(net_id: str, request: Request):
    net = get_network_or_404(net_id)
    return request.app.state.templates.TemplateResponse(
        "consensus.html", ctx(request, net),
    )


@router.get("/api/{net_id}/consensus")
async def api_consensus(net_id: str, request: Request):
    """Snapshot endpoint polled by the consensus page client.

    Combines /dump_consensus_state with our indexed validator_signatures
    table so the UI can colour each validator by recent signing rate.
    """
    get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    db = request.app.state.db

    snap: Dict[str, Any] = {}
    try:
        cs = await rpc.dump_consensus_state()
        rs = (cs.get("round_state") or {})
        valset = (rs.get("validators") or {})
        validators = valset.get("validators") or []
        proposer_addr = (valset.get("proposer") or {}).get("address", "")
        last_commit = rs.get("last_commit") or {}
        signed_bits = _parse_bit_array(last_commit.get("votes_bit_array", ""))

        # Parse current-round prevote / precommit slices when the node ships
        # them. Public proxies often strip rs.votes for size, in which case
        # both sets are empty and the UI shows a notice.
        votes = rs.get("votes") or []
        cur_round = int(rs.get("round") or 0)
        prevote_map: Dict[str, str] = {}
        precommit_map: Dict[str, str] = {}
        votes_visible = False
        if 0 <= cur_round < len(votes):
            rv = votes[cur_round] or {}
            prevote_map = _parse_vote_lines(rv.get("prevotes"))
            precommit_map = _parse_vote_lines(rv.get("precommits"))
            votes_visible = bool(rv.get("prevotes") or rv.get("precommits"))

        snap = {
            "height": int(rs.get("height") or 0),
            "round": cur_round,
            "step": int(rs.get("step") or 0),
            "step_label": _STEP_LABELS.get(str(rs.get("step")), str(rs.get("step", "?"))),
            "start_time": rs.get("start_time"),
            "proposer": proposer_addr,
            "votes_visible": votes_visible,
            "validators": [
                {
                    "address": v.get("address"),
                    "voting_power": int(v.get("voting_power") or 0),
                    "signed_last": signed_bits[i] if i < len(signed_bits) else None,
                    "prevote": prevote_map.get(v.get("address")),
                    "precommit": precommit_map.get(v.get("address")),
                }
                for i, v in enumerate(validators)
            ],
        }
    except Exception as e:
        return {"available": False, "error": str(e)}

    # Augment with monikers, last-block signed status, and recent signing rate
    # from our DB (more reliable than the live RPC bit array, which is empty
    # during the NewHeight gap between blocks).
    if db is not None and snap.get("validators"):
        addrs = [v["address"] for v in snap["validators"]]
        mon = await db.fetch_all(
            "SELECT address, moniker FROM validators "
            "WHERE network_id = %s AND address = ANY(%s) AND moniker IS NOT NULL",
            (net_id, addrs),
        )
        moniker_map = {r["address"]: r["moniker"] for r in mon}

        # Latest indexed signed-flag per validator
        latest_sig = await db.fetch_all(
            """
            WITH latest AS (
              SELECT MAX(height) AS h FROM validator_signatures WHERE network_id = %s
            )
            SELECT vs.address, vs.signed
              FROM validator_signatures vs, latest
             WHERE vs.network_id = %s AND vs.height = latest.h
            """,
            (net_id, net_id),
        )
        last_map = {r["address"]: bool(r["signed"]) for r in latest_sig}

        sig = await db.fetch_all(
            """
            WITH latest AS (
              SELECT MAX(height) AS h FROM blocks WHERE network_id = %s
            )
            SELECT address,
                   COUNT(*) FILTER (WHERE signed) AS signed,
                   COUNT(*)                       AS checked
              FROM validator_signatures, latest
             WHERE network_id = %s
               AND height > latest.h - 200
             GROUP BY address
            """,
            (net_id, net_id),
        )
        sig_map = {r["address"]: r for r in sig}
        for v in snap["validators"]:
            v["moniker"] = moniker_map.get(v["address"])
            # Prefer the indexer's view over the live (often-empty) bit array.
            if v["address"] in last_map:
                v["signed_last"] = last_map[v["address"]]
            r = sig_map.get(v["address"])
            if r and int(r["checked"]) > 0:
                v["recent_signed"] = int(r["signed"])
                v["recent_checked"] = int(r["checked"])
                v["recent_pct"] = round(int(r["signed"]) / int(r["checked"]) * 100, 2)
            else:
                v["recent_signed"] = 0
                v["recent_checked"] = 0
                v["recent_pct"] = None
    snap["available"] = True
    return snap
