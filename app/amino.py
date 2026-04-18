"""Lightweight amino wire-format decoder for gno.land transactions.

This is a pragmatic, **schema-driven** decoder rather than a general amino
implementation. It understands:

  StdTx = { msgs: []Msg, fee: StdFee, signatures: []StdSignature, memo: string }

and the following Msg types:

  vm.MsgCall       (/vm.m_call)       — caller, send, max_deposit, pkg_path, func, args
  vm.MsgRun        (/vm.m_run)        — caller, send, max_deposit, package
  vm.MsgAddPackage (/vm.m_addpkg)     — creator, package, send, max_deposit
  bank.MsgSend     (/bank.MsgSend)    — from, to, amount

For any other msg type, we return the raw 4-byte disambiguator prefix and a
flat list of extracted strings; the UI treats that as "unknown message".

The wire format follows standard proto3-style tags: `(field_num<<3) | wire`,
where wire = 0 (varint), 2 (length-delimited), etc. Interface fields (like
Msg) are length-delimited bodies whose first 4 bytes are an amino
disambiguator/prefix derived from sha256(type_name); the prefix is used here
to recognise the concrete type.
"""
from __future__ import annotations

import base64
import hashlib
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


# ---------- amino type-prefix computation --------------------------------

def _name_prefix(name: str) -> bytes:
    """Replicates tm2 amino NameToDisfix() to get the 4-byte prefix.

    Algorithm (paraphrased from tm2/pkg/amino/disfix.go):
      - bz = sha256(name)
      - strip leading 0x00 bytes from bz
      - take 3 disambiguator bytes, each time stripping any leading 0x00
        bytes that follow
      - take 4 prefix bytes by the same process
    """
    bz = list(hashlib.sha256(name.encode()).digest())
    while bz and bz[0] == 0:
        bz.pop(0)
    # disamb (3 bytes)
    for _ in range(3):
        if not bz:
            return b""
        bz.pop(0)
        while bz and bz[0] == 0:
            bz.pop(0)
    # prefix (4 bytes)
    out: List[int] = []
    for _ in range(4):
        if not bz:
            break
        out.append(bz.pop(0))
        while bz and bz[0] == 0:
            bz.pop(0)
    return bytes(out)


KNOWN_MSG_TYPES: List[str] = [
    "/vm.m_call",
    "/vm.m_addpkg",
    "/vm.m_run",
    "/vm.m_noop",
    "/bank.MsgSend",
]

# Compute prefix -> type name at import time.
PREFIX_TO_NAME: Dict[bytes, str] = {_name_prefix(n): n for n in KNOWN_MSG_TYPES}


# ---------- low-level varint / wire reader ---------------------------------

class _BR:
    __slots__ = ("b", "i")

    def __init__(self, b: bytes):
        self.b = b
        self.i = 0

    def eof(self) -> bool:
        return self.i >= len(self.b)

    def uvarint(self) -> int:
        shift = 0
        val = 0
        while True:
            if self.eof():
                raise ValueError("truncated varint")
            c = self.b[self.i]
            self.i += 1
            val |= (c & 0x7F) << shift
            if not (c & 0x80):
                return val
            shift += 7
            if shift > 63:
                raise ValueError("varint too big")

    def length_delim(self) -> bytes:
        n = self.uvarint()
        if self.i + n > len(self.b):
            raise ValueError("length-delimited overflow")
        out = self.b[self.i : self.i + n]
        self.i += n
        return out

    def skip(self, wire: int) -> None:
        if wire == 0:
            self.uvarint()
        elif wire == 2:
            self.length_delim()
        elif wire == 1:
            self.i += 8
        elif wire == 5:
            self.i += 4
        else:
            raise ValueError(f"unknown wire type {wire}")


def _read_fields(buf: bytes) -> Dict[int, List[bytes]]:
    """Read a struct body into field_num -> list of length-delimited bodies
    (or raw wire bytes for non-length-delim types)."""
    r = _BR(buf)
    out: Dict[int, List[bytes]] = {}
    while not r.eof():
        tag = r.uvarint()
        field_num, wire = tag >> 3, tag & 0x07
        if wire == 2:
            v = r.length_delim()
        elif wire == 0:
            v = r.uvarint().to_bytes(8, "little", signed=False)
        elif wire == 1:
            v = r.b[r.i : r.i + 8]; r.i += 8
        elif wire == 5:
            v = r.b[r.i : r.i + 4]; r.i += 4
        else:
            raise ValueError(f"unknown wire {wire}")
        out.setdefault(field_num, []).append(v)
    return out


