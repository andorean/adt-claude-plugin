# TRX2 Events & InputNodes

## 1. `EventType` (`events/<domain>/<action>/event.yaml` + `types.ts`)

Name events in past-tense or intent `<domain>.<action>` form (e.g. `shift_note.recorded`, `shift_note.acknowledged`, `report.requested`).

**`events/shift_note/recorded/event.yaml`:**
```yaml
event_type: shift_note.recorded
name: Shift Note Recorded
description: "Records a new or updated shift handover note."
payload_type: ShiftNoteRecordedPayload
```

**`events/shift_note/recorded/types.ts`:**
```ts
export interface ShiftNoteRecordedPayload {
  shift_id: string;
  note_id: string;
  severity?: "info" | "warn" | "critical";
  message: string;
}
```

## 2. `InputNode` (`input/<name>/input.yaml`)

### API InputNode (receives events from Frontend, `tools.json`, or `trx send-event`)
```yaml
input_node_type: shift_notes_api
name: Shift Notes API
description: "Authenticated entry point for recording and acknowledging shift notes."
allowed_sources:
  - "perm/org:andorean/admin/a:write"
  - "perm/org:andorean/plugin_shift_notes/a:write"
input_events:
  - shift_note.recorded
  - shift_note.acknowledged
```

### Periodic Timer InputNode (scheduled reconciliation / alerts)
```yaml
input_node_type: shift_summary_timer
name: Shift Summary Timer (15m)
description: "Emits shift_summary.requested every 15 minutes."
interval_sec: 900
allowed_sources:
  - "perm/org:andorean/admin/a:write"
input_events:
  - shift_summary.requested
```

Every externally sent event must be listed in at least one `InputNode`'s `input_events[]`, and the caller must satisfy `allowed_sources` (plus namespace `acls.write_roles`).

### Cross-Namespace Event InputNode (`ns/<caller_ns>[@<signer>]`)
Cross-namespace emits (`"<target_ns>:<event>"`) **always** enter through a request `InputNode` on the target namespace — peer namespaces can never inject straight into internal `StateNode`s or `ConnectNode`s:

```yaml
input_node_type: peer_reservations
name: Peer Namespace Reservations
description: "Accepts stock.reserve events from Release-Manager-signed peer namespaces."
allowed_sources:
  - "ns/org__andorean__checkout"                           # requires release_manager attestation (default)
  - "ns/org__andorean__ops@svc/release-manager-prod"       # pinned to exact RM signer
  - "ns/custom__org__andorean__checkout_dev@any"           # exact dev/unsigned opt-in (staging only)
input_events:
  - stock.reserve
```

- **Bare `"*"` never matches cross-namespace callers:** Existing `InputNode`s with `allowed_sources: ["*"]` remain closed to other namespaces until an explicit `ns/...` entry is added.
- **No duplicate `acls.write_roles` needed:** Cross-namespace emit authorization is scoped strictly to the receiving `InputNode`'s `input_events`.
- **Multiple `InputNode`s for one event:** You may separate external human API ingress (`api/input.yaml`) from peer namespace ingress (`peers/input.yaml`) for the same event — the worker checks all matching `InputNode`s.
- **Lineage:** Received events have `event.sender = "ns:<caller_ns>:state:<Node>"` (or `connect:<Node>`) and inherit `event.owner` for audit/row-level checks (never as ambient privilege).
