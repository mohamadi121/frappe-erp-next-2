"""Pure provenance rules: lossless revocation and no guessed legacy attribution."""
from asoud_erp.services.office_permission_templates import (
    apply_source_operation,
    merge_grants,
    permission_sources,
    reconcile_sources,
    source_actions,
    source_grants,
)


def test_revoke_keeps_personal_overlap_and_specialized_rights():
    source = permission_sources(None, {'A': ['read']}, ['personal'])
    profile = {'name': 'P', 'modified': '1', 'grants': {'A': ['read', 'write']},
               'action_permissions': ['personal', 'copied']}
    copied = apply_source_operation(source, 'apply', profile)
    revoked = apply_source_operation(copied, 'revoke')
    assert merge_grants(revoked['personal'], revoked['copied']) == {'A': ['read']}
    assert set(revoked['personal_actions']) | set(revoked['copied_actions']) == {'personal'}


def test_live_refresh_preserves_explicit_denies_and_independent_overlaps():
    source = apply_source_operation(permission_sources(None, {'A': ['read']}, ['independent']), 'link',
        {'name': 'P', 'modified': '1', 'grants': {'A': ['read', 'write']}, 'action_permissions': ['send']})
    source = reconcile_sources(source, {'A': ['read']}, ['independent'])
    refreshed = apply_source_operation(source, 'refresh',
        {'name': 'P', 'modified': '2', 'grants': {'A': ['read', 'write', 'create']}, 'action_permissions': ['send', 'new']})
    assert source_grants(refreshed) == {'A': ['create', 'read']}
    assert source_actions(refreshed) == ['independent', 'new']
    revoked = apply_source_operation(refreshed, 'revoke')
    assert source_grants(revoked) == {'A': ['read']}
    assert source_actions(revoked) == ['independent']


def test_live_deny_survives_profile_removal_and_later_readdition():
    source = apply_source_operation(permission_sources(None, {}, []), 'link',
        {'name': 'P', 'modified': '1', 'grants': {'A': ['write']}, 'action_permissions': ['send']})
    source = reconcile_sources(source, {}, [])
    disabled = {**source, 'copied': {}, 'copied_actions': []}
    disabled = reconcile_sources(disabled, {}, [])
    enabled = apply_source_operation(disabled, 'refresh',
        {'name': 'P', 'modified': '2', 'grants': {'A': ['write']}, 'action_permissions': ['send']})
    assert source_grants(enabled) == {}
    assert source_actions(enabled) == []


def test_freeze_is_a_lossless_reversible_migration_to_snapshot():
    source = apply_source_operation(permission_sources(None, {'A': ['read']}, ['own']), 'link',
        {'name': 'P', 'modified': '1', 'grants': {'A': ['write']}, 'action_permissions': ['send']})
    source = reconcile_sources(source, {'A': ['read']}, ['own'])
    frozen = apply_source_operation(source, 'freeze')
    assert frozen['link_mode'] == 'snapshot'
    assert source_grants(frozen) == source_grants(source)
    assert source_actions(frozen) == source_actions(source)


def test_legacy_sources_do_not_become_live_without_explicit_operation():
    source = permission_sources(None, {'A': ['create']}, [])
    copied = apply_source_operation(source, 'apply',
        {'name': 'P', 'modified': '1', 'grants': {'A': ['write']}, 'action_permissions': []})
    assert copied['link_mode'] == 'snapshot'
    assert 'link_mode' not in source


def test_refresh_removes_only_previous_copy_and_keeps_manual_addition():
    source = permission_sources(None, {'A': ['read']}, [])
    source = apply_source_operation(source, 'apply', {'name': 'P', 'modified': '1',
        'grants': {'B': ['read', 'write']}, 'action_permissions': []})
    source = reconcile_sources(source, {'A': ['read'], 'B': ['read', 'write'], 'C': ['read']}, [])
    updated = apply_source_operation(source, 'refresh', {'name': 'P', 'modified': '2',
        'grants': {'B': ['read']}, 'action_permissions': []})
    assert merge_grants(updated['personal'], updated['copied']) == {'A': ['read'], 'B': ['read'], 'C': ['read']}


