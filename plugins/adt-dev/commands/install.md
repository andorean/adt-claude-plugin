---
description: Install or update the `adt-plugin` and `trx` developer CLIs (SHA-256 verified)
argument-hint: "[<server_url>]"
---

Install or update the ADT developer CLIs (`adt-plugin` and `trx`).

1. Resolve the ADT-Control server base URL in this order:
   - The URL passed in `$ARGUMENTS` (must start with `http://` or `https://`).
   - `ADT_PLUGIN_SERVER`, or `server` in `~/.config/adt-plugin/config.json`, or `ADT_API_URL`.
   - Default to `https://adt.andorean.com` (tell the user which URL is being used and that they can pass e.g. `/adt-dev:install https://adt-staging.andorean.com`).
2. Install or update `adt-plugin` using the server's checksum-verified installer:
   ```sh
   curl -fsSL "$URL/api/cli/install.sh" | ADT_API_URL="$URL" sh -s -- adt-plugin
   ```
3. Install `trx` CLI:
   - First check if the server offers `trx` via `/api/cli/dist/checksums.txt`. If present, install it with:
     ```sh
     curl -fsSL "$URL/api/cli/install.sh" | ADT_API_URL="$URL" sh -s -- trx
     ```
   - Otherwise, install a symlink to the pure-Python stdlib `trx` bundled inside this plugin into `/usr/local/bin/trx` (if writable) or `~/.local/bin/trx`:
     ```sh
     mkdir -p "$HOME/.local/bin" && ln -sf "${CLAUDE_PLUGIN_ROOT}/bin/trx" "$HOME/.local/bin/trx"
     ```
4. Verify both CLIs work:
   ```sh
   adt-plugin version
   trx --help
   ```
5. Optionally check whether `esbuild` (`npx esbuild --version` or `command -v esbuild`) is available if the user plans to author TypeScript/TSX frontend plugins (plain ESM `frontend/entry.js` requires no Node/esbuild).
6. Remind the user to run `/adt-dev:login` next if they have not signed in yet.
