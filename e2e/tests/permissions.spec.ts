/**
 * End-to-end verification of cross-user and cross-company permissions.
 *
 * Verifies that:
 * 1. An outsider employee in the same company cannot read someone else's request,
 *    its attachments, or its workflow instance.
 * 2. The direct manager assigned to review the request can read the request,
 *    its workflow instance, and its attachments.
 * 3. An operation scoped to a company the user has no access to is refused by
 *    `require_company` with 403 "Company access denied".
 */

import { ApiSession, expect, test } from '../support/fixtures';
import { METHOD, errorText, parse } from '../support/api';
import { RUN_ID, requestId, subject } from '../support/config';
import { loadState, sitePrep } from '../support/state';

const state = loadState();

test('ordinary drafts send once and restrict read and archive to participants', async ({api}) => {
  const sender = await api.login('admin'); // Explicit company delegate, no Employee.
  const receiver = await api.login('employee');
  const outsider = await api.login('outsider');
  const prefix = 'asoud_erp.api.v1.correspondence.';
  for (const actor of [sender, receiver, outsider]) {
    await actor.mutate('asoud_erp.api.v1.session.select_office', {company: state.company});
  }
  type Letter = {id: string; revision: string; status: string; recipients: {user: string; read_at: string | null}[]};
  const payload = {subject: subject('CORRESPONDENCE', 'draft'), content: 'Synthetic internal letter',
    recipients: [{user: receiver.email, kind: 'To'}]};
  const draft = await sender.mutate<Letter>(prefix + 'save_correspondence', {
    company: state.company, payload, request_key: requestId('CORRESPONDENCE', 'draft'),
  });
  expect(draft.status).toBe('Draft');
  expect((await receiver.get(prefix + 'get_correspondence', {company: state.company, name: draft.id})).status).toBe(403);
  const send = {company: state.company, request_key: requestId('CORRESPONDENCE', 'send'),
    payload: {...payload, id: draft.id, revision: draft.revision, send: true}};
  const sent = await sender.mutate<Letter>(prefix + 'save_correspondence', send);
  expect(sent.status).toBe('Sent');
  expect((await sender.mutate<Letter>(prefix + 'save_correspondence', send)).id).toBe(sent.id);
  const mailbox = await receiver.read<{items: {id: string}[]; total: number}>(prefix + 'list_correspondence', {
    company: state.company, search: payload.subject,
  });
  expect(mailbox.total).toBe(1);
  expect(mailbox.items[0].id).toBe(sent.id);
  expect((await outsider.get(prefix + 'get_correspondence', {company: state.company, name: sent.id})).status).toBe(403);
  await receiver.mutate(prefix + 'mark_correspondence_read', {company: state.company, name: sent.id});
  const read = await receiver.read<Letter>(prefix + 'get_correspondence', {company: state.company, name: sent.id});
  expect(read.recipients.find(row => row.user === receiver.email)?.read_at).toBeTruthy();
  expect((await receiver.post(prefix + 'archive_correspondence', {
    company: state.company, name: sent.id, revision: sent.revision,
  })).status).toBe(403);
  expect((await sender.mutate<Letter>(prefix + 'archive_correspondence', {
    company: state.company, name: sent.id, revision: sent.revision,
  })).status).toBe('Archived');
});

test('ordinary correspondence rejects foreign-office and anonymous reads', async ({api}) => {
  const employee = await api.login('employee');
  const guest = await api.anonymous();
  const prefix = 'asoud_erp.api.v1.correspondence.';
  for (const method of ['list_correspondence', 'list_recipients']) {
    expect((await employee.get(prefix + method, {company: state.second_company})).status).toBe(403);
    expect((await guest.get(prefix + method, {company: state.company})).status).toBe(403);
  }
  expect((await employee.get(prefix + 'get_correspondence', {
    company: state.second_company, name: 'unavailable-letter',
  })).status).toBe(403);
});