def test_legacy_grants_never_become_removable_profile_copy():
    source = permission_sources(None, {'A': ['read', 'write']}, ['existing'])
    revoked = apply_source_operation(source, 'revoke')
    assert revoked['personal'] == source['personal']
    assert revoked['personal_actions'] == ['existing']
    assert apply_source_operation(source, 'base')['personal'] == {}


def test_corrupt_source_is_never_reclassified_as_personal():
    import json

    import pytest

    for raw in ({}, {'schema_version': 1, 'personal': {'Employee': 'read'}, 'copied': {},
                     'personal_actions': [], 'copied_actions': [], 'profile': None, 'revision': None}):
        with pytest.raises(ValueError):
            permission_sources(json.dumps(raw), {'Employee': ['read']}, [])


def test_admin_view_uses_current_operational_matrix_without_editing_a_template():
    from asoud_erp.services.office_permission_templates import administrator_matrix

    catalog = [{'doctype': 'Real', 'actions': ['read', 'report'], 'details': []},
               {'doctype': 'Future', 'actions': ['read'], 'inactive': True}]
    groups = [{'permissions': [
        {'operational': True, 'action_keys': ['visible']},
        {'operational': False, 'action_keys': ['inactive']},
    ]}]
    grants, keys = administrator_matrix(catalog, groups)
    assert grants == {'Real': ['read', 'report']}
    assert keys == ['visible']
    grants['Real'].clear()
    assert catalog[0]['actions'] == ['read', 'report']


def test_profile_link_requires_a_matching_source_and_revision():
    from asoud_erp.services.office_permission_templates import inconsistent_copy

    source = permission_sources(None, {'A': ['read']}, [])
    assert not inconsistent_copy(None, source)
    assert inconsistent_copy('P', source)
    source.update(profile='P', revision='v')
    assert not inconsistent_copy('P', source)
    assert inconsistent_copy('Q', source)
    assert inconsistent_copy(None, source)
    source.update(profile=None, revision=None, copied_actions=['orphan'])
    assert inconsistent_copy(None, source)


def test_addition_requires_both_native_and_specialist_dependencies_without_invalidating_old_data():
    from asoud_erp.services.office_permission_templates import missing_dependency

    groups = [{'permissions': [{'action_keys': ['send'], 'requires': ['read'],
                                 'requires_grants': {'Letter': ['read']}, 'operational': True}]}]
    grants = {'Letter': ['read']}
    both = ['read', 'send']
    assert missing_dependency(groups, {}, [], {}, both)
    assert missing_dependency(groups, {}, [], grants, ['send'])
    assert not missing_dependency(groups, {}, [], grants, both)
    assert missing_dependency(groups, grants, both, {}, both)
    assert missing_dependency(groups, grants, both, grants, ['send'])
    assert not missing_dependency(groups, {}, ['send'], {}, ['send'])
    assert not missing_dependency(groups, grants, both, {}, [])


def test_effective_projection_never_assumes_grants_for_inactive_or_unsatisfied_dependencies():
    from asoud_erp.services.office_permission_templates import effective_actions

    rights = [{'permissions': [
        {'operational': True, 'action_keys': ['send'], 'requires': ['read']},
        {'operational': True, 'action_keys': ['read'], 'requires_grants': {'Letter': ['read']}},
        {'operational': False, 'action_keys': ['dormant']},
        {'operational': True, 'action_keys': ['a'], 'requires': ['b']},
        {'operational': True, 'action_keys': ['b'], 'requires': ['a']},
    ]}]
    selected = ['send', 'read', 'a', 'b', 'dormant']
    assert effective_actions(rights, {'Letter': ['read']}, selected) == ['read', 'send']
    assert effective_actions(rights, {}, selected) == []
    assert effective_actions(rights, {'Letter': ['read']}, ['send']) == []
