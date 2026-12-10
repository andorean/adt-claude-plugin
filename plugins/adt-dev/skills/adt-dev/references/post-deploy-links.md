# Post-Deploy Links & Handover Guideline

Every time you finish deploying a custom plugin (via `/adt-dev:deploy` or `adt-plugin push`), **always** present direct clickable links and ready-to-run test commands so the user can open and verify their new app in one click.

## 1. Exact ADT-Control URL Format

ADT-Control's URL router (`frontend/src/url/urlManager.ts`) supports query parameters:

```text
https://<server_host>/?org=<org_id>&app=<app_id>&screen=<screen_id>
```

- Omit `&site=<site_id>` unless the app is site-scoped (add `&site=<site_id>` when targeting a specific site).
- `<server_host>` comes from the `--server` URL used in `adt-plugin push` (for example `adt-staging.andorean.com` or `adt.andorean.com`).
- `<app_id>` is the `id` passed to `sdk.applicationRegistry.register({ id: ... })` — or the existing app ID when extending an existing app with `addScreen` / `attachComponent`.
- `<screen_id>` is `defaultScreenId` (new app) or the added/extended `screen.id`.

> **Hot-reload note:** Open browser tabs for `<org_id>` receive `PLUGINS_UPDATED` over WebSocket and mount the new app/screen automatically within ~2 seconds — no page refresh required (though opening the direct link jumps straight to the app/screen).

## 2. Standard Handover Block to Print After Every Deploy

Include only the rows that apply to the deployed plugin:

```markdown
### Deployed & Live (`<plugin_id>` · build `<build_hash>`)

- **Open in ADT-Control:** https://<server_host>/?org=<org_id>&app=<app_id>&screen=<screen_id>
- **Backend API Base:** `https://<server_host>/api/orgs/<org_id>/plugins/<plugin_id>/api/`
  - Health / sample route: `GET /api/orgs/<org_id>/plugins/<plugin_id>/api/health`
- **TRX2 Namespace:** `custom__org__<org_id>__<plugin_id>` (v`<version>`) — inspect in [TRX Console](https://<server_host>/trx/console)
- **CLI / Chat Tools:**
  - Verify discovery: `adt tools list --search <plugin_id>`
  - Sample call: `adt call <tool_name> --json '{...}'`
  - Try in ADT Chat: *"<natural-language example prompt that invokes the tool>"*
- **Rollback / Remove:** `adt-plugin delete --org <org_id> --plugin <plugin_id>`
```
