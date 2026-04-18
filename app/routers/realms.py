from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request

from ..deps import get_network_or_404, get_rpc
from ..formatters import go_string_literal, is_safe_func_name, is_safe_pkg_path
from ..funcs import callable_funcs
from ._common import ctx

MAX_EVAL_ARGS = 32
MAX_EVAL_ARG_LEN = 4096

router = APIRouter()


@router.get("/{net_id}/realms", name="realms_list")
async def list_realms(net_id: str, request: Request, prefix: str = "gno.land/r"):
    net = get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    try:
        paths = await rpc.vm_paths(prefix)
    except Exception as e:
        raise HTTPException(502, f"vm/qpaths failed: {e}")
    paths.sort()
    return request.app.state.templates.TemplateResponse(
        "realms.html",
        ctx(request, net, paths=paths, prefix=prefix, count=len(paths)),
    )


@router.get("/{net_id}/realms/{pkg_path:path}", name="realm_detail")
async def realm_detail(net_id: str, pkg_path: str, request: Request, render: str = ""):
    net = get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)

    render_out, funcs, file_listing, storage = await asyncio.gather(
        rpc.vm_render(pkg_path, render),
        rpc.vm_funcs(pkg_path),
        rpc.vm_file(pkg_path),
        rpc.vm_storage(pkg_path),
        return_exceptions=True,
    )

    def _ok(v):
        return "" if isinstance(v, Exception) else v

    files = []
    fl = _ok(file_listing) or ""
    if fl:
        # dir listing comes back newline separated
        files = [ln for ln in fl.splitlines() if ln]

    raw_funcs = _ok(funcs) or []
    return request.app.state.templates.TemplateResponse(
        "realm.html",
        ctx(
            request, net,
            pkg_path=pkg_path,
            render=render,
            render_out=_ok(render_out),
            funcs=raw_funcs,
            callable_funcs=callable_funcs(raw_funcs),
            files=files,
            storage=_ok(storage),
        ),
    )


@router.post("/api/{net_id}/realm_eval")
async def api_realm_eval(net_id: str, request: Request):
    """Run a non-crossing realm function via vm/qeval and return the raw result.

    pkg_path must match ``^gno.land/...$`` and func must be a Go-style
    identifier; args are capped in count and length. Both constraints
    prevent the expression-injection path reported by the audit.
    """
    net = get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    body = await request.json()
    pkg_path = str(body.get("pkg_path") or "").strip()
    func = str(body.get("func") or "").strip()
    args_raw = body.get("args") or []

    if not is_safe_pkg_path(pkg_path):
        raise HTTPException(400, "invalid pkg_path (must be gno.land/... with safe chars)")
    if not is_safe_func_name(func):
        raise HTTPException(400, "invalid func name (must be a Go identifier)")
    if not isinstance(args_raw, list):
        raise HTTPException(400, "args must be a list")
    if len(args_raw) > MAX_EVAL_ARGS:
        raise HTTPException(400, f"too many args (max {MAX_EVAL_ARGS})")
    for a in args_raw:
        if not isinstance(a, (str, int, float, bool)) and a is not None:
            raise HTTPException(400, "args must be scalars (string / number / bool)")
        if isinstance(a, str) and len(a) > MAX_EVAL_ARG_LEN:
            raise HTTPException(400, f"arg too long (max {MAX_EVAL_ARG_LEN} chars)")

    def _lit(v, type_hint: str = "") -> str:
        t = (type_hint or "").lower()
        if isinstance(v, bool) or t == "bool":
            return "true" if (v is True or str(v).lower() in ("1", "true", "yes")) else "false"
        if any(t.startswith(n) for n in ("int", "uint", "float")):
            try:
                return str(int(v))
            except (TypeError, ValueError):
                try:
                    return str(float(v))
                except (TypeError, ValueError):
                    return "0"
        return go_string_literal(v)

    type_hints = body.get("types") or []
    parts = []
    for i, a in enumerate(args_raw):
        hint = type_hints[i] if i < len(type_hints) else ""
        parts.append(_lit(a, hint))
    expr = f"{pkg_path}.{func}({', '.join(parts)})"
    try:
        out = await rpc.vm_eval(expr)
    except Exception as e:
        raise HTTPException(502, f"eval failed: {e}")
    return {"expr": expr, "result": out}


@router.get("/{net_id}/realm_file/{pkg_path:path}", name="realm_file")
async def realm_file(net_id: str, pkg_path: str, request: Request, name: str):
    net = get_network_or_404(net_id)
    rpc = await get_rpc(request, net_id)
    target = f"{pkg_path}/{name}"
    content = await rpc.vm_file(target)
    return request.app.state.templates.TemplateResponse(
        "realm_file.html",
        ctx(request, net, pkg_path=pkg_path, file_name=name, content=content),
    )
