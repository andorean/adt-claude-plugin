---
description: Scaffold a new ADT custom plugin package (frontend, backend FastAPI service, and/or TRX2 namespace)
argument-hint: "<plugin_id> [--org <org_id>] [--with-backend] [--with-trx] [--dir <path>]"
---

Scaffold a clean ADT custom plugin package directory ready for authoring, testing, and ~2-second hot deployment.

1. Read the `adt-dev` skill (`SKILL.md` §1 & `references/package-layout.md`) first to choose the minimal required layers and enforce identifier, namespace, i18n, and permission rules (`^[a-z][a-z0-9_]{1,48}$`, `plugin_<plugin_id>`, `custom__org__<org_id>__<plugin_id>`).
   - **Default to frontend-only (`backend.mode: "none"`):** Most apps only need `frontend/` calling existing APIs. Add `--with-backend` only for complex data aggregation or custom server-side tools, and add `--with-trx` only when workflows or stateful logic are actually needed.
2. Parse `<plugin_id>`, `--org <org_id>`, and requested layers (`--with-backend`, `--with-trx`, `--dir <path>`) from `$ARGUMENTS`. If `org_id` is not provided, check `adt -o json whoami` or ask the user once.
3. Run `adt-plugin init <plugin_id> --org <org_id>` (adding `--with-backend` if a FastAPI `backend/service.py` is requested) or scaffold directly from the skill examples (`skills/adt-frontend/examples/`, `skills/adt-backend/examples/`, `skills/adt-trx/examples/`).
4. Include:
   - `adt-plugin.json`
   - `.gitignore` (ignoring `.adt-sync/`, `__pycache__/`, `node_modules/`, `*.tar.gz`, `.env`)
   - `frontend/entry.js` (or `frontend/index.tsx`) + `frontend/locales/{en,mn}.json`
   - `backend/service.py` + `tests/test_service.py` (when backend requested)
   - `tools.json` (when backend/frontend/TRX tools requested)
   - `trx/` (`namespace.yaml`, `state/`, `events/`, `input/`, `flows/manifest.yaml`, `policies/`, `tests/`) (when TRX requested)
5. Run `/adt-dev:test` (`adt-plugin validate` + local tests) immediately after scaffolding so the starter package starts green.
6. Summarize the created file tree, suggest tracking the workspace in Git (`git init` if not already in a repo), and note next steps.
