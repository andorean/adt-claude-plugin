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
