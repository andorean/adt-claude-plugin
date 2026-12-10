# `@adt/sdk` & Host Module Bridge Reference

Plugins share the host's exact React, Mantine, and Zustand singleton instances via `globalThis.__ADT_HOST__` (installed before `<App />` renders).

## 1. Allowlisted Host Packages

In `frontend/index.tsx` (compiled via `esbuild`), you may `import` from these packages (and relative `./` paths). In zero-build `frontend/entry.js`, read them from `globalThis.__ADT_HOST__['<pkg>']` or the `sdk` argument passed to `register(sdk)`:

| Module | Available on `sdk`? | Notes |
|---|---|---|
| `@adt/sdk` | Passed as `sdk` | UI primitives, `http`, registries, state hooks, i18n, notifications |
| `react` | `globalThis.__ADT_HOST__['react']` | Exact host React singleton (`useState`, `useEffect`, `createElement`, ...) |
| `react/jsx-runtime` | Auto-wired by `esbuild` | Used automatically for TSX |
| `react-dom` / `react-dom/client` | `globalThis.__ADT_HOST__[...]` | Portals / DOM helpers |
| `@mantine/core` | `globalThis.__ADT_HOST__['@mantine/core']` | `Stack`, `Group`, `Button`, `TextInput`, `Select`, `Table`, `Badge`, `Alert`, `Text`, `Modal`, ... |
| `@mantine/hooks` | `globalThis.__ADT_HOST__['@mantine/hooks']` | `useDebouncedValue`, `useDisclosure`, ... |
| `@tabler/icons-react` | `globalThis.__ADT_HOST__['@tabler/icons-react']` | Tabler SVG icons |
| `zustand` | `globalThis.__ADT_HOST__['zustand']` | Optional plugin-local stores |
| `three` | `globalThis.__ADT_HOST__['three']` | Lazily loaded on first plugin load for 3D views |

Any other bare import (`lodash`, `axios`, etc.) must be bundled locally if using `esbuild`, and **never** import `../../core/...` or `@/core/...`.

## 2. Key `sdk` Exports

### Registries (Scoped & Auto-Cleaned on Unload/Hot-Replace)
- `sdk.componentRegistry.register({ id, name, component, tools, stateSlice })`
- `sdk.applicationRegistry.register(appManifest)` — creates a new top-level app in TopBar / MobileAppShell
- `sdk.applicationRegistry.addScreen(appId, screenDef)` — adds/replaces a screen on an existing app
- `sdk.applicationRegistry.attachComponent(appId, screenId, placement)` — attaches a component into an existing screen region
- `sdk.applicationRegistry.getById(appId)` / `getAll()` / `getScreens(appId)` — inspect existing apps/screens

### HTTP & Notifications
- `sdk.http.get(path, opts?)`, `sdk.http.post(path, body, opts?)`, `sdk.http.put(path, body, opts?)`, `sdk.http.delete(path, opts?)`
  - Automatically sends `Authorization: Bearer <jwt>` and `X-Org-Id: <active_org>`.
  - Call your own FastAPI plugin backend: `/api/orgs/${orgId}/plugins/${pluginId}/api/<route>`
  - Call your own TRX2 namespace bridge: `/api/orgs/${orgId}/plugins/${pluginId}/trx/{events,states,query,history}`
- `sdk.notifySuccess(msg)`, `sdk.notifyInfo(msg)`, `sdk.notifyError(msg)`

### Session, Context & i18n Hooks
- `sdk.useAuthSession()` / `sdk.useSession()` → `{ user, organization: { org_id, name, sites }, roles, permissions }`
- `sdk.useActiveApplication()` / `sdk.useActiveScreen()` / `sdk.useActiveSite()` / `sdk.useUIMode()` (`'desktop' | 'mobile'`)
- `sdk.useT()` → `{ t, language }` (use `t('<plugin_id>.<key>', 'Fallback')`)
- `sdk.useLanguage()` → `'en' | 'mn'`

### State & Events
- `sdk.useLocalState` / `sdk.useComponentLocal(componentId)` — per-component local UI state
- `sdk.useComponentState(componentId)` / `sdk.useGlobalState` — shared state
- `sdk.EventBus.subscribe(topic, fn)` / `sdk.EventBus.publish(topic, payload)` — cross-component messaging (remember to unsubscribe in your `register()` cleanup function!)

### Built-in `@adt/sdk` UI Primitives
`sdk.Panel`, `sdk.PanelHeader`, `sdk.PanelBody`, `sdk.StatusChip`, `sdk.DataState`, `sdk.EmptyState`, `sdk.ItemList`, `sdk.SelectableRow`, `sdk.EntitySummary`, `sdk.ConfirmModal`, `sdk.styleConfig`.
