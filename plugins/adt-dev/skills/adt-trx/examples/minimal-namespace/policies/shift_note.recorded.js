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
