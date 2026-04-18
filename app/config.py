from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import List, Optional

import yaml
from pydantic import BaseModel, Field, field_validator


class Network(BaseModel):
    id: str
    name: str
    chain_id: str
    rpc_url: str
    ws_url: Optional[str] = None
    api_url: Optional[str] = None
    bech32_prefix: str = "g"
    denom: str = "ugnot"
    display_denom: str = "GNOT"
    decimals: int = 6
    logo: Optional[str] = None
    default: bool = False
    gov_realm: str = "gno.land/r/gov/dao"
    gov_vote_func: str = "MustVoteOnProposalSimple"
    gov_memberstore_realm: str = "gno.land/r/gov/dao/v3/memberstore"
    users_realm: str = "gno.land/r/sys/users"
    valopers_realm: str = "gno.land/r/gnops/valopers"
    grc20_registry_realm: str = "gno.land/r/demo/defi/grc20reg"

    @field_validator("rpc_url")
    @classmethod
    def _strip_trailing_slash(cls, v: str) -> str:
        return v.rstrip("/")


class UISettings(BaseModel):
    site_name: str = "Gno Explorer"
    theme: str = "auto"
    items_per_page: int = 25
    refresh_seconds: int = 6
    recent_blocks: int = 12


class AppConfig(BaseModel):
    networks: List[Network]
    ui: UISettings = Field(default_factory=UISettings)

    def default_network(self) -> Network:
        for n in self.networks:
            if n.default:
                return n
        return self.networks[0]

    def get(self, net_id: str) -> Optional[Network]:
        for n in self.networks:
            if n.id == net_id:
                return n
        return None


def _config_path() -> Path:
    raw = os.environ.get("CONFIG_PATH", "config/networks.yaml")
    p = Path(raw)
    if not p.is_absolute():
        # Try relative to CWD first, then relative to repo root (parent of app/)
        candidates = [Path.cwd() / p, Path(__file__).resolve().parent.parent / p]
        for c in candidates:
            if c.exists():
                return c
        return candidates[0]
    return p


def load_config(path: Optional[str] = None) -> AppConfig:
    p = Path(path) if path else _config_path()
    if not p.exists():
        raise FileNotFoundError(
            f"networks config file not found: {p}. "
            "Set CONFIG_PATH or mount config/networks.yaml."
        )
    with p.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    cfg = AppConfig(**raw)
    if not cfg.networks:
        raise ValueError("networks config must list at least one network")
    return cfg


@lru_cache(maxsize=1)
def get_config() -> AppConfig:
    return load_config()
