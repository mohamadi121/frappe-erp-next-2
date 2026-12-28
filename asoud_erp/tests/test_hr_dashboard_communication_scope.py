"""An explicit HR office must not bypass the correspondence office selection."""

import importlib
import sys
from types import SimpleNamespace

import pytest

from asoud_erp.tests import _fake_site as fake


@pytest.mark.parametrize('selected,expected', [('A', 9), ('B', 0), ('invalid', 0)])
def test_explicit_hr_company_keeps_selected_correspondence_scope(monkeypatch, selected, expected):
    site = fake.Site()
    frappe, utils = fake.install(site)
    site.add('Company', 'A')
    modules = {
        'frappe': frappe,
        'frappe.utils': utils,
        'asoud_erp.services.request_access': SimpleNamespace(
            company_access=lambda company, user=None: company == 'A', require_company=lambda company: None),
        'asoud_erp.services.communication_access': SimpleNamespace(
            office=lambda user, **kwargs: selected, query=lambda user: 'ordinary_scope'),
        'asoud_erp.services.directive_access': SimpleNamespace(communication_query=lambda user: 'recipient_scope'),
        'asoud_erp.services.open_tasks': SimpleNamespace(count=lambda user, company: 3),
    }
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    restore = fake.isolate(['asoud_erp.api.v1.hr'])
    try:
        hr = importlib.import_module('asoud_erp.api.v1.hr')
        from asoud_erp import services

        monkeypatch.setattr(services, 'open_tasks', modules['asoud_erp.services.open_tasks'], raising=False)
        monkeypatch.setattr(hr, '_notifications', lambda user, count: 2)
        monkeypatch.setattr(frappe.db, 'sql', lambda query, args: [
            [9 if 'tabASOUD Internal Communication' in query else 3]], raising=False)
        assert hr._unread_dashboard('reader@example.com', 'A') == (2, 3, expected)
    finally:
        restore()
