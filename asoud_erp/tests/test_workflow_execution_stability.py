import json

import pytest

from asoud_erp.tests import _fake_site as fake
from asoud_erp.tests.test_workflow_complete_idempotency import _completed_task
from asoud_erp.tests.test_workflow_complete_idempotency import world as _world
from asoud_erp.tests.test_workflow_graph_snapshot import _graph, _instance
from asoud_erp.tests.test_workflow_graph_snapshot import snap as _snap

world = _world
snap = _snap

def test_fingerprint_normalizes_json_object_and_transport_encoding(world):
    from asoud_erp.services.workflow_task_completion import completion_fingerprint
    assert completion_fingerprint('Approve', None, {'b': 2, 'a': 1}, None, {}) == completion_fingerprint(
        'Approve', '', '{"a":1,"b":2}', None, '{}')


def test_completed_task_never_replays_another_decision(world):
    from asoud_erp.services.workflow_task_completion import completion_fingerprint
    _completed_task(world.site)
    world.site.add('ASOUD Workflow Activity', 'receipt', workflow_task='T1', workflow_instance='WFI-1',
        actor='sara@example.com', action='Approve', created_on='2026-10-05 10:00:00',
        change_json=json.dumps({'request_id': 'req-12345678',
            'fingerprint': completion_fingerprint('Approve', None, {}, None, None)}))
    with pytest.raises(fake.Error):
        world.runtime.complete_workflow_task('T1', 'Reject', comment='reason', request_id='req-12345678')


def test_empty_populated_snapshot_is_not_a_legacy_instance(snap):
    module, site, _ = snap
    with pytest.raises(fake.Error):
        module.load(_instance(site, '{"stages":[],"transitions":[]}'))


def test_wait_destination_is_read_from_instance_graph(snap):
    import importlib
    module, site, _ = snap
    _graph(site)
    site.table('ASOUD Workflow Stage')['s-task']['stage_type'] = 'Wait'
    instance = _instance(site, module.capture('def-1'))
    site.table('ASOUD Workflow Stage')['s-end']['stage_type'] = 'Start'
    wait = importlib.import_module('asoud_erp.services.workflow_wait')
    target = wait.destination('def-1', 's-task', instance=instance)
    assert target.stage_type == 'End'

def test_simulator_approve_does_not_take_a_single_reject_route():
    from asoud_erp.services.workflow_simulation import simulate_workflow
    stages = [{'name': name, 'stage_type': kind, 'config_json': '{}'} for name, kind in
              [('start', 'Start'), ('approve', 'Approval'), ('end', 'End')]]
    routes = [{'from_stage': 'start', 'to_stage': 'approve'},
              {'from_stage': 'approve', 'to_stage': 'end', 'condition_json': '{"action":"Reject"}'}]
    result = simulate_workflow(stages, routes, [{'stage': 'approve', 'action': 'Approve'}])
    assert result['status'] == 'error'


def test_legacy_receipt_without_fingerprint_is_not_replayed(world):
    _completed_task(world.site)
    world.site.add('ASOUD Workflow Activity', 'old', workflow_task='T1', workflow_instance='WFI-1',
        actor='sara@example.com', created_on='2026-10-05 10:00:00',
        change_json=json.dumps({'request_id': 'req-12345678'}))
    with pytest.raises(fake.Error):
        world.runtime.complete_workflow_task('T1', 'Approve', request_id='req-12345678')


@pytest.mark.parametrize('action', ['Follow Up', 'Blocked', 'Claim'])
def test_nonterminal_retry_returns_stored_result_without_another_activity(world, monkeypatch, action):
    from asoud_erp.services.workflow_task_completion import completion_fingerprint
    _completed_task(world.site)
    task = world.site.table('ASOUD Workflow Task')['T1']
    task['status'] = 'Open'
    result = {'task': 'T1', 'instance_status': 'Running', 'saved': True}
    world.site.add('ASOUD Workflow Activity', 'receipt', workflow_task='T1', workflow_instance='WFI-1',
        actor='sara@example.com', created_on='2026-10-05 10:00:00',
        change_json=json.dumps({'request_id': 'req-12345678', 'result': result,
            'fingerprint': completion_fingerprint(action, None, {'action_note': 'note'})}))
    before = len(world.site.table('ASOUD Workflow Activity'))
    answer = world.runtime.complete_workflow_task('T1', action, response={'action_note': 'note'}, request_id='req-12345678')
    assert answer['data'] == result
    assert len(world.site.table('ASOUD Workflow Activity')) == before


