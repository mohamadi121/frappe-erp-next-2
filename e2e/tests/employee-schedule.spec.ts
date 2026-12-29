/**
 * `forms.employee_schedule` must not leak a colleague's schedule: it is readable
 * only with an `exclude_self` Employee link in a form the caller fills, or by
 * HR / System managers.
 */

import { execFileSync } from 'node:child_process';
import { PYTHON } from '../support/config';
import { randomBytes } from 'node:crypto';
import { expect, test } from '../support/fixtures';
import { ASOUD, METHOD, errorText } from '../support/api';
import { loadState } from '../support/state';

const state = loadState();
const SCHEDULE = `${ASOUD}.forms.employee_schedule`;
const day = { from_date: '2026-10-23', to_date: '2026-10-23' };

interface Me {
  employee: { name: string } | null;
}

test.describe('employee schedule visibility', () => {
  test('a colleague schedule is refused without an eligible form, and across companies', async ({
    api,
  }) => {
    const employee = await api.login('employee');
    const approver = await api.login('approver');
    const colleague = (await approver.read<Me>(METHOD.currentUser)).employee?.name;
    expect(colleague, 'approver must have an Employee record').toBeTruthy();

    const own = await employee.get(SCHEDULE, { company: state.company, ...day });
    expect(own.status, 'own schedule is readable').toBe(200);

    const bare = await employee.get(SCHEDULE, { company: state.company, employee: colleague!, ...day });
    expect(bare.status, 'colleague without a form must be 403').toBe(403);
    expect(errorText(bare)).toContain('دسترسی به برنامه شیفت');

    const missingForm = await employee.get(SCHEDULE, {
      company: state.company, employee: colleague!, form: 'NO-SUCH-FORM', ...day,
    });
    expect(missingForm.status, 'unknown form must not unlock the colleague').not.toBe(200);

    const otherCompany = await employee.get(SCHEDULE, {
      company: state.second_company, employee: colleague!, ...day,
    });
    expect(otherCompany.status, 'another company must be 403').toBe(403);
  });
});

test('calendar uses private native events, current office and real write permissions', async ({ api }) => {
  const fixture = (action: string, value: string) => execFileSync(PYTHON,
    [`${__dirname}/calendar_fixture.py`, action, value], {encoding: 'utf8', env: process.env});
  const line = fixture('setup', state.company).split('\n').find(row => row.startsWith('@@CALENDAR@@'));
  if (!line) throw new Error('Missing explicit calendar permission fixture');
  const snapshot = line.slice('@@CALENDAR@@'.length);
  try {
  const employee = await api.login('employee');
  await employee.mutate(`${ASOUD}.session.select_office`, { company: state.company });
  const id = randomBytes(12).toString('hex');
  const payload = { id, mutation_id: randomBytes(12).toString('hex'), kind: 'Reminder',
    title: 'یادآور آزمون تقویم', date: '2026-10-23', time: '10:00' };
  const saved = await employee.mutate<{ item: { version: string } }>(`${ASOUD}.calendar.save_personal`,
    { company: state.company, payload });
  try {
    const own = await employee.read<{ items: { id: string }[] }>(`${ASOUD}.calendar.get_calendar`,
      { company: state.company, start: payload.date, end: payload.date });
    expect(own.items.some(row => row.id === id)).toBe(true);
    const current = await employee.read<{ item: { version: string }; deleted: boolean }>(
      `${ASOUD}.calendar.get_personal`, { company: state.company, id });
    expect(current.deleted).toBe(false);
    expect(current.item.version).toBe(saved.item.version);
    const partial = await employee.read<{source_status: Record<string, string>; partial: boolean}>(
      `${ASOUD}.calendar.get_calendar`, {company: state.company, start: payload.date, end: payload.date, source: 'Reminder'});
    expect(partial.partial).toBe(true);
    expect(Object.keys(partial.source_status)).toEqual(['Reminder']);
    const deniedWorking = await employee.get(`${ASOUD}.calendar.get_work_holidays`,
      {company: state.company, start: payload.date, end: payload.date});
    expect(deniedWorking.status).toBe(403);
    const foreignMeeting = await employee.get(`${ASOUD}.calendar.get_meeting`, {company: state.second_company, name: id});
    expect(foreignMeeting.status).toBe(403);
    const adminWithoutEmployee = await api.login('admin');
    await adminWithoutEmployee.mutate(`${ASOUD}.session.select_office`, {company: state.company});
    const adminMe = await adminWithoutEmployee.read<Me>(METHOD.currentUser);
    expect(adminMe.employee).toBeNull();
    const deniedMeeting = await adminWithoutEmployee.post(`${ASOUD}.calendar.save_meeting`,
      {company: state.company, payload: {action: 'create', mutation_id: randomBytes(12).toString('hex')}});
    expect(deniedMeeting.status).toBe(403);
    const undated = await employee.mutate<{ items: { due_on: string | null }[] }>(
      `${ASOUD}.workflow_runtime.list_my_workflow_tasks`,
      { company: state.company, status: 'Any', paged: 1, filters: { without_due: true } });
    expect(undated.items.every(row => row.due_on == null)).toBe(true);
    const foreignPersonal = await employee.get(`${ASOUD}.calendar.get_personal`,
      { company: state.second_company, id });
    expect(foreignPersonal.status).toBe(403);
    const denied = await employee.post(`${ASOUD}.calendar.save_holiday`, { company: state.company,
      payload: { id, title: 'تعطیلی غیرمجاز', date: payload.date, end_date: payload.date } });
    expect(denied.status).toBe(403);
    const foreign = await employee.get(`${ASOUD}.calendar.get_calendar`,
      { company: state.second_company, start: payload.date, end: payload.date });
    expect(foreign.status).toBe(403);
    const other = await api.login('approver');
    await other.mutate(`${ASOUD}.session.select_office`, { company: state.company });
    const others = await other.read<{ items: { id: string }[] }>(`${ASOUD}.calendar.get_calendar`,
      { company: state.company, start: payload.date, end: payload.date });
    expect(others.items.some(row => row.id === id)).toBe(false);
    const privateLookup = await other.read<{ item: unknown; deleted: boolean }>(
      `${ASOUD}.calendar.get_personal`, { company: state.company, id });
    expect(privateLookup.item).toBeNull();
    expect(privateLookup.deleted).toBe(true);
  } finally {
    await employee.mutate(`${ASOUD}.calendar.save_personal`, { company: state.company,
      payload: { ...payload, version: saved.item.version, deleted: true, mutation_id: randomBytes(12).toString('hex') } });
  }
  } finally { fixture('cleanup', snapshot); }
});
