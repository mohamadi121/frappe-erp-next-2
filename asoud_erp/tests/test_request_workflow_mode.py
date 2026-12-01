import pytest

from asoud_erp.services.workflow_submission_policy import request_mode


@pytest.mark.parametrize('mode', [None, ''])
def test_old_empty_modes_keep_legacy_behavior(mode):
    assert request_mode({'kind': 'Request', 'workflow_mode': mode}) is None
    assert request_mode({'kind': 'Request', 'workflow': ''}) is None


@pytest.mark.parametrize('mode', ['Fixed', 'Conditional', 'RecordOnly'])
def test_explicit_modes_are_retained(mode):
    assert request_mode({'kind': 'Request', 'workflow_mode': mode, 'workflow': 'chosen'}) == mode


@pytest.mark.parametrize('mode', [False, 0, [], {}, 'Other'])
def test_invalid_explicit_mode_is_not_a_legacy_fallback(mode):
    with pytest.raises(ValueError, match='روش اتصال'):
        request_mode({'kind': 'Request', 'workflow_mode': mode})


@pytest.mark.parametrize('workflow', [None, '', [], ' '])
def test_fixed_requires_a_real_identifier(workflow):
    with pytest.raises(ValueError, match='گردش'):
        request_mode({'kind': 'Request', 'workflow_mode': 'Fixed', 'workflow': workflow})


def test_document_and_stage_contracts_are_unchanged():
    for kind in ('Document', 'Stage'):
        assert request_mode({'kind': kind, 'workflow_mode': 'anything'}) is None


def test_record_only_is_an_accepted_standalone_mode():
    # The owner decision: a request form is creatable and usable without a workflow.
    assert request_mode({'kind': 'Request', 'workflow_mode': 'RecordOnly'}) == 'RecordOnly'
    # RecordOnly needs no workflow identifier (unlike Fixed).
    assert request_mode({'kind': 'Request', 'workflow_mode': 'RecordOnly', 'workflow': ''}) == 'RecordOnly'


def test_invalid_modes_are_still_refused():
    for mode in (False, 0, [], {}, 'Other', 'recordonly', 'RECORDONLY'):
        with pytest.raises(ValueError, match='روش اتصال'):
            request_mode({'kind': 'Request', 'workflow_mode': mode})
