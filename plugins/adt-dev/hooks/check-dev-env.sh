#!/bin/sh
# Non-blocking, offline SessionStart readiness check for the adt-dev plugin.
# Never makes network calls, never reads or prints token contents, and always exits 0.
set -u

missing=""

if ! command -v adt-plugin >/dev/null 2>&1; then
  if [ -n "${HOME:-}" ] && [ -x "$HOME/.local/bin/adt-plugin" ]; then
    printf '%s\n' "adt-plugin is installed in ~/.local/bin (not on PATH). Add: export PATH=\"\$HOME/.local/bin:\$PATH\""
  else
    missing="adt-plugin"
  fi
fi

plugin_root="${CLAUDE_PLUGIN_ROOT:-}"
if ! command -v trx >/dev/null 2>&1 && ! command -v trx-cli >/dev/null 2>&1; then
  if [ -z "$plugin_root" ] || [ ! -x "$plugin_root/bin/trx" ]; then
    missing="${missing:+$missing, }trx"
  fi
fi

if [ -n "$missing" ]; then
  printf '%s\n' "ADT developer CLI(s) not installed ($missing). Run /adt-dev:install to set them up."
  exit 0
fi

# Check adt-plugin login state (offline, never reads token file contents)
if [ -z "${ADT_PLUGIN_TOKEN:-}" ]; then
  cfg_dir="${ADT_PLUGIN_CONFIG_DIR:-${HOME:-}/.config/adt-plugin}"
  if [ ! -s "$cfg_dir/token" ]; then
    printf '%s\n' "adt-plugin is not signed in. Run /adt-dev:login before pushing plugins."
  fi
fi

exit 0
