# Developer CLI Workflow (`adt-plugin` & `trx`)

## 1. `adt-plugin` CLI Commands

| Command | Purpose |
|---|---|
| `adt-plugin version` | Verify installation & version |
| `adt-plugin login --server https://<host>` | Browser SSO sign-in (saves `~/.config/adt-plugin/token` with `0600`) |
| `adt-plugin init <plugin_id> --org <org_id> [--with-backend]` | Scaffold a starter plugin directory |
| `adt-plugin validate --dir <path> --org <org_id>` | Offline manifest, import, Python AST, and archive checks |
| `adt-plugin push --org <org_id> --dir <path> [--server https://<host>]` | Validate, bundle (`esbuild` if `.ts`/`.tsx`), compute SHA-384, upload tar.gz, hot-reload live tabs (~2s) |
| `adt-plugin list --org <org_id>` | List installed custom plugins, build hashes, and entry URLs |
| `adt-plugin delete --org <org_id> --plugin <plugin_id>` | Remove plugin, unload from open tabs, and evict runner cache |

> **Headless / CI:** pass `--flow device` on login, or set `ADT_PLUGIN_SERVER` and `ADT_PLUGIN_TOKEN` env vars.

## 2. `trx` CLI Commands (for `trx/` namespaces)

If `trx` is not on PATH, invoke `"${CLAUDE_PLUGIN_ROOT}/bin/trx"` directly (or run `/adt-dev:install` to symlink it into `~/.local/bin/trx`).

| Command | Purpose |
|---|---|
| `trx login --server https://<host>` | Authenticate against Keycloak OIDC (`~/.config/trx/token`) |
| `trx validate --dir <path>/trx` | Offline validation of `namespace.yaml`, schemas, `flows/manifest.yaml`, and policies |
| `trx deploy --dir <path>/trx --server https://<host>/trx/server` | Deploy/upgrade the versioned namespace bundle (updates `version` in `namespace.yaml`) |
| `trx sync --dir <path>/trx --server https://<host>/trx/server` | Pull/merge latest server version if local `version` is behind |
| `trx send-event --namespace <ns> --event <type> --payload '<json>' --server https://<host>/trx/worker` | Send a live test event |
| `trx get-instance --namespace <ns> --state <StateNode> --id <instance_id> --server https://<host>/trx/worker` | Inspect live state after sending an event |
| `trx secrets group list --server https://<host>/trx/server` | List TRX v2 SecretGroups (when using `ConnectNode` plugins with `secret_slots`) |
| `trx secrets plugin-env --namespace <ns> --server https://<host>/trx/server` | Verify all `secret_slots` bindings (`declared_count == configured_count`, `missing_required == []`) |

## 3. Recommended Deploy Order

Always deploy in this order so the UI never mounts before its backend/workflow exists:

1. `adt-plugin validate --dir <dir> --org <org_id>`
2. *(If `trx/` exists)* `trx validate --dir <dir>/trx` → `trx deploy --dir <dir>/trx --server https://<host>/trx/server`
3. `adt-plugin push --org <org_id> --dir <dir> --server https://<host>`
4. Verify live (`adt-plugin list`, health/API check, `adt tools list`, and TRX instance check if applicable).

## 4. Common Errors & Fixes

| Error | Cause | Fix |
|---|---|---|
| `401 Unauthorized` / `token expired` | Local CLI token expired | Ask the user to run `/adt-dev:login` (or `adt-plugin login` / `trx login`), then retry |
| `403 Forbidden` on `adt-plugin push` | User lacks org admin `write` permission | Require `perm/org:<org_id>/admin/a:write` for the target org |
| `503 CUSTOM_SERVICE_RUNNER_DISABLED` | Target deployment does not have `custom-service-pod` enabled | Check with cluster admin or switch to `andorean-staging` / `backend.mode: "trx_namespace"` |
| `400 collision` on push | `app_id`, `component_id`, or tool name matches a built-in ID | Prefix all IDs with `<plugin_id>_` |
| `version conflict` on `trx deploy` | Server namespace version is ahead of local `namespace.yaml` | Run `trx sync --dir <dir>/trx --server https://<host>/trx/server`, then redeploy |
