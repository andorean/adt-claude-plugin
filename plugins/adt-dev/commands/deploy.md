---
description: Validate, deploy TRX2 (if present), hot-push the plugin bundle (~2s), verify live, and print direct links
argument-hint: "[--dir <path>] [--org <org_id>] [--server <url>]"
---

Deploy an ADT custom plugin package end-to-end and return clickable live links.

1. Read `skills/adt-dev/references/post-deploy-links.md` and `skills/adt-dev/references/git-and-sync.md` to ensure safe CAS push, conflict handling, and complete live links.
2. Locate the plugin directory (`adt-plugin.json`), `org_id`, and server URL (`--server`, `ADT_PLUGIN_SERVER`, `~/.config/adt-plugin/config.json`, or `https://adt.andorean.com`). If inside a Git repository, check `git status --short` and remind the user to commit/sync Git changes.
3. **Pre-flight validation:** run `adt-plugin validate --dir "$DIR" --org "$ORG_ID"` (and `trx validate --dir "$DIR/trx"` if `trx/namespace.yaml` exists). Stop if validation fails (including any unresolved merge conflict markers).
4. **Push TRX2 namespace first (if `trx/namespace.yaml` exists):**
   ```sh
   trx push --dir "$DIR/trx" --server "$URL/trx/server"
   ```
   Verify the namespace matches `custom__org__<org_id>__<plugin_id>` before pushing. (Legacy `trx deploy` remains supported as an alias.)
   - On **`HTTP 409 Conflict`**, do **not** auto-pass `--force`. Run `trx pull --namespace <ns> --dir "$DIR/trx" --server "$URL/trx/server" --merge`, resolve any conflicts, re-validate, and push again.
5. **Push the custom plugin bundle (~2s hot-reload to all open browser tabs):**
   ```sh
   adt-plugin push --org "$ORG_ID" --dir "$DIR" --server "$URL"
   ```
   - On **`HTTP 409 Conflict`**, do **not** auto-pass `--force`. Run `adt-plugin pull --org "$ORG_ID" --plugin "$PLUGIN_ID" --dir "$DIR" --merge`, resolve any conflicts, re-validate, and push again.
   - If exit code indicates expired auth, ask the user to run `/adt-dev:login` and retry.
6. **Live smoke verification:**
   - Confirm the plugin appears in `adt-plugin list --org "$ORG_ID"`.
   - If `backend.mode == "custom_service"` has a `/health` or GET route, verify it returns `200 OK` (or confirm via `adt call` if a tool wraps it).
   - If `tools.json` exists and `adt` is installed, verify `adt tools list --search <plugin_id>`.
7. **Print direct clickable links** (exact format from `post-deploy-links.md`):
   - **Open App / Screen:** `https://<host>/?org=<org_id>&app=<app_id>&screen=<screen_id>`
   - **Backend API (if any):** `https://<host>/api/orgs/<org_id>/plugins/<plugin_id>/api/<route>`
   - **TRX Console (if any):** `https://<host>/trx/console` (`custom__org__<org_id>__<plugin_id>`)
   - **Tool CLI / Chat prompt example (if any)**
