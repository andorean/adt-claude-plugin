---
description: Pull an existing deployed custom plugin and/or TRX2 namespace into a local editable directory with safe conflict detection
argument-hint: "<plugin_id> --org <org_id> [--dir <path>] [--merge] [--force] [--server <url>]"
---

Pull a live custom plugin (and its TRX2 namespace if configured) safely without silently overwriting local edits.

1. Read `skills/adt-dev/references/git-and-sync.md` first.
2. Parse `<plugin_id>`, `--org <org_id>`, `--dir <path>` (default `./<plugin_id>`), `--merge`, `--force`, and `--server` from `$ARGUMENTS`.
3. If inside a Git repository, check `git status --short` first and warn if there are uncommitted changes before pulling.
4. **Pull the plugin source bundle:**
   ```sh
   adt-plugin pull --org "$ORG_ID" --plugin "$PLUGIN_ID" --dir "$DIR" [--merge] [--force]
   ```
   - If exit code is `1` because the destination has local modifications, **do not pass `--force` automatically**. Ask the user whether to run with `--merge` (3-way merge) or pull into a fresh directory.
   - If exit code is `2`, list every file with `<<<<<<< / ======= / >>>>>>>` conflict markers and help the user resolve them cleanly before running `/adt-dev:test`.
5. **If `adt-plugin.json` declares `backend.mode == "trx_namespace"`**, also pull the matching TRX2 namespace into `$DIR/trx`:
   ```sh
   trx pull --namespace "custom__org__${ORG_ID}__${PLUGIN_ID}" --dir "$DIR/trx" --server "$URL/trx/server" [--merge] [--force]
   ```
6. Summarize the pulled version (`build_hash` and/or TRX `version`), file count, and any merged or conflicted files.
