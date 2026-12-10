# Validating, Deploying, Testing & Calling TRX2 from Custom Plugins

## 1. Local Validation & Deploy

```sh
# Validate bundle structure, schemas, flow graph, and JS policy files
trx validate --dir ./<plugin_id>/trx

# Deploy to TRX server (commits next version & updates namespace.yaml)
trx deploy --dir ./<plugin_id>/trx --server https://<host>/trx/server
```

If local `version` in `namespace.yaml` is behind the server, pull first:
```sh
trx sync --dir ./<plugin_id>/trx --server https://<host>/trx/server
```

## 2. Live CLI Smoke Test

```sh
# Send a test event
trx send-event \
  --server https://<host>/trx/worker \
  --namespace custom__org__<org_id>__<plugin_id> \
  --event shift_note.recorded \
  --payload '{"shift_id":"2026-12-10-day","note_id":"n1","severity":"info","message":"All trucks operational"}'

# Read back the persisted StateNode instance
trx get-instance \
  --server https://<host>/trx/worker \
  --namespace custom__org__<org_id>__<plugin_id> \
  --state ShiftNote \
  --id 2026-12-10-day:n1
```

## 3. Calling TRX2 from Your Frontend Plugin (`TrxPluginBridge`)

When `adt-plugin.json` sets `"backend": { "mode": "trx_namespace", "trx_namespace": "custom__org__<org_id>__<plugin_id>", "routes": [...] }`, `adt-control-backend` exposes a namespace-locked proxy at:

```text
/api/orgs/{org_id}/plugins/{plugin_id}/trx/{subpath}
```

Supported subpaths (automatically locked to `custom__org__<org_id>__<plugin_id>` — cross-namespace access is rejected):
- `POST .../trx/events` — emit an event (`{ event_type, payload }`)
- `GET .../trx/states?...` — read a `StateNode` instance or list instances
- `GET .../trx/query?...` — query a secondary index
- `GET .../trx/history?...` — read state component audit history

Example from `frontend/entry.js`:
```js
await sdk.http.post(`/api/orgs/${orgId}/plugins/shift_notes/trx/events`, {
  event_type: 'shift_note.recorded',
  payload: { shift_id: '2026-12-10-day', note_id: `n-${Date.now()}`, message },
});
```
