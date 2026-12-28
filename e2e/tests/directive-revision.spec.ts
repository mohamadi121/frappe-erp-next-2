import { randomUUID } from 'node:crypto';
import { expect, test } from '../support/fixtures';
import { loadState } from '../support/state';

const state = loadState();
const prefix = 'asoud_erp.api.v1.directives.';
const key = () => 'directive-revision-' + randomUUID();

test('issue checks the saved revision and keeps record and office boundaries', async ({ api }) => {
  const issuer = await api.login('approver');
  const executor = await api.login('employee');
  const outsider = await api.login('outsider');
  const accountOnly = await api.login('admin');
  await issuer.mutate('asoud_erp.api.v1.session.select_office', { company: state.company });
  const payload = {
    subject: 'E2E revision ' + randomUUID(), body: 'Synthetic directive',
    executor_ids: [executor.email], primary_id: executor.email,
    due_date: new Date(Date.now() + 86400000 * 7).toISOString().slice(0, 10),
  };
  const draft = await issuer.mutate<{ id: string; version: number }>(prefix + 'save_draft', {
    company: state.company, payload, request_key: key(),
  });
  for (const actor of [executor, outsider, accountOnly]) {
    expect((await actor.get(prefix + 'get_directive', {
      company: state.company, directive: draft.id,
    })).status).toBe(403);
  }
  expect((await issuer.get(prefix + 'get_directive', {
    company: state.second_company, directive: draft.id,
  })).status).toBe(403);
  const edited = await issuer.mutate<{ id: string; version: number }>(prefix + 'save_draft', {
    company: state.company,
    payload: { ...payload, id: draft.id, version: draft.version, body: 'Changed by another editor' },
    request_key: key(),
  });
  for (const version of [undefined, draft.version]) {
    expect((await issuer.post(prefix + 'issue', {
      company: state.company, directive: draft.id, version, request_key: key(),
    })).status).toBe(417);
  }
  const issueKey = key();
  const args = { company: state.company, directive: draft.id, version: edited.version, request_key: issueKey };
  expect((await issuer.mutate<{ id: string }>(prefix + 'issue', args)).id).toBe(draft.id);
  expect((await issuer.mutate<{ id: string }>(prefix + 'issue', args)).id).toBe(draft.id);
});
