import pytest
import ast
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from asoud_erp.services import action_permissions as actions
from asoud_erp.services.secretariat_permission_contract import profile_groups


@pytest.mark.parametrize('action, native', [('draft.create', 'create'), ('draft.update', 'write')])
def test_controlled_draft_native_denial_is_not_bypassed_and_flags_restore(action, native):
    source = Path(__file__).parents[1] / 'services' / 'secretariat_letter_access.py'
    function = next(node for node in ast.parse(source.read_text(encoding='utf-8')).body
                    if isinstance(node, ast.FunctionDef) and node.name == 'check_draft_permission')
    calls = []
    flags = SimpleNamespace(ignore_permissions=True)
    flags.get = lambda name: getattr(flags, name, None)

    @contextmanager
    def writing(doc):
        calls.append('bounded-context')
        yield

    def check_permission(operation):
        assert flags.ignore_permissions is False
        calls.append(operation)
        raise PermissionError('native User Permission denied')

    namespace = {'writing': writing, 'operation': lambda doc, key: calls.append(key)}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(source), 'exec'), namespace)
    doc = SimpleNamespace(flags=flags, check_permission=check_permission)
    with pytest.raises(PermissionError, match='native User Permission denied'):
        namespace['check_draft_permission'](doc, action)
    assert calls == [action, 'bounded-context', native]
    assert flags.ignore_permissions is True


@pytest.mark.parametrize('direction, kind, expected', [
    ('Incoming', 'Received', 'delivery.receive'),
    ('Outgoing', 'Sent', 'delivery.send'),
    ('Outgoing', 'Failed', 'delivery.send'),
    ('Incoming', 'Sent', None), ('Incoming', 'Failed', None),
    ('Outgoing', 'Received', None), ('Unknown', 'Received', None),
])
def test_delivery_proof_uses_event_and_direction_not_available_grants(direction, kind, expected):
    source = Path(__file__).parents[1] / 'services' / 'secretariat_letter_access.py'
    function = next(node for node in ast.parse(source.read_text(encoding='utf-8')).body
                    if isinstance(node, ast.FunctionDef) and node.name == 'delivery_action')

    def deny(message, error):
        raise error(message)

    namespace = {'frappe': SimpleNamespace(throw=deny, PermissionError=PermissionError)}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(source), 'exec'), namespace)
    doc = SimpleNamespace(letter_direction=direction)
    if expected:
        assert namespace['delivery_action'](doc, kind) == expected
    else:
        with pytest.raises(PermissionError):
            namespace['delivery_action'](doc, kind)


def test_catalog_describes_all_titles_and_independent_actions():
    groups = profile_groups()
    assert [group['key'] for group in groups] == ['management', 'access', 'operations', 'oversight']
    assert [len(group['permissions']) for group in groups] == [8, 6, 7, 7]
    actions = []
    for group in groups:
        assert group['items'] == [row['title'] for row in group['permissions']]
        for row in group['permissions']:
            assert row['editable'] is False and row['operational'] is False
            assert row['grantable'] is False
            assert row['status']
            actions.extend(row['action_keys'])
    assert len(actions) == len(set(actions)) == 28
    assert {
        'secretariat.registration.incoming', 'secretariat.registration.outgoing',
        'secretariat.registration.void', 'secretariat.delivery.receive',
        'secretariat.delivery.send', 'secretariat.task.reassign',
        'secretariat.correspondence.archive', 'secretariat.correspondence.report',
    } <= set(actions)


def test_acl_is_distinct_from_inactive_and_management_controls():
    groups = {group['key']: group['permissions'] for group in profile_groups()}
    assert {row['state'] for row in groups['management']} == {'existing'}
    assert [row['state'] for row in groups['access']] == ['inactive'] + ['record_acl'] * 5
    assert {row['state'] for row in groups['operations'] + groups['oversight']} == {'inactive'}


def test_template_and_assignment_formats_are_independent():
    native = {'Journal Entry': ['read']}
    key = 'secretariat.task.reassign'
    assert actions.template('{"Journal Entry": ["read"]}') == (native, [])
    assert actions.template(actions.template_json(native, [key])) == (native, [key])
    assert actions.assigned(actions.assignment_json([key])) == [key]
    assert actions.assigned(None) == []
    assert actions.assigned('') == []
    assert not any(row['editable'] for group in profile_groups(True) for row in group['permissions'])


