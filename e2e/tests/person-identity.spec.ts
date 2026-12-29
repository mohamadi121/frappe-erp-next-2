import { randomUUID } from 'node:crypto';
import { expect, test } from '../support/fixtures';
import { subject } from '../support/config';
import { loadState, sitePrep } from '../support/state';

const save = 'asoud_erp.api.v1.party.save_party';
const review = 'asoud_erp.api.v1.party.review_person_identity';
const reviewOptions = 'asoud_erp.api.v1.party.get_identity_review_options';

test('party directory authorizes pages, exact records and workbook export', async ({ api }) => {
  const { company, second_company } = loadState();
  const admin = await api.login('admin'); // office administrator without an Employee
  const employee = await api.login('employee');
  const accounts = await api.login('accounts');
  const page = 'asoud_erp.api.v1.party.get_party_page';
  const detail = 'asoud_erp.api.v1.party.get_party';
  const exportPage = 'asoud_erp.api.v1.party.export_party_page';
  const payload = { company, page_length: 1, status: 'all' };
  const result = await admin.read<{items: Array<{name: string}>; total: number}>(page, payload);
  expect(result.items.length).toBeLessThanOrEqual(1);
  expect(result.total).toBeGreaterThanOrEqual(result.items.length);
  expect((await employee.post(page, payload)).status).toBe(403);
  expect((await accounts.post(page, { ...payload, company: second_company })).status).toBe(403);
  expect((await employee.post(exportPage, payload)).status).toBe(403);
  expect((await accounts.post(exportPage, { ...payload, company: second_company })).status).toBe(403);
  if (result.items.length) {
    const row = await admin.read<{name: string}>(detail, {company, name: result.items[0].name});
    expect(row.name).toBe(result.items[0].name);
    expect((await accounts.post(detail, {company: second_company, name: row.name})).status).toBe(403);
  }
});

test('keyed person registration and review honor the real HTTP office and role gates', async ({ api }) => {
  const { company, second_company } = loadState();
  const displayName = subject('person-identity', 'registration');
  const fixture = sitePrep<{ setup_created: boolean }>('person-identity-http-prepare', { company });
  try {
    const admin = await api.login('admin');
    const employee = await api.login('employee');
    const accounts = await api.login('accounts');
    const payload = {
      company, party_type: 'Individual', display_name: displayName,
      roles: ['Employee'], identity_request_id: randomUUID(),
    };
    const first = await admin.mutate<{
      name: string; shared_person_code: string; identity_verification_status: string; can_review_identity: boolean;
    }>(save, payload);
    expect(first.shared_person_code).toMatch(/^\d+$/);
    expect(first.identity_verification_status).toBe('Pending');
    expect(first.can_review_identity).toBe(true);
    const replay = await admin.mutate<typeof first>(save, payload);
    expect(replay.name).toBe(first.name);
    expect(replay.shared_person_code).toBe(first.shared_person_code);
    expect((await employee.post(save, payload)).status).toBe(403);
    expect((await accounts.post(save, { ...payload, company: second_company })).status).toBe(403);
    expect((await employee.post(review, { profile: first.name })).status).toBe(403);
    expect((await employee.post(reviewOptions, { profile: first.name, company })).status).toBe(403);
    expect(await admin.mutate(reviewOptions, { profile: first.name, company }))
      .toEqual({ can_confirm: false, sources: [] });
    // Lack of Employee is not a permission shortcut, and a name-only record
    // must not be confirmed without national-ID evidence.
    expect((await admin.post(review, { profile: first.name })).status).toBe(417);
  } finally {
    sitePrep('person-identity-http-cleanup', {
      company, title: displayName, setup_created: fixture.setup_created ? '1' : '0',
    });
  }
});

test('branch gates enforce office access before validating the name', async ({ api }) => {
  const { company, second_company } = loadState();
  const method = 'asoud_erp.api.v1.setup.create_branch';
  const admin = await api.login('admin');
  const employee = await api.login('employee');
  const accounts = await api.login('accounts');
  expect((await employee.post(method, { company, branch: ' ' })).status).toBe(403);
  expect((await accounts.post(method, { company: second_company, branch: ' ' })).status).toBe(403);
  expect((await admin.post(method, { company, branch: ' ' })).status).toBe(403);
  const { added } = sitePrep<{ added: boolean }>('person-identity-grant-test-hr');
  try {
    expect((await admin.post(method, { company, branch: ' ' })).status).toBe(417);
    expect((await admin.post(method, { company: second_company, branch: ' ' })).status).toBe(403);
  } finally {
    if (added) sitePrep('person-identity-revoke-test-hr');
  }
});

test('policy writes reject insufficient roles and stale revisions', async ({ api }) => {
  const { company, second_company } = loadState();
  const method = 'asoud_erp.api.v1.setup.save_person_code_policy';
  const admin = await api.login('admin');
  const employee = await api.login('employee');
  const accounts = await api.login('accounts');
  const payload = { company, revision: 'stale', policy: '{}' };
  expect((await employee.post(method, payload)).status).toBe(403);
  expect((await accounts.post(method, { ...payload, company: second_company })).status).toBe(403);
  expect((await admin.post(method, payload)).status).toBe(417);
});
