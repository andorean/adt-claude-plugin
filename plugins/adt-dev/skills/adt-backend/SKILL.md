---
name: adt-backend
description: Author custom ADT-Control backend services (`backend/service.py` using FastAPI `APIRouter` + `AuthContext` running on `custom-service-pod`), declare route ACLs in `adt-plugin.json`, and expose backend routes as LLM/CLI/vShell tools in `tools.json`. Invoke whenever writing custom Python backend logic or backend-backed tools for an ADT custom plugin.
---

# ADT-Control Custom Backend Services & Tools (`adt-backend`)

Custom backend services run inside the isolated **`custom-service-pod`** (`python:3.12-slim` + FastAPI + Pydantic + `httpx`, ephemeral Linux UID per call, zero core/LLM secrets). You write standard FastAPI `APIRouter` code in `backend/service.py` inside the exact same plugin directory as your frontend — pushed in ~2 seconds via `adt-plugin push` with zero Docker rebuild.

> **When to add a backend service:** If your UI only needs to read and display existing ADT-Control APIs, stay **frontend-only** (`backend.mode: "none"`). Add `backend/service.py` when you need more complex server-side data aggregation/computation, external HTTPS integrations, or want to make custom server-side tools available in Chat, `adt` CLI, and vShell via `tools.json`. For workflows or stateful/persistent entities, use `adt-trx` instead.

## 1. Authoring Contract (`backend/service.py`)

Export a FastAPI `router = APIRouter()` and read the verified caller identity from `request.state.auth` (`AuthContext`):

```python
from fastapi import APIRouter, Request
from pydantic import BaseModel

router = APIRouter()


class SummaryRequest(BaseModel):
    values: list[float] = []


@router.get("/health")
async def health(request: Request):
    auth = request.state.auth
    return {"ok": True, "org_id": auth.org_id, "plugin_id": auth.plugin_id}


@router.post("/summarize")
async def summarize(request: Request, body: SummaryRequest):
    auth = request.state.auth
    total = sum(body.values)
    avg = total / len(body.values) if body.values else 0.0
    return {"count": len(body.values), "sum": round(total, 4), "average": round(avg, 4), "org_id": auth.org_id}
```

Every route is automatically proxied by `adt-control-backend` after JWT verification and ACL checks at:
```text
/api/orgs/{org_id}/plugins/{plugin_id}/api/{route_path}
```

## 2. Read the Right Reference Before Writing Code

- **Runtime environment, `AuthContext` fields, limits & sandbox boundaries:** [references/service-contract.md](references/service-contract.md)
- **Declaring `backend.routes[]` & `plugin_<id>` Keycloak ACLs:** [references/routes-and-acl.md](references/routes-and-acl.md)
- **Exposing backend endpoints as Chat / `adt` CLI / vShell tools (`tools.json`):** [references/tools-integration.md](references/tools-integration.md)

## 3. Working Example (Copy & Adapt)

- Full-stack FastAPI service + `tools.json` + local unit test: [examples/fastapi-service/](examples/fastapi-service/backend/service.py)

## 4. Mandatory Rules

1. **Always declare every route in `adt-plugin.json` `backend.routes[]`:** undeclared routes are blocked (`403`/`404`) by the core proxy.
2. **Always prefix permissions with `plugin_<plugin_id>`** (e.g. `["plugin_ore_calc", "read"]`).
3. **Never connect to cluster-internal IPs/services** (`Postgres`, `Vault`, `TRX`, `adt-control-backend`): `custom-service-pod` Egress blocks 100% of RFC1918/cluster CIDRs (only DNS + public HTTPS are allowed). For persistent state inside the cluster, use `adt-trx` (`backend.mode: "trx_namespace"`).
4. **Always include a `/health` GET route** and a local unit test in `tests/test_service.py` so `/adt-dev:test` and `/adt-dev:deploy` can verify your service automatically.
5. **Keep pure computation helpers importable** so unit tests work even on minimal laptops without FastAPI installed.