def _s(bs: bytes) -> str:
    try:
        return bs.decode("utf-8")
    except Exception:
        return bs.hex()


# ---------- schema-level decoders -----------------------------------------

@dataclass
class Coin:
    denom: str = ""
    amount: str = ""

    def as_str(self) -> str:
        if not self.denom and not self.amount:
            return ""
        return f"{self.amount}{self.denom}"


def _decode_coin(buf: bytes) -> Coin:
    f = _read_fields(buf)
    return Coin(
        denom=_s(f.get(1, [b""])[0]),
        amount=_s(f.get(2, [b""])[0]),
    )


def _decode_coins(entries: List[bytes]) -> str:
    parts = [_decode_coin(e).as_str() for e in entries]
    return ",".join(p for p in parts if p)


def _decode_mempackage(buf: bytes) -> Dict[str, Any]:
    """std.MemPackage { Name string; Path string; Files []MemFile }"""
    f = _read_fields(buf)
    name = _s(f.get(1, [b""])[0]) if f.get(1) else ""
    path = _s(f.get(2, [b""])[0]) if f.get(2) else ""
    files: List[Dict[str, str]] = []
    for fbytes in f.get(3, []):
        ff = _read_fields(fbytes)
        files.append({
            "name": _s(ff.get(1, [b""])[0]) if ff.get(1) else "",
            "body": _s(ff.get(2, [b""])[0]) if ff.get(2) else "",
        })
    return {"name": name, "path": path, "files": files}


@dataclass
class AminoMessage:
    type_url: str = ""
    raw_prefix: str = ""  # hex, for debugging
    # vm fields
    caller: str = ""
    pkg_path: str = ""
    func: str = ""
    args: List[str] = field(default_factory=list)
    send: str = ""
    max_deposit: str = ""
    # bank
    from_addr: str = ""
    to_addr: str = ""
    amount: str = ""
    # addpkg / run
    package: Dict[str, Any] = field(default_factory=dict)
    creator: str = ""
    # fallback
    raw_strings: List[str] = field(default_factory=list)


@dataclass
class AminoTx:
    hash_hex: str
    size: int
    messages: List[AminoMessage]
    memo: str = ""
    fee: str = ""
    gas_wanted: int = 0
    raw_b64: str = ""


_BECH32_ADDR_RE = re.compile(rb"\x14(g1[0-9a-z]{30,48})")


def _decode_address_field(entry: bytes) -> str:
    """crypto.Address in amino is a length-prefixed 20-byte field. The value
    we receive here is already length-delimited content; if it's 20 bytes,
    reformat to bech32 (we don't do the HRP conversion — we return hex).

    However tm2 often serialises addresses as the bech32 string directly
    inside the struct field. We handle either shape.
    """
    if not entry:
        return ""
    # Printable ASCII -> treat as bech32 string
    try:
        s = entry.decode("ascii")
        if s.startswith("g1") and all(c.isalnum() for c in s):
            return s
    except UnicodeDecodeError:
        pass
    # 20 raw bytes -> hex (caller has HRP context)
    if len(entry) == 20:
        return "0x" + entry.hex()
    return _s(entry)


def _decode_msg_call(body: bytes) -> AminoMessage:
    # MsgCall { Caller, Send, MaxDeposit, PkgPath, Func, Args }
    f = _read_fields(body)
    m = AminoMessage(type_url="/vm.m_call")
    if f.get(1): m.caller = _decode_address_field(f[1][0])
    if f.get(2): m.send = _decode_coins(f[2])
    if f.get(3): m.max_deposit = _decode_coins(f[3])
    if f.get(4): m.pkg_path = _s(f[4][0])
    if f.get(5): m.func = _s(f[5][0])
    if f.get(6): m.args = [_s(a) for a in f[6]]
    return m


