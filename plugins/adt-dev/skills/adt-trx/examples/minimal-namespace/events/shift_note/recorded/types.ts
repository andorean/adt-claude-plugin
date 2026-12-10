export interface ShiftNoteRecordedPayload {
  shift_id: string;
  note_id: string;
  severity?: "info" | "warn" | "critical";
  message: string;
}
