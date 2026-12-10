# Exposing Backend Services as Chat, `adt` CLI & vShell Tools (`tools.json`)

Placing a `tools.json` array at the root of your plugin directory automatically registers your tools in `OrgPluginToolRegistry` for `<org_id>` on push — making them immediately callable from:
- **ADT Chat assistant** (LLM tool calling)
- **`adt` CLI** (`adt tools list`, `adt tools describe <name>`, `adt call <name> ...`)
- **vShell** (`/tools/plugins/<plugin_id>/<tool_name>`)

## 1. Calling a `custom_service` Backend Route (`mode: "plugin_service"`)

```json
[
  {
    "name": "ore_calc_summarize",
    "description": "Calculate count, sum, and average ore grade from a list of numeric assay values.",
    "parameters": {
      "type": "object",
      "properties": {
        "values": {
          "type": "array",
          "items": { "type": "number" },
          "description": "Numeric assay grade values to aggregate."
        }
      },
      "required": ["values"]
    },
    "execution": {
      "mode": "plugin_service",
      "method": "POST",
      "path": "/calculate"
    }
  }
]
```

### How `ExecutionRouter` Executes It
- For `POST` / `PUT` / `PATCH`: sends tool `parameters` as the JSON request body to `backend/service.py`'s `path` (e.g. `POST /calculate`).
- For `GET` / `DELETE`: encodes tool `parameters` as URL query parameters.
- Enforces the exact same `backend.routes[].permissions` ACL using the calling user's verified `AuthContext`.

## 2. Calling a TRX2 Namespace (`mode: "plugin_trx"`)

When `backend.mode == "trx_namespace"`, tools can directly emit events or query state on `custom__org__<org_id>__<plugin_id>`:

```json
[
  {
    "name": "shift_notes_record",
    "description": "Record a persistent shift handover note into the shift_notes TRX2 workflow.",
    "parameters": {
      "type": "object",
      "properties": {
        "shift_id": { "type": "string", "description": "Shift identifier (e.g. 2026-12-10-day)" },
        "message": { "type": "string", "description": "Handover note content" }
      },
      "required": ["shift_id", "message"]
    },
    "execution": {
      "mode": "plugin_trx",
      "method": "POST",
      "path": "/events",
      "event_type": "shift_note.recorded"
    }
  }
]
```

## 3. Tool Naming & Description Best Practices

- **Prefix tool names with `<plugin_id>_`** (e.g. `ore_calc_summarize`) to avoid collisions with built-in tools or other plugins.
- Write **clear, action-oriented `description` and parameter descriptions** — the ADT Chat planner uses them directly to decide when and how to invoke your tool.
- Test immediately after deploy:
  ```sh
  adt tools list --search ore_calc
  adt tools describe ore_calc_summarize
  adt call ore_calc_summarize --json '{"values": [1.2, 1.8, 2.1]}'
  ```
