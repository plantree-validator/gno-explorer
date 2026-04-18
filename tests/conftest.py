from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sys
from pathlib import Path

import pytest
import respx
from fastapi.testclient import TestClient
from httpx import Response

# Force RPC-only mode — app lifespan skips DB init entirely.
os.environ["DISABLE_DB"] = "1"

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

os.environ.setdefault("CONFIG_PATH", str(REPO / "config" / "networks.yaml"))


def _b64(s: bytes | str) -> str:
    if isinstance(s, str):
        s = s.encode()
    return base64.b64encode(s).decode()


def _uvarint(n: int) -> bytes:
    out = bytearray()
    while True:
        lo = n & 0x7F
        n >>= 7
        if n:
            out.append(lo | 0x80)
        else:
            out.append(lo)
            return bytes(out)


def _tag(field_num: int, wire: int) -> bytes:
    return _uvarint((field_num << 3) | wire)


def _ld(body: bytes) -> bytes:
    return _uvarint(len(body)) + body


def _make_tx_bytes(caller: str, pkg_path: str, func: str, args: list[str]) -> bytes:
    """Produce a real amino-encoded StdTx carrying one vm.MsgCall."""
    from app.amino import _name_prefix
    body = b""
    body += _tag(1, 2) + _ld(caller.encode())   # caller (bech32 string)
    body += _tag(4, 2) + _ld(pkg_path.encode()) # pkg_path
    body += _tag(5, 2) + _ld(func.encode())     # func
    for a in args:
        body += _tag(6, 2) + _ld(a.encode())    # args repeated

    msg = _name_prefix("/vm.m_call") + body
    tx = _tag(1, 2) + _ld(msg)                  # StdTx.msgs[0]
    tx += _tag(4, 2) + _ld(b"")                 # StdTx.memo = ""
    return tx


def _rpc_ok(result: dict) -> Response:
    return Response(200, json={"jsonrpc": "2.0", "id": "", "result": result})


def _rpc_err(msg: str, code: int = -32603) -> Response:
    return Response(200, json={"jsonrpc": "2.0", "id": "", "error": {"code": code, "message": msg}})


LATEST_HEIGHT = 1000
TX_RAW = _make_tx_bytes("g1pdg6ugp4r8r9km4kqxfz7e7qvn9ssq3fv2yn5x", "gno.land/r/demo/boards", "CreateBoard", ["hello"])
TX_B64 = _b64(TX_RAW)
TX_HASH = hashlib.sha256(TX_RAW).hexdigest().upper()


def _fake_status():
    return {
        "node_info": {"network": "gnoland1", "version": "v1.0.0-rc.0"},
        "sync_info": {
            "latest_block_height": str(LATEST_HEIGHT),
            "latest_block_time": "2026-04-17T09:00:00Z",
            "latest_app_hash": _b64(b"appappappappapp"),
            "catching_up": False,
        },
        "validator_info": {"address": "g1pdg6ugp4r8r9km4kqxfz7e7qvn9ssq3fv2yn5x"},
    }


def _fake_net_info():
    return {"n_peers": "4", "peers": []}


def _fake_abci_info():
    return {"response": {"ResponseBase": {"Data": _b64(b"gnoland")}, "LastBlockHeight": str(LATEST_HEIGHT)}}


def _fake_validators():
    return {
        "block_height": str(LATEST_HEIGHT),
        "validators": [
            {
                "address": "g1pdg6ugp4r8r9km4kqxfz7e7qvn9ssq3fv2yn5x",
                "pub_key": {"@type": "/tm.PubKeyEd25519", "value": "AAAA"},
                "voting_power": "10",
                "proposer_priority": "-1",
            },
            {
                "address": "g10j90aqjv6uju3dksq8m08s6u47x59glkdxqzm2",
                "pub_key": {"@type": "/tm.PubKeyEd25519", "value": "BBBB"},
                "voting_power": "5",
                "proposer_priority": "2",
            },
        ],
    }


def _fake_block(height: int):
    num_txs = 1 if height == LATEST_HEIGHT - 1 else 0
    txs = [TX_B64] if num_txs else None
    return {
        "block_meta": {
            "block_id": {"hash": _b64(b"blockhash-" + str(height).encode()), "parts": {"total": "1", "hash": _b64(b"parthash")}},
            "header": {
                "chain_id": "gnoland1",
                "height": str(height),
                "time": "2026-04-17T09:00:00Z",
                "num_txs": str(num_txs),
                "total_txs": str(num_txs),
                "proposer_address": "g1pdg6ugp4r8r9km4kqxfz7e7qvn9ssq3fv2yn5x",
                "validators_hash": _b64(b"vh"),
                "app_hash": _b64(b"ah"),
                "last_block_id": {"hash": _b64(b"prev"), "parts": {"total": "1", "hash": _b64(b"ph")}},
                "consensus_hash": _b64(b"ch"),
            },
        },
        "block": {
            "header": {
                "chain_id": "gnoland1",
                "height": str(height),
                "time": "2026-04-17T09:00:00Z",
                "num_txs": str(num_txs),
                "total_txs": str(num_txs),
                "proposer_address": "g1pdg6ugp4r8r9km4kqxfz7e7qvn9ssq3fv2yn5x",
                "validators_hash": _b64(b"vh"),
                "app_hash": _b64(b"ah"),
                "last_block_id": {"hash": _b64(b"prev"), "parts": {"total": "1", "hash": _b64(b"ph")}},
                "consensus_hash": _b64(b"ch"),
            },
            "data": {"txs": txs},
        },
    }