test('office profiles copy explicitly and enforce native direct-link boundaries over HTTP', async ({api}) => {
  const fixture = sitePrep<{employee: string; user: string; token: string; assignment: string;
    own: string; foreign: string}>('office-access-fixture');
  const admin = await api.login('admin'); // explicit office delegate, no Employee
  const outsider = await api.login('employee');
  const guest = await api.anonymous();
  const prefix = 'asoud_erp.api.v1.access_profiles.';
  const listing = await admin.read<{admin_profile: unknown; departments: unknown[]}>(prefix + 'list_profiles', {
    company: state.company,
  });
  expect(listing.admin_profile).toBeNull(); // office delegation never elects a site administrator
  expect(Array.isArray(listing.departments)).toBe(true);
  expect((await admin.post(prefix + 'delete_profile', {
    company: state.company, name: '__site_admin__', modified: 'invalid',
  })).status).toBe(403);
  const profile = await admin.mutate<{name: string; modified: string}>(prefix + 'save_profile', {
    company: state.company, title: `E2E Profile ${RUN_ID}`, grants: {'Journal Entry': ['read']},
  });
  expect((await outsider.get(prefix + 'list_profiles', {company: state.company})).status).toBe(403);
  expect((await guest.get(prefix + 'list_profiles', {company: state.company})).status).toBe(403);
  expect((await admin.get(prefix + 'get_profile', {company: state.second_company, name: profile.name})).status).toBe(403);
  const specialized = {
    action_permissions: ['secretariat.task.reassign'],
    action_request_key: requestId('ACCESS', 'action'),
  };
  expect((await admin.post(prefix + 'save_account_access', {
    ...specialized, company: state.company, employee: fixture.employee, token: fixture.token, grants: {},
  })).status).toBe(403);
  const assignmentResource = '/api/resource/ASOUD%20Access%20Assignment/' + encodeURIComponent(fixture.assignment);
  const profileResource = '/api/resource/ASOUD%20Role%20Definition/' + encodeURIComponent(profile.name);
  const raw = JSON.stringify({schema_version: 1, action_permissions: specialized.action_permissions});
  const headers = {'X-Frappe-CSRF-Token': await admin.csrf()};
  expect((await admin.context.put(assignmentResource, {headers, data: {action_permissions_json: raw}}))
    .status()).toBe(403);
  expect((await outsider.context.get(assignmentResource)).status()).toBe(403);
  expect((await outsider.get('frappe.desk.form.load.getdoc', {
    doctype: 'ASOUD Access Assignment', name: fixture.assignment,
  })).status).toBe(403);
  expect((await admin.context.post('/api/resource/ASOUD%20Access%20Assignment', {headers, data: {
    user: fixture.user, company: state.company, employee: fixture.employee,
    native_role: 'System Manager', action_permissions_json: raw,
  }})).status()).toBe(403);
  expect((await admin.context.put(profileResource, {headers, data: {template_permissions: raw}}))
    .status()).toBe(403);
  for (const reference_doctype of ['ASOUD Access Assignment', 'ASOUD Role Definition']) {
    const response = await parse(await admin.context.post('/api/resource/Data%20Import', {headers, data: {
      reference_doctype, import_type: 'Update Existing Records',
    }}));
    expect(response.status, errorText(response)).toBe(417);
    expect(errorText(response)).toContain('Data Import is not allowed');
  }
  expect((await admin.post(prefix + 'save_account_access', {
    company: state.company, employee: fixture.employee, token: fixture.token, profile: profile.name, grants: {},
  })).status).toBe(417);
  const preview = await admin.read<{profile_revision: string; proposed_grants: Record<string, string[]>}>(
    prefix + 'get_account', {
      company: state.company, employee: fixture.employee, profile_operation: 'apply', profile: profile.name,
    });
  expect(preview.profile_revision).toBe(profile.modified);
  await admin.mutate(prefix + 'save_account_access', {
    company: state.company, employee: fixture.employee, token: fixture.token,
    profile: profile.name, grants: preview.proposed_grants,
    profile_operation: 'apply', profile_revision: preview.profile_revision,
  });
  const account = await admin.read<{grants: Record<string, string[]>; action_permissions: string[]}>(prefix + 'get_account', {
    company: state.company, employee: fixture.employee,
  });
  expect(account.grants['Journal Entry']).toEqual(['read']);
  expect(account.action_permissions).toEqual([]);
  // Login uses the existing one-time-password flow, without printing it.
  const activation = await admin.mutate<{temporary_password: string}>(prefix + 'invite_account', {
    company: state.company, employee: fixture.employee,
  });
  const managed = await ApiSession.login((await api.anonymous()).context, fixture.user, activation.temporary_password);
  await managed.mutate('asoud_erp.api.v1.account_security.change_password', {
    current_password: activation.temporary_password,
    new_password: 'Test-Office-Access-Long-2026!', repeat_password: 'Test-Office-Access-Long-2026!',
  });
  expect((await managed.get('frappe.client.get', {doctype: 'Journal Entry', name: fixture.own})).status).toBe(200);
  expect((await managed.get('frappe.client.get', {doctype: 'Journal Entry', name: fixture.foreign})).status).toBe(403);
  await admin.mutate(prefix + 'save_profile', {company: state.company, name: profile.name,
    modified: profile.modified, title: `E2E Profile ${RUN_ID}`, grants: {}});
  expect((await managed.get('frappe.client.get', {doctype: 'Journal Entry', name: fixture.own})).status).toBe(200);
});

