/**
 * The execution lane of a request: approval and execution are separate states,
 * and the raw execution error is never sent to an ordinary user.
 */

import { expect, test } from '../support/fixtures';
import { METHOD } from '../support/api';
import { requestId, subject } from '../support/config';
import { loadState, sitePrep } from '../support/state';

const state = loadState();
const ERROR = 'LEAVE_BALANCE: e2e-secret-execution-error';

interface Execution {
  state: string;
  label: string;
  error: string;
  reference: string;
}

interface Task {
  name: string;
  workflow_instance: string;
}

test.describe('request execution block', () => {
  test('completion retry preserves the exact decision and permission boundaries', async ({api}) => {
    const employee = await api.login('employee');
    const approver = await api.login('approver');
    const created = await employee.mutate<{name: string; workflow_instance: string}>(METHOD.createRequest, {
      company: state.company, workflow_definition: state.request_type,
      subject: subject('آزمون تکرار تصمیم', 'retry'),
      values: JSON.stringify({amount: 900, reason: 'retry test'}),
      request_id: requestId('REQ', 'retry'),
    });
    const tasks = await approver.read<Task[]>(METHOD.listMyTasks, {status: 'Open'});
    const task = tasks.find(row => row.workflow_instance === created.workflow_instance)!;
    expect(task).toBeDefined();
    const page = await approver.read<{items: Task[]; total: number; cartable_counts: {action: number}}>(
      METHOD.listMyTasks, {status: 'Open', company: state.company, paged: 1,
        query: created.workflow_instance, cartable_counts: 1});
    expect(page.items.map(row => row.name)).toContain(task.name);
    expect(page.total).toBeGreaterThanOrEqual(1);
    expect(page.cartable_counts.action).toBeGreaterThanOrEqual(1);
    const outsider = await api.login('outsider');
    expect((await outsider.post(METHOD.listMyTasks, {
      company: state.company, paged: 1, query: created.workflow_instance})).status).toBe(403);
    const payload = {task: task.name, action: 'Approve', request_id: requestId('TASK', 'retry')};
    for (const role of ['employee', 'outsider', 'admin'] as const) {
      const denied = await api.login(role);
      expect((await denied.post(METHOD.completeTask, payload)).status).toBe(403);
    }
    const result = await approver.mutate(METHOD.completeTask, payload);
    expect(await approver.mutate(METHOD.completeTask, payload)).toEqual(result);
    expect((await approver.post(METHOD.completeTask, {...payload,
      action: 'Reject', comment: 'تغییر تصمیم پس از timeout'})).status).toBe(417);
  });

  test('a failed execution is shown to an owner without its error text', async ({ api }) => {
    const employee = await api.login('employee');
    const approver = await api.login('approver');
    const tag = 'exec-failed';
    const created = await employee.mutate<{ name: string; workflow_instance: string }>(METHOD.createRequest, {
      company: state.company,
      workflow_definition: state.request_type as string,
      subject: subject('درخواست اجرا', tag),
      values: JSON.stringify({ amount: 900, reason: `e2e-${tag}` }),
      request_id: requestId('REQ', tag),
    });
    const tasks = await approver.read<Task[]>(METHOD.listMyTasks, { status: 'Open' });
    const task = tasks.find((row) => row.workflow_instance === created.workflow_instance);
    expect(task, 'the approver must hold the open task').toBeDefined();
    await approver.mutate(METHOD.completeTask, { task: (task as Task).name, action: 'Approve' });
    sitePrep('mark-native-failed', { request: created.name, error: ERROR });

    const asOwner = await employee.read<{ execution: Execution }>(METHOD.getRequest, { name: created.name });
    expect(asOwner.execution.state, JSON.stringify(asOwner)).toBe('failed');
    expect(asOwner.execution.error, 'the owner is not privileged').toBe('');
    expect(JSON.stringify(asOwner)).not.toContain('e2e-secret-execution-error');

    const asApprover = await approver.read<{ execution: Execution }>(METHOD.getRequest, {
      name: created.name,
    });
    expect(asApprover.execution.error).toBe('');
    expect(JSON.stringify(asApprover)).not.toContain('e2e-secret-execution-error');

    const asAdmin = await (await api.login('admin')).read<{ execution: Execution }>(METHOD.getRequest, {
      name: created.name,
    });
    expect(asAdmin.execution.error).toBe(ERROR);
  });
});
