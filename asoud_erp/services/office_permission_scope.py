"""Additional denial-only office boundary over native Frappe DocPerms (no new ACL engine)."""
import frappe

from asoud_erp.services.permission_catalog import PROTECTED_HR_DOCTYPES

WORKFLOW_LINKS = frozenset({'ASOUD Workflow Stage', 'ASOUD Workflow Transition'})
WORKFLOW_PARENT = 'ASOUD Workflow Definition'
PERSONNEL_SCOPE = frozenset({"Employee", "ASOUD Party Profile"})
PAYMENT_SCOPE = frozenset({"Bank Account", "Bank Transaction", "Payment Entry", "Payment Request"})
PERSONNEL_TECHNICAL = frozenset({"ASOUD Person Identity", "ASOUD Checkin Review"})
DOSSIER_CATALOGS = frozenset({"ASOUD Personnel Catalog Option", "ASOUD Office Insurance Provider"})
PERSONNEL_DENIED = "این اطلاعات پرسنلی در محدودهٔ دسترسی شما نیست."


def _scope_denied(doctype):
    if doctype in PERSONNEL_SCOPE | PAYMENT_SCOPE:
        # A negative controller decision can still fall back to a native share.
        frappe.throw(PERSONNEL_DENIED, frappe.PermissionError)
    return False


def guard_personnel_share(doc, method=None):
    if doc.share_doctype in PERSONNEL_TECHNICAL:
        frappe.throw(PERSONNEL_DENIED, frappe.PermissionError)


def managed(user):
    from asoud_erp.services.system_admin import is_system_admin

    if user == 'Administrator' or (not getattr(frappe.local, 'asoud_personnel_representation', None)
            and is_system_admin(user)):
        return False
    return frappe.db.table_exists('ASOUD Access Assignment') and bool(frappe.db.exists(
        'ASOUD Access Assignment', {'user': user, 'company': ['is', 'set']}))


def native_roles(user, company):
    # An employee-bound grant is valid only for the current employment link.
    # Preserve independent grants and the underlying account/assignment history.
    from asoud_erp.services.form_execution.exit import ended_employees

    rows = frappe.db.sql(
        "select a.native_role, a.employee from `tabASOUD Access Assignment` a "
        "left join `tabEmployee` e on e.name=a.employee "
        "inner join tabRole r on r.name=a.native_role and r.disabled=0 "
        "where a.user=%s and a.company=%s "
        "and exists (select 1 from `tabHas Role` h where h.parenttype='User' "
        "and h.parent=a.user and h.role=a.native_role) "
        "and (coalesce(a.employee, '')='' "
        "or (e.company=a.company and e.user_id=a.user and e.status='Active'))",
        (user, company))
    ended = ended_employees(company, (employee for _, employee in rows))
    return [role for role, employee in rows if employee not in ended]


def has_grant(user, company, doctype, action, level=0):
    if user == 'Administrator':
        return True
    from asoud_erp.services.request_access import company_access

    if not company_access(company, user):
        return False
    # Existing delegated managers keep native rights inside their explicit
    # office. New managed accounts use only their account/office grant role.
    scoped = managed(user)
    if scoped and action == 'delete' and doctype in PROTECTED_HR_DOCTYPES:
        return False
    roles = set(native_roles(user, company) if scoped else frappe.get_roles(user))
    return any(p.role in roles and not p.get('if_owner') and int(p.permlevel or 0) == level and p.get(action)
               for p in frappe.get_meta(doctype).permissions)


def hr_subject_access(company, employee, doctype, action='read', user=None):
    """Additional restriction for managed accounts; never grants an office or a record."""
    user = user or frappe.session.user
    if user == 'Administrator' or not managed(user):
        return True
    from asoud_erp.services.form_execution.exit import ended_employees
    from asoud_erp.services.request_access import company_access

    if not company_access(company, user):
        return False
    own = action == 'read' and employee and frappe.db.exists('Employee', {
        'name': employee, 'company': company, 'user_id': user, 'status': 'Active',
    }) and not ended_employees(company, [employee])
    return bool(own or has_grant(user, company, doctype, action))


