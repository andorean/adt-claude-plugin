# ADT-Control Developer Setup (`adt-dev`)

The `adt-dev` plugin is an **opt-in** developer package in the `andorean/adt-claude-plugin` marketplace. Regular operational users only install `adt-cli@andorean-adt`; developers who want to author, test, and hot-deploy custom frontend apps/components, isolated FastAPI backend services, and TRX2 workflows also install `adt-dev@andorean-adt`.

## 1. Install the `adt-dev` Claude Plugin

**Claude Code (terminal):**

```text
/plugin marketplace add andorean/adt-claude-plugin
/plugin install adt-dev@andorean-adt
```

Or from your shell:

```sh
claude plugin marketplace add andorean/adt-claude-plugin
claude plugin install adt-dev@andorean-adt
```

**Claude Desktop (Code tab):** merge into `~/.claude/settings.json`:

```json
{
  "extraKnownMarketplaces": {
    "andorean-adt": {
      "source": { "source": "github", "repo": "andorean/adt-claude-plugin" }
    }
  },
  "enabledPlugins": {
    "adt-cli@andorean-adt": true,
    "adt-dev@andorean-adt": true
  }
}
```

## 2. Install or Update Developer CLIs (`adt-plugin` & `trx`)

Run `/adt-dev:install` inside Claude, or install/update directly from your ADT-Control server:

```sh
# Install or update adt-plugin (SHA-256 verified)
curl -fsSL https://adt.andorean.com/api/cli/install.sh | ADT_API_URL=https://adt.andorean.com sh -s -- adt-plugin

# Check version
adt-plugin version
```

To update the Claude developer plugin (including the bundled `trx` CLI and skills):

```text
/plugin update adt-dev@andorean-adt
```

Or from your shell:

```sh
claude plugin update adt-dev@andorean-adt
```

For `trx`, `/adt-dev:install` uses your server's `/api/cli/dist/trx` if available and otherwise links the pure-Python stdlib `trx` wrapper bundled inside `plugins/adt-dev/bin/trx` into `~/.local/bin/trx` (requires only Python 3.9+, zero `pip install` or Go toolchain).

> **Optional (`esbuild`):** Plain ESM (`frontend/entry.js`) works with zero Node dependencies. Install `esbuild` (`npm install -g esbuild` or project-local `node_modules/.bin/esbuild`) only if you want `adt-plugin push` to compile TypeScript/TSX (`frontend/index.tsx`).

## 3. Sign In

Run `/adt-dev:login` or from your shell:

```sh
adt-plugin login --server https://adt.andorean.com
trx login --server https://adt.andorean.com
```

> **Permissions required:**
> - Pushing/deleting custom plugins requires **organization admin `write`** permission on `<org_id>` (`perm/org:<org_id>/admin/a:write`).
> - Deploying custom TRX namespaces requires org membership + `custom__org__<org_id>__<plugin_id>` naming.

## 4. What `adt-dev` Gives Claude

### Slash Commands
- `/adt-dev:install [<url>]` — Install or update `adt-plugin` and `trx`.
- `/adt-dev:login [--server <url>]` — Authenticate `adt-plugin` and `trx`.
- `/adt-dev:init <plugin_id> [--org <org_id>] [--with-backend] [--with-trx]` — Scaffold a new plugin package + `.gitignore`.
- `/adt-dev:pull <plugin_id> --org <org_id> [--dir <path>] [--merge]` — Pull an existing live plugin / TRX2 namespace safely into an editable directory.
- `/adt-dev:test [--dir <path>] [--org <org_id>]` — Run manifest validation, conflict-marker checks, backend ASGI tests, and `trx validate`.
- `/adt-dev:deploy [--dir <path>] [--org <org_id>]` — Validate, push `trx/` (if any), CAS-guarded hot-push the bundle (~2s), smoke-test, and print direct links to the live app/screen.
- `/adt-dev:rollback <plugin_id> --org <org_id> [--hash <h>] [--trx-version <v>]` — View release history and roll back atomically.

### Modular Skills (Loaded On Demand)
| Skill | Scope |
|---|---|
| `adt-dev` | Package structure, `adt-plugin.json`, CLI workflow, testing, deploy, and live links |
| `adt-frontend` | `@adt/sdk` components, UI primitives, `en`/`mn` i18n, new apps/screens & extending existing apps/screens |
| `adt-backend` | Isolated FastAPI `APIRouter` services on `custom-service-pod`, route ACLs, and `tools.json` for Chat/`adt` CLI/vShell |
| `adt-trx` | TRX2 `StateNode`s, `EventType`s, `InputNode`s, `ConnectNode`s, V8 JS policies, V3 secret slots, and TRX proxy bridge |

> **Layer selection rule of thumb:**
> - **Frontend-only (`frontend/`):** Enough for most cases — fetch from existing APIs and display custom screens, dashboards, or widgets.
> - **Add Backend (`backend/service.py` + `tools.json`):** Use when you need more complex data aggregation/computation or want to expose custom tools to Chat, `adt` CLI, and vShell.
> - **Add TRX2 (`trx/`):** Often unnecessary — use specifically when you need workflows, stateful logic/persistent entities, timers, or secret-backed connectors.

## 5. Quickstart: Safe Day-to-Day Workflow (Git + `pull` / `push` / `rollback`)

Use **Git** for version control (branches, PRs, commit history, `.gitignore` includes `.adt-sync/`). Both `adt-plugin` and `trx` share the same unified verbs and protect against silent overwrites with `If-Match` (`HTTP 409 Conflict`):

```sh
# Pull an existing live plugin (or TRX namespace) into a clean editable directory
adt-plugin pull --org <org_id> --plugin <plugin_id> --dir ./<plugin_id>
trx pull --namespace custom__org__<org_id>__<plugin_id> --dir ./<plugin_id>/trx --server https://adt.andorean.com/trx/server

# Validate locally and push live (~2s hot-reload; CAS-guarded against overwrites)
adt-plugin validate --dir ./<plugin_id> --org <org_id>
trx push --dir ./<plugin_id>/trx --server https://adt.andorean.com/trx/server
adt-plugin push --org <org_id> --dir ./<plugin_id>

# If someone else pushed first (HTTP 409 Conflict), 3-way merge before re-pushing
adt-plugin pull --org <org_id> --plugin <plugin_id> --dir ./<plugin_id> --merge
trx pull --namespace custom__org__<org_id>__<plugin_id> --dir ./<plugin_id>/trx --server https://adt.andorean.com/trx/server --merge

# Inspect release history and roll back atomically if needed
adt-plugin history --org <org_id> --plugin <plugin_id>
adt-plugin rollback --org <org_id> --plugin <plugin_id> --hash <previous_hash>
trx history --namespace custom__org__<org_id>__<plugin_id> --server https://adt.andorean.com/trx/server
trx rollback --namespace custom__org__<org_id>__<plugin_id> --version <previous_version> --server https://adt.andorean.com/trx/server
```

## 6. Try Your First Prompt

In a new Claude session:

> *"Build a custom ADT plugin called `shift_notes` for org `andorean` with a frontend screen to create and view shift handover notes, a FastAPI backend endpoint + chat tool, test it locally, deploy it to staging, and give me the link to open it."*
