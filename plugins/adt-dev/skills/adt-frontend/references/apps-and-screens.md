# Applications, Screens & Layout Integration Guide

A custom plugin can expose UI in **three ways**:
1. **Create a new top-level App** (appears in TopBar / MobileAppShell immediately on push).
2. **Add a new Screen (tab) to an existing App** (built-in or another plugin app).
3. **Attach a Component into an existing Screen** (adds your widget into an existing layout region).

---

## Pattern 1: New Application + Screens (Most Common)

Declare `"applications": ["<plugin_id>"]` and `"components": ["<plugin_id>_main", ...]` in `adt-plugin.json`:

```js
sdk.applicationRegistry.register({
  id: 'shift_notes',
  name: 'Shift Notes',
  description: 'Shift handover log and summary',
  icon: 'IconClipboardText',          // Tabler icon name
  category: 'operations',             // 'operations' | 'analytics' | 'admin' | 'developer'
  defaultScreenId: 'overview',
  // Optional: restrict visibility by Keycloak role
  // requiredRoles: [['plugin_shift_notes', 'read']],
  screens: [
    {
      id: 'overview',
      name: 'Overview',
      layout: {
        type: 'split',
        direction: 'horizontal',      // 'horizontal' | 'vertical'
        regions: [
          { id: 'left', defaultSize: '35%', minSize: '260px', resizable: true },
          { id: 'right', defaultSize: '65%', resizable: true },
        ],
      },
      components: [
        { componentId: 'shift_notes_list', region: 'left' },
        { componentId: 'shift_notes_detail', region: 'right' },
      ],
    },
  ],
});
```

- **Direct URL after deploy:** `https://<host>/?org=<org_id>&app=shift_notes&screen=overview`
- **Single-pane screen:** use one region `{ id: 'main', defaultSize: '100%' }`.
- **Nested layout:** any region can include `innerLayout: { direction: 'vertical', regions: [...] }`.

---

## Pattern 2: Add a New Screen to an Existing Application

Set `"applications": []` in `adt-plugin.json` (you are NOT creating a new top-level app — you are extending an existing one) and list your component ID(s) in `"components"`:

```js
const targetAppId = 'fleet_management'; // or any existing app ID from sdk.applicationRegistry.getAll()

sdk.applicationRegistry.addScreen(targetAppId, {
  id: 'shift_notes_handover',
  name: 'Shift Handover',
  layout: {
    type: 'split',
    direction: 'horizontal',
    regions: [{ id: 'main', defaultSize: '100%', resizable: false }],
  },
  components: [
    { componentId: 'shift_notes_panel', region: 'main' },
  ],
});
```

- `PluginLoader` tracks `addScreen` automatically and calls `removeScreen()` on hot-replace or `adt-plugin delete` — zero leftover state.
- **Direct URL after deploy:** `https://<host>/?org=<org_id>&app=fleet_management&screen=shift_notes_handover`

---

## Pattern 3: Attach a Component to an Existing Screen

Set `"applications": []` in `adt-plugin.json` and attach your registered component into an existing screen's region:

```js
const app = sdk.applicationRegistry.getById('fleet_management');
const screen = app && app.screens.find((s) => s.id === 'overview');
// Pick an existing region ID from screen.layout.regions (e.g. 'right' or 'main')
const regionId = screen && screen.layout.regions[screen.layout.regions.length - 1]?.id;

if (regionId) {
  sdk.applicationRegistry.attachComponent('fleet_management', 'overview', {
    componentId: 'shift_notes_widget',
    region: regionId,
  });
}
```

- `PluginLoader` tracks `attachComponent` automatically and calls `detachComponent()` on hot-replace or plugin deletion.
- Always guard with `sdk.applicationRegistry.getById(targetAppId)` in case the target app is disabled for an org.

---

## Discovering Existing App IDs & Screen Region IDs

Before extending an existing app/screen, inspect the live instance or `adt-control/frontend/src/applications/<app>/app.ts` to confirm exact `app.id`, `screen.id`, and `region.id` values (for example `fleet_management`, `maintenance`, `applications`, `org_settings`, `my_settings`).
