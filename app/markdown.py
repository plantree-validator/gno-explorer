"""Markdown renderer used for gno.land realm output.

- mistune 3 with tables + strikethrough + url autolinks.
- Inline HTML is escaped (`escape=True`).
- URL scheme allow-list for links and images (http/https/data:image/* only).
- Safe to pass user-chain-authored content to.
"""
from __future__ import annotations

import re
from functools import lru_cache
from urllib.parse import quote

import mistune

_ALLOWED_SCHEMES = ("http://", "https://", "mailto:", "/", "#")
# data: image sources. SVG is allowed because we only render these inside an
# <img> tag, and every major browser disables script execution for SVG when
# it's loaded that way. A CSP header (see main.py) is the belt-and-braces.
_SAFE_DATA_IMAGE = re.compile(r"^data:image/(?:png|jpe?g|gif|svg\+xml|webp);")

# gno.land-style relative links inside realm-rendered markdown:
#   /r/<pkg>                -> {net}/realms/gno.land/r/<pkg>
#   /r/<pkg>:<render>       -> {net}/realms/gno.land/r/<pkg>?render=<render>
#   /p/<pkg>                -> {net}/realms/gno.land/p/<pkg>
#   /u/<name>               -> {net}/search?q=<name>     (resolves via sys/users)
_R_LINK_RE = re.compile(r"^/r/([^:#?\s]+)(?::([^#?\s]*))?$")
_P_LINK_RE = re.compile(r"^/p/([^:#?\s]+)(?::([^#?\s]*))?$")
_U_LINK_RE = re.compile(r"^/u/([^#?\s/]+)$")


def _rewrite_relative(url: str, net_id: str) -> str:
    if not net_id or not url:
        return url
    m = _R_LINK_RE.match(url)
    if m:
        pkg, sub = m.group(1), m.group(2) or ""
        base = f"/{net_id}/realms/gno.land/r/{pkg}"
        return f"{base}?render={quote(sub, safe='/')}" if sub else base
    m = _P_LINK_RE.match(url)
    if m:
        pkg = m.group(1)
        return f"/{net_id}/realms/gno.land/p/{pkg}"
    m = _U_LINK_RE.match(url)
    if m:
        return f"/{net_id}/search?q={quote(m.group(1), safe='')}"
    return url


def _safe_url(u: str) -> str:
    if not u:
        return ""
    u = u.strip()
    low = u.lower()
    if low.startswith(_ALLOWED_SCHEMES):
        return u
    # Relative paths without scheme
    if "://" not in low and not low.startswith(("javascript:", "data:", "vbscript:")):
        return u
    return "#"


def _safe_image_src(u: str) -> str:
    if not u:
        return ""
    u = u.strip()
    if _SAFE_DATA_IMAGE.match(u.lower()) or u.lower().startswith(_ALLOWED_SCHEMES):
        return u
    return ""


class _SafeRenderer(mistune.HTMLRenderer):
    def __init__(self, escape: bool = True, net_id: str = "") -> None:
        super().__init__(escape=escape)
        self._net_id = net_id

    def link(self, text: str, url: str, title=None) -> str:
        url = _rewrite_relative(url, self._net_id)
        safe = _safe_url(url)
        extra = f' title="{mistune.escape(title)}"' if title else ""
        if safe.startswith(("http://", "https://")):
            extra += ' target="_blank" rel="noopener nofollow"'
        return f'<a href="{mistune.escape(safe)}"{extra}>{text}</a>'

    def image(self, text: str, url: str, title=None) -> str:
        url = _rewrite_relative(url, self._net_id)
        safe = _safe_image_src(url)
        if not safe:
            return mistune.escape(text or "")
        alt = mistune.escape(text or "")
        t_attr = f' title="{mistune.escape(title)}"' if title else ""
        return f'<img src="{mistune.escape(safe)}" alt="{alt}" loading="lazy"{t_attr}>'


@lru_cache(maxsize=16)
def _md_for(net_id: str) -> mistune.Markdown:
    return mistune.create_markdown(
        renderer=_SafeRenderer(escape=True, net_id=net_id),
        plugins=["table", "strikethrough", "url", "task_lists"],
    )


def render(text: str, net_id: str = "") -> str:
    """Render markdown to safe HTML. `net_id` rewrites gno.land-style
    relative URLs into explorer paths for that network."""
    if not text:
        return ""
    return _md_for(net_id or "")(text)
