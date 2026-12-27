"""Pure provenance rules: lossless revocation and no guessed legacy attribution."""
from asoud_erp.services.office_permission_templates import (
    apply_source_operation,
    merge_grants,
    permission_sources,
    reconcile_sources,
)


def test_revoke_keeps_personal_overlap_and_specialized_rights():
    source = permission_sources(None, {'A': ['read']}, ['personal'])
    profile = {'name': 'P', 'modified': '1', 'grants': {'A': ['read', 'write']},
               'action_permissions': ['personal', 'copied']}
    copied = apply_source_operation(source, 'apply', profile)
    revoked = apply_source_operation(copied, 'revoke')
    assert merge_grants(revoked['personal'], revoked['copied']) == {'A': ['read']}
    assert set(revoked['personal_actions']) | set(revoked['copied_actions']) == {'personal'}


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
