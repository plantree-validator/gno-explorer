"""Background block indexer.

One asyncio task per network. Tails the chain:
- inserts block rows, validator_signatures (from last_commit.precommits),
  txs (with tx_result metadata), and refreshes validator_set_snapshot.
- bounded initial backfill window (default: last 20k blocks) to keep
  cold-start finite — adjust with INDEXER_BACKFILL_BLOCKS env.
"""
from __future__ import annotations

import asyncio
import logging
import os
import signal
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from .amino import inspect_tx
from .config import Network, get_config
from .db import DB, build_and_open
from .formatters import b64_hex
from .rpc import GnoRPC, tx_hash_from_b64

log = logging.getLogger("gno-explorer.indexer")

BACKFILL_BLOCKS = int(os.environ.get("INDEXER_BACKFILL_BLOCKS", "20000"))
BATCH_SIZE = int(os.environ.get("INDEXER_BATCH_SIZE", "50"))
POLL_SECS = float(os.environ.get("INDEXER_POLL_SECS", "3"))
VALIDATOR_REFRESH_SECS = float(os.environ.get("INDEXER_VALIDATOR_REFRESH_SECS", "60"))
MONIKER_REFRESH_SECS = float(os.environ.get("INDEXER_MONIKER_REFRESH_SECS", "600"))
BALANCE_REFRESH_SECS = float(os.environ.get("INDEXER_BALANCE_REFRESH_SECS", "300"))
BALANCE_LIMIT = int(os.environ.get("INDEXER_BALANCE_LIMIT", "500"))
VALOPER_REALM = os.environ.get("VALOPER_REALM", "gno.land/r/gnops/valopers")

# Regex to extract "## <Moniker>" from the valopers Render() output.
import re as _re
_MONIKER_RE = _re.compile(r"^\s*Valoper's details:\s*\n+\s*##\s+(.+?)\s*$", _re.MULTILINE)