@pytest.mark.parametrize('value', [None, {}, [True], ['secretariat.settings.unknown'],
                                  ['unknown'], ['secretariat.task.reassign'] * 2])
def test_rejects_invalid_grant_payloads(value):
    with pytest.raises(ValueError):
        actions.keys(value)


@pytest.mark.parametrize('raw', ['{', '[]', '{"schema_version":9,"action_permissions":[]}',
                                  '{"schema_version":1,"action_permissions":[],"unknown":true}'])
def test_rejects_invalid_stored_assignments(raw):
    with pytest.raises(ValueError):
        actions.assigned(raw)


def test_dynamic_keys_survive_revisions_without_accepting_arbitrary_actions():
    form = 'a' * 32
    keys = [f'form.{form}.read', f'form.{form}.submit']
    assert actions.assigned(actions.assignment_json(keys)) == keys
    assert actions.template(actions.template_json({}, keys)) == ({}, keys)
    for key in [f'form.{form}.approve', 'form.foreign.read', f'form.{form}.read.extra']:
        with pytest.raises(ValueError):
            actions.keys([key])


def test_directive_action_mode_does_not_restore_access_when_last_action_removed():
    from asoud_erp.services.directive_action_grants import CONTROL, permits

    with pytest.raises(ValueError):
        actions.keys(['directives.report'])
    grants = set(actions.keys([CONTROL, 'directives.report']))
    assert permits('user', 'office', 'report', grants=grants, resolved=True)
    assert not permits('user', 'office', 'review', grants=grants, resolved=True)
    assert not permits('user', 'office', 'report', grants={CONTROL}, resolved=True)
    assert permits('user', 'office', 'report', grants=None, resolved=True)


def test_each_runtime_secretariat_action_has_one_checkbox_and_valid_prerequisites():
    from asoud_erp.services.secretariat_permission_contract import GRANTABLE_ACTIONS

    groups = profile_groups(True, runtime=True)
    by_key = {row['action_keys'][0]: row for group in groups for row in group['permissions']}
    assert set(by_key) == GRANTABLE_ACTIONS
    recovery = by_key['secretariat.task.reassign']
    assert not recovery['operational'] and not recovery['editable'] and recovery['revocable']
    assert 'گردش کار' in recovery['status'] and 'غیرفعال' in recovery['status']
    assert all(len(r['action_keys']) == 1 and r['operational'] and r['editable']
               for key, r in by_key.items() if key != 'secretariat.task.reassign')
    for key, row in by_key.items():
        assert key not in row['requires']
        assert set(row['requires']).issubset(by_key)
    assert 'secretariat.attachments.read' in by_key['secretariat.attachments.download']['requires']
    assert 'secretariat.correspondence.report' in by_key['secretariat.correspondence.export']['requires']
    assert 'secretariat.settings.read' in by_key['secretariat.members.manage']['requires']
    assert by_key['secretariat.registration.read']['requires_grants'] == {'ASOUD Internal Communication': ['read']}
    for action, native in [('draft.create', 'create')]:
        descriptor = by_key['secretariat.' + action]
        assert descriptor['requires'] == []
        assert descriptor['requires_grants'] == {
            'ASOUD Internal Communication': [native], 'Employee': ['read']}
    update = by_key['secretariat.draft.update']
    assert update['requires_grants']['ASOUD Internal Communication'] == ['read', 'write']
    assert update['requires'] == ['secretariat.registration.read', 'secretariat.correspondence.read']
    assert by_key['secretariat.correspondence.confidential.read']['sensitive']
    assert 'secretariat.attachments.read' in by_key['secretariat.attachments.upload']['requires']
    assert by_key['secretariat.settings.create']['requires_grants'] == {
        'ASOUD Secretariat': ['read', 'create'], 'Department': ['read']}
    for action in ('members.manage', 'registration.incoming', 'registration.outgoing'):
        assert by_key['secretariat.' + action]['requires_grants']['Employee'] == ['read']
    assert by_key['secretariat.coverage.manage']['requires_grants']['Department'] == ['read']
    assert by_key['secretariat.correspondence.route']['requires_grants']['ASOUD Workflow Definition'] == ['read']
    assert 'secretariat.settings.update' not in by_key['secretariat.members.manage']['requires']
    assert all(not row['editable']
               for group in profile_groups(False, runtime=True) for row in group['permissions'])
