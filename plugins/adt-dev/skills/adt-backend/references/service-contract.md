# Custom Backend Service Contract (`custom-service-pod`)

## 1. Runtime Stack & Available Packages

`custom-service-pod` runs `python:3.12-slim` with:
- Python 3.12 standard library
- `fastapi`
- `pydantic`
- `httpx` (for outbound calls to public HTTPS APIs)

Do **not** depend on arbitrary third-party PyPI packages unless confirmed installed in the runner image.

## 2. `request.state.auth` (`AuthContext`)

`adt-control-backend` verifies the caller's Keycloak JWT, checks org membership and `backend.routes[].permissions`, strips inbound `Authorization`, `Cookie`, and `X-ADT-*` headers, and forwards a verified context to `custom-service-pod`. `worker_shim.py` hydrates `request.state.auth` with:

| Attribute | Type | Example |
|---|---|---|
| `org_id` | `str` | `"andorean"` |
| `user_id` | `str` | `"alice@andorean.com"` |
| `user_email` | `str` | `"alice@andorean.com"` |
| `roles` | `list[tuple[str, str]]` | `[("admin", "*")]` |
| `permissions` | `list[tuple[str, str]]` | `[("plugin_ore_calc", "write")]` |
| `plugin_id` | `str` | `"ore_calc"` |
| `build_hash` | `str` | `"a1b2c3..."` |

Never trust `org_id` or `user_id` from the request body when `request.state.auth` provides the verified caller identity.

## 3. Sandbox & Resource Limits

| Boundary | Limit / Behavior |
|---|---|
| **Execution model** | Ephemeral Linux UID (`20000..20063`) per invocation via ASGI in-memory shim |
| **Filesystem** | Bundle directory is read-only (`0555`/`0444`); private `TMPDIR` (`0700`) is wiped on exit — **do not rely on local disk for persistence** |
| **Network Egress** | DNS + public HTTPS (`443`) ONLY — **all cluster/RFC1918 CIDRs are blocked** (no Postgres, Vault, TRX, ConfigPush, K8s API) |
| **Timeout** | Default `15s`, configurable in `adt-plugin.json` `backend.timeout_sec` (`1..60`) |
| **Memory & Processes** | `RLIMIT_AS=256 MiB`, `RLIMIT_NPROC=32` |
| **Payload size** | Max `2 MiB` request and response body |
| **Env vars** | Clean minimal env only (`LANG`, `TZ`, `TMPDIR`, `HOME`, `PYTHONPATH`); zero core or LLM secrets |

## 4. Error Handling

Raise standard `fastapi.HTTPException(status_code=400, detail="...")` for client validation errors. Unhandled exceptions return HTTP `500` with a sanitized JSON error body.
