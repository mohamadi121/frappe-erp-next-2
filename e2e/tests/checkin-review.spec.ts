import { randomUUID } from 'node:crypto';
import { expect, test } from '../support/fixtures';
import { loadState } from '../support/state';

const prefix = 'asoud_erp.api.v1.hr_self_service.';

type Receipt = { review_id: string; request_id: string; status: string;
  occurred_at: string; received_at: string; name: string | null };

test('only scoped HR can review offline device evidence', async ({ api }) => {
  const { company, fixture_employee, second_company } = loadState();
  const employee = await api.login('employee');
  const hr = await api.login('hr');
  const admin = await api.login('admin');
  const args = { company, employee_id: fixture_employee, log_type: 'OUT',
    request_id: randomUUID(), offline_replay: true,
    occurred_at: new Date(Date.now() - 3_600_000).toISOString() };

  expect((await employee.post(prefix + 'create_checkin', {...args, occurred_at: undefined})).status).toBe(417);
  expect((await employee.post(prefix + 'create_checkin', {...args, company: second_company})).status).toBe(403);
  const pending = await employee.mutate<Receipt>(prefix + 'create_checkin', args);
  expect(pending.status).toBe('pending_review');
  expect(pending.name).toBeNull();
  expect(Date.parse(pending.occurred_at)).toBe(Date.parse(args.occurred_at));
  expect(Date.parse(pending.received_at)).toBeGreaterThan(Date.parse(pending.occurred_at));
  const own = await employee.read<Receipt[]>(prefix + 'list_my_checkin_reviews');
  expect(own.some(row => row.review_id === pending.review_id)).toBe(true);
  expect((await employee.get(prefix + 'list_checkin_reviews', {company})).status).toBe(403);
  expect((await hr.get(prefix + 'list_checkin_reviews', {company: second_company})).status).toBe(403);
  const queue = await hr.read<Receipt[]>(prefix + 'list_checkin_reviews', {company});
  expect(queue.some(row => row.review_id === pending.review_id)).toBe(true);
  const decision = { company, review_id: pending.review_id, decision: 'reject', reason: 'E2E review' };
  expect((await employee.post(prefix + 'review_checkin', decision)).status).toBe(403);
  expect((await admin.post(prefix + 'review_checkin', {...decision, company: second_company})).status).toBe(403);
  const rejected = await hr.mutate<Receipt>(prefix + 'review_checkin', decision);
  expect(rejected.status).toBe('rejected');
  expect(rejected.name).toBeNull();
  const retried = await employee.mutate<Receipt>(prefix + 'create_checkin', args);
  expect(retried.review_id).toBe(pending.review_id);
  expect(retried.status).toBe('rejected');
  expect(retried.received_at).toBe(pending.received_at);
});