def _parse_time(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


@dataclass
class BlockFetched:
    height: int
    block_time: datetime
    num_txs: int
    proposer: str
    hash_hex: str
    raw_txs: List[str]
    precommits: List[Dict[str, Any]]
    deliver_tx: List[Dict[str, Any]]


async def _fetch_one(rpc: GnoRPC, height: int) -> Optional[BlockFetched]:
    try:
        block, br = await asyncio.gather(
            rpc.block(height), rpc.block_results(height),
        )
    except Exception as e:
        log.warning("fetch %s failed: %s", height, e)
        return None
    blk = block.get("block") or {}
    meta = block.get("block_meta") or {}
    header = blk.get("header", {})
    data = blk.get("data", {}) or {}
    lc = blk.get("last_commit") or {}
    precommits = lc.get("precommits") or []
    precommits = [p for p in precommits if p]  # drop null (missed)
    txs = data.get("txs") or []

    deliver = ((br.get("results") or {}).get("deliver_tx") or []) if br else []

    return BlockFetched(
        height=int(header.get("height") or height),
        block_time=_parse_time(header.get("time") or "1970-01-01T00:00:00Z"),
        num_txs=int(header.get("num_txs") or 0),
        proposer=header.get("proposer_address") or "",
        hash_hex=b64_hex(meta.get("block_id", {}).get("hash")),
        raw_txs=txs,
        precommits=precommits,
        deliver_tx=deliver,
    )


async def _write_batch(db: DB, net_id: str, validator_set: List[str], items: List[BlockFetched]) -> None:
    if not items:
        return
    block_rows: List[Tuple] = []
    sig_rows: List[Tuple] = []
    tx_rows: List[Tuple] = []
    daily: Dict[Tuple[str, Any], Tuple[int, int]] = {}  # (net, date) -> (blocks, txs)

    vs = set(validator_set)

    for b in items:
        block_rows.append((net_id, b.height, b.block_time, b.num_txs, b.proposer, b.hash_hex))
        day = b.block_time.date()
        blocks_n, txs_n = daily.get((net_id, day), (0, 0))
        daily[(net_id, day)] = (blocks_n + 1, txs_n + b.num_txs)

        signers = {p.get("validator_address") for p in b.precommits}
        signed_height = b.height - 1
        if signed_height >= 1 and vs:
            for addr in vs:
                sig_rows.append((net_id, signed_height, addr, addr in signers))

        for i, tx_b64 in enumerate(b.raw_txs):
            h_hex = tx_hash_from_b64(tx_b64)
            parsed = inspect_tx(tx_b64, h_hex)
            msg = parsed.messages[0] if parsed.messages else None
            caller = msg.caller if msg and msg.caller else None
            pkg = msg.pkg_path if msg and msg.pkg_path else None
            func = msg.func if msg and msg.func else None
            msg_type = msg.type_url if msg and msg.type_url else None

            dr = b.deliver_tx[i] if i < len(b.deliver_tx) else {}
            rb = (dr or {}).get("ResponseBase", {}) if isinstance(dr, dict) else {}
            success = rb.get("Error") is None
            try:
                gw = int((dr or {}).get("GasWanted") or 0)
                gu = int((dr or {}).get("GasUsed") or 0)
            except (TypeError, ValueError):
                gw, gu = 0, 0
            size = len(tx_b64) * 3 // 4
            args = list(msg.args) if msg and msg.args else None
            tx_rows.append((net_id, h_hex, b.height, i, caller, pkg, func, msg_type,
                            args, success, gw, gu, size, b.block_time))

    async with db.connection() as conn:
        async with conn.cursor() as cur:
            await cur.executemany(
                """
                INSERT INTO blocks (network_id, height, block_time, num_txs, proposer, hash)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (network_id, height) DO UPDATE
                  SET block_time = EXCLUDED.block_time,
                      num_txs    = EXCLUDED.num_txs,
                      proposer   = EXCLUDED.proposer,
                      hash       = EXCLUDED.hash
                """,
                block_rows,
            )
            if sig_rows:
                await cur.executemany(
                    """
                    INSERT INTO validator_signatures (network_id, height, address, signed)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT DO NOTHING
                    """,
                    sig_rows,
                )
            if tx_rows:
                await cur.executemany(
                    """
                    INSERT INTO txs (network_id, hash, height, idx, caller, pkg_path, func, msg_type,
                                     args, success, gas_wanted, gas_used, size_bytes, block_time)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (network_id, hash) DO NOTHING
                    """,
                    tx_rows,
                )
            for (nid, day), (nb, nt) in daily.items():
                await cur.execute(
                    """
                    INSERT INTO daily_stats (network_id, day, blocks, txs)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (network_id, day) DO UPDATE
                      SET blocks = daily_stats.blocks + EXCLUDED.blocks,
                          txs    = daily_stats.txs    + EXCLUDED.txs
                    """,
                    (nid, day, nb, nt),
                )
            highest = max(b.height for b in items)
            await cur.execute(
                """
                UPDATE network_state
                   SET indexed_height = GREATEST(indexed_height, %s),
                       updated_at = NOW()
                 WHERE network_id = %s
                """,
                (highest, net_id),
            )
        await conn.commit()


async def _refresh_validator_set(db: DB, rpc: GnoRPC, net_id: str) -> List[str]:
    try:
        data = await rpc.validators()
    except Exception as e:
        log.warning("[%s] validator refresh failed: %s", net_id, e)
        return []
    vals = data.get("validators") or []
    height = int(data.get("block_height") or 0)
    addrs = [v["address"] for v in vals]
    rows = [
        (
            net_id,
            v["address"],
            (v.get("pub_key") or {}).get("@type"),
            (v.get("pub_key") or {}).get("value"),
            int(v.get("voting_power") or 0),
            int(v.get("proposer_priority") or 0),
            height,
        )
        for v in vals
    ]
    async with db.connection() as conn:
        async with conn.cursor() as cur:
            # wipe snapshot for this net then re-fill — set membership changes
            await cur.execute("DELETE FROM validator_set_snapshot WHERE network_id = %s", (net_id,))
            await cur.executemany(
                """
                INSERT INTO validator_set_snapshot
                  (network_id, address, pub_key_type, pub_key_value,
                   voting_power, proposer_priority, height)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                rows,
            )
            for r in rows:
                await cur.execute(
                    """
                    INSERT INTO validators (network_id, address, pub_key_type, pub_key_value,
                                            voting_power, proposer_priority,
                                            first_seen_height, last_seen_height, updated_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW())
                    ON CONFLICT (network_id, address) DO UPDATE
                      SET pub_key_type     = EXCLUDED.pub_key_type,
                          pub_key_value    = EXCLUDED.pub_key_value,
                          voting_power     = EXCLUDED.voting_power,
                          proposer_priority = EXCLUDED.proposer_priority,
                          last_seen_height = GREATEST(validators.last_seen_height, EXCLUDED.last_seen_height),
                          updated_at       = NOW()
                    """,
                    r + (r[6],),  # first_seen_height = height on first insert
                )
        await conn.commit()
    return addrs


async def _refresh_monikers(db: DB, rpc: GnoRPC, net_id: str) -> None:
    """For each known validator in this network, try to fetch a moniker/desc
    from the valopers realm. Absent profiles are tolerated quietly."""
    rows = await db.fetch_all(
        "SELECT address FROM validators WHERE network_id = %s", (net_id,),
    )
    if not rows:
        return

    async def _one(addr: str):
        try:
            out = await rpc.vm_render(VALOPER_REALM, addr)
        except Exception:
            return addr, None, None
        if not out or "unknown address" in out[:80]:
            return addr, None, None
        m = _MONIKER_RE.search(out)
        moniker = m.group(1).strip() if m else None
        return addr, moniker, out

    results = await asyncio.gather(*(_one(r["address"]) for r in rows))
    async with db.connection() as conn:
        async with conn.cursor() as cur:
            for addr, moniker, desc in results:
                if moniker is None and desc is None:
                    continue
                await cur.execute(
                    """
                    UPDATE validators
                       SET moniker = %s,
                           description = %s,
                           moniker_updated_at = NOW()
                     WHERE network_id = %s AND address = %s
                    """,
                    (moniker, desc, net_id, addr),
                )
                await cur.execute(
                    "UPDATE validator_set_snapshot SET moniker = %s WHERE network_id = %s AND address = %s",
                    (moniker, net_id, addr),
                )
        await conn.commit()
    hits = sum(1 for _, m, _ in results if m)
    log.info("[%s] refreshed %d monikers (%d validators)", net_id, hits, len(results))


_UGNOT_RE = __import__("re").compile(r"(-?\d+)ugnot")


async def _harvest_addresses(rpc: GnoRPC) -> set:
    """Pull addresses from on-chain sources beyond the validators table:
    GovDAO memberstore + valoper registry. Returns a flat set."""
    out: set = set()
    import re as _re
    addr_re = _re.compile(r"\bg1[0-9a-z]{30,48}\b")
    for realm, path in (
        ("gno.land/r/gov/dao/v3/memberstore", "members"),
        ("gno.land/r/gnops/valopers", ""),
    ):
        try:
            md = await rpc.vm_render(realm, path)
        except Exception:
            continue
        for a in addr_re.findall(md or ""):
            out.add(a)
    return out


async def _refresh_balances(db: DB, rpc: GnoRPC, net_id: str) -> None:
    """Query bank/balances for interesting addresses and upsert into
    the balances table. `Interesting` = validators ∪ recent tx callers
    ∪ GovDAO members ∪ valoper profile owners. Bounded by BALANCE_LIMIT."""
    seen: set = set()
    rows = await db.fetch_all(
        """
        (SELECT address FROM validators WHERE network_id = %s)
        UNION
        (SELECT caller AS address FROM txs
           WHERE network_id = %s AND caller IS NOT NULL
           GROUP BY caller
           ORDER BY MAX(height) DESC
           LIMIT %s)
        """,
        (net_id, net_id, BALANCE_LIMIT),
    )
    for r in rows:
        seen.add(r["address"])
    # Add addresses pulled from governance / valoper renders.
    try:
        seen |= await _harvest_addresses(rpc)
    except Exception as e:
        log.warning("[%s] harvest failed: %s", net_id, e)
    if not seen:
        return
    addresses = list(seen)[:BALANCE_LIMIT]

    async def _one(addr: str):
        try:
            raw = await rpc.balances(addr)
        except Exception:
            return addr, 0, ""
        ugnot = 0
        if raw:
            m = _UGNOT_RE.search(raw)
            if m:
                try:
                    ugnot = int(m.group(1))
                except ValueError:
                    ugnot = 0
        return addr, ugnot, raw

    results = await asyncio.gather(*(_one(a) for a in addresses))
    async with db.connection() as conn:
        async with conn.cursor() as cur:
            await cur.executemany(
                """
                INSERT INTO balances (network_id, address, ugnot, raw, updated_at)
                VALUES (%s, %s, %s, %s, NOW())
                ON CONFLICT (network_id, address) DO UPDATE
                  SET ugnot = EXCLUDED.ugnot,
                      raw = EXCLUDED.raw,
                      updated_at = NOW()
                """,
                [(net_id, a, u, r) for a, u, r in results],
            )
        await conn.commit()
    log.info("[%s] refreshed balances for %d addresses", net_id, len(results))


async def _run_network(db: DB, net: Network) -> None:
    rpc = GnoRPC(net)
    await db.seed_network(net.id, net.chain_id)
    log.info("[%s] indexer starting (backfill=%s, batch=%s)", net.id, BACKFILL_BLOCKS, BATCH_SIZE)

    validator_set: List[str] = []
    validator_refresh_at: float = 0
    moniker_refresh_at: float = 0
    balance_refresh_at: float = 0

    try:
        while True:
            loop = asyncio.get_running_loop()
            now = loop.time()
            if now >= validator_refresh_at:
                validator_set = await _refresh_validator_set(db, rpc, net.id)
                validator_refresh_at = now + VALIDATOR_REFRESH_SECS

            if now >= moniker_refresh_at:
                try:
                    await _refresh_monikers(db, rpc, net.id)
                except Exception as e:
                    log.warning("[%s] moniker refresh failed: %s", net.id, e)
                moniker_refresh_at = now + MONIKER_REFRESH_SECS

            if now >= balance_refresh_at:
                try:
                    await _refresh_balances(db, rpc, net.id)
                except Exception as e:
                    log.warning("[%s] balance refresh failed: %s", net.id, e)
                balance_refresh_at = now + BALANCE_REFRESH_SECS

            try:
                tip = await rpc.latest_height()
            except Exception as e:
                log.warning("[%s] status failed: %s", net.id, e)
                await asyncio.sleep(POLL_SECS)
                continue

            row = await db.fetch_one(
                "SELECT indexed_height FROM network_state WHERE network_id = %s",
                (net.id,),
            )
            indexed = int(row["indexed_height"]) if row else 0
            if indexed == 0 and tip > BACKFILL_BLOCKS:
                indexed = tip - BACKFILL_BLOCKS

            await db.execute(
                "UPDATE network_state SET tip_height = %s, updated_at = NOW() WHERE network_id = %s",
                (tip, net.id),
            )

            if indexed >= tip:
                await asyncio.sleep(POLL_SECS)
                continue

            lo = indexed + 1
            hi = min(indexed + BATCH_SIZE, tip)
            fetched = await asyncio.gather(*(_fetch_one(rpc, h) for h in range(lo, hi + 1)))
            items = [f for f in fetched if f is not None]
            if items:
                await _write_batch(db, net.id, validator_set, items)
                log.info("[%s] wrote blocks %s..%s (%d) tip=%s", net.id, lo, hi, len(items), tip)
            else:
                log.warning("[%s] batch %s..%s empty", net.id, lo, hi)
                await db.execute(
                    "UPDATE network_state SET indexed_height = GREATEST(indexed_height, %s) WHERE network_id = %s",
                    (hi, net.id),
                )
    finally:
        await rpc.aclose()


async def main() -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    cfg = get_config()
    db = await build_and_open(min_size=2, max_size=max(4, len(cfg.networks) * 2))
    await db.migrate()

    stop = asyncio.Event()

    def _sig(*_):
        stop.set()

    loop = asyncio.get_running_loop()
    for s in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(s, _sig)

    tasks = [asyncio.create_task(_run_network(db, n), name=f"idx-{n.id}") for n in cfg.networks]
    done, pending = await asyncio.wait(
        tasks + [asyncio.create_task(stop.wait(), name="stop")],
        return_when=asyncio.FIRST_COMPLETED,
    )
    for t in pending:
        t.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    await db.close()


if __name__ == "__main__":
    asyncio.run(main())
