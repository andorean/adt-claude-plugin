---
name: adt-frontend
description: Author custom ADT-Control frontend components, applications, screens (new apps or extensions onto existing apps/screens), bilingual en/mn locales, and frontend tools using `@adt/sdk`. Invoke whenever writing or modifying frontend UI inside an ADT custom plugin.
---

# ADT-Control Frontend Plugin Development (`adt-frontend`)

Custom frontend plugins are ESM modules loaded directly by `PluginLoader` inside the host React/Mantine tree via `globalThis.__ADT_HOST__` and `@adt/sdk`. Every push hot-replaces open browser tabs in **~2 seconds** with automatic `<PluginErrorBoundary>` fault isolation.

## 1. Entry Point Contract

Export `register(sdk)` (and optional `unregister()` or return a cleanup function) from `frontend/entry.js` (zero-build ESM) or `frontend/index.tsx` (compiled automatically by `adt-plugin push` via `esbuild`):

```js
export function register(sdk) {
  const React = globalThis.__ADT_HOST__['react'];
  const Mantine = globalThis.__ADT_HOST__['@mantine/core'];

  function MyPanel() { /* ... */ }

  sdk.componentRegistry.register({
    id: 'my_plugin_panel',
    name: 'My Panel',
    component: MyPanel,
    tools: [],
    stateSlice: { initialState: {} },
  });

  sdk.applicationRegistry.register({ /* new app */ });
  // OR extend an existing app/screen:
  // sdk.applicationRegistry.addScreen('existing_app_id', { ... });
  // sdk.applicationRegistry.attachComponent('existing_app_id', 'existing_screen_id', { componentId: 'my_plugin_panel', region: 'right' });
}
```

> **Zero-build tip:** For fast iteration with zero Node/esbuild dependency, write plain ESM in `frontend/entry.js` using `const h = React.createElement` and `globalThis.__ADT_HOST__[...]`. When using JSX/TypeScript (`frontend/index.tsx`), import directly from `'@adt/sdk'`, `'react'`, `'@mantine/core'`, `'@tabler/icons-react'` — `adt-plugin push` rewrites them to `globalThis.__ADT_HOST__` automatically.

## 2. Read the Right Reference Before Writing Code

- **Host SDK & allowlisted packages:** [references/sdk-api.md](references/sdk-api.md)
- **UI primitives, layout density, styling & `en`/`mn` i18n:** [references/components-and-ui.md](references/components-and-ui.md)
- **New app vs. extending an existing app or existing screen + URL state:** [references/apps-and-screens.md](references/apps-and-screens.md)
- **Frontend tools (`tools.json` `mode: "frontend"`), `LocalState`, `EventBus`:** [references/frontend-tools.md](references/frontend-tools.md)

## 3. Working Examples (Copy & Adapt)

- **New standalone app + component:** [examples/standalone-app/](examples/standalone-app/frontend/entry.js)
- **Extending an existing app / screen:** [examples/screen-extension/](examples/screen-extension/frontend/entry.js)

## 4. Mandatory Rules

1. **Prefix every ID:** `componentId`, `app.id`, and `i18n` namespace must be unique and prefixed with `<plugin_id>` (never collide with built-in IDs).
2. **Always ship `en.json` and `mn.json`:** every visible string uses `sdk.useT()` (`t('<plugin_id>.key', 'English fallback')`).
3. **Never import internal host paths** (`../../core/`, `@/core/`, `@/components/`) — only allowlisted host modules or `./` local files.
4. **Always use `sdk.http`** for API calls (automatically attaches Bearer JWT + `X-Org-Id` and handles auth refresh).
5. **Never call `window.location.reload()`** — hot-replace handles lifecycle cleanly.
