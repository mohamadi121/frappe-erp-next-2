import importlib
import json
from datetime import datetime, timedelta

import pytest

from asoud_erp.tests._workflow_access_world import make_world, office_members


@pytest.fixture
def world(monkeypatch):
    value, restore = make_world(monkeypatch)
    yield value
    restore()


def test_shared_routing_handles_persian_and_reject_only():
    from asoud_erp.services.workflow_routes import select_route
    routes = [{'to_stage': 'approved', 'transition_label': 'تأیید'},
              {'to_stage': 'rejected', 'transition_label': 'رد'}]
    assert select_route(routes, 'Approve', 'Approval') == 'approved'
    assert select_route(routes, 'رد', 'Approval') == 'rejected'
    assert select_route(routes[1:], 'Approve', 'Approval') is None
    assert select_route([{'to_stage': 'next'}], 'Success', 'System Action') == 'next'
    assert select_route([{'to_stage': 'next'}], 'Error', 'System Action') is None
    assert select_route([{'to_stage': 'next', 'transition_label': 'ادامه'}], 'Success', 'System Action') == 'next'
    assert select_route([{'to_stage': 'failed', 'transition_label': 'خطا'}], 'Success', 'System Action') is None


def test_automatic_metadata_uses_frozen_ancestry(world):
    from types import SimpleNamespace

    from asoud_erp.services.automatic_action_metadata import prior_stages

    snapshot = {'stages': [{'name': name, 'stage_type': kind, 'config_json': '{}'}
        for name, kind in [('old', 'User Task'), ('auto', 'System Action')]],
        'transitions': [{'from_stage': 'old', 'to_stage': 'auto', 'condition_json': '{}'}]}
    instance = SimpleNamespace(graph_snapshot_json=json.dumps(snapshot))
    assert prior_stages('D', 'auto', instance=instance) == {'old'}


def test_completion_canonical_payload_and_changed_content(world):
    service = importlib.import_module('asoud_erp.services.workflow_task_completion')
    fingerprint = service.completion_fingerprint('Approve', '', {'a': 1, 'b': 2})
    assert fingerprint == service.completion_fingerprint('Approve', None, '{"b":2,"a":1}')
    assert fingerprint != service.completion_fingerprint('Reject', '', {'a': 1, 'b': 2})
    world.site.add('ASOUD Workflow Activity', 'A', workflow_task='T', actor=world.site.user,
        workflow_instance='I', change_json=service.completion_change_json('request-123',
            fingerprint=fingerprint, result={'task': 'T', 'instance_status': 'Running'}))
    assert service.previous_completion('T', 'request-123', fingerprint=fingerprint)['instance_status'] == 'Running'
    with pytest.raises(world.frappe.ValidationError):
        service.previous_completion('T', 'request-123', fingerprint='different')


@pytest.mark.parametrize('action,result', [('Follow Up', 'follow_up'), ('Blocked', 'blocked')])
def test_status_update_retry_writes_one_activity(world, monkeypatch, action, result):
    user_action = importlib.import_module('asoud_erp.services.workflow_user_action')
    site = world.site
    definition = office_members(site, site.user)
    site.add('ASOUD Workflow Instance', 'I', workflow_definition=definition, status='Running', current_stage='S')
    site.add('ASOUD Workflow Stage', 'S', workflow_definition=definition, stage_type='User Task',
        config_json=json.dumps({'action_contract_version': 1, 'result_mode': 'Simple'}))
    site.add('ASOUD Workflow Task', 'T', workflow_instance='I', workflow_stage='S', status='Open', assigned_to=site.user)
    monkeypatch.setattr(user_action, 'assert_writable', lambda *args, **kwargs: None)
    monkeypatch.setattr(user_action, 'prepare', lambda task, config, values: values)
    payload = {'action_result': result, 'action_note': 'reason'}
    first = world.runtime.complete_workflow_task('T', action, response=payload, request_id='request-123')
    second = world.runtime.complete_workflow_task('T', action, response=payload, request_id='request-123')
    assert first == second
    assert len(site.table('ASOUD Workflow Activity')) == 1
    world.runtime.complete_workflow_task('T', action, response=payload, request_id='request-456')
    assert len(site.table('ASOUD Workflow Activity')) == 2


