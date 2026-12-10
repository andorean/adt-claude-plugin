// Example: add a new screen (tab) to an existing application via sdk.applicationRegistry.addScreen.
// PluginLoader automatically removes the screen on hot-replace or plugin deletion.
export function register(sdk) {
  const React = globalThis.__ADT_HOST__['react'];
  const Mantine = globalThis.__ADT_HOST__['@mantine/core'];
  const h = React.createElement;

  const TARGET_APP_ID = 'fleet_management';

  function FleetKpiPanel() {
    const { t } = sdk.useT();
    const activeSite = sdk.useActiveSite();

    return h(
      sdk.Panel,
      null,
      h(sdk.PanelHeader, {
        title: t('fleet_kpi_ext.title', 'Custom Fleet KPIs'),
        aside: h(sdk.StatusChip, {
          tone: 'ok',
          label: activeSite ? activeSite.name || activeSite.site_id : 'All Sites',
        }),
      }),
      h(
        sdk.PanelBody,
        null,
        h(
          Mantine.Text,
          { size: 'sm', c: 'dimmed' },
          t(
            'fleet_kpi_ext.subtitle',
            'Mounted as an extra screen inside an existing application using sdk.applicationRegistry.addScreen().',
          ),
        ),
      ),
    );
  }

  sdk.componentRegistry.register({
    id: 'fleet_kpi_ext_panel',
    name: 'Fleet KPI Extension Panel',
    component: FleetKpiPanel,
    tools: [],
    stateSlice: { initialState: {} },
  });

  if (sdk.applicationRegistry.getById(TARGET_APP_ID)) {
    sdk.applicationRegistry.addScreen(TARGET_APP_ID, {
      id: 'fleet_kpi_ext_screen',
      name: 'Custom KPIs',
      layout: {
        type: 'split',
        direction: 'horizontal',
        regions: [{ id: 'main', defaultSize: '100%', resizable: false }],
      },
      components: [{ componentId: 'fleet_kpi_ext_panel', region: 'main' }],
    });
  }
}
