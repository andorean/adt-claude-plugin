# TRX2 Namespace, StateNode Entities, Components & Indexes

## 1. `namespace.yaml`

Custom plugin namespaces **must** use the `custom__org__<org_id>__<plugin_id>` naming convention:

```yaml
namespace_id: custom__org__andorean__shift_notes
version: 0
description: "Persistent shift handover notes for Andorean operations."
acls:
  read_roles:
    - "perm/org:andorean/admin/a:read"
    - "perm/org:andorean/admin/a:write"
    - "perm/org:andorean/plugin_shift_notes/a:read"
  write_roles:
    - "perm/org:andorean/admin/a:write"
    - "perm/org:andorean/plugin_shift_notes/a:write"
  admin_roles:
    - "perm/org:andorean/admin/a:write"
```

- New namespaces start at `version: 0`; `trx deploy` commits `v1` and writes `version: 1` back into local `namespace.yaml`.
- Never use `role/...` prefixes in `acls`. Use typed principals:

### Supported ACL Principal Types (`acls` & `InputNode.allowed_sources`)

| Prefix | Matches | Valid In | Example |
|---|---|---|---|
| `perm/<permission>` | Workforce `auth-matic` permission or group | `read_roles`, `write_roles`, `admin_roles`, `allowed_sources` | `perm/org:andorean/operator/a:write` |
| `svc/<client_id>` | OAuth2 `client_credentials` service account | `read_roles`, `write_roles`, `admin_roles`, `allowed_sources` | `svc/sa__org__andorean__sync` |
| `user/<email>` | Workforce human user | `read_roles`, `write_roles`, `admin_roles`, `allowed_sources` | `user/alice@andorean.com` |
| `public/<org_id>/<sub_or_*>` | Customer/public user in `<org_id>` | `read_roles`, `write_roles`, `allowed_sources` *(never `admin_roles`)* | `public/andorean/*` |
| `public_perm/<org_id>/<res>/<act>` | Public user permission/group in `<org_id>` | `read_roles`, `write_roles`, `allowed_sources` *(never `admin_roles`)* | `public_perm/andorean/orders/write` |
| `ns/<ns_pattern>[@<signer>]` | Peer TRX namespace (cross-namespace caller) | `read_roles` *(cross-ns lookups)*, `allowed_sources` *(cross-ns events)* — **never `admin_roles`** | `ns/org__andorean__checkout` |

### Namespace-Wide ACL for Cross-Namespace Lookups (`acls.read_roles`)
To allow another TRX namespace to read your `StateNode` components and secondary indexes via `read_nodes`, add an explicit `ns/...` entry to `namespace.yaml` `acls.read_roles`:

```yaml
acls:
  read_roles:
    - "perm/org:andorean/plugin_inventory/a:read"
    - "ns/org__andorean__checkout"                           # Release-Manager-signed only (default)
    - "ns/org__andorean__billing@svc/release-manager-prod"   # exact RM signing key
    - "ns/org__andorean__*"                                  # org wildcard (signed RM only)
    - "ns/custom__org__andorean__dev_tool@any"               # dev/unsigned opt-in (exact ID only)
```

- **Fail-closed:** An empty `read_roles: []` denies all cross-namespace lookups (even though it is open to authenticated external HTTP readers).
- **Signer constraints (`@<signer>`):** omitting `@<signer>` defaults to `release_manager` Ed25519 deploy attestation. Supported explicit values: `@release_manager`, `@svc/<run_by>`, `@trx_self`, `@user/<email>`, and `@any` / `@unsigned` (dev only; cannot be combined with `*` wildcards). Unscoped `ns/*` requires `@svc/<run_by>`.
- **Read-only boundary:** `acls.read_roles` grants read-only access across all `StateNode`s and indexes in the namespace; cross-namespace state mutations must go through cross-namespace events into an `InputNode`.

## 2. `StateNode` (`state/<entity>/state.yaml` + `types.ts`)

Split each entity into **cohesive components** (e.g. `spec` vs `status`, or `details` vs `review`) so independent updates don't overwrite each other and component history stays compact:

```yaml
state_node_type: ShiftNote
name: Shift Handover Note
description: "One shift handover record keyed by shift_id and note_id."
instance_id: "<shift_id>:<note_id>"
components:
  - component_id: details
    display_name: Note Details
    description: "Author, shift, severity, and handover message."
    retention:
      max_states: 20
  - component_id: ack
    display_name: Acknowledgement
    description: "Incoming supervisor acknowledgement state."
    retention:
      max_states: 10
indexes:
  - index_name: shift_note_by_shift
    component_source: details
    fields:
      - shift_id
```

### Companion `state/<entity>/types.ts`
Document the exact JSON shape of each component as TypeScript interfaces:

```ts
export interface ShiftNoteDetails {
  note_id: string;
  shift_id: string;
  author: string;
  severity: "info" | "warn" | "critical";
  message: string;
  created_at: string;
}

export interface ShiftNoteAck {
  acknowledged: boolean;
  acknowledged_by?: string;
  acknowledged_at?: string;
}
```

### Best Practices
- Choose a deterministic `instance_id` template (e.g. `<note_id>` or `<shift_id>:<note_id>`) whose placeholders match `instance_mapping.params` in `flows/manifest.yaml`.
- Add secondary `indexes` for every common list/filter query (e.g. `by_shift`, `by_site`, `by_status`) so the UI never scans every instance.
- Set `retention.max_states` appropriately (`5`–`50`) to keep `TrxStateComponentHistory` bounded.
