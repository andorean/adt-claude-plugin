---
name: adt-trx
description: Author, validate, test, and deploy TRX2 event-driven workflows (`namespace.yaml`, `StateNode` entities/components/indexes, `EventType`s, `InputNode`s, `ConnectNode`s + Python plugins + V3 `secrets:` bindings, `flows/manifest.yaml`, and V8 JS policies) for custom ADT-Control plugins. Invoke whenever building persistent state, event workflows, timers, or secret-backed connectors on TRX2.
---

# TRX2 Workflow & Persistence Development (`adt-trx`)

TRX2 is ADT-Control's event-sourced state engine.

> **When to use TRX2:** In many cases a custom plugin does **not** need a TRX setup — use frontend-only (`adt-frontend`) for reading/displaying existing APIs, or `backend/service.py` (`adt-backend`) for stateless data aggregation and tools. Use TRX2 (`trx/` directory + `backend.mode: "trx_namespace"` in `adt-plugin.json`) specifically when you need **workflows**, **stateful business logic / persistent entities**, audit history, secondary indexes, scheduled timers, or secret-slot-backed external connectors.

## 1. Core Building Blocks (At a Glance)

| Concept | Directory | Purpose |
|---|---|---|
| **Namespace** | `trx/namespace.yaml` | Root ID (`custom__org__<org_id>__<plugin_id>`), version, and RBAC `acls` |
| **StateNode (Entity)** | `trx/state/<entity>/{state.yaml, types.ts}` | Persistent entity keyed by `instance_id`, split into independent `components[]` + optional secondary `indexes[]` |
| **EventType** | `trx/events/<domain>/<action>/{event.yaml, types.ts}` | Typed immutable business event (`<domain>.<action>`) |
| **InputNode** | `trx/input/<name>/input.yaml` | Entry point (HTTP API or periodic `interval_sec` timer) with `allowed_sources` |
| **ConnectNode** | `trx/connect/<name>/connect.yaml` | Side-effect node invoking Python plugins on `agent-pod-trx` with V3 `secrets:` bindings |
| **Flow Graph** | `trx/flows/manifest.yaml` | Explicit wiring: `input_event_type` → `read_components` / `write_components` → `policies/*.js` → `output_event_types` |
| **Policy** | `trx/policies/*.js` | Deterministic V8 JS `onEvent(event, trx)` (state transitions & event emission) |

## 2. Read the Right Reference Before Writing Code

- **Namespace naming, ACL principal types (`perm/`, `svc/`, `user/`, `public/`, `ns/`), `StateNode` entities, components & indexes:** [references/namespace-and-entities.md](references/namespace-and-entities.md)
- **`EventType`s, `InputNode`s (API, timers & cross-namespace `ns/` admission):** [references/events-and-inputs.md](references/events-and-inputs.md)
- **`flows/manifest.yaml`, cross-namespace `read_nodes` / emits & V8 JS policies (`onEvent`):** [references/flows-and-policies.md](references/flows-and-policies.md)
- **`ConnectNode`s, Python plugins & Secrets V3 (`secrets:`):** [references/connect-and-secrets.md](references/connect-and-secrets.md)
- **Validating, deploying, testing & calling via `adt-control` TRX proxy:** [references/trx-deploy-and-test.md](references/trx-deploy-and-test.md)

## 3. Working Example (Copy & Adapt)

- Complete validated `custom__org__andorean__shift_notes` namespace: [examples/minimal-namespace/](examples/minimal-namespace/namespace.yaml)

## 4. Mandatory Rules

1. **Strict custom namespace ID:** Must be `custom__org__<org_id>__<plugin_id>` so `adt-control`'s `TrxPluginBridge` allows proxying `/api/orgs/{org}/plugins/{id}/trx/*`.
2. **Start new namespaces at `version: 0`** (or keep local `version` synced with the server via `trx sync` before redeploying).
3. **Never use deprecated `role/` ACL prefixes** — always use typed principals (`perm/org:<org_id>/<role>/a:<action>`, `svc/<service_account_id>`, `user/<email>`, `public/<org_id>/<sub_or_*>`, `public_perm/<org_id>/<res>/<act>`, or `ns/<namespace_pattern>[@<signer>]`).
4. **Cross-namespace access is static & dual-consent (`ns/`):**
   - **Events (`<target_ns>:<event>`):** caller declares `output_event_types` (`"<target_ns>:<event>"`, `"*:<event>"`, or `"*:*"`); target `InputNode.allowed_sources` must explicitly include `ns/<caller_ns>[@<signer>]` (`"*"` never matches cross-namespace callers).
   - **Lookups (`read_nodes`):** caller declares `read_nodes` (`state_node_type: "<target_ns>:<StateNodeType>"`) on `StateNode` or `ConnectNode` inputs; target `namespace.yaml` `acls.read_roles` must explicitly include `ns/<caller_ns>[@<signer>]` (fail-closed when `read_roles` is empty; cross-namespace `write_nodes` is forbidden).
   - **Default attestation:** `ns/<pattern>` requires `release_manager` Ed25519 attestation by default; use `@any` / `@unsigned` only for exact non-wildcard dev/staging namespaces. Never put `ns/` in `acls.admin_roles`.
5. **Always run `trx validate --dir <path>/trx`** before `trx deploy`.
6. **Keep StateNode policies pure & deterministic:** no network calls inside StateNode JS policies (all I/O goes in a `ConnectNode` Python plugin).
