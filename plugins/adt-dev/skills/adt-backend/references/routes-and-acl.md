# Backend Routes & Permission ACLs

## 1. Declaring Routes in `adt-plugin.json`

Every route exposed by `backend/service.py` must be listed in `adt-plugin.json`:

```json
{
  "backend": {
    "mode": "custom_service",
    "runtime": "python3",
    "entry": "backend/service.py",
    "timeout_sec": 15,
    "routes": [
      {
        "path": "/health",
        "methods": ["GET"],
        "permissions": [["plugin_ore_calc", "read"]]
      },
      {
        "path": "/calculate",
        "methods": ["POST"],
        "permissions": [["plugin_ore_calc", "write"]]
      }
    ]
  },
  "permissions": [
    ["plugin_ore_calc", "read"],
    ["plugin_ore_calc", "write"]
  ]
}
```

## 2. How Requests Are Routed

| Layer | Path |
|---|---|
| **External / Frontend / Proxy URL** | `/api/orgs/{org_id}/plugins/{plugin_id}/api/calculate` |
| **Path seen by `backend/service.py`** | `/calculate` |

Inside your frontend component, always build the URL using the active org from `sdk.useAuthSession()`:

```js
const orgId = session?.organization?.org_id;
const resp = await sdk.http.post(`/api/orgs/${orgId}/plugins/ore_calc/api/calculate`, { values });
```

## 3. Permission Enforcement

- Core `ServicePluginBridge` verifies:
  1. Valid Keycloak JWT
  2. Caller is a member of `{org_id}` and `{org_id}` is enabled on the instance
  3. Caller satisfies the route's `permissions` (`admin` role satisfies all org permissions; regular users need the matching `perm/org:<org_id>/plugin_<plugin_id>/a:<action>` role)
- All custom permissions declared in `adt-plugin.json` must start with `plugin_<plugin_id>`.
- You cannot register core paths (`/api/auth/*`, `/api/instance/*`, `/api/cli/*`, `/ws`, etc.) — all plugin routes live strictly under `/api/orgs/{org_id}/plugins/{plugin_id}/api/`.
