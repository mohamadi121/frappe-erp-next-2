/**
 * The general person form and the personnel file over HTTP: geo options, revision
 * check, the file's new fields, banks, and the financial grant. Numbers are synthetic.
 */

import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { request, type APIRequestContext } from 'playwright';
import { ApiSession, errorText, type FrappeResponse } from '../support/api';
import { PYTHON, RUN_ID, requestId } from '../support/config';
import { expect, test } from '../support/fixtures';
import { loadState } from '../support/state';

const state = loadState();
const FIXTURE = `${__dirname}/../support/py/personnel_file_fixture.py`;
const PARTY = 'asoud_erp.api.v1.party.';
const FILE = 'asoud_erp.api.v1.personnel.';
const BANK = 'asoud_erp.api.v1.personnel_bank.';
const BANK_NAME = 'بانک ملی ایران';

function iban(code: string): string {
  const bban = `${code}0000000000000000123`;
  const check = 98n - (BigInt(`${bban}182700`) % 97n);
  return `IR${String(check).padStart(2, '0')}${bban}`;
}

function card(prefix: string): string {
  const body = prefix.padEnd(15, '0');
  const total = [...body].reduce((sum, digit, index) => {
    const value = Number(digit) * (index % 2 === 0 ? 2 : 1);
    return sum + Math.floor(value / 10) + (value % 10);
  }, 0);
  return body + String((10 - (total % 10)) % 10);
}

function refused(result: FrappeResponse, label: string): void {
  expect(result.status, `${label}: ${errorText(result)}`).toBe(403);
}

test.describe.configure({ mode: 'serial' });

let extra: { user: string; office: string; password: string; foreign: string; pdf: string; nativeEmployee: string };
let person = '';
let employee = '';

test.beforeAll(() => {
  const output = execFileSync(PYTHON, [FIXTURE, 'setup', state.company, state.second_company, RUN_ID],
    { encoding: 'utf8', env: process.env });
  const line = output.split('\n').find(value => value.startsWith('@@PERSONNEL_JSON@@'));
  if (!line) throw new Error(`fixture printed no state:\n${output}`);
  extra = JSON.parse(line.slice('@@PERSONNEL_JSON@@'.length));
});

test.afterAll(() => {
  if (extra) execFileSync(PYTHON, [FIXTURE, 'cleanup', extra.user, extra.office], { encoding: 'utf8', env: process.env });
});

const contexts: APIRequestContext[] = [];

/** A session of one of this file's own logins. */
async function signIn(baseURL: string | undefined, email: string): Promise<ApiSession> {
  const context = await request.newContext({ baseURL });
  contexts.push(context);
  return ApiSession.login(context, email, extra.password);
}

test.afterEach(async () => {
  for (const context of contexts.splice(0)) await context.dispose();
});

test('get_geo_options serves office staff and refuses everyone else', async ({ api }) => {
  for (const key of ['admin', 'accounts', 'hr'] as const) {
    const geo = await (await api.login(key)).read<{ provinces: unknown[] }>(`${PARTY}get_geo_options`);
    expect(geo.provinces, key).toHaveLength(31);
  }
  refused(await (await api.login('outsider')).get(`${PARTY}get_geo_options`), 'employee');
  refused(await (await api.anonymous()).get(`${PARTY}get_geo_options`), 'anonymous');
});

test('employee directory shows a native Employee to office HR without a personal Employee record', async ({
  api, baseURL,
}) => {
  const office = await signIn(baseURL, extra.office);
  const directory = await office.read<{ rows: Record<string, unknown>[]; next_cursor: string | null }>(
    `${FILE}list_personnel`, { company: state.company, search: extra.nativeEmployee, limit_page_length: 1 },
  );
  expect(directory.rows).toHaveLength(1);
  expect(directory.rows[0]).toMatchObject({
    id: extra.nativeEmployee, employee_id: extra.nativeEmployee, profile_id: null, company_id: state.company,
  });
  expect(directory.next_cursor).toBeNull();
  const params = { name: extra.nativeEmployee };
  await office.read(`${FILE}get_personnel`, params);
  refused(await (await api.login('outsider')).get(`${FILE}get_personnel`, params), 'employee of another person');
  refused(await office.get(`${FILE}list_personnel`, { company: state.second_company }), 'other office');
  refused(await (await api.anonymous()).get(`${FILE}get_personnel`, params), 'anonymous');
});