def hr_subject_clause(user, doctype):
    """SQL membership (Employee names) for the same read boundary as hr_subject_access."""
    from asoud_erp.services.form_execution.exit import ended_employees
    from asoud_erp.services.request_access import company_access

    offices = [c for c in frappe.get_all('Company', pluck='name') if has_grant(user, c, doctype, 'read')]
    own = [row.name for row in frappe.get_all('Employee', filters={'user_id': user, 'status': 'Active'},
        fields=['name', 'company']) if company_access(row.company, user) and not ended_employees(row.company, [row.name])]
    office_sql = ','.join(frappe.db.escape(office) for office in offices) or 'NULL'
    own_sql = ','.join(frappe.db.escape(employee) for employee in own) or 'NULL'
    return f"SELECT name FROM `tabEmployee` WHERE company IN ({office_sql}) OR name IN ({own_sql})"


def action_assignment(user, company, *, lock=False):
    """Return only the unique, live account assignment. Ignore profile links."""
    from asoud_erp.services import action_permissions
    from asoud_erp.services.form_execution.exit import ended_employees
    from asoud_erp.services.office_permission_profiles import account_role

    if not user or not company or user in {'Guest', 'Administrator'} or not action_permissions.field_ready():
        return None
    # The left joins retain invalid rows for duplicate detection instead of
    # dropping them and accidentally selecting a second, apparently valid row.
    rows = frappe.db.sql(
        "select a.name, a.employee, a.native_role, a.action_permissions_json, "
        "u.enabled, u.user_type, e.company as employee_company, e.user_id, e.status, "
        "r.name as role_exists, r.disabled as role_disabled, s.office_saved "
        "from `tabASOUD Access Assignment` a "
        "left join `tabUser` u on u.name=a.user "
        "left join `tabEmployee` e on e.name=a.employee "
        "left join `tabRole` r on r.name=a.native_role "
        "left join `tabASOUD Company Setup` s on s.name=a.company "
        "where a.user=%s and a.company=%s limit 2" + (" for update" if lock else ""),
        (user, company), as_dict=True)
    if len(rows) != 1:
        return None
    row = rows[0]
    if (row.native_role != account_role(user, company) or not row.role_exists or row.role_disabled
            or not frappe.db.exists('Has Role', {'parenttype': 'User', 'parent': user, 'role': row.native_role})
            or not row.enabled or row.user_type != 'System User' or not row.office_saved
            or row.employee_company != company or row.user_id != user or row.status != 'Active'
            or ended_employees(company, [row.employee])):
        return None
    return row


def assigned_actions(user, company, *, lock=False):
    """One live assignment projection. None is reserved for designated admins."""
    from asoud_erp.services.action_permissions import assigned
    from asoud_erp.services.request_access import company_access
    from asoud_erp.services.system_admin import is_system_admin

    if not company_access(company, user):
        return set()
    if is_system_admin(user) and not getattr(frappe.local, 'asoud_personnel_representation', None):
        return None
    row = action_assignment(user, company, lock=lock)
    try:
        return set(assigned(row.action_permissions_json)) if row else set()
    except (TypeError, ValueError):
        frappe.logger('asoud.security').warning('Invalid action permission assignment: %s', row.name)
        return set()


def has_action_permission(user, company, action, *, lock=False):
    """This decision is not record ACL, eligibility, or permission to execute."""
    from asoud_erp.services.action_permissions import assigned, operational
    from asoud_erp.services.request_access import company_access
    from asoud_erp.services.system_admin import is_system_admin

    if not company_access(company, user) or not operational(company, action):
        return False
    if is_system_admin(user) and not getattr(frappe.local, 'asoud_personnel_representation', None):
        return True
    row = action_assignment(user, company, lock=lock)
    if not row:
        return False
    try:
        return action in assigned(row.action_permissions_json)
    except (TypeError, ValueError):
        frappe.logger('asoud.security').warning('Invalid action permission assignment: %s', row.name)
        return False