test('office cards share login scope and reject foreign selection over HTTP', async ({api}) => {
  const admin = await api.login('admin');
  const employee = await api.login('employee');
  const guest = await api.anonymous();
  const prefix = 'asoud_erp.api.v1.';
  await admin.mutate(prefix + 'setup.save_office', {
    company: state.company, company_name: state.company, office_type: 'Personal',
  });
  const login = await employee.get<{offices: {id: string}[]}>(prefix + 'session.login_state');
  const cards = await employee.get<{offices: {company: string; national_id?: string}[]}>(prefix + 'setup.list_offices');
  expect(cards.status, errorText(cards)).toBe(200);
  expect(cards.envelope.data.offices.map(row => row.company).sort()).toEqual(
    login.envelope.data.offices.map(row => row.id).sort());
  expect(cards.envelope.data.offices.find(row => row.company === state.company)).toBeTruthy();
  expect(cards.envelope.data.offices.some(row => row.company === state.second_company)).toBe(false);
  expect(cards.envelope.data.offices.every(row => row.national_id === undefined)).toBe(true);
  expect((await employee.post(prefix + 'setup.set_default_office', {company: state.company})).status).toBe(200);
  expect((await employee.post(prefix + 'setup.set_default_office', {company: state.second_company})).status).toBe(403);
  expect((await guest.get(prefix + 'setup.list_offices')).status).toBe(403);
});

interface CreatedRequest {
  name: string;
  status: string;
  workflow_instance: string;
}

interface AttachmentInfo {
  name: string;
  file_url: string;
}

