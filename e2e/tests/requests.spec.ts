/**
 * The request lifecycle a phone drives: submit, replay, edit, approve, reject
 * and cancel. Every step is a real HTTP call with its own session; the only
 * shared fixture is the request type designed by global setup.
 */

import { randomUUID } from 'node:crypto';
import { expect, test } from '../support/fixtures';
import type { ApiSession } from '../support/api';
import { METHOD, errorText, parse } from '../support/api';
import { requestId, subject, type UserKey } from '../support/config';
import { loadState } from '../support/state';

const state = loadState();

interface Api {
  login: (key: UserKey) => Promise<ApiSession>;
}

interface Task {
  name: string;
  workflow_instance: string;
  workflow_stage: string;
  task_title: string;
  status: string;
  assigned_to?: string;
}

interface Instance {
  name: string;
  status: string;
  current_stage_title: string;
  current_assignees: string[];
  reference_name: string;
  activities?: { action: string; actor: string; stage_title?: string; comment?: string }[];
}

interface Created {
  name: string;
  request_id: string;
  status: string;
  subject: string;
  workflow_instance: string;
  values: Record<string, unknown>;
  display_status: string;
  owner: string;
}

function form(tag: string, amount = 1500): Record<string, string> {
  return {
    company: state.company,
    workflow_definition: state.request_type as string,
    subject: subject('درخواست آزمون', tag),
    values: JSON.stringify({ amount, reason: `e2e-${tag}` }),
  };
}

async function submit(
  session: ApiSession,
  tag: string,
  overrides: Record<string, string> = {},
): Promise<Created> {
  return session.mutate<Created>(METHOD.createRequest, {
    ...form(tag),
    request_id: requestId('REQ', tag),
    ...overrides,
  });
}

async function openTasks(api: Api, key: UserKey): Promise<Task[]> {
  return (await api.login(key)).read<Task[]>(METHOD.listMyTasks, { status: 'Open' });
}

/** Waits for nothing: each call below is synchronous in the request lifecycle. */
async function instanceOf(session: ApiSession, name: string): Promise<Instance> {
  return session.read<Instance>(METHOD.getInstance, { instance: name });
}

