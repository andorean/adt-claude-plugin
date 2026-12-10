---
description: View release history and roll back a custom plugin and/or TRX2 namespace to a previous known-good version
argument-hint: "<plugin_id> --org <org_id> [--hash <build_hash>] [--trx-version <v>] [--server <url>]"
---

Inspect release history and atomically roll back a custom plugin and/or TRX2 namespace.

1. Parse `<plugin_id>`, `--org <org_id>`, optional `--hash <build_hash>`, optional `--trx-version <v>`, and `--server` from `$ARGUMENTS`.
2. **Inspect history first** (especially if `--hash` / `--trx-version` was not supplied):
   ```sh
   adt-plugin history --org "$ORG_ID" --plugin "$PLUGIN_ID"
   # If TRX namespace exists:
   trx history --namespace "custom__org__${ORG_ID}__${PLUGIN_ID}" --server "$URL/trx/server"
   ```
   Present the available retained releases / versions clearly and confirm the target version with the user if not explicitly specified.
3. **Execute rollback:**
   ```sh
   # Plugin rollback (~2s live hot-reload)
   adt-plugin rollback --org "$ORG_ID" --plugin "$PLUGIN_ID" --hash "$TARGET_HASH"
   # TRX rollback (if requested)
   trx rollback --namespace "custom__org__${ORG_ID}__${PLUGIN_ID}" --version "$TARGET_TRX_VER" --server "$URL/trx/server"
   ```
4. Verify with `adt-plugin list --org "$ORG_ID"` (and `trx list --server "$URL/trx/server"` if applicable) and report the restored `build_hash` / `version`.
