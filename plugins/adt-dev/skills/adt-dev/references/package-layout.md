# Custom Plugin Package Directory & Manifest Reference

Every ADT custom plugin is packaged as a single self-contained directory named `<plugin_id>/`.

## 1. Canonical Directory Tree

```text
<plugin_id>/
├── adt-plugin.json                  # Required root manifest
├── frontend/                        # Required if declaring UI components/apps
│   ├── entry.js                     # Prebuilt ESM (zero Node/esbuild needed) OR
│   ├── index.tsx                    # TS/TSX entry (auto-bundled via esbuild by `adt-plugin push`)
│   ├── style.css                    # Optional stylesheet (injected as scoped <style>)
│   └── locales/
│       ├── en.json                  # Plugin-namespaced English strings
│       └── mn.json                  # Plugin-namespaced Mongolian strings
├── backend/                         # Required when backend.mode == "custom_service"
│   └── service.py                   # Pure Python FastAPI `router = APIRouter()`
├── tools.json                       # Optional ToolSchema[] for Chat, `adt` CLI, and vShell
├── trx/                             # Required when backend.mode == "trx_namespace"
│   ├── namespace.yaml               # namespace_id: custom__org__<org_id>__<plugin_id>
│   ├── state/<entity>/{state.yaml,types.ts}
│   ├── events/<event>/{event.yaml,types.ts}
│   ├── input/<input>/input.yaml
│   ├── connect/<conn>/connect.yaml  # Optional
│   ├── plugins/...                  # Optional Python plugins with V3 catalog secrets: bindings
│   ├── flows/manifest.yaml
│   ├── policies/*.js                # V8 JS onEvent(event, trx) handlers
│   └── tests/*.test.js              # Optional in-memory TRX flow tests
└── tests/
    └── test_service.py              # Local ASGI unit tests for backend/service.py
```

## 2. Root Manifest (`adt-plugin.json`)

### Variant A: Frontend + FastAPI Backend Service (`custom_service`)
```json
{
  "schema_version": "1.0",
  "plugin_id": "shift_notes",
  "name": "Shift Notes",
  "description": "Shift handover notes with FastAPI summary endpoint and chat tool",
  "core_api_version": ">=1.5.0 <2.0.0",
  "frontend": {
    "entry": "frontend/entry.js",
    "applications": ["shift_notes"],
    "components": ["shift_notes_panel"],
    "i18n_namespaces": ["shift_notes"]
  },
  "backend": {
    "mode": "custom_service",
    "runtime": "python3",
    "entry": "backend/service.py",
    "timeout_sec": 15,
    "routes": [
      { "path": "/health", "methods": ["GET"], "permissions": [["plugin_shift_notes", "read"]] },
      { "path": "/summarize", "methods": ["POST"], "permissions": [["plugin_shift_notes", "write"]] }
    ]
  },
  "permissions": [
    ["plugin_shift_notes", "read"],
    ["plugin_shift_notes", "write"]
  ]
}
```

### Variant B: Frontend + TRX2 Persistent Workflow (`trx_namespace`)
```json
{
  "schema_version": "1.0",
  "plugin_id": "shift_notes",
  "name": "Shift Notes",
  "description": "Persistent shift handover notes backed by TRX2",
  "core_api_version": ">=1.5.0 <2.0.0",
  "frontend": {
    "entry": "frontend/entry.js",
    "applications": ["shift_notes"],
    "components": ["shift_notes_panel"],
    "i18n_namespaces": ["shift_notes"]
  },
  "backend": {
    "mode": "trx_namespace",
    "trx_namespace": "custom__org__andorean__shift_notes",
    "routes": [
      { "path": "/states", "methods": ["GET"], "permissions": [["plugin_shift_notes", "read"]] },
      { "path": "/events", "methods": ["POST"], "permissions": [["plugin_shift_notes", "write"]] }
    ]
  },
  "permissions": [
    ["plugin_shift_notes", "read"],
    ["plugin_shift_notes", "write"]
  ]
}
```

### Variant C: Frontend-Only (`mode: "none"`)
Set `"backend": { "mode": "none" }` (or omit `"backend"`). If adding a component to an **existing** app/screen without creating a new top-level app, set `"applications": []` and list your component ID(s) in `"components"`.

## 3. Enforced Validation & Collision Rules

Checked locally by `adt-plugin validate` and server-side on `adt-plugin push`:

| Rule | Exact Constraint |
|---|---|
| **Identifiers** | `plugin_id`, `app_id`, `component_id`, `org_id` must match `^[a-z][a-z0-9_]{1,48}$`. |
| **No core collisions** | Cannot reuse any built-in `app_id`, `component_id`, `service_id`, or core tool name. Prefix IDs with `<plugin_id>_`. |
| **i18n namespaces** | Must equal `<plugin_id>` or start with `<plugin_id>_`. Reserved names (`chrome`, `apps`, `screens`, `components`, `common`, `plugins`, `chat`) are rejected. |
| **Permissions** | Every permission role name must equal `plugin_<plugin_id>` or start with `plugin_<plugin_id>_`. |
| **TRX namespace** | Must equal `custom__org__<org_id>__<plugin_id>`. |
| **Tool modes** | Allowed `execution.mode` values: `"frontend"`, `"plugin_service"` (requires `backend.mode == "custom_service"`), `"plugin_trx"` (requires `backend.mode == "trx_namespace"`). Core `"backend"` / `"both"` are rejected. |
| **Frontend imports** | Only allowlisted host modules (`@adt/sdk`, `react`, `react/jsx-runtime`, `react-dom`, `react-dom/client`, `@mantine/core`, `@mantine/hooks`, `@tabler/icons-react`, `zustand`, `three`) or relative `./` imports. No `../../core/` or `@/core/` imports. |
| **Backend syntax** | All `backend/*.py` files must parse cleanly with Python 3 `ast.parse()`. `timeout_sec` must be `1..60`. |
| **Archive limits** | Regular files only (no symlinks, absolute paths, or `..`); `<= 4 MiB` compressed, `<= 16 MiB` uncompressed, `<= 200` files. |