test.describe('request lifecycle over HTTP', () => {
  test('authorized catalog opens its published revision and submits to its existing workflow over HTTP', async ({ api }) => {
    const company = state.company;
    const forms = 'asoud_erp.api.v1.forms.';
    const admin = await api.login('admin');
    const employee = await api.login('employee');
    const schema = {
      kind: 'Request', title: subject('فرم آزمایشی ثبت', 'catalog'),
      module: 'HR', workflow: state.request_type,
      sections: [{ id: 'main', title: 'اطلاعات', fields: [
        { key: 'amount', label: 'مبلغ', type: 'Integer', required: true, workflow_key: 'amount' },
        { key: 'reason', label: 'دلیل ثبت', type: 'Text', required: true, workflow_key: 'reason' },
      ] }],
    };
    const save = (suffix: string, changes: Record<string, unknown> = {}) =>
      admin.mutate<{ name: string; draft_version: number }>(forms + 'save_form', {
        company, client_id: requestId('catalog', suffix),
        schema: JSON.stringify({ ...schema, ...changes }),
      });
    const publish = (form: { name: string; draft_version: number }) =>
      admin.mutate<{ active_revision: string; draft_version: number }>(forms + 'transition', {
        name: form.name, action: 'publish', expected_version: form.draft_version,
      });
    const published = await save('published');
    const revision = await publish(published);
    const draft = await save('draft', { title: subject('پیش‌نویس', 'catalog') });
    const disabled = await save('disabled', { title: subject('غیرفعال', 'catalog') });
    const disabledRevision = await publish(disabled);
    await admin.mutate(forms + 'transition', {
      name: disabled.name, action: 'disable', expected_version: disabledRevision.draft_version,
    });
    const restricted = await save('restricted', {
      title: subject('ویژه مدیر', 'catalog'), access: { mode: 'roles', roles: ['System Manager'] },
    });
    const restrictedRevision = await publish(restricted);
    const doc = await save('document', {
      kind: 'Document', workflow: null, target: 'Journal Entry', title: subject('سند آزمایشی', 'catalog'),
      sections: [{ id: 'main', title: 'سند', fields: [
        { key: 'posting_date', label: 'تاریخ ثبت', type: 'Date', native_key: 'posting_date' },
        { key: 'accounts', label: 'ردیف‌ها', type: 'Table', native_key: 'accounts',
          columns: [{ key: 'debit', label: 'مبلغ', type: 'Money', native_key: 'debit_in_account_currency' }] },
      ] }],
    });
    await publish(doc);

    const headers = { 'X-Frappe-CSRF-Token': await employee.csrf() };
    const list = await parse<Array<{ name: string; kind: string; status: string }>>(
      await employee.context.post(`/api/method/${forms}list_forms`, {
        data: { company, kind: 'Request', manage: 0 }, headers,
      }),
    );
    expect(list.status).toBe(200);
    expect(list.envelope.meta).toMatchObject({ api_version: 'v1', registration_allowed: true });
    expect(list.envelope.data).toContainEqual(expect.objectContaining({
      name: published.name, kind: 'Request', status: 'Published',
    }));
    for (const hidden of [draft, disabled, restricted, doc]) {
      expect(list.envelope.data.some(row => row.name === hidden.name)).toBe(false);
    }
    expect((await employee.get(forms + 'list_forms', {
      company: state.second_company, kind: 'Request', manage: 0,
    })).status).toBe(403);
    expect((await employee.get(forms + 'get_form', { name: restricted.name })).status).toBe(403);
    expect((await employee.get(forms + 'get_form', { name: disabled.name })).status).toBe(403);
    const definition = await employee.get<Array<{ name: string }>>(
      'asoud_erp.api.v1.workflow_request.request_options', { company },
    );
    expect(definition.status).toBe(200);
    expect(definition.envelope.data.some(row => row.name === state.request_type)).toBe(true);

    const opened = await employee.read<{ name: string; revision: string }>(forms + 'get_form', {
      name: published.name, manage: 0,
    });
    expect(opened).toMatchObject({ name: published.name, revision: revision.active_revision });
    const payload = {
      name: opened.name, revision_name: opened.revision, subject: subject('ارسال از فهرست', 'catalog'),
      values: JSON.stringify({ amount: 2700, reason: 'E2E catalog' }), request_key: requestId('catalog', 'entry'),
    };
    expect((await employee.post(forms + 'submit_form', {
      ...payload, name: restricted.name, revision_name: restrictedRevision.active_revision,
    })).status).toBe(403);
    const review = await employee.read<{ valid: boolean }>(forms + 'get_validation', {
      company, form: payload.name, revision_name: payload.revision_name,
      subject: payload.subject, values: payload.values, request_key: payload.request_key,
    });
    expect(review.valid).toBe(true);
    const entry = await employee.mutate<{ name: string; reference_name: string; workflow_instance: string }>(
      forms + 'submit_form', payload,
    );
    expect(entry.workflow_instance).toMatch(/^WFI-/);
    const request = await employee.read<{ workflow_definition: string; workflow_instance: string }>(
      METHOD.getRequest, { name: entry.reference_name },
    );
    expect(request).toMatchObject({
      workflow_definition: state.request_type, workflow_instance: entry.workflow_instance,
    });

  });

  test('personal request workspace and legacy list return distinct contracts over HTTP', async ({ api }) => {
    const employee = await api.login('employee');
    const created = await submit(employee, 'workspace-contract');
    const headers = { 'X-Frappe-CSRF-Token': await employee.csrf() };
    const post = async (data: Record<string, unknown>) => parse<Array<{ name: string; source?: string }>>(
      await employee.context.post(`/api/method/${METHOD.listMyRequests}`, { data, headers }),
    );
    const args = { company: state.company, search: created.subject, limit_page_length: 1 };
    const workspace = await post({ ...args, workspace: 1, status_group: 'all' });
    expect(workspace.status).toBe(200);
    expect(workspace.envelope.meta).toMatchObject({
      api_version: 'v1', workspace: 1, total: 1, next_cursor: null,
      counts: { all: expect.any(Number), processing: expect.any(Number),
        correction: expect.any(Number), resolved: expect.any(Number) },
    });
    expect(workspace.envelope.data).toEqual([expect.objectContaining({ name: created.name, source: 'request' })]);
    const legacy = await post(args);
    expect(legacy.status).toBe(200);
    expect(legacy.envelope.meta).not.toHaveProperty('workspace');
    expect(legacy.envelope.data).toEqual([expect.objectContaining({ name: created.name })]);
    expect((await post({ ...args, company: state.second_company, workspace: 1 })).status).toBe(403);
  });

  test('inventory checks the office and management role before returning counts', async ({ api }) => {
    const method = 'asoud_erp.api.v1.workflow_request.get_attachment_inventory';
    const admin = await api.login('admin');
    const page = await admin.read<{ total: number; items: unknown[] }>(method, {
      company: state.company, module: 'request', search: randomUUID(),
    });
    expect(page).toMatchObject({ total: 0, items: [], next_offset: null });
    for (const key of ['employee', 'outsider'] as const) {
      const session = await api.login(key);
      expect((await session.get(method, { company: state.company })).status).toBe(403);
    }
    const employee = await api.login('employee');
    expect((await employee.get(method, { company: state.second_company })).status).toBe(403);
  });

  test('private RecordOnly attachment is downloadable by its owner over HTTP', async ({ api }) => {
    const forms = 'asoud_erp.api.v1.forms.';
    const download = 'asoud_erp.api.v1.workflow_request.get_attachment';
    const admin = await api.login('admin');
    const employee = await api.login('employee');
    const form = await admin.mutate<{ name: string; draft_version: number }>(forms + 'save_form', {
      company: state.company, client_id: requestId('record-only', 'form'),
      schema: JSON.stringify({
        kind: 'Request', module: 'HR', title: subject('آزمون پیوست', 'record-only'),
        workflow_mode: 'RecordOnly',
        sections: [{ id: 'main', title: 'اطلاعات', fields: [
          { key: 'proof', label: 'مدرک', type: 'File', extensions: ['csv'] },
        ] }],
      }),
    });
    const revision = await admin.mutate<{ active_revision: string }>(forms + 'transition', {
      name: form.name, action: 'publish', expected_version: form.draft_version,
    });
    const filename = `request-evidence-${randomUUID()}.csv`;
    const content = Buffer.from(`fixture\n${filename}\n`).toString('base64');
    const file = await employee.mutate<{ name: string; label: string }>(forms + 'upload_file', {
      form: form.name, filename, content,
    });
    const retry = await employee.mutate<{ name: string }>(forms + 'upload_file', {
      form: form.name, filename, content,
    });
    expect(retry.name).toBe(file.name);
    expect(file.label).toMatch(/^request-evidence-.*\.csv$/);
    // Exact upload replay must not consume another temporary slot.
    expect(await employee.mutate(forms + 'upload_file', { form: form.name, filename, content }))
      .toMatchObject({ name: file.name, label: file.label });
    const damaged = await employee.context.post(`/api/method/${forms}upload_file`, {
      headers: { 'X-Frappe-CSRF-Token': await employee.csrf() },
      data: { form: form.name, filename: 'invalid.pdf', content: Buffer.from('%PDF-1.7 broken').toString('base64') },
    });
    expect(damaged.status()).toBe(417);

    const entry = await employee.mutate<{ name: string }>(forms + 'submit_form', {
      name: form.name, revision_name: revision.active_revision, subject: subject('ثبت پیوست', 'record-only'),
      request_key: requestId('record-only', 'entry'), values: JSON.stringify({ proof: file.name }),
    });
    expect(await employee.read(forms + 'get_entry', { name: entry.name })).toMatchObject({
      tracking_state: 'recorded_only', display_number: '',
      request_attachments: [{ filename: file.label, download_name: file.name, download_entry: entry.name }],
    });
    expect(await employee.read(download, { name: file.name, entry_name: entry.name })).toMatchObject({
      filename: file.label, content_base64: content,
    });
    expect((await employee.get(download, { name: file.name })).status).toBe(403);
    for (const key of ['accountant', 'outsider'] as const) {
      const other = await api.login(key);
      const denied = await other.get(download, { name: file.name, entry_name: entry.name });
      expect(denied.status).toBe(403);
      expect(denied.body.exc_type).toBe('PermissionError');
    }
  });

  test('a submission is normalized, echoed back and readable by its requester', async ({ api }) => {
    const employee = await api.login('employee');
    const tag = 'create';
    const created = await submit(employee, tag, { priority: 'High' });

    expect(created.name).toMatch(/^REQ-\d+$/);
    expect(created.request_id).toBe(requestId('REQ', tag));
    expect(created.status).toBe('Running');
    expect(created.subject).toBe(subject('درخواست آزمون', tag));
    expect(created.owner).toBe('asoud.employee@example.com');
    expect(created.values, 'amount must be normalized to a number').toEqual({
      amount: 1500,
      reason: `e2e-${tag}`,
    });
    expect(created.workflow_instance).toMatch(/^WFI-/);

    const fetched = await employee.read<Created>(METHOD.getRequest, { name: created.name });
    expect(fetched).toMatchObject({ name: created.name, status: 'Running', priority: 'High' });
  });

  test('replaying the same request_id returns the same request and a different body conflicts', async ({
    api,
  }) => {
    const employee = await api.login('employee');
    const tag = 'replay';
    const id = requestId('REQ', tag);
    const payload = { ...form(tag), request_id: id };

    const first = await employee.mutate<Created>(METHOD.createRequest, payload);
    const replay = await employee.mutate<Created>(METHOD.createRequest, payload);
    expect(replay.name, 'a replay must not create a second request').toBe(first.name);

    const listed = await employee.read<Created[]>(METHOD.listMyRequests, {
      company: state.company,
    });
    expect(listed.filter((row) => row.request_id === id)).toHaveLength(1);

    const conflict = await employee.post(METHOD.createRequest, {
      ...payload,
      subject: subject('درخواست آزمون', `${tag}-changed`),
    });
    expect(conflict.status).toBe(417);
    expect(errorText(conflict)).toMatch(
      /Request ID conflict|این شناسه درخواست قبلاً برای درخواست دیگری استفاده شده است/,
    );
  });

  test('invalid submissions are refused without writing a request', async ({ api }) => {
    const employee = await api.login('employee');
    const cases: { tag: string; form: Record<string, string>; refused: string }[] = [
      {
        tag: 'unknown-definition',
        form: { workflow_definition: 'WF-DOES-NOT-EXIST' },
        // Frappe refuses the read before asoud_erp can report a missing draft.
        refused: 'ASOUD Workflow Definition',
      },
      {
        // The employee has no Employee row in the second company, so the
        // company boundary is checked before the definition's own company.
        tag: 'wrong-company',
        form: { company: state.second_company },
        refused: 'Company access denied',
      },
      { tag: 'short-subject', form: { subject: 'ab' }, refused: 'at least 3 characters' },
      {
        tag: 'missing-required',
        form: { values: JSON.stringify({ amount: 10 }) },
        refused: 'Required workflow field is empty',
      },
      {
        tag: 'unknown-field',
        form: { values: JSON.stringify({ amount: 10, reason: 'x', extra: 1 }) },
        refused: 'unknown fields',
      },
      { tag: 'bad-priority', form: { priority: 'Immediate' }, refused: 'priority' },
    ];

    for (const item of cases) {
      const result = await employee.post(METHOD.createRequest, {
        ...form(item.tag),
        request_id: requestId('REQ', item.tag),
        ...item.form,
      });
      expect(result.status, `${item.tag} must be refused`).toBeGreaterThanOrEqual(400);
      expect(errorText(result), item.tag).toContain(item.refused);
    }

    const listed = await employee.read<Created[]>(METHOD.listMyRequests, {
      company: state.company,
    });
    const ids = listed.map((row) => row.request_id);
    for (const item of cases) {
      expect(ids, `${item.tag} must not have been written`).not.toContain(requestId('REQ', item.tag));
    }
  });

  test('the request type is offered to employees and hidden from another company', async ({ api }) => {
    const employee = await api.login('employee');
    const offered = await employee.read<{ name: string; fields: { key: string }[] }[]>(
      METHOD.requestOptions,
      { company: state.company },
    );
    const definition = offered.find((row) => row.name === state.request_type);
    expect(definition, 'the E2E request type must be offered to its employees').toBeTruthy();
    expect(definition!.fields.map((field) => field.key)).toEqual(['amount', 'reason']);

    // The employee has no Employee row in the second company: the request type
    // of their own company is unreachable there.
    const refused = await employee.get(METHOD.requestOptions, { company: state.second_company });
    expect(refused.status).toBe(403);
    expect(errorText(refused)).toContain('Company access denied');
  });

  test('the requester can edit a running request until it is reviewed', async ({ api }) => {
    const employee = await api.login('employee');
    const approver = await api.login('approver');
    const created = await submit(employee, 'edit');

    const updated = await employee.mutate<Created>(METHOD.updateRequest, {
      name: created.name,
      subject: subject('درخواست ویرایش‌شده', 'edit'),
      values: JSON.stringify({ amount: 2500, reason: 'e2e-edit' }),
    });
    expect(updated.subject).toBe(subject('درخواست ویرایش‌شده', 'edit'));
    expect(updated.values.amount).toBe(2500);

    const task = (await openTasks(api, 'approver')).find(
      (row) => row.workflow_instance === created.workflow_instance,
    );
    expect(task, 'the direct manager must own the approval task').toBeTruthy();
    await approver.mutate(METHOD.completeTask, { task: task!.name, action: 'Approve' });

    const tooLate = await employee.post(METHOD.updateRequest, {
      name: created.name,
      subject: subject('درخواست دیرهنگام', 'edit'),
      values: JSON.stringify({ amount: 1, reason: 'late' }),
    });
    expect(tooLate.status).toBeGreaterThanOrEqual(400);
    // The instance is finished, so the request is no longer in progress.
    expect(errorText(tooLate)).toMatch(/in progress|این درخواست دیگر قابل ویرایش نیست/);
  });

  test('a direct manager approves and the system action closes the instance', async ({ api }) => {
    const employee = await api.login('employee');
    const approver = await api.login('approver');
    const created = await submit(employee, 'approve');

    expect((await instanceOf(employee, created.workflow_instance)).status).toBe('Running');

    const task = (await openTasks(api, 'approver')).find(
      (row) => row.workflow_instance === created.workflow_instance,
    );
    expect(task!.task_title).toBe('تأیید مدیر مستقیم');

    // The employee who submitted the request has no approval task.
    expect(
      (await openTasks(api, 'employee')).filter(
        (row) => row.workflow_instance === created.workflow_instance,
      ),
    ).toHaveLength(0);

    // A colleague cannot act on someone else's task.
    const accountant = await api.login('accountant');
    const stolen = await accountant.post(METHOD.completeTask, {
      task: task!.name,
      action: 'Approve',
    });
    expect(stolen.status).toBe(403);
    expect(stolen.body.exc_type).toBe('PermissionError');

    await approver.mutate(METHOD.completeTask, { task: task!.name, action: 'Approve', comment: 'تأیید شد' });

    const instance = await instanceOf(employee, created.workflow_instance);
    expect(instance.status).toBe('Completed');
    expect(instance.current_stage_title).toBe('پایان');

    const actions = (instance.activities ?? []).map((row) => row.action);
    expect(actions).toContain('Approve');
    expect(actions).toContain('System Action Succeeded');

    const request = await employee.read<Created>(METHOD.getRequest, { name: created.name });
    expect(request.status).toBe('Completed');
    expect(request.display_status, 'the system action must have set the display status').toBe(
      'در حال بررسی خودکار',
    );

    // The completed task is no longer offered as open work.
    expect(
      (await openTasks(api, 'approver')).filter(
        (row) => row.workflow_instance === created.workflow_instance,
      ),
    ).toHaveLength(0);
  });

  test('a rejection needs a reason and ends the request', async ({ api }) => {
    const employee = await api.login('employee');
    const approver = await api.login('approver');
    const created = await submit(employee, 'reject');
    const task = (await openTasks(api, 'approver')).find(
      (row) => row.workflow_instance === created.workflow_instance,
    );

    const silent = await approver.post(METHOD.completeTask, { task: task!.name, action: 'Reject' });
    expect(silent.status).toBeGreaterThanOrEqual(400);
    expect(errorText(silent)).toContain('ثبت دلیل رد یا بازگشت الزامی است');

    await approver.mutate(METHOD.completeTask, {
      task: task!.name,
      action: 'Reject',
      comment: 'بودجه کافی نیست',
    });

    const instance = await instanceOf(employee, created.workflow_instance);
    expect(instance.status).toBe('Rejected');
    const request = await employee.read<Created>(METHOD.getRequest, { name: created.name });
    expect(request.status).toBe('Rejected');

    const again = await approver.post(METHOD.completeTask, {
      task: task!.name,
      action: 'Approve',
    });
    expect(again.status).toBeGreaterThanOrEqual(400);
    expect(errorText(again)).toContain('already been completed');
  });

  test('the requester can cancel a running request but not a finished one', async ({ api }) => {
    const employee = await api.login('employee');
    const approver = await api.login('approver');

    const cancelled = await submit(employee, 'cancel');
    const result = await employee.mutate<Created>(METHOD.cancelRequest, {
      name: cancelled.name,
      reason: 'انصراف از درخواست',
    });
    expect(result.status).toBe('Cancelled');
    expect((await instanceOf(employee, cancelled.workflow_instance)).status).toBe('Cancelled');

    const edit = await employee.post(METHOD.updateRequest, {
      name: cancelled.name,
      subject: subject('درخواست لغوشده', 'cancel'),
      values: JSON.stringify({ amount: 5, reason: 'late' }),
    });
    expect(edit.status).toBeGreaterThanOrEqual(400);
    expect(errorText(edit)).toMatch(/in progress|این درخواست دیگر قابل ویرایش نیست/);

    const done = await submit(employee, 'cancel-after-approval');
    const task = (await openTasks(api, 'approver')).find(
      (row) => row.workflow_instance === done.workflow_instance,
    );
    await approver.mutate(METHOD.completeTask, { task: task!.name, action: 'Approve' });

    const refused = await employee.post(METHOD.cancelRequest, { name: done.name });
    expect(refused.status).toBe(417);
    expect(refused.body.exc_type).toBe('ValidationError');
    expect((await instanceOf(employee, done.workflow_instance)).status).toBe('Completed');
  });

  test('a non-requester cannot read, edit or cancel a request', async ({ api }) => {
    const employee = await api.login('employee');
    const created = await submit(employee, 'ownership');

    for (const key of ['accountant', 'outsider'] as const) {
      const other = await api.login(key);
      const read = await other.get(METHOD.getRequest, { name: created.name });
      expect(read.status, `${key} must not read the request`).toBe(403);
      expect(read.body.exc_type).toBe('PermissionError');

      const edit = await other.post(METHOD.updateRequest, {
        name: created.name,
        subject: subject('دستکاری', 'ownership'),
        values: JSON.stringify({ amount: 1, reason: 'x' }),
      });
      expect(edit.status, `${key} must not edit`).toBe(403);
      expect(edit.body.exc_type).toBe('PermissionError');

      const cancel = await other.post(METHOD.cancelRequest, { name: created.name });
      expect(cancel.status, `${key} must not cancel`).toBe(403);
      expect(cancel.body.exc_type).toBe('PermissionError');
    }

    const stillRunning = await employee.read<Created>(METHOD.getRequest, { name: created.name });
    expect(stillRunning.subject).toBe(created.subject);
  });
});
