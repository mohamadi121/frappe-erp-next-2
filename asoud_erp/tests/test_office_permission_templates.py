from asoud_erp.services.office_permission_templates import accountant_example


def test_accountant_uses_only_real_catalogue_and_never_advanced_rights():
    result = accountant_example([
        {'doctype': 'Journal Entry', 'actions': ['read', 'create', 'write', 'delete', 'submit']},
        {'doctype': 'Account', 'actions': ['read', 'write', 'delete']},
        {'doctype': 'Employee', 'actions': ['read', 'write']},
    ])
    assert result['grants'] == {'Journal Entry': ['create', 'read', 'write'], 'Account': ['read']}


def test_report_only_has_read_and_missing_resources_are_not_invented():
    result = accountant_example([{'doctype': 'Real Report', 'read_only_report': True, 'actions': ['read']}])
    assert result['grants'] == {'Real Report': ['read']}
    assert accountant_example([])['grants'] == {}


def test_suggested_accounting_access_never_invents_missing_native_rights():
    from asoud_erp.services.office_permission_templates import suggested_actions

    groups = [{'permissions': [
        {'action_keys': ['accounting.chart.read'], 'operational': True, 'editable': True,
         'requires_grants': {'Account': ['read']}},
        {'action_keys': ['accounting.chart.create'], 'operational': True, 'editable': True,
         'requires': ['accounting.chart.read'], 'requires_grants': {'Account': ['read', 'create']}},
    ]}]
    assert suggested_actions('FINANCE_MANAGER', {}, groups) == []
    assert suggested_actions('FINANCE_MANAGER', {'Account': ['read']}, groups) == ['accounting.chart.read']
    assert suggested_actions('ACCOUNTANT', {'Account': ['read', 'create']}, groups) == ['accounting.chart.read']
    groups[0]['permissions'][0]['editable'] = False
    assert suggested_actions('FINANCE_MANAGER', {'Account': ['read', 'create']}, groups) == []
