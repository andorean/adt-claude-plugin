# Frontend Tools, LocalState & EventBus

Custom frontend components can expose UI actions to ADT Chat (and `adt` CLI) via `tools.json` (`mode: "frontend"`) and coordinate with sibling components via `LocalState` / `EventBus`.

## 1. Frontend Tool (`tools.json`)

```json
[
  {
    "name": "shift_notes_filter",
    "description": "Filter the Shift Notes table in the active UI by shift name or keyword.",
    "parameters": {
      "type": "object",
      "properties": {
        "shift": { "type": "string", "enum": ["day", "night", "all"] },
        "query": { "type": "string" }
      }
    },
    "execution": {
      "mode": "frontend",
      "component_id": "shift_notes_panel",
      "action": "set_filter"
    }
  }
]
```

Handle the tool action inside your component by declaring `tools` in `sdk.componentRegistry.register(...)` or subscribing to `sdk.EventBus`:

```js
React.useEffect(() => {
  const unsub = sdk.EventBus.subscribe('PLUGIN_TOOL_ACTION', (payload) => {
    if (payload?.component_id === 'shift_notes_panel' && payload?.action === 'set_filter') {
      if (payload.args?.shift) setShift(payload.args.shift);
      if (payload.args?.query !== undefined) setQuery(payload.args.query);
    }
  });
  return () => { if (typeof unsub === 'function') unsub(); };
}, []);
```

## 2. Sharing State Between Two Plugin Components

When your screen splits into a list panel (`left`) and detail panel (`right`), share selection via `sdk.EventBus` or a plugin-scoped Zustand store:

```js
const { create } = globalThis.__ADT_HOST__['zustand'];

const useShiftNotesStore = create((set) => ({
  selectedId: null,
  setSelectedId: (selectedId) => set({ selectedId }),
}));
```

Both `ShiftNotesList` and `ShiftNotesDetail` read/write `useShiftNotesStore` with zero global collisions and clean teardown on hot-replace.
