# Developer CLI Workflow (`adt-plugin` & `trx`)

`adt-plugin` and `trx` share the same unified verbs (`login`, `whoami`, `list`, `validate`, `pull`, `push`, `history`, `rollback`, `delete`). Legacy `trx` verbs (`deploy`, `clone`, `list-namespaces`) remain supported as aliases.

## 1. `adt-plugin` CLI Commands

| Command | Purpose |
|---|---|
| `adt-plugin version` | Verify installation & version |
| `adt-plugin login --server https://<host>` | Browser SSO sign-in (saves `~/.config/adt-plugin/token` with `0600`) |
| `adt-plugin whoami` | Inspect active server URL and JWT identity |
| `adt-plugin init <plugin_id> --org <org_id> [--with-backend]` | Scaffold a starter plugin directory + `.gitignore` |
| `adt-plugin validate --dir <path> --org <org_id>` | Offline manifest, import, conflict-marker, Python AST, and archive checks |
| `adt-plugin pull --org <org_id> --plugin <id> --dir <path> [--merge] [--force]` | Download editable source tree & record `.adt-sync/` base snapshot |
| `adt-plugin push --org <org_id> --dir <path> [--expected-hash <h>] [--force] [--dry-run]` | Validate, bundle, compute SHA-384, CAS-guarded upload (`If-Match`), hot-reload live tabs (~2s) |
| `adt-plugin list --org <org_id>` | List installed custom plugins, build hashes, and entry URLs |
| `adt-plugin history --org <org_id> --plugin <plugin_id>` | List recent retained release hashes, authors, and timestamps |
| `adt-plugin rollback --org <org_id> --plugin <plugin_id> --hash <h>` | Atomically restore a retained release hash (~2s live reload) |
| `adt-plugin delete --org <org_id> --plugin <plugin_id>` | Remove plugin, unload from open tabs, and evict runner cache |

> **Headless / CI:** pass `--flow device` on login, or set `ADT_PLUGIN_SERVER` and `ADT_PLUGIN_TOKEN` env vars.

## 2. `trx` CLI Commands (for `trx/` namespaces)

If `trx` is not on PATH, invoke `"${CLAUDE_PLUGIN_ROOT}/bin/trx"` directly (or run `/adt-dev:install` to symlink it into `~/.local/bin/trx`).

| Command | Purpose |
|---|---|
| `trx login --server https://<host>` | Authenticate against Keycloak OIDC (`~/.config/trx/token`) |
| `trx whoami` | Inspect active token claims and expiry |
| `trx list --server https://<host>/trx/server` | List deployed namespaces (alias: `list-namespaces`) |
| `trx validate --dir <path>/trx` | Offline validation of `namespace.yaml`, schemas, conflict markers, `flows/manifest.yaml`, and policies |
| `trx pull --namespace <ns> --dir <path>/trx --server https://<host>/trx/server [--merge] [--force]` | Download & unpack live namespace into editable directory tree + `.adt-sync/` base |
| `trx push --dir <path>/trx --server https://<host>/trx/server [--expected-version <v>] [--force] [--dry-run]` | CAS-guarded deploy (`If-Match` from `.adt-sync/`); alias: `trx deploy` |
| `trx history --namespace <ns> --server https://<host>/trx/server` | List deployed version history |
| `trx rollback --namespace <ns> --version <v> --server https://<host>/trx/server` | Restore a previous version atomically |
| `trx send-event --namespace <ns> --event-type <type> --payload '<json>' --worker https://<host>/trx/worker` | Send a live test event |
| `trx get-instance --namespace <ns> --type <StateNode> --id <instance_id> --worker https://<host>/trx/worker` | Inspect live state after sending an event |
| `trx secrets group list --server https://<host>/trx/server` | List TRX v2 SecretGroups (when using `ConnectNode` plugins with `secret_slots`) |
| `trx secrets plugin-env --namespace <ns> --server https://<host>/trx/server` | Verify all `secret_slots` bindings (`declared_count == configured_count`, `missing_required == []`) |

## 3. Recommended Deploy Order

Always deploy in this order so the UI never mounts before its backend/workflow exists:

1. `adt-plugin validate --dir <dir> --org <org_id>`
2. *(If `trx/` exists)* `trx validate --dir <dir>/trx` → `trx push --dir <dir>/trx --server https://<host>/trx/server`
3. `adt-plugin push --org <org_id> --dir <dir> --server https://<host>`
4. Verify live (`adt-plugin list`, health/API check, `adt tools list`, and TRX instance check if applicable).

## 4. Common Errors & Fixes

| Error | Cause | Fix |
|---|---|---|
| `401 Unauthorized` / `token expired` | Local CLI token expired | Ask the user to run `/adt-dev:login` (or `adt-plugin login` / `trx login`), then retry |
| `403 Forbidden` on `adt-plugin push` | User lacks org admin `write` permission | Require `perm/org:<org_id>/admin/a:write` for the target org |
| `409 Conflict` on `push` | Another user pushed a newer `build_hash` / TRX `version` | Run `adt-plugin pull --merge` or `trx pull --merge`, resolve any conflicts, re-validate, and push again (never blindly `--force`) |
| `503 CUSTOM_SERVICE_RUNNER_DISABLED` | Target deployment does not have `custom-service-pod` enabled | Check with cluster admin or switch to `andorean-staging` / `backend.mode: "trx_namespace"` |
| `400 collision` on push | `app_id`, `component_id`, or tool name matches a built-in ID | Prefix all IDs with `<plugin_id>_` |
| `400 merge conflict markers` | Unresolved `<<<<<<< / ======= / >>>>>>>` lines remain | Resolve conflicts cleanly and re-run `validate` |
