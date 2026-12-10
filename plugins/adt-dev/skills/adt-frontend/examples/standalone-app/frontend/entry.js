// Zero-build ESM standalone custom ADT app example.
export function register(sdk) {
  const React = globalThis.__ADT_HOST__['react'];
  const Mantine = globalThis.__ADT_HOST__['@mantine/core'];
  const h = React.createElement;

  function ShiftNotesPanel() {
    const { t } = sdk.useT();
    const session = sdk.useAuthSession();
    const author =
      (session && session.user && (session.user.email || session.user.name)) || 'operator';
    const [draft, setDraft] = React.useState('');
    const [notes, setNotes] = React.useState([
      { id: 'n-1', shift: 'Day', author, text: 'All haul trucks inspected and dispatched.' },
    ]);

    const addNote = () => {
      const text = draft.trim();
      if (!text) return;
      setNotes((prev) => [{ id: `n-${Date.now()}`, shift: 'Current', author, text }, ...prev]);
      setDraft('');
      sdk.notifySuccess(t('shift_notes.saved', 'Note added'));
    };

    return h(
      sdk.Panel,
      null,
      h(sdk.PanelHeader, {
        title: t('shift_notes.title', 'Shift Handover Notes'),
        aside: h(sdk.StatusChip, {
          tone: 'ok',
          label: `${notes.length} ${t('shift_notes.entries', 'entries')}`,
        }),
      }),
      h(
        sdk.PanelBody,
        null,
        h(
          Mantine.Stack,
          { gap: 'sm' },
          h(
            Mantine.Group,
            { align: 'flex-end', gap: 'sm' },
            h(Mantine.TextInput, {
              style: { flex: 1 },
              size: 'xs',
              label: t('shift_notes.noteLabel', 'New handover note'),
              placeholder: t('shift_notes.notePlaceholder', 'Equipment status, safety alerts...'),
              value: draft,
              onChange: (e) => setDraft(e.currentTarget.value),
            }),
            h(
              Mantine.Button,
              { size: 'xs', onClick: addNote },
              t('shift_notes.addButton', 'Add Note'),
            ),
          ),
          notes.length === 0
            ? h(sdk.EmptyState, {
                title: t('shift_notes.empty', 'No handover notes recorded yet.'),
              })
            : h(
                Mantine.Stack,
                { gap: 'xs' },
                ...notes.map((n) =>
                  h(
                    Mantine.Paper,
                    { key: n.id, withBorder: true, p: 'xs', radius: 'sm' },
                    h(
                      Mantine.Group,
                      { justify: 'space-between', mb: 4 },
                      h(Mantine.Text, { size: 'xs', fw: 600 }, n.author),
                      h(sdk.StatusChip, { tone: 'neutral', label: n.shift }),
                    ),
                    h(Mantine.Text, { size: 'sm' }, n.text),
                  ),
                ),
              ),
        ),
      ),
    );
  }

  sdk.componentRegistry.register({
    id: 'shift_notes_panel',
    name: 'Shift Notes Panel',
    component: ShiftNotesPanel,
    tools: [],
    stateSlice: { initialState: {} },
  });

  sdk.applicationRegistry.register({
    id: 'shift_notes',
    name: 'Shift Notes',
    description: 'Shift handover notes',
    icon: 'IconClipboardText',
    category: 'operations',
    defaultScreenId: 'overview',
    screens: [
      {
        id: 'overview',
        name: 'Overview',
        layout: {
          type: 'split',
          direction: 'horizontal',
          regions: [{ id: 'main', defaultSize: '100%', resizable: false }],
        },
        components: [{ componentId: 'shift_notes_panel', region: 'main' }],
      },
    ],
  });
}
