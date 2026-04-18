"""Parse the markdown output of gno.land/r/gov/dao Render() into dicts.

The GovDAO realm does not expose a JSON query of its proposals; everything goes
through Render(). This module is a small, tolerant parser of the documented
output shape (fields show up in a predictable markdown layout).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional


_PROP_ITEM_RE = re.compile(
    r"^###\s+\[Prop\s+#(?P<id>\d+)\s+-\s+(?P<title>.+?)\]\((?P<link>[^)]+)\)\s*\n"
    r"Author:\s*(?P<author>.+?)\s*\n\s*\n"
    r"Status:\s*(?P<status>[A-Z_]+)",
    re.MULTILINE,
)

_DETAIL_TITLE_RE = re.compile(r"^##\s+Prop\s+#(?P<id>\d+)\s+-\s+(?P<title>.+?)\s*$", re.MULTILINE)
_DETAIL_AUTHOR_RE = re.compile(r"^Author:\s*(?P<author>.+?)\s*$", re.MULTILINE)
_STATUS_LINE_RE = re.compile(r"^-\s+\*\*(?P<status>PROPOSAL[^*]+)\*\*", re.MULTILINE)
_YES_PCT_RE = re.compile(r"YES PERCENT:\s*([\d.]+)\s*%")
_NO_PCT_RE = re.compile(r"NO PERCENT:\s*([\d.]+)\s*%")
_TIERS_RE = re.compile(r"Tiers eligible to vote:\s*([T0-9, ]+)")
_ADDR_RE = re.compile(r"\bg1[0-9a-z]{30,48}\b")
_USERDATA_ADDR_RE = re.compile(r'"(g1[0-9a-z]{30,48})"\s+\.uverse\.address')
# Inside struct the name follows the address, and is the second string literal.
# Example:  ("g12..." .uverse.address),("onbloc" string),(false bool)
_USERDATA_NAME_RE = re.compile(
    r'\.uverse\.address\)\s*,\s*\(\s*"([^"]+)"\s+string',
)
_USER_LINK_RE = re.compile(r"\[@([^\]]+)\]\(/u/[^)]+\)")


@dataclass
class Proposal:
    id: int
    title: str
    author: str          # may be "@username" or g1-address
    author_addr: Optional[str] = None
    status: str = ""
    yes_pct: Optional[float] = None
    no_pct: Optional[float] = None
    tiers: str = ""
    body: str = ""


@dataclass
class VoterRow:
    tier: str
    option: str   # YES / NO / ABSTAIN
    address: str = ""   # g1… bech32, or empty if only a username is known
    username: str = ""  # gno.land/u/<name>, or empty

    @property
    def label(self) -> str:
        return self.address or (f"@{self.username}" if self.username else "")


@dataclass
class Member:
    tier: str
    address: str


def _clean_author(author_raw: str) -> tuple[str, Optional[str]]:
    """Accept either `g1...`, `@user` or `[@user](/u/foo)` shapes."""
    m = _USER_LINK_RE.search(author_raw)
    if m:
        return "@" + m.group(1), None
    m = _ADDR_RE.search(author_raw)
    if m:
        return author_raw.strip(), m.group(0)
    return author_raw.strip(), None


def parse_proposal_list(md: str) -> List[Proposal]:
    out: List[Proposal] = []
    for m in _PROP_ITEM_RE.finditer(md or ""):
        author_text, addr = _clean_author(m.group("author"))
        out.append(Proposal(
            id=int(m.group("id")),
            title=m.group("title").strip(),
            author=author_text,
            author_addr=addr,
            status=m.group("status").strip(),
        ))
    # sort newest first
    out.sort(key=lambda p: p.id, reverse=True)
    return out


def parse_proposal_detail(md: str) -> Optional[Proposal]:
    if not md:
        return None
    mt = _DETAIL_TITLE_RE.search(md)
    if not mt:
        return None
    ma = _DETAIL_AUTHOR_RE.search(md)
    author = ma.group("author") if ma else ""
    author_text, addr = _clean_author(author)

    status = ""
    ms = _STATUS_LINE_RE.search(md)
    if ms:
        s = ms.group("status").strip()
        # e.g. "PROPOSAL HAS BEEN ACCEPTED"
        s = s.replace("PROPOSAL HAS BEEN", "").replace("PROPOSAL IS", "").strip()
        status = s
    else:
        # Sometimes list-style "Status: ACCEPTED"
        ms2 = re.search(r"^Status:\s*([A-Z_]+)", md, re.MULTILINE)
        if ms2:
            status = ms2.group(1).strip()

    yes = _YES_PCT_RE.search(md)
    no = _NO_PCT_RE.search(md)
    tiers_m = _TIERS_RE.search(md)

    # body = lines between title and first "---" or "### Stats"
    body_m = re.search(
        r"^##\s+Prop\s+#\d+[^\n]*\n(?:Author:.*?\n)?\s*\n(?P<body>.*?)(?:^---\s*$|^###\s+Stats)",
        md, re.MULTILINE | re.DOTALL,
    )
    body = (body_m.group("body") if body_m else "").strip()

    return Proposal(
        id=int(mt.group("id")),
        title=mt.group("title").strip(),
        author=author_text,
        author_addr=addr,
        status=status,
        yes_pct=float(yes.group(1)) if yes else None,
        no_pct=float(no.group(1)) if no else None,
        tiers=tiers_m.group(1).strip() if tiers_m else "",
        body=body,
    )


_MEMBER_ROW_RE = re.compile(
    r"^\|\s*!\[[^\]]*?\]\([^)]*?\)\s*(?P<tier>T\d+)\s*\|\s*(?P<addr>g1[0-9a-z]{30,48})\s*\|",
    re.MULTILINE,
)


def extract_userdata_name(eval_output: str) -> str:
    """Pull the username out of UserData returned by ResolveAddress/ResolveName."""
    if not eval_output:
        return ""
    m = _USERDATA_NAME_RE.search(eval_output)
    return m.group(1) if m else ""


def extract_userdata_address(eval_output: str) -> str:
    """Pull the g1... address out of vm/qeval output for
    `gno.land/r/sys/users.ResolveName("name")`. The result string looks like:
      (&(struct{("g12vx7..." .uverse.address),("onbloc" string),(false bool)} ...))
    Return '' if nothing matched.
    """
    if not eval_output:
        return ""
    m = _USERDATA_ADDR_RE.search(eval_output)
    return m.group(1) if m else ""


# `* [<moniker>](/r/gnops/valopers:<addr>) - [profile](/r/demo/profile:u/<owner>)`
_VALOPER_LINE_RE = re.compile(
    r"^\s*\*\s*\[([^\]]+)\]\(/r/gnops/valopers:(g1[0-9a-z]{30,48})\)"
    r"(?:\s*-\s*\[profile\]\(/r/demo/profile:u/(g1[0-9a-z]{30,48})\))?",
    re.MULTILINE,
)


@dataclass
class ValoperProfile:
    address: str
    moniker: str
    owner: str = ""


def parse_valoper_list(md: str) -> List[ValoperProfile]:
    """Parse the home render of gno.land/r/gnops/valopers into profile entries."""
    out: List[ValoperProfile] = []
    seen: set = set()
    for m in _VALOPER_LINE_RE.finditer(md or ""):
        addr = m.group(2)
        if addr in seen:
            continue
        seen.add(addr)
        out.append(ValoperProfile(
            address=addr,
            moniker=m.group(1).strip(),
            owner=m.group(3) or "",
        ))
    return out


# "Add validator g1xxxxxx..." or "Add another batch of Gno.land partner validators to test11"
# Extract any `g1...` addresses appearing in the proposal title as a fast pending-check.
_ADDR_IN_TEXT_RE = re.compile(r"\bg1[0-9a-z]{30,48}\b")


def addresses_in_text(text: str) -> List[str]:
    return _ADDR_IN_TEXT_RE.findall(text or "")


def parse_members(md: str) -> List[Member]:
    """Parse the memberstore members-page output into (tier, address) rows."""
    out: List[Member] = []
    for m in _MEMBER_ROW_RE.finditer(md or ""):
        out.append(Member(tier=m.group("tier").upper(), address=m.group("addr")))
    return out


def parse_votes(md: str) -> List[VoterRow]:
    """Parse the `:N/votes` Render() output.

    Sections look like:
      YES from T1 (VPPM 3):
      - g1xxxxxx                          # raw address
      - [@username](/u/username)          # named user (resolved by gno.land/r/sys/users)
    """
    out: List[VoterRow] = []
    current_option = ""
    current_tier = ""
    section_re = re.compile(r"^(YES|NO|ABSTAIN)\s+from\s+(T\d+)", re.IGNORECASE)
    addr_line_re = re.compile(r"^-\s*(g1[0-9a-z]{30,48})\s*$")
    user_line_re = re.compile(r"^-\s*\[@([^\]]+)\]\(/u/[^)]+\)\s*$")
    for raw in (md or "").splitlines():
        line = raw.strip()
        m = section_re.match(line)
        if m:
            current_option = m.group(1).upper()
            current_tier = m.group(2).upper()
            continue
        if not current_option:
            continue
        ma = addr_line_re.match(line)
        if ma:
            out.append(VoterRow(tier=current_tier, option=current_option, address=ma.group(1)))
            continue
        mu = user_line_re.match(line)
        if mu:
            out.append(VoterRow(tier=current_tier, option=current_option, username=mu.group(1)))
    return out