def _management_office(user):
    from asoud_erp.services.office_access import effective_roles
    from asoud_erp.services.request_access import company_access
    from asoud_erp.services.secretariat_routing import office_matches

    company = frappe.defaults.get_user_default('company', user=user)
    if (company and office_matches(company, user)
            and company_access(company, user)
            and frappe.db.get_value('ASOUD Company Setup', company, 'office_saved')
            and ('ASOUD Role Assigner' in effective_roles(user, company)
                 or has_action_permission(user, company, 'access.manage'))):
        return company
    return None


def access_record_permission(doc, user=None, ptype=None, permission_type=None, **kwargs):
    user = user or frappe.session.user
    # Frappe can populate Company before the native create check, earlier than
    # the Role Definition validator clears it for legacy technical roles.
    company = document_company(doc) if doc.doctype == 'ASOUD Role Definition' else doc.get('company')
    if user == 'Administrator' or not company:
        return None  # Original native policy for legacy technical definitions.
    if _management_office(user) != company:
        return False
    return permission(doc, user, ptype=ptype, permission_type=permission_type, **kwargs)


def _access_record_query(doctype, user):
    user = user or frappe.session.user
    if user == 'Administrator':
        return ''
    company = _management_office(user)
    field = f'`tab{doctype}`.company'
    condition = f"coalesce({field}, '') = ''"
    return f'({condition} OR {field} = {frappe.db.escape(company)})' if company else condition


def assignment_query(user=None):
    return _access_record_query('ASOUD Access Assignment', user)


def role_definition_query(user=None):
    return _access_record_query('ASOUD Role Definition', user)


def document_company(doc):
    if doc.doctype == 'ASOUD Role Definition' and not doc.get('template_key'):
        return None  # legacy technical role, not an office template
    if doc.doctype == 'ASOUD Access Assignment' and str(doc.get('native_role') or '').startswith('ASOUD-ACCESS-'):
        return None  # legacy technical assignment, awaiting explicit review
    if doc.doctype == 'Company':
        return doc.name
    if doc.doctype in WORKFLOW_LINKS:
        parent = doc.get('workflow_definition')
        return frappe.db.get_value(WORKFLOW_PARENT, parent, 'company') if parent else None
    if doc.doctype == 'Contract' and doc.get('party_type') == 'Employee':
        return frappe.db.get_value('Employee', doc.get('party_name'), 'company') if doc.get('party_name') else None
    if doc.meta.has_field('company'):
        return doc.get('company')
    if doc.meta.has_field('employee') and doc.get('employee'):
        return frappe.db.get_value('Employee', doc.employee, 'company')
    if doc.get('workflow_instance'):
        # The instance row has no company column; it is derived from its document or definition.
        from asoud_erp.services.request_link_values import workflow_company

        return workflow_company(doc.workflow_instance)
    return None


def _check_party_detail(doc, user):
    from asoud_erp.services.request_access import company_access

    if doc.get("linked_doctype") == "ASOUD Party Profile":
        owner = doc.get("linked_document")
        company = owner and frappe.db.get_value("ASOUD Party Profile", owner, "company")
        if (not company or not company_access(company, user)
                or not frappe.has_permission("ASOUD Party Profile", "read", doc=owner, user=user)):
            frappe.throw("اجازهٔ دسترسی به تفصیلی این شخص را ندارید.", frappe.PermissionError)


