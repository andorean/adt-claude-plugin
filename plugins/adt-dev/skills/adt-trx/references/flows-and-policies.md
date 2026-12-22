# TRX2 Flow Graph (`flows/manifest.yaml`) & V8 JS Policies

## 1. `flows/manifest.yaml`

Explicitly binds events to `StateNode`s and `ConnectNode`s, declaring exact `read_components`, `write_components`, `output_event_types`, and `instance_mapping`:

```yaml
state_nodes:
  - state_node_type: ShiftNote
    inputs:
      - input_event_type: shift_note.recorded
        policies:
          - policy_id: shift_note_recorded
            name: Save Shift Handover Note
            description: "Persists shift note details and initializes unacknowledged state."
            language: js
            script_path: policies/shift_note.recorded.js
            function_name: onEvent
        read_components:
          - details
          - ack
        write_components:
          - details
          - ack
        instance_mapping:
          params:
            shift_id: "payload.shift_id"
            note_id: "payload.note_id"
```

## 2. StateNode V8 JS Policy (`policies/*.js`)

Policies run synchronously inside an embedded V8/Goja sandbox with **no network/filesystem I/O** and **strict component scoping** (only components declared in `read_components` / `write_components` can be read/written):

```js
function onEvent(event, trx) {
  var p = event.payload || {};
  var nowIso = trx.now().toISOString();
  var actor = event.owner || p.author || "operator";

  var existing = trx.state.get("details");
  var nextDetails = {
    note_id: String(p.note_id || ""),
    shift_id: String(p.shift_id || ""),
    author: (existing && existing.author) || actor,
    severity: p.severity || "info",
    message: String(p.message || ""),
    created_at: (existing && existing.created_at) || nowIso,
    updated_at: nowIso
  };

  trx.state.set("details", nextDetails);

  if (!trx.state.get("ack")) {
    trx.state.set("ack", { acknowledged: false });
  }
}
```

### `trx` Runtime Helpers Available in JS Policies
- `trx.state.get(componentId)` → current component object or `null`
- `trx.state.set(componentId, obj)` → overwrite component state
- `trx.state.update(tx => ...)` → atomic OCC read/write/emit transaction (`tx.get`, `tx.set`, `tx.patch`, `tx.delete`, `tx.emit`, `tx.node`)
- `trx.node(type, id).get(names)` / `.getWithVersion(names)` and `trx.node(type).find(index, key, { limit })` / `.getMany(ids, names)` → read-only lookup of local `"<StateNodeType>"` or cross-namespace `"<target_ns>:<StateNodeType>"` (requires `read_nodes` grant; also available as `tx.node(...)` inside `trx.state.update`)
- `trx.emit(eventType, payload)` → emit a downstream event (local `"<event>"` or cross-namespace `"<target_ns>:<event>"`; must be declared in `output_event_types` via exact match, `"*:<event>"`, or `"*:*"`)
- `trx.now()` → deterministic `Date` object
- `trx.uuid()` → UUID string
- `trx.log.info(msg)` / `trx.log.warn(msg)` / `trx.log.error(msg)`
- `event.owner` → verified caller identity from Keycloak JWT (prefer `event.owner` over trusting payload fields for audit actors)

## 3. Cross-Namespace Lookups & Event Emits (Caller Side)

Declare both `read_nodes` (for cross-namespace lookups on `StateNode` or `ConnectNode` inputs) and `output_event_types` (for cross-namespace emits) explicitly in `flows/manifest.yaml`:

```yaml
state_nodes:
  - state_node_type: Order
    inputs:
      - input_event_type: order.submitted
        read_components: [spec]
        write_components: [spec]
        read_nodes:
          - state_node_type: "org__andorean__inventory:StockItem"
            components: [ledger]
            indexes: [by_warehouse]
        output_event_types:
          - "org__andorean__inventory:stock.reserve"
          - "*:order.callback"          # wildcard target namespace for dynamic callbacks
        policies:
          - policy_id: order_submitted
            script_path: policies/order.submitted.js
```

```js
function onEvent(event, trx) {
  trx.state.update(function(tx) {
    var stock = tx.node("org__andorean__inventory:StockItem", event.payload.sku).get(["ledger"]);
    if (!stock.ledger || stock.ledger.available < event.payload.qty) {
      throw new TrxError("OUT_OF_STOCK", "Insufficient stock");
    }
    tx.patch("spec", { status: "RESERVING" });
    tx.emit("org__andorean__inventory:stock.reserve", {
      order_id: event.instanceId,
      sku: event.payload.sku,
      qty: event.payload.qty
    });
  });
}
```

- **Target namespace requirements:** Target must list `ns/<caller_ns>[@<signer>]` in `namespace.yaml` `acls.read_roles` (for `read_nodes`) and in the receiving `InputNode`'s `allowed_sources` (for cross-namespace emits). Both commit atomically inside the `StateNode` transaction and fail closed if unauthorized or unsigned (when Release Manager attestation is required).

### Policy Best Practices
- **Use ES5-compatible syntax (`var`, `Object.assign`)** for maximum V8/Goja compatibility.
- **Skip no-op writes** on scheduled/idempotent events (compare hash or fields before calling `trx.state.set`) to avoid noisy state history.
- **Keep `onEvent` fast** (< 50ms) — never loop over huge payloads or perform heavy work in JS.
