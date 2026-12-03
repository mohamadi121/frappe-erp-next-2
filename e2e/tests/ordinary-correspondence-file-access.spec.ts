import { randomUUID } from 'node:crypto';
import { test, expect } from '../support/fixtures';

test('ordinary correspondence Desk and private HTTP respect independent File access', async ({ api }) => {
  test.skip(process.env.E2E_SITE !== 'form-final-20261120.localhost' ||
    !process.env.E2E_BENCH_PATH?.endsWith('/asoud-routing-test-20261111'),
  'Use only the designated isolated site.');
  const sender = await api.login('admin');
  const receiver = await api.login('employee');
  const state = await receiver.get<{ offices: { id: string }[] }>('asoud_erp.api.v1.session.login_state');
  const senderState = await sender.get<{ offices: { id: string }[] }>('asoud_erp.api.v1.session.login_state');
  const company = state.envelope.data.offices.find(
    (office) => senderState.envelope.data.offices.some((other) => other.id === office.id),
  )?.id;
  expect(company).toBeTruthy();
  for (const actor of [sender, receiver]) {
    await actor.mutate('asoud_erp.api.v1.session.select_office', { company });
  }
  const label = 'E2E-ordinary-' + randomUUID();
  const doctype = 'ASOUD Internal Communication';
  const { name } = await sender.mutate<{ name: string }>('asoud_erp.api.v1.hr.create_communication', {
    payload: { company, subject: label, content: 'Synthetic correspondence', recipients: [receiver.email] },
  });
  const content = Buffer.concat([
    Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR4nGNgAAAAAgABSK+kcQAAAABJRU5ErkJggg==', 'base64'),
    Buffer.from(label),
  ]);
  const upload = await sender.context.post('/api/method/upload_file', {
    headers: { 'X-Frappe-CSRF-Token': await sender.csrf() },
    multipart: { doctype, docname: name, is_private: '1',
      file: { name: label + '.png', mimeType: 'image/png', buffer: content } },
  });
  expect(upload.status()).toBe(200);
  const file = (await upload.json()).message;
  const uri = '/api/resource/File/' + encodeURIComponent(file.name);
  expect((await sender.context.get(uri)).status()).toBe(200);
  const preview = await sender.context.get(file.file_url, { headers: { Accept: 'image/png' } });
  expect(preview.status()).toBe(200);
  expect(await preview.body()).toEqual(content);
  expect((await receiver.context.get('/api/resource/' + encodeURIComponent(doctype) + '/' +
    encodeURIComponent(name))).status()).toBe(200);
  for (const method of ['getdoc', 'get_docinfo']) {
    const desk = await receiver.get('frappe.desk.form.load.' + method, { doctype, name });
    expect(desk.status).toBe(200);
    const attachments = (desk.body.docinfo as { attachments: { name: string }[] }).attachments;
    expect(attachments.map((item) => item.name)).not.toContain(file.name);
  }
  for (const path of [uri, file.file_url]) {
    const denied = await receiver.context.get(path);
    expect(denied.status()).toBe(403);
    expect(await denied.text()).not.toContain(label);
  }
});

test('same-content private attachments keep separate parents and owners', async ({ api }) => {
  test.skip(process.env.E2E_SITE !== 'form-final-20261120.localhost' ||
    !process.env.E2E_BENCH_PATH?.endsWith('/asoud-routing-test-20261111'), 'Isolated site only.');
  const first = await api.login('approver');
  const second = await api.login('employee');
  const outsiders = await api.login('outsider');
  const state = await first.get<{ offices: { id: string }[] }>('asoud_erp.api.v1.session.login_state');
  const otherState = await second.get<{ offices: { id: string }[] }>('asoud_erp.api.v1.session.login_state');
  const company = state.envelope.data.offices.find(o => otherState.envelope.data.offices.some(p => p.id === o.id))?.id;
  expect(company).toBeTruthy();
  const label = 'E2E-dedup-' + randomUUID();
  const bytes = Buffer.concat([
    Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR4nGNgAAAAAgABSK+kcQAAAABJRU5ErkJggg==', 'base64'),
    Buffer.from(label),
  ]);
  const doctype = 'ASOUD Internal Communication';
  const records = [];
  for (const [owner, recipient, suffix] of [[first, second, 'a'], [second, first, 'b']] as const) {
    await owner.mutate('asoud_erp.api.v1.session.select_office', { company });
    const { name } = await owner.mutate<{ name: string }>('asoud_erp.api.v1.hr.create_communication', {
      payload: { company, subject: label + suffix, content: 'Synthetic testing', recipients: [recipient.email] },
    });
    const res = await owner.context.post('/api/method/upload_file', {
      headers: { 'X-Frappe-CSRF-Token': await owner.csrf() },
      multipart: { doctype, docname: name, is_private: '1',
        file: { name: label + suffix + '.png', mimeType: 'image/png', buffer: bytes } },
    });
    expect(res.status()).toBe(200);
    records.push({ owner, recipient, name, file: (await res.json()).message });
  }
  expect(records[0].file.name).not.toBe(records[1].file.name);
  expect(records[0].file.file_url).toBe(records[1].file.file_url);
  for (const { owner, recipient, name, file } of records) {
    const metadata = '/api/resource/File/' + encodeURIComponent(file.name);
    expect((await owner.context.get(metadata)).status()).toBe(200);
    expect((await recipient.context.get(metadata)).status()).toBe(403);
    for (const [actor, allowed] of [[owner, true], [recipient, false]] as const) {
      const desk = await actor.get('frappe.desk.form.load.get_docinfo', { doctype, name });
      expect(desk.status).toBe(200);
      const attachments = (desk.body.docinfo as { attachments: { name: string }[] }).attachments;
      expect(attachments.some(row => row.name === file.name)).toBe(allowed);
    }
    const scoped = `${file.file_url}?fid=${encodeURIComponent(file.name)}`;
    const preview = await owner.context.get(scoped, { headers: { Accept: 'image/png' } });
    expect(preview.status()).toBe(200);
    expect(await preview.body()).toEqual(bytes);
    expect((await recipient.context.get(scoped)).status()).toBe(403);
    expect((await outsiders.context.get(scoped)).status()).toBe(403);
    expect((await owner.context.get(file.file_url)).status()).toBe(403);
  }
});
