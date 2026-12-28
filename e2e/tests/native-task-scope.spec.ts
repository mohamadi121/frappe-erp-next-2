import { randomUUID } from 'node:crypto';
import { expect, test } from '../support/fixtures';
import { loadState, sitePrep } from '../support/state';

const state = loadState();
const prefix = 'asoud_erp.api.v1.projects.';

test('native assignment allows own office progress but never grants another company', async ({ api }) => {
  const employee = await api.login('employee');
  const outsider = await api.login('outsider');
  const accountOnly = await api.login('admin');
  const title = 'E2E-native-task-' + randomUUID();
  const tasks = sitePrep<{ company: string; second_company: string }>('native-task-scope-prepare', {
    title, company: state.company, second_company: state.second_company, employee: employee.email,
  });
  try {
    await employee.mutate('asoud_erp.api.v1.session.select_office', { company: state.company });
    const changed = await employee.mutate<{ name: string; progress: number }>(prefix + 'update_task_status', {
      name: tasks.company, status: 'Working', progress: 40,
    });
    expect(changed.progress).toBe(40);
    expect((await employee.post(prefix + 'update_task_status', {
      name: tasks.second_company, status: 'Working', progress: 40,
    })).status).toBe(403);
    for (const actor of [outsider, accountOnly]) {
      expect((await actor.post(prefix + 'update_task_status', {
        name: tasks.company, status: 'Working', progress: 90,
      })).status).toBe(403);
    }
    expect((await employee.get(prefix + 'list_my_tasks', { company: state.company })).status).toBe(200);
    expect((await employee.get(prefix + 'list_my_tasks', { company: state.second_company })).status).toBe(403);
  } finally {
    sitePrep('native-task-scope-cleanup', { title });
  }
});
