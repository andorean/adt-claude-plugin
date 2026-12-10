# Git Version Control, Safe Sync (`pull`/`push`), Conflict Resolution & Rollback

ADT-Control uses a **Hybrid Development Model**:
- **Your Git repository** (GitHub / GitLab / Bitbucket) owns version control: branching, PR reviews, commit history, and team merges.
- **ADT-Control & TRX2** own lightweight safety guardrails: `pull` (recover editable sources), `If-Match` **`409 Conflict`** on `push` (prevent silent overwrites), `.adt-sync/` dirty-file protection + 3-way merge, and `history` / `rollback` (instant ~2s recovery).

---

## 1. Recommended Client Git Workflow (Teams)

Keep all custom plugins for an org in one Git repo (or one repo per plugin), and ignore `.adt-sync/`:

```gitignore
.adt-sync/
__pycache__/
*.pyc
node_modules/
*.tar.gz
.env
.DS_Store
```

### Standard Team Loop
1. `git pull --rebase` (stay current with teammates).
2. Edit code (`frontend/`, optional `backend/`, optional `trx/`).
3. Validate & test locally (`/adt-dev:test`).
4. `git add <files> && git commit -m "..." && git push` (Git is your source of truth).
5. Push live:
   - `trx push --dir <dir>/trx --server <url>/trx/server` (if `trx/` exists)
   - `adt-plugin push --org <org_id> --dir <dir> --server <url>`

---

## 2. Pulling Live Code onto a Fresh Machine (No Local Checkout)

When modifying an already-deployed plugin without an existing local folder:

```sh
# Pull UI + backend service source tree
adt-plugin pull --org <org_id> --plugin <plugin_id> --dir ./<plugin_id>

# If the plugin also has a TRX2 namespace:
trx pull --namespace custom__org__<org_id>__<plugin_id> --dir ./<plugin_id>/trx --server https://<host>/trx/server
```

- Both commands unpack the editable source tree and record the remote `build_hash` / `version` + clean `base/` snapshot under `<dir>/.adt-sync/`.
- **Dirty-file protection:** If the target directory already has modified or untracked files, `pull` aborts without overwriting anything. Pass `--merge` for a 3-way merge, `--force` to overwrite, or pick an empty `--dir`.

---

## 3. Handling `HTTP 409 Conflict` on Push

Both `adt-plugin push` and `trx push` automatically send an `If-Match` header with the last synced `build_hash` / `version` from `.adt-sync/state.json` (keyed per server + org/namespace, so pushing the same folder to staging and then prod tracks each environment independently).

If someone else pushed a newer version in the meantime, the server refuses the overwrite with **`HTTP 409 Conflict`**:

1. **Pull and 3-way merge:**
   ```sh
   adt-plugin pull --org <org_id> --plugin <plugin_id> --dir <dir> --merge
   # or for TRX:
   trx pull --namespace <ns> --dir <dir>/trx --server https://<host>/trx/server --merge
   ```
   - Non-overlapping edits auto-merge cleanly (`exit 0`).
   - Overlapping edits write standard `<<<<<<< local / ======= / >>>>>>> remote` conflict markers and exit with code `2`.
2. **Resolve any conflict markers** (both `validate` and server-side push reject unresolved conflict markers!).
3. **Re-run `/adt-dev:test`** (validate + unit tests).
4. **Push again** (`.adt-sync/state.json` now matches the latest remote version).
5. Use `--force` **only** when you intentionally want to overwrite remote changes.

---

## 4. Instant Rollback

If a live push introduces a bug, restore a previous known-good release in ~2 seconds:

```sh
# Inspect retained releases (last 10 plugin releases / all TRX versions)
adt-plugin history --org <org_id> --plugin <plugin_id>
trx history --namespace custom__org__<org_id>__<plugin_id> --server https://<host>/trx/server

# Roll back atomically
adt-plugin rollback --org <org_id> --plugin <plugin_id> --hash <previous_build_hash>
trx rollback --namespace custom__org__<org_id>__<plugin_id> --version <previous_version> --server https://<host>/trx/server
```
