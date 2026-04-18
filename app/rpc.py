"""Async client for a Gno.land (tm2/CometBFT) JSON-RPC endpoint.

Only uses documented endpoints listed in `tm2/pkg/bft/rpc/core/routes.go`.
Note: there is no `tx_search` on gnoland, so "recent transactions" is
implemented by scanning blocks backwards from the tip.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import httpx
from cachetools import TTLCache

from .config import Network


class RPCError(RuntimeError):
    def __init__(self, message: str, code: int | None = None, data: Any = None):
        super().__init__(message)
        self.code = code
        self.data = data


def b64_to_hex(s: Optional[str]) -> str:
    if not s:
        return ""
    try:
        return base64.b64decode(s).hex().upper()
    except Exception:
        return s


def decode_b64(s: Optional[str]) -> bytes:
    if not s:
        return b""
    try:
        return base64.b64decode(s)
    except Exception:
        return b""


def decode_b64_str(s: Optional[str]) -> str:
    try:
        return decode_b64(s).decode("utf-8", errors="replace")
    except Exception:
        return ""


def tx_hash_from_b64(tx_b64: str) -> str:
    """The canonical tm2 tx hash is sha256 of the base64-decoded tx bytes."""
    raw = decode_b64(tx_b64)
    return hashlib.sha256(raw).hexdigest().upper()


@dataclass
class TxRef:
    height: int
    index: int
    hash_hex: str
    raw_b64: str


class GnoRPC:
    """Thin async wrapper around a gno tm2 JSON-RPC node.

    Results are returned as the `result` portion of the JSON-RPC response.
    A small in-process TTL cache is used for idempotent reads.
    """

    def __init__(self, network: Network, timeout: float = 10.0):
        self.network = network
        self._client = httpx.AsyncClient(
            base_url=network.rpc_url,
            timeout=timeout,
            headers={"User-Agent": "gno-explorer/0.1"},
        )
        # key -> (expiry, value)
        self._cache: TTLCache = TTLCache(maxsize=512, ttl=5)
        self._long_cache: TTLCache = TTLCache(maxsize=2048, ttl=600)
        self._lock = asyncio.Lock()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _get(self, path: str, params: Dict[str, Any] | None = None) -> Dict[str, Any]:
        r = await self._client.get(path, params=params)
        r.raise_for_status()
        js = r.json()
        if "error" in js and js["error"]:
            err = js["error"]
            raise RPCError(err.get("message") or "rpc error", err.get("code"), err.get("data"))
        return js.get("result", {})

    async def _cached(self, key: str, coro_factory, *, long: bool = False):
        cache = self._long_cache if long else self._cache
        if key in cache:
            return cache[key]
        async with self._lock:
            if key in cache:
                return cache[key]
            val = await coro_factory()
            cache[key] = val
            return val

    # ---------- direct RPC methods ----------
    async def status(self) -> Dict[str, Any]:
        return await self._cached("status", lambda: self._get("/status"))

    async def abci_info(self) -> Dict[str, Any]:
        return await self._cached("abci_info", lambda: self._get("/abci_info"))

    async def net_info(self) -> Dict[str, Any]:
        return await self._cached("net_info", lambda: self._get("/net_info"))

    async def genesis(self) -> Dict[str, Any]:
        return await self._cached("genesis", lambda: self._get("/genesis"), long=True)

    async def consensus_state(self) -> Dict[str, Any]:
        return await self._get("/consensus_state")

    async def dump_consensus_state(self) -> Dict[str, Any]:
        return await self._get("/dump_consensus_state")

    async def consensus_params(self, height: Optional[int] = None) -> Dict[str, Any]:
        params = {"height": str(height)} if height else None
        key = f"consensus_params:{height or 'latest'}"
        return await self._cached(key, lambda: self._get("/consensus_params", params=params), long=True)

    async def unconfirmed_txs(self, limit: int = 100) -> Dict[str, Any]:
        return await self._get("/unconfirmed_txs", params={"limit": str(limit)})

    async def validators(self, height: Optional[int] = None) -> Dict[str, Any]:
        params = {"height": str(height)} if height else None
        key = f"validators:{height or 'latest'}"
        return await self._cached(key, lambda: self._get("/validators", params=params))

    async def block(self, height: int) -> Dict[str, Any]:
        return await self._cached(
            f"block:{height}",
            lambda: self._get("/block", params={"height": str(height)}),
            long=True,
        )

    async def block_results(self, height: int) -> Dict[str, Any]:
        return await self._cached(
            f"block_results:{height}",
            lambda: self._get("/block_results", params={"height": str(height)}),
            long=True,
        )

    async def blockchain(self, min_height: int, max_height: int) -> Dict[str, Any]:
        return await self._cached(
            f"blockchain:{min_height}:{max_height}",
            lambda: self._get(
                "/blockchain",
                params={"minHeight": str(min_height), "maxHeight": str(max_height)},
            ),
        )

    async def tx(self, tx_hash_hex: str) -> Dict[str, Any]:
        # tm2's /tx expects hash as 0x<hex>
        h = tx_hash_hex.lower().removeprefix("0x")
        return await self._cached(
            f"tx:{h}",
            lambda: self._get("/tx", params={"hash": f"0x{h}"}),
            long=True,
        )

    async def abci_query(
        self, path: str, data: bytes = b"", height: int = 0, prove: bool = False
    ) -> Dict[str, Any]:
        # tm2 expects the path to be a quoted string and data to be 0x<hex>
        params = {
            "path": f'"{path}"',
            "data": "0x" + data.hex(),
            "height": str(height),
            "prove": "true" if prove else "false",
        }
        res = await self._get("/abci_query", params=params)
        return res.get("response", {})

    # ---------- high-level helpers ----------
    async def latest_height(self) -> int:
        s = await self.status()
        return int(s["sync_info"]["latest_block_height"])

    async def account(self, address: str) -> Optional[Dict[str, Any]]:
        resp = await self.abci_query(f"auth/accounts/{address}")
        data_b64 = resp.get("ResponseBase", {}).get("Data")
        raw = decode_b64_str(data_b64)
        if not raw or raw.strip() in ("null", ""):
            return None
        try:
            return json.loads(raw)
        except Exception:
            return {"raw": raw}

    async def balances(self, address: str) -> str:
        resp = await self.abci_query(f"bank/balances/{address}")
        return decode_b64_str(resp.get("ResponseBase", {}).get("Data")).strip('"')

    async def vm_render(self, pkg_path: str, render_path: str = "") -> str:
        resp = await self.abci_query("vm/qrender", f"{pkg_path}:{render_path}".encode())
        if resp.get("ResponseBase", {}).get("Error"):
            return ""
        return decode_b64_str(resp.get("ResponseBase", {}).get("Data"))

    async def vm_funcs(self, pkg_path: str) -> List[Dict[str, Any]]:
        resp = await self.abci_query("vm/qfuncs", pkg_path.encode())
        raw = decode_b64_str(resp.get("ResponseBase", {}).get("Data"))
        if not raw:
            return []
        try:
            return json.loads(raw) or []
        except Exception:
            return []

    async def vm_file(self, path: str) -> str:
        resp = await self.abci_query("vm/qfile", path.encode())
        if resp.get("ResponseBase", {}).get("Error"):
            return ""
        return decode_b64_str(resp.get("ResponseBase", {}).get("Data"))

    async def vm_eval(self, expr: str) -> str:
        """Evaluate a Gno expression (e.g. `gno.land/r/sys/users.ResolveName("x")`)
        and return the raw text result. Empty on error."""
        resp = await self.abci_query("vm/qeval", expr.encode())
        if resp.get("ResponseBase", {}).get("Error"):
            return ""
        return decode_b64_str(resp.get("ResponseBase", {}).get("Data"))

    async def vm_paths(self, prefix: str = "") -> List[str]:
        resp = await self.abci_query("vm/qpaths", prefix.encode())
        raw = decode_b64_str(resp.get("ResponseBase", {}).get("Data"))
        return [line for line in raw.splitlines() if line]

    async def vm_storage(self, pkg_path: str) -> Optional[Dict[str, Any]]:
        resp = await self.abci_query("vm/qstorage", pkg_path.encode())
        raw = decode_b64_str(resp.get("ResponseBase", {}).get("Data"))
        if not raw:
            return None
        try:
            return json.loads(raw)
        except Exception:
            return {"raw": raw}

    async def gas_price(self) -> Optional[Dict[str, Any]]:
        resp = await self.abci_query("auth/gasprice")
        raw = decode_b64_str(resp.get("ResponseBase", {}).get("Data"))
        if not raw:
            return None
        try:
            return json.loads(raw)
        except Exception:
            return {"raw": raw}

    # ---------- tx scanning (no tx_search in gnoland) ----------
    async def recent_txs(
        self,
        limit: int = 25,
        max_scan_blocks: int = 400,
        fanout: int = 8,
    ) -> List[TxRef]:
        """Walk blocks backwards from tip until we gather `limit` txs or run out.

        `fanout` bounds the number of concurrent /block fetches to avoid
        hammering the upstream RPC when many empty blocks are scanned.
        """
        tip = await self.latest_height()
        out: List[TxRef] = []
        lo = max(1, tip - max_scan_blocks + 1)
        cursor = tip
        sem = asyncio.Semaphore(max(1, fanout))

        async def _bounded_block(h: int):
            async with sem:
                return await self.block(h)

        while cursor >= lo and len(out) < limit:
            hi = cursor
            lo_chunk = max(lo, cursor - 19)
            chain = await self.blockchain(lo_chunk, hi)
            metas = chain.get("block_metas", []) or []
            metas.sort(key=lambda m: int(m["header"]["height"]), reverse=True)
            to_fetch = [int(m["header"]["height"]) for m in metas if int(m["header"]["num_txs"]) > 0]
            if to_fetch:
                blocks = await asyncio.gather(*(_bounded_block(h) for h in to_fetch))
                for blk in blocks:
                    h = int(blk["block"]["header"]["height"])
                    txs = blk["block"]["data"].get("txs") or []
                    for idx, tx_b64 in enumerate(txs):
                        out.append(
                            TxRef(
                                height=h,
                                index=idx,
                                hash_hex=tx_hash_from_b64(tx_b64),
                                raw_b64=tx_b64,
                            )
                        )
                        if len(out) >= limit:
                            return out
            cursor = lo_chunk - 1
        return out
