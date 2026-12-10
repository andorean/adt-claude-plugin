---
description: Validate and test an ADT custom plugin package locally (manifest, frontend, backend ASGI, and TRX2)
argument-hint: "[--dir <path>] [--org <org_id>]"
---

Run all local validation and tests for an ADT custom plugin package before deploying.

1. Locate the plugin directory (`--dir` from `$ARGUMENTS`, or the directory containing `adt-plugin.json` in the current workspace) and target `org_id`.
2. **Manifest, collision & bundle validation:**
   ```sh
   adt-plugin validate --dir "$DIR" --org "$ORG_ID"
   ```
3. **Backend service unit tests (if `backend/service.py` exists):**
   - Check Python syntax (`python3 -m py_compile "$DIR/backend/service.py"`).
   - Run local `tests/` (e.g. `python3 -m unittest discover -s "$DIR/tests" -v` or `pytest "$DIR/tests"`). If no test file exists yet, offer to create a fast in-memory `FastAPI` + `ASGITransport` smoke test from `skills/adt-backend/examples/fastapi-service/`.
4. **TRX2 namespace validation & tests (if `trx/namespace.yaml` exists):**
   ```sh
   trx validate --dir "$DIR/trx"
   ```
   If `trx/tests/*.test.js` exists and the Go `trx-cli` test runner is available, also run `trx-cli test --namespace_dir="$DIR/trx"`.
5. Report a clear pass/fail table across all layers and fix any failures before deploying.
