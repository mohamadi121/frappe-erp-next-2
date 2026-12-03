from dataclasses import replace

import pytest

from asoud_erp.services.secretariat_event_contract import Event, compare_event

INCOMING = Event('office-a', 'letter', 'record-a', 'v1', 'Incoming', 'Receipt', 'sec-1', 'reg-1')


@pytest.mark.parametrize(('intent', 'changes', 'expected'), [
    ('Register', {}, 'POSSIBLE_DUPLICATE'),  # even when a client uses a fresh request key
    ('Forward', {'secretariat': 'sec-2'}, 'NOT_REGISTRATION'),
    ('Register', {'register': 'reg-2'}, 'MULTIPLE_DESTINATIONS_POLICY_REQUIRED'),
    ('Register', {'secretariat': 'sec-2'}, 'MULTIPLE_DESTINATIONS_POLICY_REQUIRED'),
    ('Register', {'company': 'office-b'}, 'INDEPENDENT_OFFICE_REVIEW'),
    ('Register', {'direction': 'Outgoing', 'event_kind': 'Reply'}, 'DIFFERENT_EVENT_CANDIDATE'),
    ('RetryDelivery', {'direction': 'Outgoing'}, 'NOT_REGISTRATION'),
    ('Register', {'replaces': 'old-entry'}, 'REPLACEMENT_POLICY_REQUIRED'),
    ('Register', {'source_version': 'v2'}, 'REVISION_POLICY_REQUIRED'),
    ('Register', {'source_version': ''}, 'INVALID_CONTEXT'),
])
def test_business_event_proposals_are_diagnostic_only(intent, changes, expected):
    assert compare_event(INCOMING, replace(INCOMING, **changes), intent=intent) == expected
