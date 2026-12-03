"""Non-operative comparison of event proposals; never grants or reserves a registration."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Event:
    company: str
    source_kind: str
    source_id: str
    source_version: str
    direction: str
    event_kind: str
    secretariat: str
    register: str
    replaces: str | None = None


def compare_event(previous: Event, proposed: Event, *, intent='Register'):
    """Return a diagnostic, not a database identity key or execution decision.

    Technical request retries are handled by ASOUD API Request, not here. The
    caller must already have an independently authorised pair of source records.
    """
    if intent in ('Forward', 'RetryDelivery'):
        return 'NOT_REGISTRATION'
    if intent != 'Register' or not all(
        all((item.company, item.source_kind, item.source_id, item.source_version, item.event_kind,
             item.secretariat, item.register)) and item.direction in ('Incoming', 'Outgoing')
        for item in (previous, proposed)
    ):
        return 'INVALID_CONTEXT'
    if proposed.replaces:
        return 'REPLACEMENT_POLICY_REQUIRED'
    if previous.company != proposed.company:
        return 'INDEPENDENT_OFFICE_REVIEW'
    if (previous.source_kind, previous.source_id, previous.direction, previous.event_kind) != (
        proposed.source_kind, proposed.source_id, proposed.direction, proposed.event_kind,
    ):
        return 'DIFFERENT_EVENT_CANDIDATE'
    if previous.source_version != proposed.source_version:
        return 'REVISION_POLICY_REQUIRED'
    if (previous.secretariat, previous.register) != (proposed.secretariat, proposed.register):
        return 'MULTIPLE_DESTINATIONS_POLICY_REQUIRED'
    return 'POSSIBLE_DUPLICATE'
