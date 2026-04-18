from __future__ import annotations

import base64
import datetime as dt
import re
from typing import Any, Iterable, List, Tuple

import bech32


def b64_hex(s: str | None) -> str:
    if not s:
        return ""
    try:
        return base64.b64decode(s).hex().upper()
    except Exception:
        return s


def short_hash(h: str, head: int = 6, tail: int = 4) -> str:
    h = h or ""
    if len(h) <= head + tail + 1:
        return h
    return f"{h[:head]}…{h[-tail:]}"


def short_addr(a: str, head: int = 8, tail: int = 5) -> str:
    return short_hash(a or "", head, tail)


def fmt_time_iso(ts: str | None) -> str:
    if not ts:
        return ""
    try:
        t = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return t.strftime("%Y-%m-%d %H:%M:%S UTC")
    except Exception:
        return ts


def rel_time(ts: str | None) -> str:
    if not ts:
        return ""
    try:
        t = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        now = dt.datetime.now(dt.timezone.utc)
        delta = now - t
        secs = int(delta.total_seconds())
        if secs < 0:
            secs = 0
        if secs < 60:
            return f"{secs}s ago"
        if secs < 3600:
            return f"{secs // 60}m ago"
        if secs < 86400:
            return f"{secs // 3600}h ago"
        return f"{secs // 86400}d ago"
    except Exception:
        return ""


def fmt_amount(coins_str: str, display_denom: str = "GNOT", decimals: int = 6) -> str:
    """Format a coins string like '12345ugnot' or '1ugnot,2foo' into human units."""
    if not coins_str:
        return "0"
    parts = []
    for piece in re.split(r"[,\s]+", coins_str.strip()):
        m = re.match(r"(-?\d+)([A-Za-z][A-Za-z0-9/]*)", piece)
        if not m:
            parts.append(piece)
            continue
        amount, denom = m.group(1), m.group(2)
        if denom == "ugnot":
            val = int(amount) / (10 ** decimals)
            parts.append(f"{val:,.{decimals}f}".rstrip("0").rstrip(".") + f" {display_denom}")
        else:
            parts.append(f"{amount} {denom}")
    return ", ".join(parts) or "0"


def is_valid_bech32(addr: str, prefix: str = "g") -> bool:
    if not addr:
        return False
    try:
        hrp, data = bech32.bech32_decode(addr)
        return hrp == prefix and data is not None
    except Exception:
        return False


def is_hex_hash(s: str) -> bool:
    s = s.strip().removeprefix("0x")
    return bool(re.fullmatch(r"[0-9a-fA-F]{64}", s))


def is_int(s: str) -> bool:
    return bool(re.fullmatch(r"\d+", s.strip()))


# ---- Gno expression / identifier validation ----

_PKG_PATH_RE = re.compile(r"^gno\.land/[a-z0-9]+(?:/[a-z0-9][a-z0-9._-]*)+$", re.IGNORECASE)
_FUNC_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_USERNAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_-]{0,63}$")


def is_safe_pkg_path(s: str) -> bool:
    """Only a gno.land/... path with allow-listed characters."""
    return bool(s) and bool(_PKG_PATH_RE.match(s))


def is_safe_func_name(s: str) -> bool:
    """Go-style identifier, <= 64 chars."""
    return bool(s) and bool(_FUNC_NAME_RE.match(s))


def is_safe_username(s: str) -> bool:
    """gno.land/r/sys/users name: alnum + _ + -, <= 64 chars."""
    return bool(s) and bool(_USERNAME_RE.match(s))


def go_string_literal(s: str) -> str:
    """Escape a Python string into a safe Go double-quoted string literal."""
    if s is None:
        return '""'
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def highlight_gno(source: str) -> str:
    """Syntax-highlight a .gno / .go source blob.

    Returns an HTML <pre class="gno-src"> block with token spans.
    """
    if not source:
        return ""
    try:
        from pygments import highlight
        from pygments.formatters.html import HtmlFormatter
        from pygments.lexers.go import GoLexer
    except Exception:
        # Fallback to plain escaped pre if pygments isn't installed.
        import html as _html
        return f'<pre class="gno-src plain">{_html.escape(source)}</pre>'
    formatter = HtmlFormatter(nowrap=False, cssclass="gno-src")
    return highlight(source, GoLexer(), formatter)
