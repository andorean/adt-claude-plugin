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
- Never use `role/...` prefixes in `acls` — always use `perm/org:<org_id>/<role>/a:<action>` or `svc/<sa_id>`.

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
