// Frontend ESM calling its own FastAPI backend/service.py via sdk.http.
export function register(sdk) {
  const React = globalThis.__ADT_HOST__['react'];
  const Mantine = globalThis.__ADT_HOST__['@mantine/core'];
  const h = React.createElement;

  function OreCalcPanel() {
    const { t } = sdk.useT();
    const session = sdk.useAuthSession();
    const orgId = session && session.organization ? session.organization.org_id : 'andorean';
    const [raw, setRaw] = React.useState('1.2, 1.8, 2.4');
    const [loading, setLoading] = React.useState(false);
    const [result, setResult] = React.useState(null);
    const [error, setError] = React.useState('');

    const run = async () => {
      setLoading(true);
      setError('');
      try {
        const values = raw
          .split(',')
          .map((s) => Number(s.trim()))
          .filter((n) => !Number.isNaN(n));
        const resp = await sdk.http.post(`/api/orgs/${orgId}/plugins/ore_calc/api/calculate`, { values });
        setResult(resp);
      } catch (err) {
        setError(err && err.message ? err.message : String(err));
      } finally {
        setLoading(false);
      }
    };

    return h(
      sdk.Panel,
      null,
      h(sdk.PanelHeader, {
        title: t('ore_calc.title', 'Ore Grade Calculator'),
        aside: h(sdk.StatusChip, { tone: 'ok', label: t('ore_calc.backendLive', 'FastAPI Service') }),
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
              label: t('ore_calc.valuesLabel', 'Assay grades (comma-separated)'),
              value: raw,
              onChange: (e) => setRaw(e.currentTarget.value),
            }),
            h(Mantine.Button, { size: 'xs', loading, onClick: run }, t('ore_calc.runButton', 'Calculate')),
          ),
          error ? h(Mantine.Alert, { color: 'red', variant: 'light' }, error) : null,
          result
            ? h(
                Mantine.Text,
                { size: 'sm', fw: 600 },
                `${t('ore_calc.result', 'Result')}: avg=${result.average}, sum=${result.sum}, min=${result.min}, max=${result.max} (n=${result.count})`,
              )
            : null,
        ),
      ),
    );
  }

  sdk.componentRegistry.register({
    id: 'ore_calc_panel',
    name: 'Ore Grade Calculator Panel',
    component: OreCalcPanel,
    tools: [],
    stateSlice: { initialState: {} },
  });

  sdk.applicationRegistry.register({
    id: 'ore_calc',
    name: 'Ore Grade Calculator',
    description: 'Assay grade aggregation backed by custom-service-pod',
    icon: 'IconCalculator',
    category: 'analytics',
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
        components: [{ componentId: 'ore_calc_panel', region: 'main' }],
      },
    ],
  });
}