test('attendance management keeps company and employee role boundaries', async ({ api, baseURL }) => {
  const endpoint = 'asoud_erp.api.v1.personnel_file.get_attendance';
  const office = await signIn(baseURL, extra.office);
  const params = { company: state.company, page_length: 1 };
  const admin = await api.login('admin');
  const report = await office.read<{ company: string; rows: unknown[]; work_summary: Record<string, unknown> }>(
    endpoint, { ...params, query: extra.nativeEmployee },
  );
  expect(report.company).toBe(state.company);
  expect(report.work_summary).toHaveProperty('actual_minutes');
  expect(report.work_summary).toHaveProperty('partial');
  expect(report.work_summary).toHaveProperty('partial_metrics');
  refused(await admin.get(endpoint, params), 'System Manager without native attendance permissions');
  refused(await office.get(endpoint, { company: state.second_company }), 'foreign company');
  refused(await (await api.login('outsider')).get(endpoint, { company: state.company }), 'no HR role');
  refused(await (await api.anonymous()).get(endpoint, { company: state.company }), 'anonymous');
});

test('verified person search and native insurance enforce scope over HTTP', async ({ api, baseURL }) => {
  const search = 'asoud_erp.api.v1.hr_onboarding.search_verified_personnel';
  const insurance = 'asoud_erp.api.v1.personnel_file.';
  const office = await signIn(baseURL, extra.office);
  const outsider = await api.login('outsider');
  const query = { company: state.company, search: 'unmatched-verified-person' };
  expect(await office.read(search, query)).toEqual([]);
  refused(await office.get(search, { ...query, company: state.second_company }), 'other office');
  refused(await outsider.get(search, query), 'no HR role');
  const params = {name: extra.nativeEmployee};
  const opened = await office.read<{ revision: string }>(`${insurance}get_insurance`, params);
  refused(await outsider.get(`${insurance}get_insurance`, params), 'other employee insurance');
  const saved = await office.mutate<{ insurance_number: string; employee_id: string }>(
    `${insurance}save_insurance`, {
      ...params, revision: opened.revision, request_id: requestId('insurance', 'save'),
      values: { insurance_number: '۰۰۰۷' },
    },
  );
  expect(saved).toMatchObject({ employee_id: extra.nativeEmployee, insurance_number: '0007' });
});

test('office HR without an Employee can view insurer policy only for its office', async ({ api, baseURL }) => {
  const office = await signIn(baseURL, extra.office);
  const method = 'asoud_erp.api.v1.personnel_file.get_personnel_catalog';
  const args = { company: state.company, kind: 'insurance_provider', manage: true };
  const data = await office.read<{ state: string; scope_restricted: boolean }>(method, args);
  expect(typeof data.scope_restricted).toBe('boolean');
  expect(['empty', 'ok']).toContain(data.state);
  refused(await office.get(method, {...args, company: state.second_company}), 'other office');
  refused(await (await api.login('outsider')).get(method, args), 'no HR role');
});

test('compensation draft list enforces document and company scope over HTTP', async ({ api, baseURL }) => {
  const method = 'asoud_erp.api.v1.payroll.get_employee_compensation_records';
  const admin = await api.login('admin');
  const outsider = await api.login('outsider');
  const office = await signIn(baseURL, extra.office);
  const args = { company: state.company, employee: extra.nativeEmployee };
  const report = await office.read<{ employee_id: string; can_edit: boolean; records: unknown[] }>(method, args);
  expect(report.employee_id).toBe(extra.nativeEmployee);
  expect(report.records).toEqual([]);
  expect(report.can_edit).toBe(false); // The fixture Employee has no payroll assignment.
  refused(await admin.get(method, args), 'System Manager without native Employee read permission');
  refused(await outsider.get(method, args), 'no HR role');
  refused(await office.get(method, {...args, company: state.second_company}), 'other office');
});

