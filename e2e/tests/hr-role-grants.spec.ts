import { execFileSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { request } from 'playwright';
import { ApiSession, expect, test } from '../support/fixtures';
import { errorText } from '../support/api';
import { PYTHON } from '../support/config';
import { loadState } from '../support/state';

test('only the system administrator grants HR authority through all public paths', async ({ api, baseURL }) => {
  const state = loadState();
  const token = `HG${randomBytes(6).toString('hex').toUpperCase()}`;
  const fixture = (action: string) => execFileSync(PYTHON,
    [`${__dirname}/hr_role_grants_fixture.py`, action, state.company, token],
    { encoding: 'utf8', env: process.env });
  const context = await request.newContext({ baseURL });
  try {
    const line = fixture('setup').split('\n').find(value => value.startsWith('@@HR_GRANT@@'));
    if (!line) throw new Error('Missing HR grant reservation');
    const reserved = JSON.parse(line.slice('@@HR_GRANT@@'.length)) as {
      actor: string; target: string; global: string; office: string; employee: string;
    };
    const delegate = await ApiSession.login(context, reserved.actor, 'Http-HR-Grant-42');
    const employee = await api.login('employee');
    const admin = await api.login('admin');
    const prefix = 'asoud_erp.api.v1.';
    for (const session of [admin, delegate, employee]) {
      const retired = await session.post(prefix + 'auth.sync_employee_access', {
        party_profile: reserved.employee, email: reserved.target,
        personnel_roles: JSON.stringify(['employee']),
      });
      expect(retired.status).toBe(403);
      expect(retired.body.exc_type).toBe('PermissionError');
      expect(errorText(retired)).toMatch(/[آ-ی]/);
    }
    // The delegate has explicit Company membership and no Employee record.
    const profilesPath = prefix + 'access_profiles.list_profiles';
    const allowedProfiles = await delegate.post(profilesPath, { company: state.company });
    expect(allowedProfiles.status).toBe(200);
    expect(allowedProfiles.envelope.ok).toBe(true);
    for (const [session, company] of [[employee, state.company], [delegate, state.second_company]] as const) {
      const denied = await session.post(profilesPath, { company });
      expect(denied.status).toBe(403);
    }
    const rows = JSON.stringify([{ title: token, grants: {} }]);
    const preview = await delegate.post<{ confirmation: string; created: unknown[] }>(prefix + 'access_profiles.save_profile', {
      company: state.company, import_rows: rows,
    });
    expect(preview.status).toBe(200);
    expect(preview.envelope.data.created).toEqual([]);
    const imported = await delegate.post<{ created: { name: string; modified: string }[] }>(prefix + 'access_profiles.save_profile', {
      company: state.company, import_rows: rows, import_confirmation: preview.envelope.data.confirmation,
    });
    expect(imported.status).toBe(200);
    expect(imported.envelope.data.created).toHaveLength(1);
    const created = imported.envelope.data.created[0];
    const removed = await delegate.post(prefix + 'access_profiles.delete_profile', {
      company: state.company, name: created.name, modified: created.modified,
    });
    expect(removed.status).toBe(200);

    for (const session of [delegate, employee]) {
      for (const [method, payload] of [
        ['role_access.assign_role', { user: reserved.target, role: reserved.global }],
        ['user_access.apply', { payload: JSON.stringify({ code: reserved.global, user: reserved.target }) }],
        ['hr_onboarding.register_personnel', {
          company: state.company, first_name: 'سارا', last_name: 'رضایی', mobile: '09123456789',
          email: `denied-${token.toLowerCase()}@example.com`, gender: 'Female',
          birth_date: '1995-01-01', date_of_joining: '2024-01-01',
          activation: 'temporary_password', roles: JSON.stringify([reserved.global]),
        }],
      ] as Array<[string, Record<string, string>]>) {
        const denied = await session.post(prefix + method, payload);
        expect(denied.status).toBe(403);
        expect(denied.body.exc_type).toBe('PermissionError');
        expect(errorText(denied)).toMatch(/[آ-ی]/);
      }
    }
    const foreign = await delegate.post(prefix + 'role_access.assign_role', {
      user: reserved.target, role: reserved.office, company: state.second_company,
    });
    expect(foreign.status).toBe(403);
    expect(errorText(foreign)).toMatch(/[آ-ی]/);
    const accountPath = prefix + 'hr_onboarding.manage_personnel_account';
    const account = {
      company: state.company, employee_id: reserved.employee, account_mode: 'link', user_id: reserved.target,
    };
    const noRole = await employee.post(accountPath, account);
    expect(noRole.status).toBe(403);
    const wrongCompany = await delegate.post(accountPath, { ...account, company: state.second_company });
    expect(wrongCompany.status).toBe(403);
    const linked = await delegate.post<{ user_id: string; employee_id: string; account_created: boolean }>(
      accountPath, account,
    );
    expect(linked.status).toBe(200);
    expect(linked.envelope.ok).toBe(true);
    expect(linked.envelope.data).toMatchObject({
      user_id: reserved.target, employee_id: reserved.employee, account_created: false,
    });
    const allowed = await admin.post<{ assigned: boolean }>(prefix + 'role_access.assign_role', {
      user: reserved.target, role: reserved.global,
    });
    expect(allowed.status).toBe(403);
    expect(allowed.body.exc_type).toBe('PermissionError');
    expect(errorText(allowed)).toMatch(/[آ-ی]/);
  } finally {
    await context.dispose();
    fixture('cleanup');
  }
});
