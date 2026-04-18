"""Normalise the output of vm/qfuncs into something we can render as a form.

Gno distinguishes two flavours of exported functions:

- **Crossing functions** take an implicit first param named ``cur`` (or
  ``cross``) of the realm-context interface type. They mutate state and
  must be invoked via a signed tx (MsgCall) — that's where Adena comes in.

- **Non-crossing functions** are read-only views. They **cannot** be called
  via MsgCall and will panic with:
    `function X is non-crossing and cannot be called with MsgCall; query with vm/qeval or use MsgRun`
  We call these via `vm/qeval` instead and render the result inline.

The UI surfaces the two kinds distinctly: call → Adena, query → inline result.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List


_TYPE_MAP = {
    "string":  "text",
    "int":     "number",
    "int8":    "number",
    "int16":   "number",
    "int32":   "number",
    "int64":   "number",
    "uint":    "number",
    "uint8":   "number",
    "uint16":  "number",
    "uint32":  "number",
    "uint64":  "number",
    "bool":    "bool",
    "float32": "text",
    "float64": "text",
    "bytes":   "text",
}


@dataclass
class FuncParam:
    name: str
    type: str
    input_kind: str  # text | number | bool

    @property
    def is_bool(self) -> bool:
        return self.input_kind == "bool"


@dataclass
class CallableFunc:
    name: str
    params: List[FuncParam]
    kind: str  # "call" (crossing / MsgCall) or "query" (non-crossing / vm_eval)
    returns: List[str]  # textual Go types of the return values (for display)


def _type_kind(t: str) -> str:
    base = (t or "").strip()
    if base.startswith("*"):
        base = base[1:]
    return _TYPE_MAP.get(base, "text")


def _is_context_param(p: dict) -> bool:
    """First arg `cur` / `cross` with interface-type marks a crossing function."""
    name = (p.get("Name") or "").strip()
    ptype = (p.get("Type") or "").strip()
    return name in ("cur", "cross") and ptype.startswith("interface")


def callable_funcs(raw: List[dict]) -> List[CallableFunc]:
    out: List[CallableFunc] = []
    for f in raw or []:
        name = f.get("FuncName") or f.get("Name") or ""
        if not name:
            continue
        # Skip render + bootstrap helpers.
        if name.startswith("init") or name == "Render":
            continue
        raw_params = f.get("Params") or []
        is_crossing = bool(raw_params and _is_context_param(raw_params[0]))
        params_src = raw_params[1:] if is_crossing else raw_params
        params: List[FuncParam] = []
        for p in params_src:
            pname = (p.get("Name") or "").strip()
            ptype = (p.get("Type") or "").strip()
            params.append(FuncParam(name=pname, type=ptype, input_kind=_type_kind(ptype)))
        # Any interface-typed user param: we can't safely render an input for it.
        if any(fp.type.startswith("interface") for fp in params):
            continue
        returns = [
            (r.get("Type") or "").strip() for r in (f.get("Results") or [])
        ]
        out.append(CallableFunc(
            name=name,
            params=params,
            kind="call" if is_crossing else "query",
            returns=returns,
        ))
    out.sort(key=lambda c: (c.kind != "query", c.name.lower()))
    return out
