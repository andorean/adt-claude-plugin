# UI Components, Styling & Bilingual i18n Guidelines

ADT-Control components follow a clean, dense operational UI style built on `@adt/sdk` primitives + Mantine controls.

## 1. Standard Panel Composition

Always wrap component content inside `sdk.Panel` → `sdk.PanelHeader` + `sdk.PanelBody` so it blends seamlessly with core screens in both desktop split panes and mobile accordions:

```js
return h(
  sdk.Panel,
  null,
  h(sdk.PanelHeader, {
    title: t('shift_notes.title', 'Shift Notes'),
    aside: h(sdk.StatusChip, { tone: 'ok', label: t('shift_notes.live', 'Live') }),
  }),
  h(
    sdk.PanelBody,
    null,
    /* compact Mantine Stack / Group / Table / ItemList */
  ),
);
```

### UI Rules
- **Use `@adt/sdk` primitives first:** `Panel`, `PanelHeader`, `PanelBody`, `StatusChip` (`tone: 'ok' | 'warn' | 'err' | 'neutral'`), `DataState` (loading/error/empty), `EmptyState`, `ItemList`, `SelectableRow`, `EntitySummary`, `ConfirmModal`.
- **Keep controls compact:** prefer Mantine `size="xs"` or `size="sm"` for inputs, selects, buttons, and table rows — avoid oversized hero banners or marketing chrome.
- **Responsive by default:** check `const uiMode = sdk.useUIMode()` (`'desktop' | 'mobile'`) when adjusting dense tables or side-by-side forms.
- **Scoped CSS (`frontend/style.css`):** optional; prefix all custom CSS class names with `.<plugin_id>-` (for example `.shift_notes-card`) because `PluginLoader` injects it as a `<style data-adt-plugin="<plugin_id>">` tag in `document.head`.

## 2. Bilingual Locales (`en` & `mn`)

Every plugin declares `"i18n_namespaces": ["<plugin_id>"]` in `adt-plugin.json` and ships both `frontend/locales/en.json` and `frontend/locales/mn.json`.

**`frontend/locales/en.json`:**
```json
{
  "shift_notes": {
    "title": "Shift Handover Notes",
    "addNote": "Add note",
    "empty": "No handover notes recorded yet."
  }
}
```

**`frontend/locales/mn.json`:**
```json
{
  "shift_notes": {
    "title": "Ээлж хүлээлцэх тэмдэглэл",
    "addNote": "Тэмдэглэл нэмэх",
    "empty": "Ээлжийн тэмдэглэл хараахан бүртгэгдээгүй байна."
  }
}
```

Inside your component:
```js
const { t } = sdk.useT();
const label = t('shift_notes.addNote', 'Add note');
```

> **Validation rule:** `i18n_namespaces` must equal `<plugin_id>` or start with `<plugin_id>_`. Never use reserved core namespaces (`chrome`, `apps`, `screens`, `components`, `common`, `plugins`, `chat`).
