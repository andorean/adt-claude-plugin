---
description: Sign in to ADT-Control and TRX for plugin and workflow deployment
argument-hint: "[--server <url>] [--flow auto|browser|device|none]"
---

Authenticate `adt-plugin` (and `trx` if deploying TRX2 namespaces).

1. Verify `adt-plugin` is installed (`command -v adt-plugin`, then `~/.local/bin/adt-plugin`). If missing, ask the user to run `/adt-dev:install` first.
2. Determine the server URL:
   - Use `--server <url>` from `$ARGUMENTS`, else `ADT_PLUGIN_SERVER`, else `server` from `~/.config/adt-plugin/config.json`, else `https://adt.andorean.com`.
3. Sign in to `adt-plugin`:
   ```sh
   adt-plugin login --server "$URL"
   ```
   (Pass `--flow device` only in headless/SSH sessions, or `--flow none` for local unauthenticated dev servers.)
   Browser SSO opens a tab and waits for callback — tell the user to finish sign-in in their browser.
4. If the user is also developing/deploying TRX namespaces (`trx/`), sign in to `trx` against the same server:
   ```sh
   trx login --server "$URL"
   ```
5. Confirm authentication works by running `adt-plugin list --org <org_id>` (if org is known) or checking `adt whoami` if `adt` is also installed.
6. **Never** read, print, or copy `~/.config/adt-plugin/token` or `~/.config/trx/token`.
