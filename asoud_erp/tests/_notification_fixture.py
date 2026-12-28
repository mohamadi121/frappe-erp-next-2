"""Explicit accounts/offices and a small SQL adapter for pure producer tests.

Real SQL and ACL coverage belongs to the installed-site notification regressions.
This adapter never authorizes a record; it only resolves its actual office links.
"""
MODULES = ["asoud_erp.services." + name for name in (
    "daily_work", "communication_access", "open_tasks", "request_access", "directive_access",
    "office_permission_scope", "office_access", "system_admin", "workflow_secretariat_members",
    "workflow_submission_source", "certificate_access", "form_execution.exit",
)]


def install(monkeypatch, frappe, site):
    original_sql = getattr(frappe.db, "sql", None)
    original_list = getattr(frappe.db, "sql_list", None)

    def sql(query, values=None, **kwargs):
        if "select defvalue from `tabDefaultValue`" in query:
            return [row['defvalue'] for row in site.table('DefaultValue').values()
                    if row.get('parent') == values and row.get('defkey') == 'company']
        if original_sql:
            return original_sql(query, values, **kwargs)
        raise AssertionError("Unexpected SQL in pure notification fixture")

    def sql_list(query, values=None, **kwargs):
        if query.startswith("SELECT name FROM `tabASOUD Workflow Instance` WHERE name="):
            instance = site.table('ASOUD Workflow Instance').get(values['instance'])
            if not instance:
                return []
            definition = site.table('ASOUD Workflow Definition').get(instance.get('workflow_definition'), {})
            company = values.get('company')
            if not company or definition.get('company') != company:
                return []
            kind = instance.get('reference_doctype')
            if kind in ('ASOUD Workflow Request', 'ASOUD Form Entry', 'ASOUD Internal Communication'):
                reference = site.table(kind).get(instance.get('reference_name'), {})
                if reference.get('company') != company:
                    return []
            return [instance['name']]
        if original_list:
            return original_list(query, values, **kwargs)
        raise AssertionError("Unexpected SQL list in pure notification fixture")

    monkeypatch.setattr(frappe.db, 'sql', sql, raising=False)
    monkeypatch.setattr(frappe.db, 'sql_list', sql_list, raising=False)
    roles = frappe.get_roles
    monkeypatch.setattr(frappe, 'get_roles', lambda user=None: getattr(site, 'notice_roles', {}).get(user, roles(user)))


def actor(site, user, company, *, roles=None, definition=None):
    if company not in site.table('Company'):
        site.add('Company', company)
    if user not in site.table('User'):
        site.add('User', user, enabled=1, user_type='System User')
    site.add('Employee', 'NOTICE-' + user, user_id=user, company=company, status='Active')
    if roles is not None:
        if not hasattr(site, 'notice_roles'):
            site.notice_roles = {}
        site.notice_roles[user] = roles
    if definition:
        existing = site.table('ASOUD Workflow Definition').get(definition)
        if existing:
            existing.setdefault('company', company)
        else:
            site.add('ASOUD Workflow Definition', definition, company=company)
