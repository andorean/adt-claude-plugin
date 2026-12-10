export interface ShiftNoteDetails {
  note_id: string;
  shift_id: string;
  author: string;
  severity: "info" | "warn" | "critical";
  message: string;
  created_at: string;
  updated_at: string;
}

export interface ShiftNoteAck {
  acknowledged: boolean;
  acknowledged_by?: string;
  acknowledged_at?: string;
}
