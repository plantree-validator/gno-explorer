"""Parse the gno.land GRC20 registry + individual token renders."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional

# Lines in the grc20reg render look like:
#   - **Name** - [gno.land/r/foo/bar](/r/foo/bar) - [info](/r/demo/grc20reg:gno.land/r/foo/bar)
# Factory-minted tokens append a ".<SYMBOL>" fragment:
#   - **Apollo** - [gno.land/r/demo/defi/grc20factory](/r/demo/defi/grc20factory).APLL - [info](...)
_REGISTRY_LINE_RE = re.compile(
    r"^-\s*\*\*(?P<name>[^*]+?)\*\*\s*-\s*"
    r"\[(?P<pkg>[^\]]+)\]\([^)]+\)"
    r"(?:\\?\.(?P<suffix>[A-Za-z0-9_]+))?",
    re.MULTILINE,
)

_DECIMALS_RE = re.compile(r"\*\*Decimals\*\*:\s*(\d+)")
_SUPPLY_RE = re.compile(r"\*\*Total supply\*\*:\s*([\d_\.,]+)")
_KNOWN_ACC_RE = re.compile(r"\*\*Known accounts\*\*:\s*(\d+)")
_SYMBOL_RE = re.compile(r"\(\$([A-Za-z0-9_]+)\)")   # "wrapped GNOT ($wugnot)"


@dataclass
class TokenRef:
    name: str
    pkg_path: str      # where to render detail
    symbol: str = ""   # factory suffix or inferred
    is_factory: bool = False


@dataclass
class TokenInfo:
    pkg_path: str
    symbol: str = ""
    name: str = ""
    decimals: Optional[int] = None
    total_supply: Optional[str] = None
    known_accounts: Optional[int] = None
    raw_md: str = ""


def parse_registry(md: str) -> List[TokenRef]:
    out: List[TokenRef] = []
    seen = set()
    for m in _REGISTRY_LINE_RE.finditer(md or ""):
        pkg = m.group("pkg").strip()
        suf = m.group("suffix")
        path = f"{pkg}:{suf}" if suf else pkg
        if path in seen:
            continue
        seen.add(path)
        out.append(TokenRef(
            name=m.group("name").strip(),
            pkg_path=pkg,
            symbol=suf or "",
            is_factory=bool(suf),
        ))
    return out


def parse_token_detail(md: str, pkg_path: str, symbol_hint: str = "") -> TokenInfo:
    info = TokenInfo(pkg_path=pkg_path, raw_md=md or "", symbol=symbol_hint)
    if not md:
        return info
    ms = _SYMBOL_RE.search(md)
    if ms and not info.symbol:
        info.symbol = ms.group(1)
    # First heading line contains name
    for line in (md or "").splitlines():
        line = line.strip()
        if line.startswith("#"):
            info.name = line.lstrip("# ").split("(")[0].strip()
            break
    md_ = _DECIMALS_RE.search(md)
    if md_:
        try: info.decimals = int(md_.group(1))
        except ValueError: pass
    mts = _SUPPLY_RE.search(md)
    if mts:
        info.total_supply = mts.group(1).replace(",", "").replace("_", "")
    mka = _KNOWN_ACC_RE.search(md)
    if mka:
        try: info.known_accounts = int(mka.group(1))
        except ValueError: pass
    return info