test('save_party checks the revision, names ignored values and keeps the office boundary', async ({ api, baseURL }) => {
  const office = await signIn(baseURL, extra.office); // no Employee of their own
  const form = {
    company: state.company, party_type: 'Individual', roles: ['Employee'],
    display_name: `E2E- پرسنل ${RUN_ID}`,
  };
  const created = await office.mutate<Record<string, any>>(`${PARTY}save_party`, {
    ...form, identity_request_id: randomUUID(), employee_gender: 'Male',
    birth_date: '1990-01-01', date_of_joining: '2025-01-01', mobile: '09121111111',
  });
  person = created.name;
  employee = created.employee;
  expect(employee).toBeTruthy();
  expect(created.ignored_fields).toEqual([]);

  const fresh = await office.mutate<Record<string, any>>(`${PARTY}save_party`, {
    ...form, name: person, revision: created.profile_revision, mobile: '09122222222',
    date_of_joining: '2025-01-01',
  });
  expect(fresh.ignored_fields).toEqual([]);
  expect(fresh.mobile).toBe('09122222222');

  const stale = await office.post(`${PARTY}save_party`, {
    ...form, name: person, revision: created.profile_revision, mobile: '09129999999',
  });
  expect(stale.status, errorText(stale)).not.toBe(200);
  expect(errorText(stale)).toContain('پس از باز شدن فرم');

  const unticked = await office.mutate<Record<string, any>>(`${PARTY}save_party`, {
    ...form, name: person, revision: fresh.profile_revision, roles: ['Other'], mobile: '09122222222',
    date_of_joining: '2020-01-01',
  });
  expect(unticked.ignored_fields).toEqual(['date_of_joining', 'roles']);
  expect(unticked.roles).toContain('Employee');

  const edit = { ...form, name: person };
  refused(await (await api.login('outsider')).post(`${PARTY}save_party`, edit), 'employee');
  refused(await (await api.login('hr')).post(`${PARTY}save_party`, edit), 'HR Manager');
  refused(await office.post(`${PARTY}save_party`, {
    ...form, name: extra.foreign, company: state.second_company,
  }), 'other office');
});

test('update_personnel stores the new fields for the office HR only', async ({ api }) => {
  const hr = await api.login('hr');
  const opened = await hr.read<{ revision: string }>(`${FILE}get_personnel`, { name: person });
  const values = {
    secondary_phone: '09123333333', region: 'منطقه ۳', neighborhood: 'محله', plaque: '12', unit: '4',
    latitude: 35.7, longitude: 51.4, operational_roles: ['صندوق'],
  };
  const form = { name: person, values, revision: opened.revision, request_id: requestId('person', 'update') };
  refused(await (await api.login('outsider')).post(`${FILE}update_personnel`, form), 'employee');
  refused(await hr.post(`${FILE}update_personnel`, { ...form, name: extra.foreign }), 'other office');
  const saved = await hr.mutate<{ profile: Record<string, any> }>(`${FILE}update_personnel`, form);
  for (const [key, value] of Object.entries(values)) expect(saved.profile[key], key).toEqual(value);
});