def _party_detail_query(user):
    from asoud_erp.services.request_access import _deny_shared_protected_list

    names = frappe.get_list("ASOUD Party Profile", pluck="name", limit_page_length=0, user=user) if frappe.has_permission(
        "ASOUD Party Profile", "read", user=user) else []
    allowed = ",".join(frappe.db.escape(name) for name in names) or "NULL"
    denied = ("(COALESCE(`tabASOUD Floating Detail`.`linked_doctype`, '') = 'ASOUD Party Profile' "
              "AND NOT EXISTS (SELECT 1 FROM `tabASOUD Party Profile` AS party_scope "
              "WHERE party_scope.name = `tabASOUD Floating Detail`.`linked_document` "
              f"AND party_scope.name IN ({allowed})))")
    _deny_shared_protected_list("ASOUD Floating Detail", user, denied)
    return f"NOT {denied}"


def permission(doc, user=None, ptype=None, permission_type=None, **kwargs):
    user = user or frappe.session.user
    if doc.doctype in {"Contact", "Address"} and user != "Administrator":
        from asoud_erp.services.party_related import native_permission

        native_permission(doc, user, ptype or permission_type or "read")
    if doc.doctype in {'ASOUD Security Audit', 'ASOUD API Request'}:
        from asoud_erp.services.security_record_access import permission as technical_permission

        # Run before tenant/native denials that Frappe may turn into a share check.
        technical_permission(doc, user=user)
    if user == 'Administrator':
        return None
    if doc.doctype == 'Salary Component' and (ptype or permission_type or 'read') not in {'read', 'select', 'print', 'report', 'export'}:
        from asoud_erp.services.system_admin import is_system_admin

        if not is_system_admin(user):
            return False
    if doc.doctype in PERSONNEL_TECHNICAL:
        frappe.throw(PERSONNEL_DENIED, frappe.PermissionError)
    if user == 'Guest' and doc.doctype not in PERSONNEL_SCOPE | PAYMENT_SCOPE:
        return None
    if doc.doctype == "ASOUD Floating Detail":
        _check_party_detail(doc, user)
    if doc.doctype in PAYMENT_SCOPE:
        from asoud_erp.services.native_bank_access import require_payment_scope

        require_payment_scope(doc, user)
    if doc.doctype == 'Company' and doc.is_new() and (ptype or permission_type) == 'create':
        return None  # native create permission still applies before ownership exists
    from asoud_erp.services.request_access import company_access

    action = ptype or permission_type or 'read'
    if action in {'write', 'delete', 'submit', 'cancel', 'amend'} and not doc.is_new():
        # Authorise the stored tenant as well as the proposed tenant. A caller
        # must not move a foreign row into his office in the submitted JSON.
        before = doc.get_doc_before_save() or frappe.get_doc(doc.doctype, doc.name)
        if doc.doctype == "ASOUD Floating Detail":
            _check_party_detail(before, user)
        if doc.doctype in PAYMENT_SCOPE:
            require_payment_scope(before, user)
        stored_company = document_company(before)
        if stored_company and not company_access(stored_company, user):
            return _scope_denied(doc.doctype)
        if (doc.doctype == 'Contract' and managed(user)
                and 'Employee' in {before.get('party_type'), doc.get('party_type')}
                and (before.get('party_type'), before.get('party_name'))
                != (doc.get('party_type'), doc.get('party_name'))):
            return False
        if (doc.doctype in WORKFLOW_LINKS and managed(user)
                and before.get('workflow_definition') != doc.get('workflow_definition')):
            frappe.throw('تغییر گردش کار مرجع مجاز نیست.', frappe.PermissionError)
    company = document_company(doc)
    if doc.doctype in WORKFLOW_LINKS and managed(user):
        parent_action = 'write' if action in {'create', 'write', 'delete'} else 'read'
        if (not company or not has_grant(user, company, WORKFLOW_PARENT, parent_action)
                or not has_grant(user, company, doc.doctype, 'read' if action == 'select' else action)):
            frappe.throw('مجوز دسترسی به این بخش از گردش کار را ندارید.', frappe.PermissionError)
        return None
    if doc.doctype == 'Contract' and doc.get('party_type') != 'Employee' and managed(user):
        # The office role may carry Contract for employee contracts only.
        frappe.throw('مجوز قرارداد پرسنلی به سایر قراردادها تسری ندارد.', frappe.PermissionError)
    if (doc.doctype == 'Contract' and doc.get('party_type') == 'Employee'
            and action in {'read', 'select'} and managed(user)):
        if not company or not hr_subject_access(company, doc.get('party_name'), 'Contract', user=user):
            frappe.throw('مجوز مشاهدهٔ قرارداد پرسنلی در این دفتر وجود ندارد.', frappe.PermissionError)
        return None
    if (company or doc.doctype in PERSONNEL_SCOPE) and not company_access(company, user):
        return _scope_denied(doc.doctype)
    if action in {'read', 'select', 'print', 'export', 'report'} and company and has_grant(user, company, doc.doctype, 'read'):
        from asoud_erp.services.security_audit import sensitive_document_read

        if user == frappe.session.user:
            sensitive_document_read(doc)
    if not managed(user) or not company:
        return None
    if doc.doctype == 'Account' and action in {'write', 'delete'} and not has_grant(user, company, 'Account', 'read'):
        # Ownership, a guessed id or DocShare is not a live operation referral.
        # Keep legacy assignments fail-closed until such a route is supported.
        frappe.throw('ویرایش یا حذف بدون مشاهده در این سند مسیر ارجاع معتبر ندارد.', frappe.PermissionError)
    if action == 'delete' and doc.doctype in PROTECTED_HR_DOCTYPES:
        return False
    if action == 'select':
        action = 'read'
    if doc.doctype == 'Company' and action == 'read':
        return None
    # Native personal Employee access remains personal, not HR authority.
    if doc.doctype == 'Employee' and doc.user_id == user and action == 'read':
        return None
    if doc.meta.has_field('employee') and doc.get('employee') and action in {'read', 'create', 'write'}:
        if frappe.db.get_value('Employee', doc.employee, 'user_id') == user:
            # Native self-service permissions still decide the permitted actions.
            return None
    # Workflow task/instance permissions remain owned by the existing runtime.
    if doc.doctype.startswith('ASOUD Workflow') and doc.doctype != 'ASOUD Workflow Definition':
        return None
    grant_doctype = "ASOUD Party Profile" if doc.doctype in DOSSIER_CATALOGS else doc.doctype
    grant_action = "write" if grant_doctype != doc.doctype and action == "create" else action
    return None if has_grant(user, company, grant_doctype, grant_action) else _scope_denied(doc.doctype)