def _fake_block_results(height: int):
    if height == LATEST_HEIGHT - 1:
        return {
            "height": str(height),
            "results": {
                "deliver_tx": [{"ResponseBase": {"Error": None, "Log": "ok"}, "GasWanted": "100000", "GasUsed": "55000"}],
                "begin_block": {"ResponseBase": {}},
                "end_block": {"ResponseBase": {}},
            },
        }
    return {"height": str(height), "results": {"deliver_tx": None, "begin_block": {"ResponseBase": {}}, "end_block": {"ResponseBase": {}}}}


def _fake_blockchain(lo: int, hi: int):
    metas = [_fake_block(h)["block_meta"] for h in range(hi, lo - 1, -1)]
    return {"last_height": str(LATEST_HEIGHT), "block_metas": metas}


def _fake_tx(hash_hex: str):
    return {
        "hash": hash_hex,
        "height": str(LATEST_HEIGHT - 1),
        "index": 0,
        "tx": TX_B64,
        "tx_result": {
            "ResponseBase": {"Error": None, "Log": "ok", "Events": [{"type": "storage", "attrs": []}]},
            "GasWanted": "100000",
            "GasUsed": "55000",
        },
    }


def _fake_abci_query(path: str, data_hex: str):
    data = bytes.fromhex(data_hex) if data_hex else b""
    data_s = data.decode("utf-8", errors="replace")
    if path == "auth/accounts/g1pdg6ugp4r8r9km4kqxfz7e7qvn9ssq3fv2yn5x":
        body = {"BaseAccount": {"address": "g1pdg6ugp4r8r9km4kqxfz7e7qvn9ssq3fv2yn5x", "coins": "1000000ugnot", "sequence": "0", "account_number": "1"}}
        return {"response": {"ResponseBase": {"Data": _b64(json.dumps(body).encode())}, "Height": "0"}}
    if path == "bank/balances/g1pdg6ugp4r8r9km4kqxfz7e7qvn9ssq3fv2yn5x":
        return {"response": {"ResponseBase": {"Data": _b64(b'"1000000ugnot"')}, "Height": "0"}}
    if path == "vm/qeval" and data_s.startswith("gno.land/r/sys/users.ResolveName"):
        # Map usernames to fake resolved addresses for the fixture.
        table = {
            "onbloc": "g12vx7dn3dqq89mz550zwunvg4qw6epq73d9csay",
            "berty000": "g1beeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
        }
        name = ""
        import re as _re
        m = _re.search(r'ResolveName\("([^"]+)"\)', data_s)
        if m:
            name = m.group(1)
        addr = table.get(name, "")
        payload = (
            f'(&(struct{{("{addr}" .uverse.address),("{name}" string),(false bool)}} '
            f'gno.land/r/sys/users.UserData) *gno.land/r/sys/users.UserData)'
            if addr else "(nil *gno.land/r/sys/users.UserData)"
        )
        return {"response": {"ResponseBase": {"Data": _b64(payload.encode())}, "Height": "0"}}
    if path == "vm/qrender" and data_s == "gno.land/r/gov/dao/v3/memberstore:members":
        md = (
            "# Memberstore Govdao v3\n\n"
            "| Tier | Address |\n| --- | --- |\n"
            "| ![T1](d) T1 | g1manfred47kzduec920z88wfr64ylksmdcedlf5 |\n"
            "| ![T2](d) T2 | g1pdg6ugp4r8r9km4kqxfz7e7qvn9ssq3fv2yn5x |\n"
        )
        return {"response": {"ResponseBase": {"Data": _b64(md.encode())}, "Height": "0"}}
    if path == "vm/qrender" and data_s == "gno.land/r/gov/dao:":
        md = (
            "# GovDAO\n\n## Proposals\n"
            "### [Prop #2 - Test proposal two](/r/gov/dao:2)\n"
            "Author: g1pdg6ugp4r8r9km4kqxfz7e7qvn9ssq3fv2yn5x\n\n"
            "Status: ACTIVE\n\n---\n\n"
            "### [Prop #1 - Hello world](/r/gov/dao:1)\n"
            "Author: g1manfred47kzduec920z88wfr64ylksmdcedlf5\n\n"
            "Status: ACCEPTED\n\n"
        )
        return {"response": {"ResponseBase": {"Data": _b64(md.encode())}, "Height": "0"}}
    if path == "vm/qrender" and data_s == "gno.land/r/gov/dao:1":
        md = (
            "## Prop #1 - Hello world\n"
            "Author: g1manfred47kzduec920z88wfr64ylksmdcedlf5\n\n"
            "Proposal body text here.\n\n"
            "---\n\n### Stats\n"
            "- **PROPOSAL HAS BEEN ACCEPTED**\n"
            "- Tiers eligible to vote: T1, T2, T3\n"
            "- YES PERCENT: 80%\n- NO PERCENT: 20%\n\n"
            "[Detailed voting list](/r/gov/dao:1/votes)\n"
        )
        return {"response": {"ResponseBase": {"Data": _b64(md.encode())}, "Height": "0"}}
    if path == "vm/qrender" and data_s == "gno.land/r/gov/dao:1/votes":
        md = (
            "# Proposal #1 - Vote List\n\n"
            "YES from T1 (VPPM 3):\n"
            "- g1manfred47kzduec920z88wfr64ylksmdcedlf5\n"
            "- [@onbloc](/u/onbloc)\n\n"
            "NO from T1 (VPPM 3):\n- g1pdg6ugp4r8r9km4kqxfz7e7qvn9ssq3fv2yn5x\n"
        )
        return {"response": {"ResponseBase": {"Data": _b64(md.encode())}, "Height": "0"}}
    if path == "vm/qpaths":
        if data_s == "gno.land/r":
            return {"response": {"ResponseBase": {"Data": _b64(b"gno.land/r/demo/boards\ngno.land/r/demo/hello")}, "Height": "0"}}
        if data_s.startswith("@g1"):
            return {"response": {"ResponseBase": {"Data": _b64(b"")}, "Height": "0"}}
        return {"response": {"ResponseBase": {"Data": _b64(b"")}, "Height": "0"}}
    if path == "vm/qrender":
        return {"response": {"ResponseBase": {"Data": _b64(b"# Demo realm\n\nHello from tests.")}, "Height": "0"}}
    if path == "vm/qfuncs":
        return {"response": {"ResponseBase": {"Data": _b64(b'[{"FuncName":"Hello","Params":null,"Results":[{"Name":"","Type":"string"}]}]')}, "Height": "0"}}
    if path == "vm/qfile":
        return {"response": {"ResponseBase": {"Data": _b64(b"readme.md\nmain.gno")}, "Height": "0"}}
    if path == "vm/qstorage":
        return {"response": {"ResponseBase": {"Data": _b64(b'{"Bytes":128}')}, "Height": "0"}}
    return {"response": {"ResponseBase": {"Data": _b64(b"null")}, "Height": "0"}}