def test_deadline_rechecks_locked_task_and_skips_expired_reminder(world, monkeypatch):
    runtime = world.runtime
    utils = importlib.import_module('frappe.utils')
    monkeypatch.setattr(utils, 'get_datetime', lambda value: value, raising=False)
    now = datetime(2026, 12, 1, 12)
    monkeypatch.setattr(runtime, 'now_datetime', lambda: now)
    world.site.add('ASOUD Workflow Instance', 'I', workflow_definition='D', current_stage='S', status='Running')
    world.site.add('ASOUD Workflow Stage', 'S', stage_type='User Task', config_json='{}')
    world.site.add('ASOUD Workflow Task', 'T', workflow_instance='I', workflow_stage='S', status='Open',
        assigned_to='u', task_title='due', reminder_on=now-timedelta(minutes=2), due_on=now-timedelta(minutes=1))
    # Simulate both workers having selected the same candidate before either locked it.
    monkeypatch.setattr(runtime, '_deadline_task_names', lambda filters: ['T'])
    monkeypatch.setattr(runtime, '_scoped_role_users', lambda *args: [])
    notices = []
    monkeypatch.setattr(runtime, '_notify_user', lambda *args, **kwargs: notices.append(args))
    runtime.process_workflow_deadlines()
    runtime.process_workflow_deadlines()
    assert len(notices) == 1  # overdue once, never an expired reminder
    assert world.site.table('ASOUD Workflow Task')['T']['escalated_on'] == now


def test_start_receipt_rejects_changed_and_unverifiable_payload(world):
    world.runtime._assert_start_receipt('{"fingerprint":"same"}', 'same')
    for raw in ['{}', '{broken', '{"fingerprint":"old"}']:
        with pytest.raises(world.frappe.ValidationError):
            world.runtime._assert_start_receipt(raw, 'same')


def test_reminder_must_fit_the_short_deadline():
    from asoud_erp.services.workflow_stage_policy import _deadline_policy
    assert _deadline_policy({'deadline_value': 5, 'deadline_unit': 'Minute',
        'reminder_before_minutes': 1})['reminder_before_minutes'] == 1
    with pytest.raises(ValueError):
        _deadline_policy({'deadline_value': 5, 'deadline_unit': 'Minute', 'reminder_before_minutes': 6})


def test_directive_notification_level_tracks_current_recipient_access(world, monkeypatch):
    from asoud_erp.services.daily_work import _notification_instance_level
    from asoud_erp.services.request_access_policy import FULL, NONE

    site, frappe = world.site, world.frappe
    office_members(site, 'issuer', 'recipient', 'outsider')
    site.add('ASOUD Internal Communication', 'DIRECTIVE', communication_type='Directive',
        company='C-1', sender='issuer', status='Sent', recipients=[frappe._dict(user='recipient')])
    site.add('ASOUD Workflow Instance', 'DIRECTIVE-I', reference_doctype='ASOUD Internal Communication',
        reference_name='DIRECTIVE')
    meta = frappe.get_meta
    def directive_meta(doctype):
        result = meta(doctype)
        if doctype == 'ASOUD Internal Communication':
            result.permissions = [frappe._dict(role='Employee', read=1, permlevel=0)]
        return result

    monkeypatch.setattr(frappe, 'get_meta', directive_meta)
    instance = frappe.get_doc('ASOUD Workflow Instance', 'DIRECTIVE-I')
    assert _notification_instance_level(instance, 'recipient') == FULL
    assert _notification_instance_level(instance, 'issuer') == FULL
    assert _notification_instance_level(instance, 'outsider') == NONE
    frappe.db.set_value('User', 'recipient', 'enabled', 0)
    assert _notification_instance_level(instance, 'recipient') == NONE


def test_escalation_persists_assignment_before_recipient_access_check(world, monkeypatch):
    from asoud_erp.services import workflow_user_action as action

    site, frappe = world.site, world.frappe
    office_members(site, 'old', 'new')
    site.add('ASOUD Workflow Instance', 'I', workflow_definition='DEF-1', current_stage='S', status='Running')
    site.add('ASOUD Workflow Task', 'T', workflow_instance='I', workflow_stage='S', status='Open',
        task_title='Escalation', assigned_to='old')
    stage = frappe._dict(config_json=json.dumps({'reassign_on_overdue': True}))
    monkeypatch.setattr(action, 'require_stage', lambda *args: stage)
    monkeypatch.setattr(action, 'escalation_users', lambda *args: ['new'])
    monkeypatch.setattr(action, 'filter_reference_users', lambda *args: ['new'])
    monkeypatch.setattr(world.runtime, '_record_activity', lambda *args, **kwargs: None)
    notices = []

    def notify(user, subject, instance, **kwargs):
        assert frappe.db.get_value('ASOUD Workflow Task', 'T', 'assigned_to') == 'new'
        notices.append((user, subject))

    monkeypatch.setattr(world.runtime, '_notify_user', notify)
    action.escalate('T', datetime(2026, 12, 1, 12))
    assert len(notices) == 2
    action.escalate('T', datetime(2026, 12, 1, 12))
    assert len(notices) == 2