def query(user=None, doctype=None):
    user = user or frappe.session.user
    if user == 'Administrator' or not doctype:
        return ''
    if doctype in {"Contact", "Address"}:
        from asoud_erp.services.party_related import native_query

        return native_query(doctype, user)
    if doctype in PERSONNEL_TECHNICAL:
        frappe.throw(PERSONNEL_DENIED, frappe.PermissionError)
    if user == 'Guest' and doctype not in PERSONNEL_SCOPE | PAYMENT_SCOPE:
        return ''
    if doctype in PERSONNEL_SCOPE | PAYMENT_SCOPE or doctype == "Salary Slip":
        from asoud_erp.services.native_bank_access import require_bank_filter_permissions

        require_bank_filter_permissions(doctype, user)
    if doctype == "ASOUD Floating Detail":
        return _party_detail_query(user)
    meta = frappe.get_meta(doctype)
    if doctype in WORKFLOW_LINKS and managed(user):
        from asoud_erp.services.request_access import _deny_shared_protected_list

        offices = [frappe.db.escape(c) for c in frappe.get_all('Company', pluck='name')
                   if has_grant(user, c, WORKFLOW_PARENT, 'read') and has_grant(user, c, doctype, 'read')]
        allowed = (f"`tab{doctype}`.`workflow_definition` IN (SELECT `name` FROM `tab{WORKFLOW_PARENT}` "
                   f"WHERE `company` IN ({','.join(offices)}))") if offices else '1=0'
        _deny_shared_protected_list(doctype, user, f'NOT COALESCE(({allowed}), 0)')
        return allowed
    if doctype == 'Contract' and managed(user):
        from asoud_erp.services.request_access import _deny_shared_protected_list

        denied = (f"(COALESCE(`tabContract`.`party_type`,'') <> 'Employee' OR "
                  f"COALESCE(`tabContract`.`party_name`,'') NOT IN ({hr_subject_clause(user, doctype)}))")
        _deny_shared_protected_list(doctype, user, denied)
        return f'NOT {denied}'
    linked_employee = doctype != 'Employee' and meta.has_field('employee')
    if doctype != 'Company' and not meta.has_field('company') and not linked_employee:
        return ''
    from asoud_erp.services.request_access import _deny_shared_protected_list, company_access

    companies = [name for name in frappe.get_all('Company', pluck='name') if company_access(name, user)]
    personal = doctype == 'Employee' or linked_employee
    if managed(user) and doctype != 'Company' and (doctype == 'ASOUD Workflow Definition' or not doctype.startswith('ASOUD Workflow')):
        grant_doctype = "ASOUD Party Profile" if doctype in DOSSIER_CATALOGS else doctype
        companies = [c for c in companies if has_grant(user, c, grant_doctype, 'read') or (
            personal and frappe.db.exists('Employee', {'company': c, 'user_id': user}))]
    if not companies:
        if doctype in PERSONNEL_SCOPE | PAYMENT_SCOPE:
            _deny_shared_protected_list(doctype, user, '1=1')
        return '1=0'
    if doctype in PERSONNEL_SCOPE | PAYMENT_SCOPE | {'Salary Slip', 'Salary Structure Assignment'}:
        from asoud_erp.services.security_audit import admin_read

        if all(has_grant(user, company, doctype, 'read') for company in companies):
            admin_read(doctype, user=user, category='personnel_or_financial')
    if linked_employee and not meta.has_field('company'):
        clauses = [f"(`company`={frappe.db.escape(c)}" + (
            ')' if not managed(user) or has_grant(user, c, doctype, 'read')
            else f" AND `user_id`={frappe.db.escape(user)})") for c in companies]
        return f"`tab{doctype}`.`employee` IN (SELECT `name` FROM `tabEmployee` WHERE " + ' OR '.join(clauses) + ')'
    field = 'name' if doctype == 'Company' else 'company'
    scope = f"`tab{doctype}`.`{field}` IN ({','.join(frappe.db.escape(c) for c in companies)})"
    if managed(user) and personal:
        personal_clause = (f"`user_id`={frappe.db.escape(user)}" if doctype == 'Employee' else
            f"`tab{doctype}`.`employee` IN (SELECT `name` FROM `tabEmployee` WHERE `user_id`={frappe.db.escape(user)})")
        clauses = [f"(`company`={frappe.db.escape(c)} AND " + (
            '1=1)' if has_grant(user, c, doctype, 'read') else personal_clause + ')')
            for c in companies]
        scope += ' AND (' + ' OR '.join(clauses) + ')'
    if doctype in PAYMENT_SCOPE:
        from asoud_erp.services.native_bank_access import payment_query_scope

        scope = payment_query_scope(doctype, user, companies, scope)
    if doctype in PERSONNEL_SCOPE | PAYMENT_SCOPE:
        _deny_shared_protected_list(doctype, user, f'NOT COALESCE(({scope}), 0)')
    return scope


