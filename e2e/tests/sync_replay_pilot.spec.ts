import { request } from 'playwright';
import { ASOUD, METHOD, ApiSession, errorText, parse } from '../support/api';
import { RUN_ID, USERS } from '../support/config';
import { expect, test } from '../support/fixtures';
import { loadState, sitePrep } from '../support/state';

test.skip(process.env.ASOUD_REPLAY_PILOT_HTTP !== '1', 'Requires isolated loopback pilot server');

const execute = `${ASOUD}.sync.execute_mutation`;
const selectOffice = `${ASOUD}.setup.set_default_office`;

test('draft replay uses current role and office with independently authenticated HTTP sessions', async ({
  api, baseURL,
}) => {
  const state = loadState();
  sitePrep('secretariat-fixture');
  const grant = sitePrep<{ grant: string | null }>('secretariat-grant-second-office').grant;
  const admin = await api.login('admin');
  const accounts = await api.login('accounts');
  const otherContext = await request.newContext({ baseURL });
  const title = `E2E-Replay-Pilot-${RUN_ID}`;
  const payload = {
    workflow_title: title, company: state.company, module_key: 'Support',
    target_doctype: 'ASOUD Workflow Request',
  };
  let revoked = false;
  try {
    const second = await ApiSession.login(otherContext, USERS.admin.email, USERS.admin.password);
    await admin.mutate(selectOffice, { company: state.company });
    const send = (
      session = admin, target_method = METHOD.createWorkflowDraft, values = payload, suffix = 'admin',
    ) => session.post(execute, {
      request_key: `${title}-${suffix}`, target_method, payload: JSON.stringify(values),
    });
    const first = await send();
    expect(first.envelope.ok, errorText(first)).toBe(true);
    const current = await send();
    expect(current.envelope.ok, errorText(current)).toBe(true);
    expect(current.envelope.meta).toMatchObject({ replay: 'current' });
    expect(current.envelope.data).toMatchObject({ name: (first.envelope.data as {name: string}).name });
    const outsider = await api.login('outsider');
    expect((await send(outsider)).envelope.error?.code).toBe('INVALID_REQUEST_KEY');
    expect((await send(admin, `${ASOUD}.workflow_runtime.mark_workflow_notification_read`))
      .envelope.error?.code).toBe('REQUEST_KEY_CONFLICT');
    expect((await send(admin, METHOD.createWorkflowDraft, { ...payload, workflow_title: title + '-other' }))
      .envelope.error?.code).toBe('REQUEST_KEY_CONFLICT');
    await second.mutate(selectOffice, { company: state.second_company });
    const otherOffice = await send();
    expect(otherOffice.envelope.error?.code).toBe('REPLAY_RESULT_UNAVAILABLE');
    expect(otherOffice.envelope.data).toBeUndefined();
    await admin.mutate(selectOffice, { company: state.company });
    await accounts.mutate(selectOffice, { company: state.company });
    const accountValues = { ...payload, workflow_title: title + '-accounts' };
    const owned = await send(accounts, METHOD.createWorkflowDraft, accountValues, 'accounts');
    expect(owned.envelope.ok, errorText(owned)).toBe(true);
    sitePrep('replay-pilot-revoke');
    revoked = true;
    const denied = await send(accounts, METHOD.createWorkflowDraft, accountValues, 'accounts');
    expect(denied.envelope.error?.code).toBe('REPLAY_RESULT_UNAVAILABLE');
    expect(denied.envelope.data).toBeUndefined();
    for (const expected of [title, accountValues.workflow_title]) {
      const entries = await admin.read<{ workflow_title: string }[]>(METHOD.listWorkflows, {
        company: state.company, search: expected,
      });
      expect(entries.filter((row) => row.workflow_title === expected)).toHaveLength(1);
    }
  } finally {
    if (revoked) sitePrep('replay-pilot-restore');
    for (const row of sitePrep<{ definitions: { name: string; workflow_title: string }[] }>('status')
      .definitions.filter((row) => [title, title + '-accounts'].includes(row.workflow_title))) {
      sitePrep('drop-definition', { definition: row.name });
    }
    if (grant) sitePrep('secretariat-revoke-second-office', { grant });
    await otherContext.dispose();
  }
});

test('notification replay acknowledges only the current recipient', async ({ api }) => {
  const { notification } = sitePrep<{ notification: string }>('replay-pilot-make-note', { suffix: RUN_ID });
  try {
    const employee = await api.login('employee');
    const mark = () => employee.post(execute, {
      request_key: `E2E-Replay-Pilot-${RUN_ID}-notification`,
      target_method: `${ASOUD}.workflow_runtime.mark_workflow_notification_read`,
      payload: JSON.stringify({ notification }),
    });
    const first = await mark();
    expect(first.envelope.ok, errorText(first)).toBe(true);
    const ack = await mark();
    expect(ack.envelope.data).toEqual({ read: true });
    expect(ack.envelope.meta).toMatchObject({ replay: 'acknowledgement' });
    sitePrep('replay-pilot-transfer-note', { notification });
    const declined = await mark();
    expect(declined.envelope.error?.code).toBe('REPLAY_RESULT_UNAVAILABLE');
    expect(declined.envelope.data).toBeUndefined();
  } finally {
    sitePrep('replay-pilot-drop-note', { notification });
  }
});