@pytest.mark.parametrize('config', [
    {'deadline_value': 1.5}, {'deadline_value': True},
    {'deadline_value': 1, 'deadline_unit': 'Minute', 'reminder_before_minutes': 1},
    {'deadline_value': 1, 'deadline_unit': 'Minute', 'reminder_before_minutes': 2},
])
def test_deadline_settings_reject_invalid_interval(config):
    from asoud_erp.services.workflow_stage_policy import _deadline_policy
    with pytest.raises(ValueError):
        _deadline_policy(config)


def test_deadline_rechecks_locked_task_and_does_not_send_expired_reminder(world, monkeypatch):
    import sys
    from datetime import datetime
    current = datetime(2026, 12, 27, 10)
    monkeypatch.setattr(sys.modules['frappe.utils'], 'get_datetime', lambda value: value, raising=False)
    monkeypatch.setattr(world.runtime, 'now_datetime', lambda: current)
    _completed_task(world.site)
    task = world.site.table('ASOUD Workflow Task')['T1']
    world.site.table('ASOUD Workflow Instance')['WFI-1'].update(status='Running', current_stage='STAGE-1')
    task.update(status='Open', due_on=current, reminder_on=current, reminder_sent_on=None, escalated_on=None)
    calls = []
    monkeypatch.setattr(world.runtime, '_deadline_task_names', lambda filters: ['T1'])
    monkeypatch.setattr(world.runtime, '_notify_user', lambda *args, **kwargs: calls.append(args[1]))
    monkeypatch.setattr(world.runtime, '_scoped_role_users', lambda *args: [])
    world.runtime.process_workflow_deadlines()
    world.runtime.process_workflow_deadlines()
    assert calls == ['Workflow task is overdue']
    assert task.get('reminder_sent_on') is None


def test_route_aliases_and_disabled_rejection_share_one_policy():
    from asoud_erp.services.workflow_paths import allowed_decisions, select_decision_transition
    edge = {'to_stage': 'end', 'transition_label': 'تأیید'}
    assert select_decision_transition([edge], 'Approve') == edge
    assert select_decision_transition([edge], 'تایید') == edge
    assert select_decision_transition([edge], 'Reject') is None
    assert allowed_decisions({'stage_type': 'Approval', 'config_json': '{}'}) == ['Approve']


def test_cartable_counts_distinct_cards_and_ignores_pagination(world, monkeypatch):
    import sys
    from datetime import datetime

    from asoud_erp.services import open_tasks
    current = datetime(2026, 12, 27, 10)
    monkeypatch.setattr(sys.modules['frappe.utils'], 'get_datetime', lambda value: value, raising=False)
    monkeypatch.setattr(sys.modules['frappe.utils'], 'now_datetime', lambda: current, raising=False)
    rows = [world.frappe._dict(name=name, workflow_instance=instance, workflow_stage='S',
        due_on=datetime(2026, 12, 27, 9)) for name, instance in [('T1', 'I1'), ('T2', 'I1'), ('T3', 'I2')]]
    monkeypatch.setattr(open_tasks, 'where_clause', lambda *args, **kwargs: ('status=%(status)s', {'status': 'Open'}))
    monkeypatch.setattr(open_tasks, 'actionable_rows', lambda rows, user: rows[:2])
    monkeypatch.setattr(world.frappe.db, 'sql', lambda *args, **kwargs: rows)
    queries = []
    def names(sql, params):
        queries.append((sql, params))
        return ['I1', 'sent-running']
    monkeypatch.setattr(world.frappe.db, 'sql_list', names)
    assert open_tasks.cartable_counts('sara@example.com') == {'open': 2, 'action': 1, 'overdue': 1}
    assert 'LIMIT' not in queries[0][0]
    assert queries[0][1]['action_instances'] == ('I1',)


def test_snapshot_with_missing_configuration_does_not_fall_back(snap):
    module, site, _ = snap
    _graph(site)
    graph = json.loads(module.capture('def-1'))
    del graph['stages'][0]['config_json']
    with pytest.raises(fake.Error):
        module.load(_instance(site, json.dumps(graph)))