test('bank details: masked by default, full only with the financial grant', async ({ api, baseURL }) => {
  const hr = await api.login('hr');
  const noGrant = await signIn(baseURL, extra.user);
  const outsider = await api.login('outsider');

  const banks = await hr.read<{ id: string }[]>(`${BANK}list_banks`);
  expect(banks.map(row => row.id)).toContain(BANK_NAME);
  refused(await (await api.anonymous()).get(`${BANK}list_banks`), 'anonymous');

  const numbers = { iban: iban('017'), card_number: card('603799'), account_number: '0012345' };
  const empty = await hr.read<{ revision: string; state: string }>(`${BANK}get_bank_details`, { name: person });
  expect(empty.state).toBe('not_recorded');
  const form = { name: person, bank_name: BANK_NAME, revision: empty.revision, ...numbers };
  refused(await noGrant.post(`${BANK}save_bank_details`, form), 'no grant save');
  refused(await outsider.post(`${BANK}save_bank_details`, form), 'employee save');
  await hr.mutate(`${BANK}save_bank_details`, form);

  const masked = await hr.read<Record<string, any>>(`${BANK}get_bank_details`, { name: person });
  expect(masked.masked).toBe(true);
  expect(JSON.stringify(masked)).not.toContain(numbers.iban);
  expect(JSON.stringify(masked)).not.toContain(numbers.card_number);
  const full = await hr.mutate<Record<string, any>>(`${BANK}get_full_bank_details`, { name: person });
  expect(full).toMatchObject({ masked: false, ...numbers });

  const hidden = await noGrant.read<Record<string, any>>(`${BANK}get_bank_details`, { name: person });
  expect(hidden.state).toBe('not_permitted');
  expect(hidden.iban).toBeUndefined();
  refused(await noGrant.post(`${BANK}get_full_bank_details`, { name: person }), 'no grant reveal');
  refused(await outsider.get(`${BANK}get_bank_details`, { name: person }), 'employee read');
  refused(await outsider.post(`${BANK}get_full_bank_details`, { name: person }), 'employee reveal');
  refused(await hr.get(`${BANK}get_bank_details`, { name: extra.foreign }), 'other office read');
  refused(await hr.post(`${BANK}get_full_bank_details`, { name: extra.foreign }), 'other office reveal');
  const native = await hr.context.get(`/api/resource/Employee/${encodeURIComponent(employee)}`);
  expect(native.status()).toBe(200);
  const desk = await hr.get('frappe.desk.form.load.getdoc', { doctype: 'Employee', name: employee });
  expect(desk.status).toBe(200);
  for (const value of Object.values(numbers)) {
    expect(await native.text()).not.toContain(value);
    expect(JSON.stringify(desk.body)).not.toContain(value);
  }
  refused(await noGrant.get('frappe.desk.query_report.run', {
    report_name: 'Bank Remittance', filters: JSON.stringify({ company: state.company }),
  }), 'native bank report without grant');
});

test('get_record refuses a financial document without the grant', async ({ api, baseURL }) => {
  const hr = await api.login('hr');
  const add = (category: string, key: string) => hr.mutate<{ id: string }>(`${FILE}add_record`, {
    name: person,
    payload: {
      kind: 'document', title: `E2E- مدرک ${key}`, date: '2026-01-02', document_category: category,
      file: extra.pdf, filename: `${key}-${RUN_ID}.pdf`,
    },
    request_id: requestId('document', key),
  });
  const financial = await add('Financial', 'financial');
  const ordinary = await add('Other', 'ordinary');
  const noGrant = await signIn(baseURL, extra.user);
  await hr.read(`${FILE}get_record`, { name: financial.id });
  // The same user reads an ordinary document, so the refusal is the grant.
  await noGrant.read(`${FILE}get_record`, { name: ordinary.id });
  refused(await noGrant.get(`${FILE}get_record`, { name: financial.id }), 'no grant');
  refused(await (await api.login('outsider')).get(`${FILE}get_record`, { name: financial.id }), 'employee');
});


test('HR dashboard uses office capabilities for a manager without an Employee', async ({ api, baseURL }) => {
  const method = 'asoud_erp.api.v1.hr.get_dashboard';
  const office = await signIn(baseURL, extra.office);
  const navigation = 'asoud_erp.api.v1.hr.get_navigation_access';
  const params = { company: state.company };
  expect(await office.read(navigation, params)).toEqual({ company: state.company, allowed: true });
  const post = await office.post(navigation, params);
  expect(post.status).toBe(200);
  expect(post.envelope.data).toEqual({ company: state.company, allowed: true });
  refused(await office.get(navigation, { company: state.second_company }), 'foreign navigation');
  refused(await (await api.anonymous()).get(navigation, params), 'anonymous navigation');
  const dashboard = await office.read<{
    employee: unknown; today_report: unknown; employment_state: string;
    access: Record<string, boolean>; office_roles: string[];
  }>(
    method, { company: state.company },
  );
  expect(dashboard.employee).toBeNull();
  expect(dashboard.today_report).toBeNull();
  expect(dashboard.employment_state).toBe('unlinked');
  expect(dashboard.access.personnel).toBe(true);
  expect(Array.isArray(dashboard.office_roles)).toBe(true);
  refused(await office.get(method, { company: state.second_company }), 'foreign company');
  refused(await (await api.anonymous()).get(method, { company: state.company }), 'anonymous');
  refused(await (await api.login('outsider')).get('asoud_erp.api.v1.personnel_file.get_attendance',
    { name: extra.nativeEmployee, day_filter: 'review' }), 'another employee through direct filtered API');
});