test('task draft sends normally and does not expose a completed response on replay', async ({ api }) => {
  const { definition, task } = sitePrep<{ definition: string; task: string }>(
    'replay-pilot-make-task', { suffix: RUN_ID },
  );
  try {
    const employee = await api.login('employee');
    const save = () => employee.post(execute, {
      request_key: `E2E-Replay-Pilot-${RUN_ID}-task`,
      target_method: `${ASOUD}.workflow_runtime.save_workflow_task_draft`,
      payload: JSON.stringify({ task, response: { action_note: 'پیش‌نویس آزمایشی' } }),
    });
    const first = await save();
    expect(first.envelope.ok, errorText(first)).toBe(true);
    const replay = await save();
    expect(replay.envelope.error?.code).toBe('REPLAY_RESULT_UNAVAILABLE');
    expect(replay.envelope.data).toBeUndefined();
  } finally {
    sitePrep('drop-replay-pilot-test', { definition });
  }
});

for (const kind of ['draft', 'note', 'task'] as const) {
  for (const mode of ['race', 'drop', 'fail-receipt'] as const) {
    test(`B1.2.1 ${kind}: ${mode}`, async ({api, baseURL}) => {
      const state = loadState();
      const key = `E2E-B121-${mode}-${RUN_ID}-${kind}`;
      const user = kind === 'draft' ? 'admin' : 'employee';
      const session = await api.login(user);
      const device = await request.newContext({ baseURL });
      let cleanup = () => {};
      let source = key;
      try {
        let method: string = METHOD.createWorkflowDraft;
        let payload: object = { workflow_title: key, company: state.company, module_key: 'Support',
          target_doctype: 'ASOUD Workflow Request' };
        let different: object = { ...payload, workflow_title: key + '-different' };
        if (kind === 'draft') {
          sitePrep('secretariat-fixture');
          await session.mutate(selectOffice, { company: state.company });
          cleanup = () => {
            const rows = sitePrep<{ definitions: { name: string; workflow_title: string }[] }>('status')
              .definitions.filter((row) => [key, key + '-different'].includes(row.workflow_title));
            for (const row of rows) sitePrep('drop-definition', { definition: row.name });
          };
        } else if (kind === 'note') {
          const { notification } = sitePrep<{ notification: string }>(
            'replay-pilot-make-note', { suffix: key });
          source = notification;
          method = `${ASOUD}.workflow_runtime.mark_workflow_notification_read`;
          payload = { notification };
          different = { notification: 'different-synthetic-notification' };
          cleanup = () => { sitePrep('replay-pilot-drop-note', { notification }); };
        } else {
          const { definition, task } = sitePrep<{ definition: string; task: string }>(
            'replay-pilot-make-task', { suffix: key });
          source = task;
          method = `${ASOUD}.workflow_runtime.save_workflow_task_draft`;
          payload = { task, response: { action_note: 'اول' } };
          different = { task, response: { action_note: 'دوم' } };
          cleanup = () => { sitePrep('drop-replay-pilot-test', { definition }); };
        }

        const second = await ApiSession.login(device, USERS[user].email, USERS[user].password);
        const rawSend = async (client = session, values = payload) => parse(await client.context.post(
          `/api/method/${execute}`, {
            form: { request_key: key, target_method: method, payload: JSON.stringify(values) },
            headers: { 'X-Frappe-CSRF-Token': await client.csrf() },
            failOnStatusCode: false, maxRetries: 0, timeout: 20000,
          }));
        const snapshot = () => sitePrep<{receipt?: {status: string}; count: number; effect: unknown }>(
          'replay-pilot-snapshot', { key, kind, source });
        const before = snapshot();
        expect(before.count).toBe(0);
        if (mode === 'fail-receipt') {
          const failed = await rawSend();
          expect(failed.status).toBeGreaterThanOrEqual(400);
          expect(snapshot()).toEqual(before);
          return;
        }

        let raceResponses: Awaited<ReturnType<typeof rawSend>>[] = [];
        if (mode === 'drop') {
          await expect(rawSend()).rejects.toThrow(/socket hang up|ECONNRESET|connection reset/i);
        } else {
          raceResponses = await Promise.all([rawSend(), rawSend(second)]);
          expect(raceResponses.filter((result) => result.envelope.ok === true)).toHaveLength(1);
        }
        const committed = snapshot();
        expect(committed.count).toBe(1);
        expect(committed.receipt?.status).toBe('Completed');
        if (kind === 'draft') expect(committed.effect).toBe(1);
        if (kind === 'note') expect(committed.effect).toEqual([1, expect.any(String)]);
        if (kind === 'task') expect(committed.effect).toMatchObject({
          saved: true, activities: (before.effect as {activities: number}).activities + 1,
        });
        const replay = await rawSend(second);
        if (kind === 'draft') expect(replay.envelope.meta).toMatchObject({ replay: 'current' });
        if (kind === 'note') expect(replay.envelope.data).toEqual({ read: true });
        if (kind === 'task') expect(replay.envelope.error?.code).toBe('REPLAY_RESULT_UNAVAILABLE');
        const conflict = await rawSend(second, different);
        expect(conflict.envelope.error?.code).toBe('REQUEST_KEY_CONFLICT');
        expect(conflict.envelope.data).toBeUndefined();
        expect(snapshot()).toEqual(committed);
        if (mode === 'race') {
          // Record the real losing response before judging it; never retry the
          // original race through ApiSession's deadlock retries.
          const other = raceResponses.find((result) => !result.envelope.ok)!;
          expect(other.envelope.error?.code,
            `losing request: HTTP ${other.status}, exception ${other.body.exc_type ?? '-'}`)
            .toBe('REQUEST_IN_PROGRESS');
        }
      } finally {
        cleanup();
        await device.dispose();
      }
    });
  }
}
