# TRX2 ConnectNodes, Python Plugins & Slot-First Secrets (`trx.andorean.com/v2`)

Use a **`ConnectNode`** when your workflow needs outbound I/O (calling external HTTPS APIs, webhooks, Kafka, or databases) using credentials stored in **TRX Secrets V3 (`trx.andorean.com/v2`)**.

In V3, slots are declared once in the platform-signed catalog (`argo/trx-secret-slots/`), scoped to `global`, `org`, or `org/user`. Plugins simply reference a catalog slot name under `secrets:` — no duplicated `secret_slots` schema and no separate `SecretGroupGrant` rows.

## 1. `connect/<name>/connect.yaml`

```yaml
connect_node_type: webhook_notifier
name: Webhook Notifier
description: "Sends critical shift alerts to an external webhook via agent-pod-trx."
connector_address: agent-andorean-default
```

## 2. Python Plugin Manifest (`plugins/<pkg>/<name>/plugin.yaml`)

Reference a catalog slot under **`secrets:`** (e.g., `org_custom` for custom org integrations, `user_http_connector` for per-user HTTP credentials, or a dedicated platform slot in `argo/trx-secret-slots/slots/`). TRX injects every variable as **`<slot_name>__<VAR>`** (or `<env_prefix>__<VAR>` if `env_prefix` is set):

```yaml
plugin_name: shift_notes.webhook
description: "Posts critical shift handover alerts to an external webhook."
script_path: plugins/shift_notes/webhook/webhook.py
secrets:
  - slot: org_custom
    group: alert_webhook
    required: true
methods:
  - name: send_alert
    description: "POST JSON alert payload to the configured webhook."
    timeout_sec: 15
```

Inside `webhook.py`, read strictly the scoped env vars:
```python
webhook_url = os.environ.get("org_custom__WEBHOOK_URL", "").strip()
webhook_token = os.environ.get("org_custom__WEBHOOK_TOKEN", "").strip()
```

> **Stdlib-first rule:** Write TRX Python plugins using Python 3 standard library (`urllib.request`, `json`, `os`) so they run cleanly even when `ALLOW_PLUGIN_PIP_INSTALL=false`.

## 3. ConnectNode JS Policy (`policies/connect.*.js`)

If the secret group is chosen dynamically at runtime (for example, per-user connector or multi-group org slot), pass `secrets` in the plugin call options:

```js
async function onEvent(event, trx) {
  var p = event.payload || {};
  var res = await trx.plugins.shift_notes.webhook.send_alert(
    {
      shift_id: p.shift_id,
      message: p.message
    },
    {
      secrets: {
        org_custom: "org/" + p.org_id + "/org_custom/alert_webhook"
      }
    }
  ).result({ timeoutMs: 15000 });
  trx.emit("alert.sent", { shift_id: p.shift_id, ok: true, response: res });
}
```

## 4. Managing Secrets After `trx deploy`

Canonical secret paths:
- Global (deployment-wide): `global/<slot>/<group>`
- Org-scoped: `org/<org_id>/<slot>/<group>`
- Org+User-scoped: `org/<org_id>/user/<user_id>/<slot>/<group>`

```sh
# 1. Inspect active slots for this TRX deployment
trx secrets slots --server https://<host>/trx/server

# 2. Create or update a group and set non-secret/secret vars (prefer --stdin for secrets)
trx secrets put org/<org_id>/org_custom/alert_webhook \
  --description="Shift alert webhook" \
  --var WEBHOOK_URL=https://hooks.example.com/shift \
  --server https://<host>/trx/server

printf '<SECRET_TOKEN>' | trx secrets set \
  org/<org_id>/org_custom/alert_webhook WEBHOOK_TOKEN --stdin \
  --server https://<host>/trx/server

# 3. Inspect group metadata (never returns write-only plaintext) and audit trail
trx secrets get org/<org_id>/org_custom/alert_webhook --server https://<host>/trx/server
trx secrets audit org/<org_id>/org_custom/alert_webhook --server https://<host>/trx/server
```
