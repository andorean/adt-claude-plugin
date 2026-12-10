---
name: adt-dev
description: Build, package, validate, test, and hot-deploy custom ADT-Control plugins (frontend apps/components, isolated FastAPI backend services, tools, and TRX2 workflows) using `adt-plugin` and `trx`. Invoke whenever the user wants to create, modify, package, test, or deploy custom code on ADT-Control.
---

# ADT-Control Custom Plugin Development (`adt-dev`)

Use this skill as the **orchestrator** when building, testing, packaging, or deploying custom code for an organization on ADT-Control. Custom plugins push via `adt-plugin push` and hot-reload into open browser tabs in **~2 seconds** with zero core Docker rebuild or pod restart.

## 1. Choose the Right Architecture (Decision Tree)

| What the user needs | Layers to build | `backend.mode` | Skills to load |
|---|---|---|---|
| Custom UI screen, widget, chart, or new app calling existing APIs | `frontend/` (+ optional `tools.json`) | `"none"` | `adt-frontend` |
| UI + custom Python computation / external HTTPS API + LLM/CLI tools | `frontend/` + `backend/service.py` + `tools.json` | `"custom_service"` | `adt-frontend` + `adt-backend` |
| Persistent entities, state machines, timers, audit history, or `TrxSecrets` connectors | `frontend/` + `trx/` (+ optional `tools.json`) | `"trx_namespace"` | `adt-frontend` + `adt-trx` |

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
5. **Deploy & verify live:** Follow [references/cli-workflow.md](references/cli-workflow.md):
   - Deploy `trx/` first (`trx deploy --dir <dir>/trx --server <url>/trx/server`) if present.
   - Push the bundle (`adt-plugin push --org <org_id> --dir <dir>`).
   - Verify with `adt-plugin list --org <org_id>` + smoke checks.
6. **Return live clickable links:** Always finish using the template in [references/post-deploy-links.md](references/post-deploy-links.md) so the user can open the new app/screen or test the new tool in one click.

## 3. Security & Safety Rules

- **Never read, print, or copy** `~/.config/adt-plugin/token`, `~/.config/trx/token`, or `~/.config/adt/token`.
- **Never hardcode secrets** in `adt-plugin.json`, `frontend/`, `backend/service.py`, or `trx/` — use TRX v2 `secret_slots` (`<slot_name>__<KEY>`).
- **Respect org isolation:** every `plugin_id` is scoped to one `org_id`; TRX namespaces must match `custom__org__<org_id>__<plugin_id>`; custom permissions must be prefixed `plugin_<plugin_id>`.
