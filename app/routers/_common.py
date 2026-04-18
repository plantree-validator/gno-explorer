from __future__ import annotations

from typing import Any, Dict

from fastapi import Request

from ..config import Network, get_config


def ctx(request: Request, net: Network, **extra: Any) -> Dict[str, Any]:
    cfg = get_config()
    base = {
        "request": request,
        "cfg": cfg,
        "net": net,
        "networks": cfg.networks,
    }
    base.update(extra)
    return base