@pytest.fixture
def mock_rpc():
    with respx.mock(base_url="https://rpc.gno.land", assert_all_called=False) as m:
        m.get("/status").mock(return_value=_rpc_ok(_fake_status()))
        m.get("/net_info").mock(return_value=_rpc_ok(_fake_net_info()))
        m.get("/abci_info").mock(return_value=_rpc_ok(_fake_abci_info()))
        m.get("/validators").mock(return_value=_rpc_ok(_fake_validators()))

        def _block_handler(request):
            h = int(request.url.params.get("height"))
            return _rpc_ok(_fake_block(h))
        m.get("/block").mock(side_effect=_block_handler)

        def _block_results_handler(request):
            h = int(request.url.params.get("height"))
            return _rpc_ok(_fake_block_results(h))
        m.get("/block_results").mock(side_effect=_block_results_handler)

        def _blockchain_handler(request):
            lo = int(request.url.params.get("minHeight"))
            hi = int(request.url.params.get("maxHeight"))
            return _rpc_ok(_fake_blockchain(lo, hi))
        m.get("/blockchain").mock(side_effect=_blockchain_handler)

        def _tx_handler(request):
            h = request.url.params.get("hash", "").removeprefix("0x")
            return _rpc_ok(_fake_tx(h.upper()))
        m.get("/tx").mock(side_effect=_tx_handler)

        def _abci_query_handler(request):
            path = request.url.params.get("path", "").strip('"')
            data_hex = request.url.params.get("data", "").removeprefix("0x")
            return _rpc_ok(_fake_abci_query(path, data_hex))
        m.get("/abci_query").mock(side_effect=_abci_query_handler)

        yield m


@pytest.fixture
def client(mock_rpc):
    # Reset config cache and import app fresh
    from app import config as app_config
    app_config.get_config.cache_clear()
    from app.main import app
    with TestClient(app) as c:
        yield c


@pytest.fixture
def tx_hash():
    return TX_HASH
