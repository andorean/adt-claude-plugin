# Testing Guide for ADT Custom Plugins

Run all applicable layers locally before deploying, then execute a quick live smoke verification right after `adt-plugin push`.

## 1. Static & Manifest Validation (Always Required)

```sh
adt-plugin validate --dir ./<plugin_id> --org <org_id>
```

Verifies:
- `adt-plugin.json` schema, identifier regex, and permission prefixes
- No forbidden internal frontend imports (`../../core/`, `@/core/`)
- Valid JSON in `tools.json` and `frontend/locales/{en,mn}.json`
- Valid Python syntax (`ast.parse`) for `backend/*.py`
- Bundle file count & size limits

## 2. Frontend Checks

- **Zero-build ESM (`frontend/entry.js`):** check JS syntax with `node --check frontend/entry.js` (if `node` is installed).
- **TypeScript/TSX (`frontend/index.tsx`):** verify bundling locally before pushing via `esbuild` or `adt-plugin validate`.
- **Locale parity:** verify every key used in `t('<plugin_id>.<key>', 'Fallback')` exists in both `frontend/locales/en.json` and `frontend/locales/mn.json`.

## 3. Backend Service Unit Tests (`backend/service.py`)

Test your FastAPI `router` in-memory with zero network calls using a tiny `unittest` harness that mimics `custom-service-pod`'s `worker_shim.py` (injects `request.state.auth`):

```python
import types, unittest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient  # or httpx.ASGITransport

from backend.service import router

def make_app(org_id="andorean", user_email="dev@andorean.com"):
    app = FastAPI()

    @app.middleware("http")
    async def inject_auth(request: Request, call_next):
        request.state.auth = types.SimpleNamespace(
            org_id=org_id,
            user_id=user_email,
            user_email=user_email,
            roles=[("admin", "*")],
            permissions=[],
            plugin_id="my_plugin",
            build_hash="local-test",
        )
        return await call_next(request)

    app.include_router(router)
    return app
```

Run with:
```sh
PYTHONPATH=./<plugin_id> python3 -m unittest discover -s ./<plugin_id>/tests -v
```
*(Even if `fastapi` is not installed on the local laptop, always run `python3 -m py_compile ./<plugin_id>/backend/service.py` and test pure helper functions directly with `unittest`.)*

## 4. TRX2 Namespace Validation & Flow Tests (`trx/`)

1. **Bundle structure, flow graph, and manifest validation:**
   ```sh
   trx validate --dir ./<plugin_id>/trx
   ```
2. **In-memory V8 JS policy tests** (if Go `trx-cli` is available and `trx/tests/*.test.js` exists):
   ```sh
   trx-cli test --namespace_dir=./<plugin_id>/trx
   ```

## 5. Live Post-Deploy Smoke Checks

Immediately after `trx deploy` + `adt-plugin push`:
1. **Plugin registered:** `adt-plugin list --org <org_id>` shows `<plugin_id>` with the new `build_hash`.
2. **Backend route live (if `custom_service`):** call `GET /api/orgs/<org_id>/plugins/<plugin_id>/api/health` (or via `adt call <tool_name>` if a tool wraps it) and confirm `200 OK`.
3. **Tools discoverable (if `tools.json`):** `adt tools list --search <plugin_id>` lists the new tool(s), and `adt call <tool_name> ...` returns expected JSON.
4. **TRX event round-trip (if `trx/`):** send one test event with `trx send-event` and read it back with `trx get-instance`.