def _service_write(doc, company, action):
    """Recognize private service storage only after the office and actor are known.

    No native document share is granted. On a normal Desk/API write these
    records still follow the native permission and controller restrictions.
    """
    if action not in {'create', 'write'} or not doc.flags.get('ignore_permissions'):
        return False
    from asoud_erp.services.request_access import company_access

    if not company_access(company):
        return False
    if doc.doctype == 'ASOUD Internal Communication':
        from asoud_erp.services.secretariat_letter_access import service_write

        return service_write(doc)
    if doc.doctype == 'ASOUD Secretariat Numbering Settings':
        from asoud_erp.services.secretariat_scope import current_office

        # The controller separately requires the exact numbering_write context.
        current_office(company, 'write', capability='numbering.configure')
        return True
    if doc.doctype == 'ASOUD Checkin Review':
        from asoud_erp.services.attendance_capture import receipt_write

        return receipt_write(doc)
    if doc.doctype == 'ASOUD Calendar Scope' and doc.flags.get('calendar_service'):
        return doc.get('user') == frappe.session.user
    from asoud_erp.services import business_permissions as business

    if doc.doctype == 'ASOUD Calendar Holiday' and doc.flags.get('calendar_service'):
        return business.allowed(company, 'calendar.holidays')
    if doc.doctype == 'ASOUD Form' and doc.flags.get('form_service'):
        from asoud_erp.services.hr_template_identity import design_permission, template_family

        family = template_family(company, doc.name, doc.get('module_key'))
        if family and action == 'create':
            # The service can install these built-in defaults on first issue.
            issue = 'salary.orders.issue' if family == 'salary' else f'hr.{family}.issue'
            if doc.flags.get('initial_hr_template') and not doc.get('active_revision') and business.allowed(company, issue):
                return True
        return business.allowed(company, design_permission(family) if family else 'forms.design')
    return False


