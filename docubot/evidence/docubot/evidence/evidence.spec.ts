// Evidence for the Azure Log Analytics connector on a FortiSOAR box: its configuration.
// Read-only: nothing is created, enabled or deleted. The configuration below belongs to the box the pictures come
// from: point it at your own.
// The Microsoft lab behind it has closed, so there is no step for a playbook run.
//   make chapter T=../../ConnectorsV2/azure-log-analytics/docubot/evidence CH=evidence      (from the docubot kit)
import { chapter, fortisoar, fortisoarPolicy, type StepCtx } from 'docubot';

const C = {
  label: 'Azure Log Analytics',
  config: 'LA capture good 1795969239',
};
const must = (ok: boolean, msg: string): void => { if (!ok) throw new Error(msg); };

async function configuration(ctx: StepCtx): Promise<void> {
  const soar = await ctx.open(fortisoar, 'soar');
  await soar.ui.contentHub.openConnector(C.label);
  await soar.ui.contentHub.openConnectorTab('Configurations');
  must(await soar.ui.contentHub.selectConfig(C.config), `${C.label} has no configuration named ${C.config}`);
  await soar.shot('log-analytics-01-configuration', { expect: 'Configurations' });
}

export default chapter('evidence', {
  devices: ['soar'],
  policy: fortisoarPolicy,
  stepTimeoutMs: 720_000,
  steps: {
    'ev01-01-configuration': (ctx) => configuration(ctx),
  },
});
