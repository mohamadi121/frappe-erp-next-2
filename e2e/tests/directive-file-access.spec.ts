import { randomUUID } from 'node:crypto';
import { test, expect } from '../support/fixtures';

function onePagePdf(): Buffer {
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 64 64] >>',
  ];
  let pdf = '%PDF-1.4\n';
  const offsets = objects.map((body, index) => {
    const offset = pdf.length;
    pdf += `${index + 1} 0 obj\n${body}\nendobj\n`;
    return String(offset).padStart(10, '0') + ' 00000 n \n';
  });
  const xref = pdf.length;
  pdf += `xref\n0 4\n0000000000 65535 f \n${offsets.join('')}trailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  return Buffer.from(pdf);
}

for (const [ext, mime, sourceContent] of [
  ['png', 'image/png', Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR4nGNgAAAAAgABSK+kcQAAAABJRU5ErkJggg==', 'base64')],
  ['pdf', 'application/pdf', onePagePdf()],
] as const) {
test(`private directive ${ext} is authorized for metadata, preview and download`, async ({ api }) => {
  test.skip(process.env.E2E_SITE !== 'form-final-20261120.localhost' ||
    !process.env.E2E_BENCH_PATH?.endsWith('/asoud-routing-test-20261111'),
  'Use only the designated isolated site.');
  const issuer = await api.login('approver');
  const recipient = await api.login('employee');
  const outsider = await api.login('outsider');
  const stateMethod = 'asoud_erp.api.v1.session.login_state';
  const employeeState = await recipient.get<{ offices: { id: string }[] }>(stateMethod);
  const issuerState = await issuer.get<{ offices: { id: string }[] }>(stateMethod);
  const company = employeeState.envelope.data.offices.find(
    (office) => issuerState.envelope.data.offices.some((other) => other.id === office.id),
  )?.id;
  expect(company, 'Both fixture accounts must have one office in common').toBeTruthy();
  const key = () => 'directive-file-' + randomUUID();
  const prefix = 'asoud_erp.api.v1.directives.';
  for (const actor of [issuer, recipient]) {
    await actor.mutate('asoud_erp.api.v1.session.select_office', { company });
  }
  const label = 'E2E-private-' + randomUUID();
  const content = Buffer.concat([sourceContent, Buffer.from(label)]);
  const payload = {
    subject: label, body: 'Synthetic test attachment',
    executor_ids: [recipient.email], primary_id: recipient.email,
    due_date: new Date(Date.now() + 86400000 * 7).toISOString().slice(0, 10),
  };
  const { id, version } = await issuer.mutate<{ id: string; version: number }>(prefix + 'save_draft', {
    company, payload, request_key: key(),
  });
  const attachment = await issuer.mutate<{ id: string }>(prefix + 'upload_attachment', {
    company, directive: id, filename: label + '.' + ext, content_base64: content.toString('base64'),
    request_key: key(),
  });
  const resource = '/api/resource/File/' + encodeURIComponent(attachment.id);
  const metadata = await issuer.context.get(resource);
  expect(metadata.status()).toBe(200);
  const { file_url: url } = (await metadata.json()).data;
  expect(url).toMatch(/^\/private\/files\//);
  expect((await recipient.context.get(resource)).status()).toBe(403);
  expect((await issuer.context.get(url)).status()).toBe(200);
  const updated = await issuer.mutate<{ id: string; version: number }>(prefix + 'save_draft', {
    company, payload: { ...payload, id, version, attachment_ids: [attachment.id] }, request_key: key(),
  });
  const stale = await issuer.post(prefix + 'issue', {
    company, directive: id, version, request_key: key(),
  });
  expect(stale.status).toBe(417);
  await issuer.mutate(prefix + 'issue', {
    company, directive: id, version: updated.version, request_key: key(),
  });
  const pending = await recipient.mutate<{ id: string }>(prefix + 'upload_attachment', {
    company, directive: id, filename: label + '-draft.' + ext,
    content_base64: Buffer.concat([content, Buffer.from(label)]).toString('base64'), request_key: key(),
  });
  for (const method of ['getdoc', 'get_docinfo']) {
    const desk = await issuer.get('frappe.desk.form.load.' + method, {
      doctype: 'ASOUD Internal Communication', name: id,
    });
    expect(desk.status).toBe(200);
    const attachments = (desk.body.docinfo as { attachments: { name: string }[] }).attachments;
    expect(attachments.map((item) => item.name)).toContain(attachment.id);
    expect(attachments.map((item) => item.name)).not.toContain(pending.id);
  }
  expect((await recipient.context.get(resource)).status()).toBe(200);
  const preview = await recipient.context.get(url, { headers: { Accept: mime } });
  expect(preview.status()).toBe(200);
  expect(preview.headers()['content-type']).toContain(mime);
  expect(await preview.body()).toEqual(content);
  const download = await recipient.get<{ content_base64: string }>(prefix + 'download_attachment', {
    company, attachment: attachment.id,
  });
  expect(download.status).toBe(200);
  expect(download.envelope.data.content_base64).toBe(content.toString('base64'));
  for (const path of [resource, url]) {
    const denied = await outsider.context.get(path);
    expect(denied.status()).toBe(403);
    expect(await denied.text()).not.toContain(label);
  }
});
}