def guard_write(doc, method=None):
    if doc.doctype == 'Salary Component':
        from asoud_erp.services.system_admin import is_system_admin

        if not is_system_admin():
            frappe.throw('تغییر اقلام مشترک حقوق نیازمند مجوز مدیر سامانه است.', frappe.PermissionError)
    if frappe.session.user in {'Administrator', 'Guest'} or not managed(frappe.session.user):
        return
    if doc.doctype in {'ASOUD Access Assignment', 'ASOUD Role Definition', 'ASOUD Security Audit'}:
        return
    before = doc.get_doc_before_save()
    company = document_company(doc)
    if doc.doctype in WORKFLOW_LINKS and not company:
        frappe.throw('دفتر گردش کار مرجع مشخص نیست.', frappe.PermissionError)
    if not company and doc.doctype != 'Contract':
        return
    if before and document_company(before) != company:
        frappe.throw('تغییر دفتر سند از مسیر ویرایش مجاز نیست.', frappe.PermissionError)
    if not company:
        return
    action = 'delete' if method == 'on_trash' else 'create' if doc.is_new() else 'write'
    if method == 'before_submit':
        action = 'submit'
    elif method == 'before_cancel':
        action = 'cancel'
    if _service_write(doc, company, action):
        return
    if doc.doctype == 'ASOUD Document Template':
        from asoud_erp.api.v1.document_templates import _managed_draft
        from asoud_erp.services import business_permissions as business

        business.require(company, 'documents.design')
        _managed_draft(company, doc)
        if before:
            _managed_draft(company, before)
    if (doc.doctype == 'ASOUD Form Entry' and action == 'create'
            and doc.flags.get('form_service') and doc.form and doc.revision):
        from asoud_erp.services.action_permissions import form_allowed
        from asoud_erp.services.request_access import company_access

        form = frappe.get_doc('ASOUD Form', doc.form)
        if (form.company == company and form.active_revision == doc.revision
                and not form.disabled and company_access(company)
                and form_allowed(form, 'submit')):
            # submit_form already validates schema, registration and native
            # target permissions. The private snapshot is not a native grant.
            return
    if permission(doc, ptype=action) is False:
        frappe.throw('مجوز این عملیات را در دفتر این سند ندارید.', frappe.PermissionError)
