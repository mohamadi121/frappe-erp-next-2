import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { existsSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { request } from 'playwright';
import { BENCH, PYTHON, USERS } from '../support/config';
import { errorText } from '../support/api';
import { ApiSession, expect, test } from '../support/fixtures';

const method = 'asoud_erp.api.v1.secretariats.list_secretariats';
const selectOffice = 'asoud_erp.api.v1.session.select_office';
const create = 'asoud_erp.api.v1.secretariats.create_secretariat';
const details = 'asoud_erp.api.v1.secretariats.get_secretariat';
const edit = 'asoud_erp.api.v1.secretariats.get_secretariat_edit';
const editPeople = 'asoud_erp.api.v1.secretariats.list_edit_people';
const update = 'asoud_erp.api.v1.secretariats.update_secretariat';
const members = 'asoud_erp.api.v1.secretariat_members.';
const scope = 'asoud_erp.api.v1.secretariat_coverage.';
const registers = 'asoud_erp.api.v1.secretariat_registers.';
type Created = { company: string; id: string; code: string };
type Directory = { company: string; counts: { all: number }; items: { company: string; id: string }[]; total: number };

test('HTTP managerial recovery guard exposes neither records nor action', async ({ api }) => {
  test.skip(process.env.E2E_SITE !== 'form-final-20261120.localhost' ||
    !process.env.E2E_BENCH_PATH?.endsWith('/asoud-routing-test-20261111'),
    'Only the designated isolated site is permitted.');
  const runtime = 'asoud_erp.api.v1.workflow_runtime.';
  const employee = await api.login('employee');
  const admin = await api.login('admin');
  const params = { company: 'not-an-office', task: randomUUID() };
  for (const session of [employee, admin]) {
    expect(await session.mutate(runtime + 'list_task_recovery', { company: params.company }))
      .toEqual({ available: false });
    expect((await session.post(runtime + 'get_task_recovery', params)).status).toBe(403);
    expect((await session.post(runtime + 'recover_secretariat_task', {
      ...params, assignee: USERS.employee.email, reason: 'isolated fixture',
      revision: 'a'.repeat(64), request_key: randomUUID(),
    })).status).toBe(403);
  }
});

function fixture(action: string, ...args: string[]) {
  const result = execFileSync(PYTHON, [`${__dirname}/../support/py/site_prep.py`, action, ...args], {
    cwd: BENCH, encoding: 'utf8',
  });
  const line = result.split('\n').find(value => value.startsWith('@@E2E_JSON@@'))!;
  return JSON.parse(line.slice('@@E2E_JSON@@'.length));
}

test('formal letter reads and writes require explicit office actions over HTTP', async ({ api }) => {
  test.skip(process.env.E2E_SITE !== 'form-final-20261120.localhost' ||
    !process.env.E2E_BENCH_PATH?.endsWith('/asoud-routing-test-20261111'), 'Isolated site only.');
  const { company } = fixture('secretariat-register-fixture', `suffix=-${randomUUID().slice(0, 13)}`);
  const admin = await api.login('admin'); // Designated administrator needs no Employee.
  const employee = await api.login('employee');
  const outsider = await api.login('outsider');
  await admin.mutate(selectOffice, { company });
  await employee.mutate(selectOffice, { company });
  const prefix = 'asoud_erp.api.v1.secretariat_correspondence.';
  const page = await admin.get<{ items: unknown[]; total: number; capabilities: Record<string, boolean> }>(prefix + 'list_letters', { company });
  expect(page.status).toBe(200);
  expect(Array.isArray(page.envelope.data.items)).toBe(true);
  for (const key of ['registration.read', 'correspondence.read', 'attachments.download', 'correspondence.print']) {
    expect(page.envelope.data.capabilities[key]).toBe(true);
  }
  for (const actor of [employee, outsider]) {
    expect((await actor.get(prefix + 'list_letters', { company })).status).toBe(403);
    expect((await actor.get(prefix + 'get_report', { company })).status).toBe(403);
    expect((await actor.get(prefix + 'get_export_page', { company })).status).toBe(403);
    expect((await actor.get(prefix + 'get_print_html', { company, name: randomUUID() })).status).toBe(403);
    expect((await actor.post(prefix + 'register_letter', {
      company, name: randomUUID(), revision: 'stale', request_key: randomUUID(),
    })).status).toBe(403);
  }
});

test('HTTP correspondence record and private download require independent access', async ({ api }) => {
  test.skip(process.env.E2E_SITE !== 'form-final-20261120.localhost' ||
    !process.env.E2E_BENCH_PATH?.endsWith('/asoud-routing-test-20261111'),
    'This fixture may write only to the designated isolated ASOUD site.');
  const { company } = fixture('secretariat-register-fixture', `suffix=-${randomUUID().slice(0, 13)}`);
  const admin = await api.login('admin');
  const reader = await api.login('employee');
  const outsider = await api.login('outsider');
  const token = randomUUID();
  await admin.mutate(selectOffice, { company });
  await reader.mutate(selectOffice, { company });
  const { name } = await admin.mutate<{ name: string }>('asoud_erp.api.v1.hr.create_communication', {
    payload: { company, subject: token, content: token, recipients: [reader.email], confidential: 1 },
  });
  let file: string | undefined;
  try {
    const resource = '/api/resource/ASOUD%20Internal%20Communication/' + encodeURIComponent(name);
    expect((await reader.context.get(resource)).status()).toBe(200);
    const denied = await outsider.context.get(resource);
    expect(denied.status()).toBe(403);
    expect(await denied.text()).not.toContain(token);
    const desk = await outsider.get('frappe.desk.form.load.getdoc', {
      doctype: 'ASOUD Internal Communication', name,
    });
    expect(desk.status).toBe(403);
    expect(JSON.stringify(desk.body)).not.toContain(token);
    const replay = await admin.post('asoud_erp.api.v1.sync.execute_mutation', {
      request_key: randomUUID(), target_method: 'asoud_erp.api.v1.hr.create_communication',
      payload: { payload: { company, subject: token, content: token, recipients: [reader.email] } },
    });
    expect(replay.envelope.ok).toBe(false);
    const publicFile = 'forbidden-' + token + '.txt';
    const secretBytes = 'synthetic-secret-content:' + token;
    const rejectedUpload = await admin.context.post('/api/method/upload_file', {
      headers: { 'X-Frappe-CSRF-Token': await admin.csrf() },
      multipart: { doctype: 'ASOUD Internal Communication', docname: name, is_private: '0',
        file: { name: publicFile, mimeType: 'text/plain', buffer: Buffer.from(secretBytes) } },
    });
    expect(rejectedUpload.status()).toBe(403);
    expect(existsSync(resolve(BENCH, 'sites', process.env.E2E_SITE!, 'public', 'files', publicFile))).toBe(false);
    // Frappe's test middleware can turn an uncaught NotFound into HTTP 500.
    // The upload denial and disk check above are the actual security assertions.
    const publicResponse = await outsider.context.get('/files/' + publicFile);
    expect(publicResponse.ok()).toBe(false);
    expect(await publicResponse.text()).not.toContain(secretBytes);
    const uploaded = await admin.context.post('/api/method/upload_file', {
      headers: { 'X-Frappe-CSRF-Token': await admin.csrf() },
      multipart: { doctype: 'ASOUD Internal Communication', docname: name, is_private: '1',
        file: { name: token + '.txt', mimeType: 'text/plain', buffer: Buffer.from(token) } },
    });
    expect(uploaded.status()).toBe(200);
    const data = (await uploaded.json()).message;
    file = data.name;
    expect(data.file_url).toMatch(/^\/private\/files\//);
    expect((await admin.context.get(data.file_url)).status()).toBe(200);
    for (const nonOwner of [reader, outsider]) {
      const response = await nonOwner.context.get(data.file_url);
      expect([403, 404]).toContain(response.status());
      expect(await response.text()).not.toContain(token);
    }
  } finally {
    if (file) expect((await admin.post('frappe.client.delete', { doctype: 'File', name: file })).status).toBe(200);
    expect((await admin.post('frappe.client.delete', { doctype: 'ASOUD Internal Communication', name })).status).toBe(200);
  }
});

test('HTTP workflow link is office scoped, versioned and non-operational', async ({ api, baseURL }) => {
  test.skip(process.env.E2E_SITE !== 'form-final-20261120.localhost' ||
    !process.env.E2E_BENCH_PATH?.endsWith('/asoud-routing-test-20261111'),
    'This fixture may write only to the designated isolated ASOUD site.');
  fixture('secretariat-fixture');
  const { company, foreign, parents, records } = fixture('secretariat-register-fixture',
    `suffix=-${randomUUID().slice(0, 13)}`);
  const { definition, stage } = fixture('secretariat-workflow-fixture');
  const apiPath = 'asoud_erp.api.v1.secretariat_workflows.';
  const admin = await api.login('admin');
  const employee = await api.login('employee');
  await admin.mutate(selectOffice, { company });
  const scope = { company, secretariat_id: parents[0] };
  const context = await admin.read<{ workflow: { selectable: boolean }; stages: { id: string; revision: string }[] }>(
    apiPath + 'get_context', { ...scope, definition });
  expect(context.workflow.selectable).toBe(true);
  const revision = context.stages.find(row => row.id === stage)!.revision;
  const args = { ...scope, definition, stage, revision, direction: 'Incoming', policy: 'Fixed',
    register_id: records[0], request_key: randomUUID() };
  const seriesBefore = fixture('secretariat-register-series-snapshot');
  expect((await employee.get(apiPath + 'list_links', scope)).status).toBe(403);
  expect((await admin.post(apiPath + 'save_link', { ...args, register_id: records[1] })).status).toBe(417);
  expect((await admin.post(apiPath + 'save_link', { ...args, config_json: {} })).status).toBe(417);
  const rival = { ...args, request_key: randomUUID() };
  const saves = await Promise.all([admin.post(apiPath + 'save_link', args), admin.post(apiPath + 'save_link', rival)]);
  expect(saves.map(row => row.status).sort()).toEqual([200, 417]);
  const winner = saves[0].status === 200 ? args : rival;
  expect((await admin.post(apiPath + 'save_link', winner)).status).toBe(200);
  expect((await admin.post(apiPath + 'save_link', { ...args, request_key: randomUUID() })).status).toBe(417);
  expect((await admin.post('asoud_erp.api.v1.workflow.set_workflow_status', { name: definition, status: 'Active' })).status).toBe(417);
  expect((await admin.post('asoud_erp.api.v1.workflow_runtime.start_workflow_instance',
    { definition, subject: 'آزمون اجرای غیرمجاز', reason: 'آزمون' })).status).toBe(417);
  expect((await admin.post('frappe.client.insert', { doc: {
    doctype: 'ASOUD Workflow Instance', workflow_definition: definition,
    subject: 'آزمون درج مستقیم', status: 'Running', current_stage: stage,
  } })).status).toBe(417);
  expect((await admin.post('frappe.client.set_value', {
    doctype: 'ASOUD Workflow Stage', name: stage, fieldname: 'config_json', value: '{}',
  })).status).toBe(403);
  expect(await admin.read(apiPath + 'list_links', { ...scope, search: 'ثَبْت' })).toMatchObject({
    counts: { all: 1, Incoming: 1, Outgoing: 0 },
  });
  expect(fixture('secretariat-register-series-snapshot')).toEqual(seriesBefore);
  const { grant } = fixture('secretariat-grant-second-office');
  const device = await request.newContext({ baseURL });
  try {
    const second = await ApiSession.login(device, USERS.admin.email, USERS.admin.password);
    await second.mutate(selectOffice, { company: foreign });
    // The fixture grant, login and office selection are not actions of this feature.
    const afterSetup = fixture('secretariat-register-series-snapshot');
    expect((await admin.post(apiPath + 'save_link', winner)).status).toBe(417);
    expect((await second.get(apiPath + 'get_context', { company: foreign, secretariat_id: parents[2], definition })).status).toBe(417);
    expect(fixture('secretariat-register-series-snapshot')).toEqual(afterSetup);
  } finally {
    await admin.mutate(selectOffice, { company });
    await device.dispose();
    if (grant) fixture('secretariat-revoke-second-office', `grant=${grant}`);
  }
});

test('HTTP registers are parent and office scoped without changing any counter', async ({ api, baseURL }) => {
  fixture('secretariat-fixture'); // Saved-office permissions used by the normal module.
  const snapshot = () => fixture('secretariat-register-series-snapshot');
  const beforeFixtures = snapshot();
  const { company, foreign, parents, records } = fixture('secretariat-register-fixture');
  expect(snapshot()).toEqual(beforeFixtures);
  const admin = await api.login('admin');
  const employee = await api.login('employee');
  await admin.mutate(selectOffice, { company });
  const args = { company, secretariat_id: parents[0] };
  const listing = registers + 'list_secretariat_registers';
  const details = registers + 'get_secretariat_register';
  const query = { ...args, search: 'e2e-reg-۰۰۱', status: 'active', register_type: 'Incoming' };
  const beforeReads = snapshot();
  const data = await admin.read<Record<string, unknown>>(listing, query);
  expect(data).toMatchObject({
    company, can_manage: true, counts: { all: 1, active: 1, inactive: 0 }, total: 1,
    secretariat: { id: parents[0], active: false },
    items: [{ id: records[0], active: true, code: 'E2E-REG-001', type: 'Incoming' }],
  });
  expect(await admin.read(details, { ...args, register_id: records[0] })).toMatchObject({
    register: { id: records[0], title: 'دفتر آزمون HTTP' },
  });
  expect((await admin.get(listing)).status).toBe(417);
  expect((await admin.get(listing, { company })).status).toBe(417);
  expect((await admin.get(listing, { company: foreign, secretariat_id: parents[2] })).status).toBe(403);
  expect((await employee.get(listing, args)).status).toBe(403);
  expect((await employee.get(details, { ...args, register_id: records[0] })).status).toBe(403);
  expect((await admin.get(details, { ...args, register_id: records[1] })).status).toBe(417);
  expect((await admin.get('frappe.client.get', {
    doctype: 'ASOUD Secretariat Register', name: records[0],
  })).status).toBe(403);
  expect((await admin.post('frappe.client.set_value', {
    doctype: 'ASOUD Secretariat Register', name: records[0], fieldname: 'is_active', value: 0,
  })).status).toBe(403);
  expect(snapshot()).toEqual(beforeReads);
  const { grant } = fixture('secretariat-grant-second-office');
  const device = await request.newContext({ baseURL });
  try {
    const second = await ApiSession.login(device, USERS.admin.email, USERS.admin.password);
    await second.mutate(selectOffice, { company: foreign });
    const afterSwitch = snapshot();
    const stale = await admin.get(listing, args);
    expect(stale.status).toBe(417);
    expect(errorText(stale)).toContain('دفتر جاری تغییر کرده');
    expect((await second.get(details, { company: foreign, secretariat_id: parents[2], register_id: records[0] })).status).toBe(417);
    expect(await second.read(listing, { company: foreign, secretariat_id: parents[2] })).toMatchObject({
      company: foreign, items: [{ id: records[2] }],
    });
    expect(snapshot()).toEqual(afterSwitch);
  } finally {
    try {
      await admin.mutate(selectOffice, { company });
    } finally {
      await device.dispose();
      if (grant) fixture('secretariat-revoke-second-office', `grant=${grant}`);
    }
  }
});

test('HTTP register creation is atomic, retryable and office scoped', async ({ api, baseURL }) => {
  fixture('secretariat-fixture');
  const { company, foreign, parents, code_collation } =
    fixture('secretariat-register-fixture', `suffix=-${randomUUID().slice(0, 13)}`);
  test.info().annotations.push({ type: 'code collation', description: code_collation });
  const admin = await api.login('admin');
  const employee = await api.login('employee');
  const device = await request.newContext({ baseURL });
  const method = registers + 'create_secretariat_register';
  const suggest = registers + 'suggest_secretariat_register_code';
  const args = { company, secretariat_id: parents[0] };
  const draft = (code: string, secretariat_id = parents[0]) => ({
    company, secretariat_id, register_name: 'دفتر ثبت آزمایشی هم‌زمان',
    register_code: code, register_type: 'Incoming', request_key: randomUUID(), active: false,
  });
  try {
    const second = await ApiSession.login(device, USERS.admin.email, USERS.admin.password);
    await admin.mutate(selectOffice, { company });
    const snapshot = () => fixture('secretariat-register-series-snapshot');
    const before = snapshot();
    expect((await employee.get(suggest, { ...args, register_type: 'Incoming' })).status).toBe(403);
    expect((await employee.post(method, draft('IN-01'))).status).toBe(403);
    expect((await admin.get(method, draft('NOT-CREATED'))).status).toBe(403);
    expect((await admin.post(method, { ...draft('FOREIGN'), secretariat_id: parents[2] })).status).toBe(417);
    expect(await admin.read(suggest, { ...args, register_type: 'Incoming' })).toMatchObject({
      type: 'Incoming', code: 'IN-01', secretariat: { active: false },
    });
    const a = draft('in-۰١');
    const b = draft('IN-01');
    const pair = await Promise.all([admin.post(method, a), second.post(method, b)]);
    expect(pair.map(r => r.status).sort()).toEqual([200, 417]);
    const winner = pair.findIndex(r => r.status === 200);
    expect(errorText(pair[1 - winner])).toContain('همین دبیرخانه');
    const result = pair[winner].envelope.data;
    expect(result).toMatchObject({ company, secretariat: { active: false },
      register: { active: false, code: 'IN-01', id: expect.stringMatching(/^.{10}$/) } });
    const payload = [a, b][winner];
    expect(await second.mutate(method, payload)).toEqual(result);
    expect((await second.post(method, { ...payload, register_code: 'IN-03' })).status).toBe(417);
    expect((await second.post(method, { ...payload, secretariat_id: parents[1] })).status).toBe(417);
    const different = await Promise.all([
      admin.post(method, draft('IN-02')),
      second.post(method, draft('IN-04')),
    ]);
    expect(different.map(r => r.status)).toEqual([200, 200]);
    const byParent = await Promise.all([
      admin.post(method, draft('IN-05')),
      second.post(method, draft('IN-05', parents[1])),
    ]);
    expect(byParent.map(r => r.status)).toEqual([200, 200]);
    const { modified, title } = await admin.read<{ modified: string; title: string }>(edit, args);
    const alongWithParentChange = await Promise.all([
      admin.post(method, draft('IN-06')),
      second.post(update, { ...args, modified, title, active: true }),
    ]);
    expect(alongWithParentChange.map(r => r.status)).toEqual([200, 200]);
    expect(await admin.read(registers + 'list_secretariat_registers', args)).toMatchObject({
      counts: { all: 6, active: 1, inactive: 5 },
      secretariat: { active: true },
    });
    expect(await admin.read(suggest, { ...args, register_type: 'Incoming' })).toMatchObject({ code: 'IN-03' });
    expect(snapshot()).toEqual(before);

    const { grant } = fixture('secretariat-grant-second-office');
    try {
      await second.mutate(selectOffice, { company: foreign });
      expect(errorText(await admin.post(method, payload))).toContain('دفتر جاری تغییر کرده');
    } finally {
      await admin.mutate(selectOffice, { company });
      if (grant) fixture('secretariat-revoke-second-office', `grant=${grant}`);
    }
  } finally {
    await device.dispose();
  }
});

test('HTTP register edit rejects stale writes, records native history and keeps office boundaries', async ({ api, baseURL }) => {
  fixture('secretariat-fixture');
  const { company, foreign, parents, records } = fixture(
    'secretariat-register-fixture', `suffix=-${randomUUID().slice(0, 13)}`,
  );
  const admin = await api.login('admin');
  const employee = await api.login('employee');
  const device = await request.newContext({ baseURL });
  const read = registers + 'get_secretariat_register';
  const history = registers + 'get_secretariat_register_history';
  const save = registers + 'update_secretariat_register';
  const args = { company, secretariat_id: parents[0], register_id: records[0] };
  const other = { ...args, register_id: records[1] };
  try {
    const second = await ApiSession.login(device, USERS.admin.email, USERS.admin.password);
    await admin.mutate(selectOffice, { company });
    const numbers = fixture('secretariat-register-series-snapshot');
    const { revision } = await admin.read<{ revision: string }>(read, args);
    const draft = { ...args, revision, register_name: 'دفتر ویرایش HTTP',
      register_code: 'http-۰۱', register_type: 'Outgoing', active: false };
    expect((await employee.get(history, args)).status).toBe(403);
    expect((await employee.post(save, draft)).status).toBe(403);
    expect((await admin.get(history, other)).status).toBe(417);
    expect((await admin.post(save, { ...draft, owner: 'Administrator' })).status).toBe(417);
    expect((await admin.post('frappe.client.set_value', {
      doctype: 'ASOUD Secretariat Register', name: records[0], fieldname: 'register_code', value: 'BYPASS',
    })).status).toBe(403);
    const outcomes = await Promise.all([
      admin.post(save, draft),
      second.post(save, { ...draft, register_name: 'عنوان رقیب', register_code: 'HTTP-02' }),
    ]);
    expect(outcomes.map(row => row.status).sort()).toEqual([200, 417]);
    expect(errorText(outcomes.find(row => row.status === 417)!)).toContain('تغییر کرده');
    const modified = await admin.read<{
      revision: string; register: { id: string; title: string; code: string; type: string; active: boolean }
    }>(read, args);
    expect(modified.register).toMatchObject({ id: records[0], type: 'Outgoing', active: false });
    const recorded = await admin.read(history, args);
    expect(recorded).toMatchObject({
      partial: false, events: [{
        kind: 'edited', at: expect.any(String), actor: expect.any(String),
        changes: expect.arrayContaining([
          { field: 'register_code', before: 'E2E-REG-001', after: modified.register.code },
          { field: 'register_type', before: 'Incoming', after: 'Outgoing' },
          { field: 'is_active', before: true, after: false },
        ]),
      }, { kind: 'created' }],
    });
    if (process.env.ASOUD_CAPTURE_REGISTER_HISTORY === '1') {
      writeFileSync(resolve(__dirname, '../../../runtime-checks/phase53-native-register-history.json'),
        JSON.stringify(recorded, null, 2), 'utf8');
    }
    const extra = await admin.mutate<{ register: { id: string } }>(
      registers + 'create_secretariat_register', {
        company, secretariat_id: parents[0], register_name: 'دفتر هم‌نوع',
        register_code: 'EXTRA-01', register_type: 'Outgoing', request_key: randomUUID(),
      },
    );
    const extraArgs = { ...args, register_id: extra.register.id };
    const extraBefore = await admin.read<{ revision: string }>(read, extraArgs);
    const conflict = await Promise.all([
      admin.post(save, { ...draft, revision: modified.revision, register_code: 'RACE-01' }),
      second.post(save, { ...draft, ...extraArgs, revision: extraBefore.revision, register_code: 'race-۰١' }),
    ]);
    expect(conflict.map(row => row.status).sort()).toEqual([200, 417]);
    expect(errorText(conflict.find(row => row.status === 417)!)).toContain('همین دبیرخانه');
    expect(fixture('secretariat-register-series-snapshot')).toEqual(numbers);
    const { grant } = fixture('secretariat-grant-second-office');
    try {
      await second.mutate(selectOffice, { company: foreign });
      expect(errorText(await admin.post(save, draft))).toContain('دفتر جاری تغییر کرده');
      expect((await admin.get(history, args)).status).toBe(417);
    } finally {
      await admin.mutate(selectOffice, { company });
      if (grant) fixture('secretariat-revoke-second-office', `grant=${grant}`);
    }
  } finally {
    await device.dispose();
  }
});

test('HTTP numbering uses the server period, rejects concurrent namespace conflicts and never advances a counter', async ({ api, baseURL }) => {
  fixture('secretariat-fixture');
  const { company, foreign, parents, records } = fixture(
    'secretariat-register-fixture', `suffix=-${randomUUID().slice(0, 13)}`,
  );
  const policy = process.env.ASOUD_NUMBERING_E2E_POLICY === '1'
    ? fixture('secretariat-numbering-test-policy') : null;
  const make = registers + 'create_secretariat_register';
  const read = registers + 'get_secretariat_numbering_settings';
  const save = registers + 'save_secretariat_numbering_settings';
  const preview = registers + 'preview_secretariat_numbering';
  const history = registers + 'get_secretariat_numbering_history';
  const device = await request.newContext({ baseURL });
  try {
    const admin = await api.login('admin');
    const employee = await api.login('employee');
    const second = await ApiSession.login(device, USERS.admin.email, USERS.admin.password);
    await admin.mutate(selectOffice, { company });
    const first = { company, secretariat_id: parents[0], register_id: records[0] };
    const rival = { company, secretariat_id: parents[1], register_id: records[1] };
    const state = async (args: typeof first) =>
      admin.read<{ year: number; revision: string; saved: boolean }>(read, args);
    const initial = await state(first);
    const other = await state(rival);
    expect(initial.year).toBeGreaterThan(1300);
    expect(initial.year).toBe(other.year);
    expect(initial.saved).toBe(false);
    const newRegister = await admin.mutate<{ register: { id: string } }>(make, {
      company, secretariat_id: first.secretariat_id, register_name: 'دفتر دوم همان دبیرخانه',
      register_code: 'NUMBER-E2E', register_type: 'Outgoing', request_key: randomUUID(), active: false,
    });
    const third = { ...first, register_id: newRegister.register.id };
    const settings = {
      year: initial.year, shared_abbreviation: `AS${randomUUID().replace(/-/g, '').slice(0, 8)}`,
      register_abbreviation: 'و۱', separator: '/', digit_width: '۴', start_number: '۵٨۰',
    };
    const before = fixture('secretariat-register-series-snapshot');
    const expected = [580, 581, 582].map(n => `${initial.year}/${settings.shared_abbreviation.toUpperCase()}/و1/${String(n).padStart(4, '0')}`);
    expect(await admin.mutate(preview, { ...first, ...settings })).toEqual({ samples: expected });
    expect(await state(first)).toMatchObject({ saved: false });
    expect((await employee.get(read, first)).status).toBe(403);
    expect((await employee.post(save, { ...first, ...settings, revision: initial.revision })).status).toBe(403);
    expect((await admin.get(history, { ...first, register_id: records[1] })).status).toBe(417);
    expect((await admin.post(save, { ...first, ...settings, revision: initial.revision, last_number: 1 })).status).toBe(417);
    const competing = await Promise.all([
      admin.post(save, { ...first, ...settings, revision: initial.revision }),
      second.post(save, { ...rival, ...settings, revision: other.revision }),
    ]);
    expect(competing.map(row => row.status).sort()).toEqual([200, 417]);
    expect(errorText(competing.find(row => row.status === 417)!)).toContain('در همین دفتر');
    // Continue against the first Secretariat regardless of which authenticated
    // session won the race for the shared mark.
    const selected = { ...settings, shared_abbreviation: competing[0].status === 200
      ? settings.shared_abbreviation : `NS${randomUUID().replace(/-/g, '').slice(0, 8)}` };
    const ensured = await state(first);
    const saved = await admin.mutate<{ revision: string; saved: boolean; samples: string[] }>(
      save, { ...first, ...selected, revision: ensured.revision });
    expect(saved.saved).toBe(true);
    const thirdInitial = await state(third);
    const sameParent = await Promise.all([
      admin.post(save, { ...first, ...selected, revision: saved.revision, register_abbreviation: 'و۲' }),
      second.post(save, { ...third, ...selected, revision: thirdInitial.revision, register_abbreviation: 'و2' }),
    ]);
    expect(sameParent.map(row => row.status).sort()).toEqual([200, 417]);
    const current = await state(first);
    expect((await admin.post(save, { ...first, ...selected, revision: current.revision,
      year: current.year - 1 })).status).toBe(417);
    const audit = await admin.read(history, first);
    expect(audit).toMatchObject({ events: expect.arrayContaining([
      expect.objectContaining({ kind: 'numbering_created', year: initial.year }),
      expect.objectContaining({ kind: 'numbering_shared', year: initial.year }),
    ]) });
    if (process.env.ASOUD_NUMBERING_E2E_CAPTURE === '1') {
      writeFileSync(resolve(__dirname, '../../../runtime-checks/phase54-numbering-http.json'),
        JSON.stringify({ settings: await admin.read(read, first), history: audit }, null, 2), 'utf8');
    }
    expect(fixture('secretariat-register-series-snapshot')).toEqual(before);
    const { grant } = fixture('secretariat-grant-second-office');
    try {
      await second.mutate(selectOffice, { company: foreign });
      expect((await admin.get(read, first)).status).toBe(417);
      expect((await admin.post(save, { ...first, ...selected, revision: current.revision })).status).toBe(417);
    } finally {
      await admin.mutate(selectOffice, { company });
      if (grant) fixture('secretariat-revoke-second-office', `grant=${grant}`);
    }
  } finally {
    await device.dispose();
    if (policy) fixture('secretariat-numbering-test-policy', `restore=${JSON.stringify(policy)}`);
  }
});

test('HTTP coverage uses native history and rejects concurrent writes and stale office', async ({ api, baseURL }) => {
  const { company, foreign } = fixture('secretariat-fixture');
  const admin = await api.login('admin');
  const employee = await api.login('employee');
  await admin.mutate(selectOffice, { company });
  const parent = await admin.mutate<Created>(create, {
    company, title: 'E2E-آزمون حوزه فعالیت', coverage: 'Company',
    departments: [], active: false, request_key: randomUUID(),
  });
  const args = { company, secretariat_id: parent.id };
  type Coverage = { revision: string; coverage: string; active: boolean; options: { id: string }[] };
  await admin.read<Coverage>(scope + 'get_coverage', args);
  expect((await admin.get(scope + 'get_coverage', { secretariat_id: parent.id })).status).toBe(417);
  expect((await admin.get(scope + 'get_coverage', { ...args, company: foreign })).status).toBe(403);
  expect((await employee.get(scope + 'get_coverage_history', args)).status).toBe(403);
  expect((await admin.post('frappe.client.set_value', {
    doctype: 'ASOUD Secretariat', name: parent.id, fieldname: 'coverage', value: 'Selected',
  })).status).toBe(403);
  const { grant } = fixture('secretariat-grant-second-office');
  const { added } = fixture('secretariat-grant-test-hr');
  const context = await request.newContext({ baseURL });
  try {
    const { unit } = fixture('secretariat-coverage-unit');
    const snapshot = await admin.read<Coverage>(scope + 'get_coverage', args);
    expect(snapshot.options.map(option => option.id)).toContain(unit);
    const change = { ...args, revision: snapshot.revision, coverage: 'Selected', departments: [unit] };
    expect((await employee.post(scope + 'update_coverage', change)).status).toBe(403);
    expect((await admin.post(scope + 'update_coverage', { ...change, active: true })).status).toBe(417);
    const second = await ApiSession.login(context, USERS.admin.email, USERS.admin.password);
    await Promise.all([admin.csrf(), second.csrf()]);
    const writes = await Promise.all([
      admin.post(scope + 'update_coverage', change), second.post(scope + 'update_coverage', change),
    ]);
    expect(writes.map(response => response.status).sort()).toEqual([200, 417]);
    const saved = await admin.read<Coverage>(scope + 'get_coverage', args);
    expect(saved).toMatchObject({ coverage: 'Selected', active: false });
    expect(saved.revision).not.toBe(snapshot.revision);
    const history = await admin.read<{ events: { before: unknown; after: unknown }[] }>(scope + 'get_coverage_history', args);
    expect(history.events).toHaveLength(1);
    expect(history.events[0].before).toMatchObject({ coverage: 'Company', units: [] });
    expect(history.events[0].after).toMatchObject({ coverage: 'Selected', units: [{ id: unit }] });
    await second.mutate(selectOffice, { company: foreign });
    const stale = await admin.post(scope + 'update_coverage', {
      ...args, revision: saved.revision, coverage: 'Company', departments: [],
    });
    expect(stale.status).toBe(417);
    expect(errorText(stale)).toContain('دفتر جاری تغییر کرده');
    expect((await second.get(scope + 'get_coverage_history', { ...args, company: foreign })).status).toBe(417);
    expect((await admin.get('frappe.client.get', { doctype: 'ASOUD Secretariat', name: parent.id })).status).toBe(403);
  } finally {
    try {
      await admin.mutate(selectOffice, { company });
    } finally {
      await context.dispose();
      if (added) fixture('secretariat-revoke-test-hr');
      if (grant) fixture('secretariat-revoke-second-office', `grant=${grant}`);
    }
  }
});

test('HTTP membership is atomic, office scoped and leaves an auditable lifecycle', async ({ api, baseURL }) => {
  const { company, foreign } = fixture('secretariat-fixture');
  const admin = await api.login('admin');
  const employee = await api.login('employee');
  await admin.mutate(selectOffice, { company });
  const created = await admin.mutate<Created>(create, {
    company, title: 'دبیرخانه آزمون عضویت', coverage: 'Company',
    departments: [], active: true, request_key: randomUUID(),
  });
  const args = { company, secretariat_id: created.id };
  expect((await admin.get(members + 'list_members', { ...args, company: foreign })).status).toBe(403);
  const context = await request.newContext({ baseURL });
  const { added } = fixture('secretariat-grant-test-hr');
  const { grant } = fixture('secretariat-grant-second-office');
  try {
    const candidates = await admin.read<{ items: { id: string }[] }>(members + 'list_candidates', args);
    expect(candidates.items.length).toBeGreaterThan(0);
    const payload = { ...args, employees: [candidates.items[0].id] };
    const second = await ApiSession.login(context, USERS.admin.email, USERS.admin.password);
    await second.csrf();
    const both = await Promise.all([
      admin.post(members + 'add_members', payload),
      second.post(members + 'add_members', payload),
    ]);
    expect(both.map(result => result.status).sort()).toEqual([200, 417]);
    const saved = await admin.read<{ items: { id: string; modified: string }[] }>(members + 'list_members', args);
    expect(saved.items).toHaveLength(1);
    const row = { ...args, member_id: saved.items[0].id };
    expect((await employee.get(members + 'get_history', row)).status).toBe(403);
    expect((await admin.get(members + 'get_history', { ...row, company: foreign })).status).toBe(417);
    expect((await employee.get('frappe.client.get', {
      doctype: 'ASOUD Secretariat Member', name: row.member_id,
    })).status).toBe(403);
    expect((await admin.post('frappe.client.set_value', {
      doctype: 'ASOUD Secretariat Member', name: row.member_id, fieldname: 'status', value: 'Ended',
    })).status).toBe(403);
    const current = { ...row, modified: saved.items[0].modified };
    const end = await Promise.all([
      admin.post(members + 'end_membership', current),
      second.post(members + 'end_membership', current),
    ]);
    expect(end.map(result => result.status).sort()).toEqual([200, 417]);
    expect((await admin.post(members + 'reactivate_membership', { ...row, modified: saved.items[0].modified })).status).toBe(417);
    const updated = await admin.read<{ member: { modified: string } }>(members + 'get_member', row);
    const latest = { ...row, modified: updated.member.modified };
    const reactivate = await Promise.all([
      admin.post(members + 'reactivate_membership', latest),
      second.post(members + 'reactivate_membership', latest),
    ]);
    expect(reactivate.map(result => result.status).sort()).toEqual([200, 417]);
    const ended = await admin.read<{ events: { event: string }[] }>(members + 'get_history', row);
    expect(ended.events.map(event => event.event)).toEqual(['reactivated', 'ended', 'created']);
    await second.mutate(selectOffice, { company: foreign });
    expect((await admin.get(members + 'get_history', row)).status).toBe(417);
    expect((await second.get(members + 'get_history', { ...row, company: foreign })).status).toBe(417);
  } finally {
    try {
      await admin.mutate(selectOffice, { company });
    } finally {
      await context.dispose();
      if (added) fixture('secretariat-revoke-test-hr');
      if (grant) fixture('secretariat-revoke-second-office', `grant=${grant}`);
    }
  }
});

test('secretariats require the active office and reject stale requests between two sessions', async ({ api, baseURL }) => {
  const { company, foreign } = fixture('secretariat-fixture');
  const admin = await api.login('admin'); // System Manager without an Employee record
  const employee = await api.login('employee');
  await admin.mutate(selectOffice, { company });
  // The directory also searches covered unit names; use this fixture's title,
  // not its code prefix, which can overlap a unit from another scenario.
  const fixtureTitle = 'دبیرخانه آزمایشی HTTP';
  const response = await admin.read<Directory>(method, { company, search: fixtureTitle });
  expect(response.company).toBe(company);
  expect(response.items.map(row => row.company)).toEqual([company]);
  expect(response.total).toBe(1);
  expect((await admin.get(method)).status).toBe(417);
  expect((await admin.get(method, { company: foreign })).status).toBe(403);
  expect((await employee.get(method, { company })).status).toBe(403);
  expect((await admin.post(method, { company })).status).toBe(200);
  const args = { company, secretariat_id: response.items[0].id };
  const detail = await admin.read<Record<string, unknown>>(details, args);
  expect(detail).toMatchObject({ id: args.secretariat_id, company, code: 'E2E-SECRETARIAT',
    active: true, units: [], branches: [], primary_contact: null, can_edit: true });
  expect((await employee.get(details, args)).status).toBe(403);
  expect((await admin.get(details, { ...args, company: foreign })).status).toBe(403);
  const missing = await admin.get(details, { ...args, secretariat_id: 'missing' });
  expect(missing.status).toBe(417);
  expect(errorText(missing)).toContain('دبیرخانه در دفتر جاری یافت نشد');
  expect((await admin.post(details, args)).status).toBe(200);

  const { grant } = fixture('secretariat-grant-second-office');
  const context = await request.newContext({ baseURL });
  try {
    const device2 = await ApiSession.login(context, USERS.admin.email, USERS.admin.password);
    expect((await device2.get(method, { company: foreign })).status).toBe(417);
    await device2.mutate(selectOffice, { company: foreign });
    expect((await admin.get(method, { company })).status).toBe(417);
    const stale = await admin.get(details, args);
    expect(stale.status).toBe(417);
    expect(errorText(stale)).toContain('دفتر جاری تغییر کرده');
    const fromOtherOffice = await device2.get(details, { ...args, company: foreign });
    expect(fromOtherOffice.status).toBe(417);
    expect(errorText(fromOtherOffice)).toBe(errorText(missing));
    expect((await admin.post(create, {
      company, title: 'Stale save', coverage: 'Company', departments: [], active: true, request_key: randomUUID(),
    })).status).toBe(417);
    const second = await device2.read<Directory>(method, { company: foreign, search: fixtureTitle });
    expect(second.company).toBe(foreign);
    expect(second.items.map(row => row.company)).toEqual([foreign]);
    expect(second.items[0].id).not.toBe(response.items[0].id);
    expect(second.total).toBe(1);
  } finally {
    try {
      await admin.mutate(selectOffice, { company });
    } finally {
      await context.dispose();
      if (grant) fixture('secretariat-revoke-second-office', `grant=${grant}`);
    }
  }
});

test('HTTP creation assigns unique codes and retries do not duplicate records', async ({ api, baseURL }) => {
  const { company, foreign } = fixture('secretariat-fixture');
  const admin = await api.login('admin');
  const employee = await api.login('employee');
  await admin.mutate(selectOffice, { company });
  const context = await request.newContext({ baseURL });
  try {
    const second = await ApiSession.login(context, USERS.admin.email, USERS.admin.password);
    await Promise.all([admin.csrf(), second.csrf()]);
    const request_key = randomUUID();
    const payload = { company, title: 'دبیرخانه HTTP ' + request_key, coverage: 'Company',
      departments: [], active: false, request_key };
    const [first, retry, different] = await Promise.all([
      admin.mutate<Created>(create, payload),
      second.mutate<Created>(create, payload),
      second.mutate<Created>(create, { ...payload, request_key: randomUUID() }),
    ]);
    expect(first).toEqual(retry);
    expect(first.code).toMatch(/^SEC-\d{3,}$/);
    expect(first.code).not.toBe(different.code);
    expect(first.id).not.toBe(different.id);
    const saved = await admin.read<Directory>(method, { company, status: 'inactive', search: request_key });
    expect(saved.items.map(row => row.id).sort()).toEqual([first.id, different.id].sort());
    expect((await admin.post(create, { ...payload, company: foreign })).status).toBe(403);
    expect((await employee.post(create, payload)).status).toBe(403);
    expect((await admin.post(create, { ...payload, branch: 'not-accepted' })).status).toBe(417);
  } finally {
    await context.dispose();
  }
});

test('HTTP editing checks record and office permissions and rejects a concurrent save', async ({ api, baseURL }) => {
  const { company, foreign } = fixture('secretariat-fixture');
  const admin = await api.login('admin');
  const employee = await api.login('employee');
  await admin.mutate(selectOffice, { company });
  const created = await admin.mutate<Created>(create, {
    company, title: 'دبیرخانه آزمون ویرایش', coverage: 'Company',
    departments: [], active: true, request_key: randomUUID(),
  });
  const args = { company, secretariat_id: created.id };
  const current = await admin.read<{ modified: string; code: string }>(edit, args);
  const proposed = { ...args, modified: current.modified, active: false, title: 'دبیرخانه ویرایش‌شده' };
  expect((await employee.get(edit, args)).status).toBe(403);
  expect((await employee.get(editPeople, args)).status).toBe(403);
  expect((await employee.post(update, proposed)).status).toBe(403);
  expect((await admin.post(update, { ...proposed, company: foreign })).status).toBe(403);
  expect((await admin.post(update, { ...proposed, coverage: 'Selected' })).status).toBe(417);
  expect((await admin.post('frappe.client.set_value', {
    doctype: 'ASOUD Secretariat', name: created.id, fieldname: 'title', value: 'Generic write',
  })).status).toBe(403);
  const { grant } = fixture('secretariat-grant-second-office');
  const context = await request.newContext({ baseURL });
  try {
    const second = await ApiSession.login(context, USERS.admin.email, USERS.admin.password);
    await second.csrf();
    const both = await Promise.all([
      admin.post(update, proposed), second.post(update, { ...proposed, title: 'ویرایش دوم' }),
    ]);
    expect(both.map(result => result.status).sort()).toEqual([200, 417]);
    expect(errorText(both.find(result => result.status === 417)!)).toContain('کاربر دیگری تغییر کرده است');
    const latest = await admin.read<Record<string, unknown>>(edit, args);
    expect(latest).toMatchObject({ code: current.code, company, active: false, coverage: 'Company' });
    await second.mutate(selectOffice, { company: foreign });
    const stale = await admin.post(update, { ...proposed, modified: latest.modified });
    expect(stale.status).toBe(417);
    expect(errorText(stale)).toContain('دفتر جاری تغییر کرده');
    expect((await second.get(edit, { ...args, company: foreign })).status).toBe(417);
  } finally {
    try {
      await admin.mutate(selectOffice, { company });
    } finally {
      await context.dispose();
      if (grant) fixture('secretariat-revoke-second-office', `grant=${grant}`);
    }
  }
});
