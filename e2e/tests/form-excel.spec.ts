import { expect, test } from '../support/fixtures';
import { loadState } from '../support/state';

const state = loadState();
const prefix = 'asoud_erp.api.v1.form_excel.';

test('form Excel catalog and malformed input use real HTTP and office/role gates', async ({ api }) => {
  const admin = await api.login('admin');
  const employee = await api.login('employee');
  await admin.mutate('asoud_erp.api.v1.session.select_office', { company: state.company });
  const catalog = await admin.read<{items: unknown[]; has_more: boolean}>(
    prefix + 'get_catalog', { company: state.company },
  );
  expect(Array.isArray(catalog.items)).toBe(true);
  expect((await employee.get(prefix + 'get_catalog', { company: state.company })).status).toBe(403);
  expect((await employee.get(prefix + 'get_catalog', { company: state.second_company })).status).toBe(403);
  expect((await admin.get(prefix + 'get_catalog', { company: state.second_company })).status).toBe(403);
  const bad = await admin.mutate<{forms: unknown[]; errors: Array<{sheet: string}>; confirmation: string | null}>(
    prefix + 'preview_workbook', { company: state.company, content: '!invalid base64!' },
  );
  expect(bad.forms).toEqual([]);
  expect(bad.confirmation).toBeNull();
  expect(bad.errors[0].sheet).toBe('Manifest');
});
