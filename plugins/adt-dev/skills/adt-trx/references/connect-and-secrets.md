# TRX2 ConnectNodes, Python Plugins & Slot-First Secrets (`trx.andorean.com/v2`)

Use a **`ConnectNode`** when your workflow needs outbound I/O (calling external HTTPS APIs, webhooks, Kafka, or databases) using credentials stored in **TRX Secrets V3 (`trx.andorean.com/v2`)**.

Slots are declared once in the Release-Manager-signed catalog (`argo/configs/trx-secret-slots/`), scoped to `global`, `org`, or `org/user`. Each plugin binds only the catalog slot names it consumes under `secrets:` in `plugin.yaml`, and `trx-worker` resolves the scoped group, enforces catalog `read` principals and group `restrictions`, and injects variables at runtime.

## 1. `connect/<name>/connect.yaml`

```yaml
connect_node_type: webhook_notifier
name: Webhook Notifier
description: "Sends critical shift alerts to an external webhook via agent-pod-trx."
target_connector:
  type: AGENT
  address: agent-andorean-default
```

## 2. Python Plugin Manifest (`plugins/<pkg>/<name>/plugin.yaml`)

Reference catalog slots under **`secrets:`** as a `slot_name: group_name` YAML mapping (for example, `org_custom` for custom org integrations, `user_custom` / `user_http_connector` for per-user credentials, or a dedicated platform slot in `argo/configs/trx-secret-slots/slots/`). TRX injects every variable into the plugin subprocess as **`<slot_name>__<VAR>`** (for `file_memory`/`file_disk` vars, `<slot_name>__<VAR>` holds the `0600` materialized file path):

```yaml
plugin_name: shift_notes.webhook
description: "Posts critical shift handover alerts to an external webhook."
script_path: plugins/shift_notes/webhook/webhook.py
secrets:
  org_custom: alert_webhook
methods:
  - name: send_alert
    timeout_sec: 15
```

- **Static group binding:** set `org_custom: alert_webhook` to always resolve `org/<org_id>/org_custom/alert_webhook`.
- **Dynamic per-call group binding:** set `org_custom: ""` (or override the default per call) and pass `secrets: { org_custom: "<group_name>" }` in the ConnectNode JS call.

Inside `webhook.py`, read strictly the slot-scoped env vars:
```python
webhook_url = os.environ.get("org_custom__WEBHOOK_URL", "").strip()
webhook_token = os.environ.get("org_custom__WEBHOOK_TOKEN", "").strip()
```

> **Stdlib-first rule:** Write TRX Python plugins using Python 3 standard library (`urllib.request`, `json`, `os`) so they run cleanly even when `ALLOW_PLUGIN_PIP_INSTALL=false`.

## 3. ConnectNode JS Policy (`policies/connect.*.js`)

If the secret group is chosen dynamically at runtime (for example, a per-user connector or multi-group org slot), pass `secrets` in `.result({...})` with the **group name** only (`trx-worker` derives `global`, `org/<org_id>`, or `org/<org_id>/user/<user_id>` automatically from the slot's declared scope and verified execution context):

```js
export async function onEvent(event, trx) {
  var p = event.payload || {};
  var res = await trx.plugins.shift_notes.webhook.send_alert({
    shift_id: p.shift_id,
    message: p.message
  }).result({
    timeoutMs: 15000,
    secrets: {
      org_custom: p.webhook_group || "alert_webhook"
    }
  });
  trx.emit("alert.sent", { shift_id: p.shift_id, ok: true, response: res });
}
```

## 4. Managing Secrets After `trx push`

Canonical secret paths:
- Global (deployment-wide): `global/<slot>/<group>`
- Org-scoped: `org/<org_id>/<slot>/<group>`
- Org+User-scoped: `org/<org_id>/user/<user_id>/<slot>/<group>`

```sh
# 1. Inspect active signed slots for this TRX deployment
trx secrets slots --server https://<host>/trx/server

# 2. Create or update a group with non-secret vars and optional narrowing restrictions
trx secrets put org/<org_id>/org_custom/alert_webhook \
  --description="Shift alert webhook" \
  --var WEBHOOK_URL=https://hooks.example.com/shift \
  --restrict-read plugin:shift_notes.webhook \
  --server https://<host>/trx/server

# 3. Set or rotate a secret variable via stdin (or --value-file) to keep values out of shell history
printf '<SECRET_TOKEN>' | trx secrets set \
  org/<org_id>/org_custom/alert_webhook WEBHOOK_TOKEN --stdin \
  --server https://<host>/trx/server

# 4. Inspect group metadata (never returns write-only plaintext) and audit trail
trx secrets get org/<org_id>/org_custom/alert_webhook --server https://<host>/trx/server
trx secrets audit org/<org_id>/org_custom/alert_webhook --server https://<host>/trx/server
```
