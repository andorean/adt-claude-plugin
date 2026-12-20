---
name: adt-dev
description: Build, package, validate, test, and hot-deploy custom ADT-Control plugins (frontend apps/components, isolated FastAPI backend services, tools, and TRX2 workflows) using `adt-plugin` and `trx`. Invoke whenever the user wants to create, modify, package, test, or deploy custom code on ADT-Control.
---

# ADT-Control Custom Plugin Development (`adt-dev`)

Use this skill as the **orchestrator** when building, testing, packaging, or deploying custom code for an organization on ADT-Control. Custom plugins push via `adt-plugin push` and hot-reload into open browser tabs in **~2 seconds** with zero core Docker rebuild or pod restart.

## 1. Choose the Right Architecture (Start Minimal)

**Guideline — do not over-engineer:**
- **Frontend-only is enough for most cases (`backend.mode: "none"`):** If the goal is to fetch information from existing ADT-Control APIs (`sdk.http`) and render a screen, dashboard, chart, or widget, build **only `frontend/`**. Do not add a backend service or TRX setup when existing APIs already provide the data.
- **Add a Backend Service (`backend.mode: "custom_service"`) when needed:** Add `backend/service.py` (+ `tools.json`) when you need more complex server-side data aggregation/computation, external HTTPS calls, or want to expose custom tools to Chat, `adt` CLI, and vShell.
- **Add TRX2 (`backend.mode: "trx_namespace"`) only for workflows or stateful logic:** In many cases there is **no need for a TRX setup**. Only add `trx/` when you genuinely need event-driven **workflows**, **stateful logic / persistent entities** (state machines, audit history, secondary indexes), scheduled timers, or secret-slot-backed connectors.

| What the user needs | Layers to build | `backend.mode` | Skills to load |
|---|---|---|---|
| **Most cases:** Fetch data from existing APIs and display UI (new app, screen, widget, chart) | `frontend/` (+ optional frontend `tools.json`) | `"none"` | `adt-frontend` |
| Complex data aggregation/computation, external HTTPS API, or server-side Chat/CLI tools | `frontend/` + `backend/service.py` + `tools.json` | `"custom_service"` | `adt-frontend` + `adt-backend` |
| Workflows, stateful business logic, persistent entities, audit history, timers, or secret-slot connectors | `frontend/` + `trx/` (+ optional `tools.json`) | `"trx_namespace"` | `adt-frontend` + `adt-trx` |

> Need both a FastAPI service AND TRX persistence? Start with `backend.mode: "trx_namespace"` if persistence/events are primary, or deploy the `trx/` namespace alongside a UI that calls `/api/orgs/{org}/plugins/{id}/trx/*`.

## 2. Fast End-to-End Workflow (Few Prompts → Live in Seconds)

1. **Confirm target `org_id` & server URL** (check `~/.config/adt-plugin/config.json`, `ADT_PLUGIN_SERVER`, or `adt -o json whoami` — never guess).
2. **Design & lay out the package directory:** Read [references/package-layout.md](references/package-layout.md) for the canonical `<plugin_id>/` tree, `adt-plugin.json` schema, and strict validation/collision rules.
3. **Author each layer using its focused skill:**
   - Frontend UI / apps / screens / i18n → `adt-frontend`
   - FastAPI backend service & `tools.json` → `adt-backend`
   - TRX2 entities, events, flows, policies & plugins → `adt-trx`
4. **Validate & test locally before pushing:** Follow [references/testing-guide.md](references/testing-guide.md):
   - `adt-plugin validate --dir <dir> --org <org_id>`
   - Backend `unittest` / ASGI smoke tests (when `backend/service.py` exists)
   - `trx validate --dir <dir>/trx` (when `trx/` exists)
5. **Deploy & verify live (CAS-guarded):** Follow [references/cli-workflow.md](references/cli-workflow.md) and [references/git-and-sync.md](references/git-and-sync.md):
   - Use **client Git** for version control (commit/pull before pushing); if modifying an existing live plugin without a local checkout, run `adt-plugin pull` / `trx pull` first.
   - Push `trx/` first (`trx push --dir <dir>/trx --server <url>/trx/server`) if present.
   - Push the bundle (`adt-plugin push --org <org_id> --dir <dir>`).
   - On `HTTP 409 Conflict`, run `pull --merge` instead of blindly using `--force`; use `history` + `rollback` for instant recovery.
   - Verify with `adt-plugin list --org <org_id>` + smoke checks.
6. **Return live clickable links:** Always finish using the template in [references/post-deploy-links.md](references/post-deploy-links.md) so the user can open the new app/screen or test the new tool in one click.

## 3. Security & Safety Rules

- **Never read, print, or copy** `~/.config/adt-plugin/token`, `~/.config/trx/token`, or `~/.config/adt/token`.
- **Never hardcode secrets** in `adt-plugin.json`, `frontend/`, `backend/service.py`, or `trx/` — use TRX Secrets V3 (`secrets: { <slot>: <group> }` in `plugin.yaml`, backed by the signed slot catalog at `argo/configs/trx-secret-slots/`, injected as `<slot>__<VAR>`).
- **Respect org isolation:** every `plugin_id` is scoped to one `org_id`; TRX namespaces must match `custom__org__<org_id>__<plugin_id>`; custom permissions must be prefixed `plugin_<plugin_id>`.