test.describe('cross-user and cross-company permissions', () => {
  test("another employee cannot read someone else's request, its attachments or its instance", async ({
    api,
  }) => {
    const employee = await api.login('employee');
    const outsider = await api.login('outsider');
    const tag = 'cross-user';

    // 1. Employee creates a request
    const created = await employee.mutate<CreatedRequest>(METHOD.createRequest, {
      company: state.company,
      workflow_definition: state.request_type,
      subject: subject('درخواست محرمانه', tag),
      values: JSON.stringify({ amount: 2000, reason: `e2e-${tag}` }),
      request_id: requestId('PERM', tag),
    });
    expect(created.name).toMatch(/^REQ-\d+$/);

    // 2. Attach a private document to the request
    const attachment = sitePrep<AttachmentInfo>('attach', {
      request: created.name,
      filename: `doc-${tag}.txt`,
      content: `confidential content for ${tag}`,
    });
    expect(attachment.name).toBeTruthy();

    // 3. Outsider employee attempts to read the request
    const requestRead = await outsider.get(METHOD.getRequest, { name: created.name });
    expect(requestRead.status, 'outsider reading request must be 403').toBe(403);
    expect(errorText(requestRead)).toMatch(/مشاهدهٔ این درخواست برای شما مجاز نیست|PermissionError/i);

    // 4. Outsider employee attempts to read the workflow instance
    const instanceRead = await outsider.get(METHOD.getInstance, {
      instance: created.workflow_instance,
    });
    expect(instanceRead.status, 'outsider reading workflow instance must be 403').toBe(403);
    expect(errorText(instanceRead)).toMatch(/مشاهدهٔ این نمونهٔ گردش‌کار برای شما مجاز نیست|PermissionError/i);

    // 5. Outsider employee attempts to download the private attachment
    const attachmentRead = await outsider.get(METHOD.getAttachment, { name: attachment.name });
    expect(attachmentRead.status, 'outsider reading attachment must be 403').toBe(403);
    expect(errorText(attachmentRead)).toMatch(/مشاهدهٔ این درخواست برای شما مجاز نیست|PermissionError/i);
  });

  test('the direct manager can read the request, its instance and its attachments', async ({
    api,
  }) => {
    const employee = await api.login('employee');
    const approver = await api.login('approver');
    const tag = `${RUN_ID}-manager-read`;

    // 1. Employee creates a request
    const created = await employee.mutate<CreatedRequest>(METHOD.createRequest, {
      company: state.company,
      workflow_definition: state.request_type,
      subject: subject('درخواست بررسی مدیر', tag),
      values: JSON.stringify({ amount: 1800, reason: `e2e-${tag}` }),
      request_id: requestId('PERM', tag),
    });

    // 2. Attach a private file
    const attachmentText = `invoice data for ${tag}`;
    const attachment = sitePrep<AttachmentInfo>('attach', {
      request: created.name,
      filename: `invoice-${tag}.txt`,
      content: attachmentText,
    });
    expect(attachment.name).toBeTruthy();

    // 3. Direct manager reads the request they act on
    const requestData = await approver.read<{ name: string; owner: string }>(METHOD.getRequest, {
      name: created.name,
    });
    expect(requestData.name).toBe(created.name);
    expect(requestData.owner).toBe('asoud.employee@example.com');

    // 4. Direct manager reads the workflow instance
    const instanceData = await approver.read<{ name: string; status: string }>(METHOD.getInstance, {
      instance: created.workflow_instance,
    });
    expect(instanceData.name).toBe(created.workflow_instance);
    expect(instanceData.status).toBe('Running');

    // 5. Direct manager downloads the private attachment
    const attachmentData = await approver.read<{ filename: string; content_base64: string }>(
      METHOD.getAttachment,
      {
        name: attachment.name,
      },
    );
    expect(attachmentData.filename).toContain(`invoice-${tag}.txt`);
    const decoded = Buffer.from(attachmentData.content_base64, 'base64').toString('utf8');
    expect(decoded).toBe(attachmentText);
  });

  test('require_company refuses a company the user has no access to', async ({ api }) => {
    const employee = await api.login('employee');
    const accounts = await api.login('accounts');
    const secondCompany = state.second_company;
    expect(secondCompany, 'second company must be present').toBeTruthy();

    // 1. Employee calling request_options for the inaccessible company
    const employeeOptions = await employee.get(METHOD.requestOptions, { company: secondCompany });
    expect(employeeOptions.status, 'employee querying options for foreign company must be 403').toBe(403);
    expect(errorText(employeeOptions)).toContain('Company access denied');

    // 2. Employee calling create_request for the inaccessible company
    const employeeCreate = await employee.post(METHOD.createRequest, {
      company: secondCompany,
      workflow_definition: state.request_type,
      subject: subject('درخواست شرکت دوم', 'foreign-comp'),
      values: JSON.stringify({ amount: 500, reason: 'غیرمجاز' }),
      request_id: requestId('PERM', 'foreign-comp'),
    });
    expect(employeeCreate.status, 'employee creating request in foreign company must be 403').toBe(403);
    expect(errorText(employeeCreate)).toContain('Company access denied');

    // 3. Accounts Manager restricted to first company querying document templates in second company
    const accountsTemplates = await accounts.get(METHOD.listDocumentTemplates, {
      company: secondCompany,
    });
    expect(accountsTemplates.status, 'accounts manager listing templates in foreign company must be 403').toBe(403);
    expect(errorText(accountsTemplates)).toContain('Company access denied');

    // 4. Accounts Manager querying template options in second company
    const accountsOptions = await accounts.get(METHOD.documentTemplateOptions, {
      company: secondCompany,
    });
    expect(accountsOptions.status, 'accounts manager querying options in foreign company must be 403').toBe(403);
    expect(errorText(accountsOptions)).toContain('Company access denied');
  });
});


test('accounting report APIs reject non-accountants and foreign companies', async ({api}) => {
  const employee = await api.login('employee');
  const guest = await api.anonymous();
  const accounts = await api.login('accounts');
  const method = 'asoud_erp.api.v1.report.trial_balance';
  const filters = {company: state.company, from_date: '2025-01-01', to_date: '2027-12-31'};
  expect((await accounts.get(method, filters)).status).toBe(200);
  expect((await accounts.get(method, {...filters, company: state.second_company})).status).toBe(403);
  expect((await employee.get(method, filters)).status).toBe(403);
  expect((await employee.get(method, {...filters, company: state.second_company})).status).toBe(403);
  expect((await guest.get(method, filters)).status).toBe(403);
});