def _decode_msg_run(body: bytes) -> AminoMessage:
    # MsgRun { Caller, Send, MaxDeposit, Package }
    f = _read_fields(body)
    m = AminoMessage(type_url="/vm.m_run")
    if f.get(1): m.caller = _decode_address_field(f[1][0])
    if f.get(2): m.send = _decode_coins(f[2])
    if f.get(3): m.max_deposit = _decode_coins(f[3])
    if f.get(4): m.package = _decode_mempackage(f[4][0])
    return m


def _decode_msg_addpkg(body: bytes) -> AminoMessage:
    # MsgAddPackage { Creator, Package, Send, MaxDeposit }
    f = _read_fields(body)
    m = AminoMessage(type_url="/vm.m_addpkg")
    if f.get(1): m.creator = _decode_address_field(f[1][0])
    if f.get(2): m.package = _decode_mempackage(f[2][0])
    if f.get(3): m.send = _decode_coins(f[3])
    if f.get(4): m.max_deposit = _decode_coins(f[4])
    return m


def _decode_msg_send(body: bytes) -> AminoMessage:
    # bank.MsgSend { FromAddress, ToAddress, Amount }
    f = _read_fields(body)
    m = AminoMessage(type_url="/bank.MsgSend")
    if f.get(1): m.from_addr = _decode_address_field(f[1][0])
    if f.get(2): m.to_addr = _decode_address_field(f[2][0])
    if f.get(3): m.amount = _decode_coins(f[3])
    return m


_DECODERS = {
    "/vm.m_call":    _decode_msg_call,
    "/vm.m_run":     _decode_msg_run,
    "/vm.m_addpkg":  _decode_msg_addpkg,
    "/bank.MsgSend": _decode_msg_send,
}


def _fallback_message(body: bytes, prefix: bytes) -> AminoMessage:
    # Extract any printable-ascii UTF-8 runs for diagnostic display.
    matches = re.findall(rb"[\x20-\x7e]{3,}", body)
    return AminoMessage(
        type_url="",
        raw_prefix=prefix.hex(),
        raw_strings=[m.decode("utf-8", "replace") for m in matches],
    )


def _decode_message(entry: bytes) -> AminoMessage:
    if len(entry) < 4:
        return _fallback_message(entry, b"")
    prefix = entry[:4]
    body = entry[4:]
    name = PREFIX_TO_NAME.get(prefix)
    if name and name in _DECODERS:
        try:
            return _DECODERS[name](body)
        except Exception:
            pass
    msg = _fallback_message(body, prefix)
    if name:
        msg.type_url = name
    return msg


def _decode_stdfee(buf: bytes) -> Tuple[int, str]:
    # StdFee { GasWanted int64, GasFee Coin }
    f = _read_fields(buf)
    gas = int.from_bytes(f.get(1, [b"\x00"])[0][:8], "little", signed=False) if f.get(1) else 0
    fee = _decode_coin(f.get(2, [b""])[0]).as_str() if f.get(2) else ""
    return gas, fee


def decode_tx(raw: bytes) -> Tuple[List[AminoMessage], str, int, str]:
    """Decode raw tx bytes. Returns (messages, memo, gas_wanted, fee_str)."""
    f = _read_fields(raw)
    messages: List[AminoMessage] = []
    for m in f.get(1, []):
        messages.append(_decode_message(m))
    gas = 0
    fee = ""
    if f.get(2):
        gas, fee = _decode_stdfee(f[2][0])
    memo = _s(f.get(4, [b""])[0]) if f.get(4) else ""
    return messages, memo, gas, fee


# ---------- public API ------------------------------------------------------

def inspect_tx(tx_b64: str, tx_hash_hex: str) -> AminoTx:
    """Decode a base64-encoded tm2 tx into a structured AminoTx."""
    try:
        raw = base64.b64decode(tx_b64)
    except Exception:
        return AminoTx(hash_hex=tx_hash_hex, size=0, messages=[], raw_b64=tx_b64)
    try:
        messages, memo, gas, fee = decode_tx(raw)
    except Exception:
        # Fall back to legacy string-scan behaviour: one unknown message.
        messages = [_fallback_message(raw, b"")]
        memo = ""
        gas = 0
        fee = ""
    return AminoTx(
        hash_hex=tx_hash_hex,
        size=len(raw),
        messages=messages,
        memo=memo,
        fee=fee,
        gas_wanted=gas,
        raw_b64=tx_b64,
    )
