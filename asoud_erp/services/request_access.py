import frappe

from asoud_erp.services import certificate_access
from asoud_erp.services import request_access_policy as policy


def company_access(company, user=None):
    user = user or frappe.session.user
    if user == "Guest" or not company:
        return False
    if not frappe.db.get_value('User', user, 'enabled'):
        return False
    from asoud_erp.services.system_admin import is_system_admin

    if is_system_admin(user):
        return True
    # Native creation records an explicit owner. This authorises the creator's
    # own office, not every office merely because he holds System Manager.
    if frappe.db.get_value('Company', company, 'owner') == user:
        return True
    conf = getattr(frappe, "conf", None) or {}
    if user == conf.get("asoud_workflow_service_user"):
        from asoud_erp.services.automatic_action_metadata import service_user

        # service_user() asks Frappe for native Company read permission, which runs the
        # office permission hook, which asks company_access() again. The nested ask is
        # answered from the native check alone; the outer call still decides.
        checking = frappe.flags.setdefault("asoud_service_company_check", set())
        if company in checking:
            return True
        checking.add(company)
        try:
            return service_user(company) == user
        except frappe.PermissionError:
            return False
        finally:
            checking.discard(company)
    roles = set(frappe.get_roles(user))
    # An account-only first HR lead has no Employee yet. Native Company User
    # Permission is its explicit scope, not membership in every company.
    if "HR Manager" in roles and frappe.db.exists("User Permission", {
        "user": user, "allow": "Company", "for_value": company, "apply_to_all_doctypes": 1
    }):
        return True
    from asoud_erp.services.office_access import office_roles
    if office_roles(user, company):
        return True
    if frappe.db.exists('User Permission', {'user': user, 'allow': 'Company', 'for_value': company,
            'apply_to_all_doctypes': 1}):
        return True
    # A manager (e.g. an HR Manager, who has no Company read right in a standard install) who is
    # an active employee of this very office belongs to it, exactly like any other employee.
    from asoud_erp.services.form_execution.exit import ended_employees

    employees = set(frappe.get_all('Employee', filters={'user_id': user, 'company': company, 'status': 'Active'},
        pluck='name'))
    return bool(employees - ended_employees(company, employees))


def admin_oversight(company, doctype, user=None):
    """Explicit site designation plus actual native read rights, without action authority."""
    from asoud_erp.services.system_admin import is_system_admin
    from asoud_erp.services.office_permission_scope import has_grant

    user = user or frappe.session.user
    return bool(is_system_admin(user) and not getattr(frappe.local, 'asoud_personnel_representation', None)
        and company_access(company, user) and has_grant(user, company, doctype, 'read'))


def require_company(company):
    if not company_access(company):
        frappe.throw("شما به اطلاعات این شرکت دسترسی ندارید.", frappe.PermissionError,
                     title="COMPANY_ACCESS_DENIED")


#: Activity actions that are a decision the user made on a task. Claiming a shared task,
#: being assigned, saving a draft, escalation and system actions are not decisions (PA-055 P5).
DECISION_ACTIONS = ("Approve", "Reject", "Return", "Complete", "Follow Up", "Blocked",
                    "Reassigned", "Resubmitted")


def _form_stage_of(doc):
    """The name of the request's own form stage (the user task right after Start), or None.

    Completing this stage is the requester submitting the request, not an assignee decision.
    Imported locally to avoid a circular import at module load (``workflow_request`` imports
    this module).
    """
    definition = doc.get("workflow_definition")
    if not definition:
        return None
    from asoud_erp.api.v1.workflow_request import form_stage_name

    return form_stage_name(definition)


#: Roles that read every run of their office through the raw document/REST layer. System
#: Manager is deliberately absent: it keeps FULL through the dedicated workflow API
#: (``request_level``/``instance_level`` without ``raw``), but raw REST must not be a way
#: around the masking for someone who is not part of the run.
RAW_PRIVILEGED_ROLES = frozenset({"HR Manager"})
PRIVILEGED_ROLES = frozenset({"System Manager", "HR Manager"})
#: Frappe hands a has_permission hook ``ptype``, which these hooks historically ignored: every
#: check (read, write, create) was answered by the read rule. Only the read checks use the
#: stricter raw rule; any other check keeps the earlier answer so writes stay as they were.
READ_ACTIONS = (None, "read", "select")


def effective_roles(user, company):
    from asoud_erp.services.office_permission_scope import managed, native_roles

    return set(native_roles(user, company) if managed(user) else frappe.get_roles(user))


def request_level(doc, user=None, raw=False):
    """The approved access level (FULL/MASKED/NONE) of ``user`` for this request (PA-055).

    The office boundary is enforced here, not only in ``request_permission``: a user without
    company access to the request's company is NONE, even if they are the owner or hold an
    Open task (the service-user path in ``request_permission`` is unchanged).
    """
    user = user or frappe.session.user
    if not company_access(doc.company, user):
        return policy.NONE
    if admin_oversight(doc.company, 'ASOUD Workflow Request', user):
        from asoud_erp.services.security_audit import admin_read

        admin_read(doc.doctype, doc.name, company=doc.company, user=user, category='workflow_request')
        return policy.FULL
    instance = doc.get("workflow_instance")
    # The requester's own submission (completing the request's form stage as the submitter)
    # is not an assignee decision (PA-055 P1 vs P3). Only that submission is excluded: a
    # decision on the same stage by another user still counts as acting. ``started_by`` is
    # the stable "who submitted" marker (``doc.owner`` can move, e.g. in the doctype test).
    form_stage = _form_stage_of(doc)
    started_by = frappe.db.get_value("ASOUD Workflow Instance", instance, "started_by") if instance else None

    def is_submission(stage):
        return policy.is_submission(user, started_by, stage, form_stage)

    task_rows = []
    if instance:
        task_rows = [{"status": row.status,
                      "acted": row.status == "Completed" and not is_submission(row.workflow_stage)}
                     for row in frappe.get_all("ASOUD Workflow Task",
                                               filters={"workflow_instance": instance,
                                                        "assigned_to": user},
                                               fields=["status", "workflow_stage"], limit_page_length=0)]
    # Acting = a decision activity the user made, except their own form submission (a mere
    # Claim of a shared task is not one either). Filtered in Python so a NULL stage (e.g. a
    # Reassigned row) is not dropped by a SQL ``!=`` comparison.
    acted = False
    if instance:
        activities = frappe.get_all("ASOUD Workflow Activity",
            filters={"workflow_instance": instance, "actor": user,
                     "action": ["in", list(DECISION_ACTIONS)]},
            fields=["workflow_stage"], limit_page_length=0)
        acted = any(not is_submission(row.workflow_stage) for row in activities)
    # company_access is already guaranteed above, so only the role matters here.
    roles = RAW_PRIVILEGED_ROLES if raw else PRIVILEGED_ROLES
    privileged = bool(roles.intersection(effective_roles(user, doc.company)))
    return policy.classify(doc.owner == user, privileged, task_rows, acted)



def notification_levels(requests, instances, entries, user, company):
    """Batch PA-055 for already source-office-scoped, ordinary notification targets.

    Complex source adapters and service accounts are handled by the single-record
    authority. This projection shares the pure classifier and effective role policy.
    """
    from collections import defaultdict

    from asoud_erp.services.workflow_submission_source import MANAGER_ROLES
    from asoud_erp.services.security_audit import admin_read

    if not company_access(company, user):
        return {}, {}
    roles = effective_roles(user, company)
    privileged = bool(PRIVILEGED_ROLES & roles)
    ids = set(instances) | {doc.workflow_instance for doc in requests.values() if doc.workflow_instance}
    tasks, activities = defaultdict(list), defaultdict(list)
    starters = {}
    if ids:
        starters = {row.name: row.started_by for row in frappe.get_all(
            "ASOUD Workflow Instance", filters={"name": ["in", list(ids)]},
            fields=["name", "started_by"], limit_page_length=0)}
        for row in frappe.get_all(TASK, filters={"workflow_instance": ["in", list(ids)], "assigned_to": user},
                                  fields=["workflow_instance", "status", "workflow_stage"], limit_page_length=0):
            tasks[row.workflow_instance].append(row)
        for row in frappe.get_all("ASOUD Workflow Activity", filters={"workflow_instance": ["in", list(ids)],
                "actor": user, "action": ["in", list(DECISION_ACTIONS)]},
                fields=["workflow_instance", "workflow_stage"], limit_page_length=0):
            activities[row.workflow_instance].append(row)

    oversight = {doctype: admin_oversight(company, doctype, user) for doctype in (
        "ASOUD Workflow Request", "ASOUD Workflow Instance", "ASOUD Form Entry")}
    form_stages = {}

    def classify(identity, run, manager=False, request=None):
        rows = tasks[run]
        # Only the submitter's own submission is excluded from decision history.
        # Most rows need no form-stage lookup at all; reuse by definition in this batch.
        form_stage = None
        starter = starters.get(run)
        if request and user == starter and identity != user and not manager and not any(
                row.status == "Open" for row in rows):
            key = request.workflow_definition
            if key not in form_stages:
                form_stages[key] = _form_stage_of(request)
            form_stage = form_stages[key]
        def submission(stage):
            return policy.is_submission(user, starter, stage, form_stage)
        return policy.classify(identity == user, manager,
            [{"status": row.status, "acted": row.status == "Completed" and not submission(row.workflow_stage)}
             for row in rows], any(not submission(row.workflow_stage) for row in activities[run]))

    request_result, instance_result = {}, {}
    for name, doc in requests.items():
        if doc.company != company:
            request_result[name] = policy.NONE
        elif oversight["ASOUD Workflow Request"]:
            admin_read("ASOUD Workflow Request", name, company=company, user=user, category="workflow_request")
            request_result[name] = policy.FULL
        else:
            request_result[name] = classify(doc.owner, doc.workflow_instance, privileged, request=doc)

    for name, instance in instances.items():
        if instance.reference_doctype == "ASOUD Workflow Request":
            instance_result[name] = request_result.get(instance.reference_name, policy.NONE)
        elif instance.reference_doctype == "ASOUD Form Entry":
            entry = entries.get(instance.reference_name)
            if not entry or entry.company != company:
                instance_result[name] = policy.NONE
            elif entry.reference_doctype and entry.reference_name:
                # The native referenced record has its own document ACL, not a bulk role check.
                continue
            elif oversight["ASOUD Form Entry"]:
                admin_read("ASOUD Form Entry", entry.name, company=company, user=user, category="submitted_form")
                instance_result[name] = policy.FULL
            else:
                level = classify(entry.owner, name)
                instance_result[name] = policy.MASKED if level == policy.NONE and MANAGER_ROLES & roles else level
        elif not instance.reference_doctype:
            if oversight["ASOUD Workflow Instance"]:
                admin_read("ASOUD Workflow Instance", name, company=company, user=user, category="workflow")
                instance_result[name] = policy.FULL
            else:
                instance_result[name] = classify(instance.started_by, name, privileged)
    return request_result, instance_result


def request_rest_permission(doc, user=None, permission_type=None, ptype=None):
    """The ``has_permission`` hook of a request: raw REST/document reads (no System Manager bypass)."""
    return request_permission(doc, user, permission_type, raw=(permission_type or ptype) in READ_ACTIONS)


def request_permission(doc, user=None, permission_type=None, raw=False):
    user = user or frappe.session.user
    conf = getattr(frappe, "conf", None) or {}
    if user == conf.get("asoud_workflow_service_user"):
        # Returning None delegates to ordinary DocType permissions; it does not
        # grant write/read itself. Admin must explicitly grant the required role.
        return None if company_access(doc.company, user) else False
    if permission_type not in (None, "read", "select"):
        return False
    if not company_access(doc.company, user):
        return False
    # Raw document read (REST / frappe.get_doc) is granted only at FULL: the owner, a
    # privileged manager with company access, or the current assignee. A previous assignee
    # who acted (MASKED) reads through the masked whitelisted APIs, not the raw document.
    return request_level(doc, user, raw=raw) == policy.FULL


def request_query(user=None):
    user = user or frappe.session.user
    if user == "Guest":
        return "1=0"
    companies = frappe.get_all("Company", pluck="name")
    allowed = [company for company in companies if company_access(company, user)]
    if not allowed:
        return "1=0"
    allowed_sql = ",".join(frappe.db.escape(company) for company in allowed)
    if all(admin_oversight(company, 'ASOUD Workflow Request', user) for company in allowed):
        from asoud_erp.services.security_audit import admin_read

        admin_read('ASOUD Workflow Request', user=user, category='workflow_request')
        return "`tabASOUD Workflow Request`.`company` IN (" + allowed_sql + ")"
    privileged = [company for company in allowed
                  if RAW_PRIVILEGED_ROLES.intersection(effective_roles(user, company))]
    privileged_sql = ",".join(frappe.db.escape(company) for company in privileged) or "''"
    # FULL only (PA-055): the owner, the current assignee (a task still Open for them), or a
    # privileged manager. A previous assignee who acted (MASKED) is excluded from the raw
    # list so a raw REST list cannot hand them unmasked values; they read through the masked
    # whitelisted APIs.
    return ("((`tabASOUD Workflow Request`.`owner` = " + frappe.db.escape(user)
        + " OR `tabASOUD Workflow Request`.`workflow_instance` IN (SELECT `workflow_instance`"
        " FROM `tabASOUD Workflow Task` WHERE `assigned_to` = " + frappe.db.escape(user)
        + " AND `status` = 'Open'))"
        + " AND `tabASOUD Workflow Request`.`company` IN (" + allowed_sql + ")"
        + " OR `tabASOUD Workflow Request`.`company` IN (" + privileged_sql + "))")


TASK = 'ASOUD Workflow Task'
DENIED = 'دسترسی به این رکورد مجاز نیست.'


def _guarded_task(task):
    from asoud_erp.services.workflow_secretariat_members import marked_instance

    return bool(task.get('workflow_instance') and marked_instance(
        frappe.get_doc('ASOUD Workflow Instance', task.workflow_instance)))


def guarded_file_denied(doc, user=None, permission_type='read'):
    """Resolve every protected parent of a private storage path, not just its selected File row."""
    from asoud_erp.services.workflow_secretariat_members import read_denied

    user = user or frappe.session.user
    tasks = set()
    if doc.attached_to_doctype == TASK:
        if not doc.attached_to_name:
            return True
        tasks.add(doc.attached_to_name)
    if doc.is_private and doc.file_url:
        tasks.update(frappe.get_all('File', filters={
            'file_url': doc.file_url, 'is_private': 1, 'attached_to_doctype': TASK,
        }, pluck='attached_to_name', limit_page_length=0))
    for name in tasks:
        if not name or not frappe.db.exists(TASK, name):
            return True
        task = frappe.get_doc(TASK, name)
        if not task.get('workflow_instance') or not frappe.db.exists('ASOUD Workflow Instance', task.workflow_instance):
            return True
        if read_denied(task, user, permission_type):
            return True
    return False


def file_document_permission(doc, user=None, permission_type=None, ptype=None):
    # A Boolean denial alone lets native Frappe try DocShare again.
    action = permission_type or ptype
    if action in (None, 'read', 'select') and (guarded_file_denied(doc, user, action) or hr_file_denied(doc, user)):
        frappe.throw(DENIED, frappe.PermissionError)
    return file_permission(doc, user, permission_type, ptype=ptype)


def hr_file_denied(doc, user=None):
    from asoud_erp.services.office_permission_scope import hr_subject_access, managed

    user = user or frappe.session.user
    # Party Profile has accounting readers who are not authorized personnel
    # readers. Serve these portraits only through personnel.get_record.
    from asoud_erp.services.system_admin import is_system_admin

    if not is_system_admin(user) or getattr(frappe.local, 'asoud_personnel_representation', None):
        from asoud_erp.services.personnel_contract import PARTY_PORTRAIT_FIELD

        if (doc.attached_to_doctype == 'ASOUD Party Profile'
                and doc.get('attached_to_field') == PARTY_PORTRAIT_FIELD):
            return True
        if doc.is_private and doc.file_url and frappe.db.exists('File', {
                'file_url': doc.file_url, 'is_private': 1, 'attached_to_doctype': 'ASOUD Party Profile',
                'attached_to_field': PARTY_PORTRAIT_FIELD}):
            return True
    if user == 'Administrator':
        return False
    # Only an Employee attachment, or a private path that may alias one, can be financial.
    if doc.attached_to_doctype == 'Employee' or (doc.is_private and doc.file_url):
        from asoud_erp.services.personnel_documents import file_denied

        if file_denied(doc, user):
            return True
    if not managed(user):
        return False
    parents = {(doc.attached_to_doctype, doc.attached_to_name, doc.get('attached_to_field'))}
    if doc.is_private and doc.file_url:
        parents.update((row.attached_to_doctype, row.attached_to_name, row.attached_to_field) for row in frappe.get_all(
            'File', filters={'file_url': doc.file_url, 'is_private': 1,
                            'attached_to_doctype': ['in', ['Employee', 'Contract']]},
            fields=['attached_to_doctype', 'attached_to_name', 'attached_to_field'], limit_page_length=0))
    for kind, name, field in parents:
        if kind == 'Employee' and field != 'image':
            employee, resource = name, 'ASOUD Personnel Record'
        elif kind == 'Contract' and name:
            party = frappe.db.get_value('Contract', name, ['party_type', 'party_name'], as_dict=True)
            if not party or party.party_type != 'Employee':
                continue
            employee, resource = party.party_name, 'Contract'
        else:
            continue
        company = frappe.db.get_value('Employee', employee, 'company') if employee else None
        if not company or not hr_subject_access(company, employee, resource, user=user):
            return True
    return False


def file_permission(doc, user=None, permission_type=None, ptype=None):
    from asoud_erp.services.communication_access import file_access
    from asoud_erp.services.directive_access import file_permission as directive_file_permission
    result = file_access(doc, user, permission_type)
    if result is not None:
        return result
    result = directive_file_permission(doc, user, permission_type)
    if result is not None:
        return result
    if doc.attached_to_doctype == "ASOUD Form Entry" and doc.attached_to_name:
        return form_entry_file_permission(doc.attached_to_name, user, permission_type)
    if doc.attached_to_doctype == "ASOUD Workflow Task" and doc.attached_to_name:
        task = frappe.get_doc("ASOUD Workflow Task", doc.attached_to_name)
        entry = frappe.db.get_value("ASOUD Workflow Instance", task.workflow_instance, ["reference_doctype", "reference_name"],
                                    as_dict=True)
        if entry and entry.reference_doctype == "ASOUD Form Entry" and entry.reference_name:
            return form_entry_file_permission(entry.reference_name, user, permission_type, task)
        return workflow_record_permission(task, user=user, permission_type=permission_type, ptype=ptype)
    if doc.attached_to_doctype == "ASOUD Workflow Request":
        if not doc.is_private or not doc.attached_to_name:
            return False
        request = frappe.get_doc(doc.attached_to_doctype, doc.attached_to_name)
        allowed = request_rest_permission(request, user=user, permission_type=permission_type, ptype=ptype)
        if allowed and doc.get("attached_to_field") == certificate_access.FIELD:
            return certificate_permission(request, user)
        return allowed
    return None


def form_entry_file_permission(entry_name, user=None, permission_type=None, task=None) -> bool:
    """A private file of a submitted form entry or of a task in its run.

    Only the submitter, and the assignee of the task the file is attached to, may read it.
    The manager roles that open the submission in the inbox (Accounts Manager and the like)
    get the masked workflow views, not the private files, exactly as they cannot read the
    entry's own document through REST.
    """
    user = user or frappe.session.user
    entry = frappe.db.get_value("ASOUD Form Entry", entry_name, ["owner", "company"], as_dict=True)
    if not entry or not company_access(entry.company, user):
        return False
    if entry.owner == user:
        return True
    return bool(task is not None and task.assigned_to == user and task.status == "Open"
                and permission_type in (None, "read", "select"))


FORM_ENTRY = "ASOUD Form Entry"


def form_entry_permission(doc, user=None, permission_type=None, ptype=None):
    """Raw read of a submitted form entry: its own owner, inside an allowed office.

    A denied read/select is a guarded hard deny (throw), so the native DocShare fallback
    cannot widen it. Allow returns None so Frappe's native grants still decide the owner;
    non-read checks and Administrator are untouched.
    """
    action = permission_type or ptype
    if action not in READ_ACTIONS:
        return None
    user = user or frappe.session.user
    if user == "Administrator":
        return None
    if admin_oversight(doc.company, FORM_ENTRY, user):
        from asoud_erp.services.security_audit import admin_read

        admin_read(FORM_ENTRY, doc.name, company=doc.company, user=user, category='submitted_form')
        return None
    if doc.owner == user and company_access(doc.company, user):
        return None
    frappe.throw(DENIED, frappe.PermissionError)


def form_entry_query(user=None):
    """Raw list scope: the user's own entries inside the offices they may access."""
    user = user or frappe.session.user
    if user == "Administrator":
        return ""
    if user == "Guest":
        return "1=0"
    allowed = [company for company in frappe.get_all("Company", pluck="name") if company_access(company, user)]
    actor = frappe.db.escape(user)
    offices = ",".join(frappe.db.escape(company) for company in allowed) or "''"
    if allowed and all(admin_oversight(company, FORM_ENTRY, user) for company in allowed):
        from asoud_erp.services.security_audit import admin_read

        admin_read(FORM_ENTRY, user=user, category='submitted_form')
        return f"`tab{FORM_ENTRY}`.`company` IN ({offices})"
    # The share guard uses the same escaped scope as the filter: a share of one's own
    # in-scope entry stays allowed, a share of a foreign row or another office fails closed.
    _deny_shared_protected_list(FORM_ENTRY, user, (
        f"(COALESCE(`tab{FORM_ENTRY}`.`owner`, '') <> {actor}"
        f" OR COALESCE(`tab{FORM_ENTRY}`.`company`, '') NOT IN ({offices}))"))
    if not allowed:
        return "1=0"
    return (f"`tab{FORM_ENTRY}`.`owner` = {actor}"
            f" AND `tab{FORM_ENTRY}`.`company` IN ({offices})")


def certificate_permission(request, user=None) -> bool:
    """The issued employment certificate: the requester, HR Managers and System Managers only."""
    user = user or frappe.session.user
    return certificate_access.can_download(
        user=user, roles=frappe.get_roles(user), owner=request.owner,
        company_ok=company_access(request.company, user))



def file_query(user=None):
    from asoud_erp.services.communication_access import file_query as ordinary_file_query
    from asoud_erp.services.directive_access import file_clause
    user = user or frappe.session.user
    protected = _guarded_file_sql('`tabFile`')
    _deny_shared_protected_list('File', user, protected)
    hr_denied = _hr_file_sql(user)
    if hr_denied:
        _deny_shared_protected_list('File', user, hr_denied)
    financial = _financial_file_sql(user)
    if financial:
        _deny_shared_protected_list('File', user, financial)
    manager = bool(certificate_access.MANAGER_ROLES & set(frappe.get_roles(user)))
    certificate = "" if manager else (
        " AND (COALESCE(`tabFile`.`attached_to_doctype`, '') != 'ASOUD Workflow Request'"
        " OR COALESCE(`tabFile`.`attached_to_field`, '') != '" + certificate_access.FIELD + "'"
        " OR `tabFile`.`attached_to_name` IN (SELECT `name` FROM `tabASOUD Workflow Request` WHERE `owner` = "
        + frappe.db.escape(user) + "))")
    return ("(COALESCE(`tabFile`.`attached_to_doctype`, '') != 'ASOUD Workflow Request'"
            " OR `tabFile`.`attached_to_name` IN (SELECT `name` FROM `tabASOUD Workflow Request` WHERE "
            + request_query(user) + ")) AND (" + file_clause(user) + ")" + certificate
            + " AND " + ordinary_file_query(user)
            + " AND NOT " + protected + (" AND NOT " + hr_denied if hr_denied else "")
            + (" AND NOT " + financial if financial else ""))


def _financial_file_sql(user):
    """The list-query form of ``personnel_documents.file_denied``."""
    from asoud_erp.services.personnel_documents import FINANCIAL, _record_files, can_see_financial

    if user == 'Administrator':
        return ''
    records = frappe.get_all('ASOUD Personnel Record', filters={'kind': 'document', 'document_category': FINANCIAL},
                             fields=['company', 'native_name', 'versions_json'], limit_page_length=0)
    closed = {company for company in {row.company for row in records} if not can_see_financial(company, user)}
    names = set().union(*(_record_files(row) for row in records if row.company in closed))
    if not names:
        return ''
    listed = ','.join(frappe.db.escape(name) for name in sorted(names))
    return (f"((COALESCE(`tabFile`.attached_to_doctype,'')='Employee' AND `tabFile`.name IN ({listed}))"
            f" OR (COALESCE(`tabFile`.is_private,0)=1 AND COALESCE(`tabFile`.file_url,'') IN"
            f" (SELECT f.file_url FROM `tabFile` f WHERE f.is_private=1 AND COALESCE(f.file_url,'')<>''"
            f" AND f.attached_to_doctype='Employee' AND f.name IN ({listed}))))")


def _hr_file_sql(user):
    from asoud_erp.services.office_permission_scope import hr_subject_clause, managed
    from asoud_erp.services.personnel_contract import PARTY_PORTRAIT_FIELD

    if user == 'Administrator':
        return ''
    scoped = user != 'Guest' and managed(user)
    staff = hr_subject_clause(user, 'ASOUD Personnel Record') if scoped else None
    contracts = hr_subject_clause(user, 'Contract') if scoped else None

    def denied(alias):
        portrait = (f"(COALESCE({alias}.attached_to_doctype,'')='ASOUD Party Profile'"
                    f" AND COALESCE({alias}.attached_to_field,'')='{PARTY_PORTRAIT_FIELD}')")
        if not scoped:
            return portrait
        return (f"({portrait} OR (COALESCE({alias}.attached_to_doctype,'')='Employee'"
                f" AND COALESCE({alias}.attached_to_field,'')<>'image'"
                f" AND COALESCE({alias}.attached_to_name,'') NOT IN ({staff}))"
                f" OR (COALESCE({alias}.attached_to_doctype,'')='Contract' AND EXISTS ("
                f"SELECT 1 FROM `tabContract` c WHERE c.name={alias}.attached_to_name AND c.party_type='Employee'"
                f" AND COALESCE(c.party_name,'') NOT IN ({contracts}))))")

    return (f"({denied('`tabFile`')} OR (COALESCE(`tabFile`.is_private,0)=1"
            f" AND COALESCE(`tabFile`.file_url,'') IN (SELECT f.file_url FROM `tabFile` f"
            f" WHERE f.is_private=1 AND COALESCE(f.file_url,'')<>'' AND {denied('f')})))")


def _guarded_task_sql(table):
    from asoud_erp.services.workflow_secretariat_members import guarded_instance_clause

    return (f"COALESCE({table}.workflow_instance,'') IN (SELECT name FROM `tabASOUD Workflow Instance`"
            f" WHERE NOT ({guarded_instance_clause()}))")


def _guarded_file_sql(table):
    def task_file(alias):
        return (f"(COALESCE({alias}.attached_to_doctype,'')='{TASK}' AND "
                f"NOT EXISTS (SELECT 1 FROM `tab{TASK}` t JOIN `tabASOUD Workflow Instance` i"
                f" ON i.name=t.workflow_instance WHERE t.name={alias}.attached_to_name"
                f" AND NOT ({_guarded_task_sql('t')})))")

    return (f"({task_file(table)} OR (COALESCE({table}.is_private,0)=1"
            f" AND COALESCE({table}.file_url,'') IN (SELECT f.file_url FROM `tabFile` f"
            f" WHERE f.is_private=1 AND COALESCE(f.file_url,'')!='' AND {task_file('f')})))")


def _deny_shared_protected_list(doctype, user, protected):
    # Native DatabaseQuery can OR DocShare with its permission filters. Deny
    # the affected native list, but only for principals with a protected share.
    if frappe.db.sql(
        f"SELECT 1 FROM `tabDocShare` s JOIN `tab{doctype}` ON `tab{doctype}`.name=s.share_name"
        f" WHERE s.share_doctype=%s AND (s.user=%s OR s.everyone=1) AND {protected} LIMIT 1",
        (doctype, user),
    ):
        frappe.throw(DENIED, frappe.PermissionError)



def _workflow_read_base(doc, user, permission_type, raw=False, *, for_creation=False):
    """The shared task/instance/activity read rule (PA-055).

    Returns ``(decision, request)`` where ``decision`` is the answer for non-request
    instances (a bool, or None to delegate to native permissions) and ``request`` is the
    request doc when the instance references one (else None).
    """
    from asoud_erp.services.directive_access import workflow_permission
    from asoud_erp.services.secretariat_letter_access import workflow_permission as letter_permission
    from asoud_erp.services.workflow_secretariat_members import read_denied

    if doc.get('workflow_instance') or doc.doctype == 'ASOUD Workflow Instance':
        if read_denied(doc, user, permission_type):
            return False, None

    result = workflow_permission(doc, user, permission_type)
    if result is not None:
        return result, None
    result = letter_permission(doc, user, raw=raw, for_creation=for_creation)
    if result is not None:
        return result, None
    instance = doc if doc.doctype == "ASOUD Workflow Instance" else frappe.get_doc(
        "ASOUD Workflow Instance", doc.workflow_instance)
    if instance.reference_doctype == 'ASOUD Form Entry':
        from asoud_erp.services.workflow_submission_source import instance_permission

        return instance_permission(instance, user, permission_type, raw=raw), None
    if instance.reference_doctype and instance.reference_doctype not in (
            "ASOUD Workflow Request", "ASOUD Form Entry"):
        # A standard ERPNext reference document (e.g. Purchase Order): the user must be able
        # to read the document, and the run then follows the same PA-055 level as a manual
        # run (reading the document alone shows no task content).
        if not instance.reference_name:
            return False, None
        if not frappe.has_permission(instance.reference_doctype, "read", instance.reference_name, user=user):
            return False, None
        return None, None
    if instance.reference_doctype != "ASOUD Workflow Request":
        return None, None
    return None, frappe.get_doc("ASOUD Workflow Request", instance.reference_name)


def instance_company(instance):
    """The office of a workflow instance: the company of its definition."""
    return frappe.db.get_value("ASOUD Workflow Definition", instance.workflow_definition, "company")


POLICY_REFERENCES = ("ASOUD Workflow Request", "ASOUD Form Entry", "ASOUD Internal Communication")


def unlinked(instance) -> bool:
    """Whether ``instance`` has no request, form entry or communication behind it.

    A run started by hand and a run started from a standard document both follow
    ``instance_level``.
    """
    return instance.get("reference_doctype") not in POLICY_REFERENCES


def instance_level(instance, user=None, raw=False):
    """The PA-055 level (FULL/MASKED/NONE) of ``user`` for a manually started instance.

    The same rule as ``request_level``: the starter, a privileged manager of the office and
    the holder of an Open task are FULL; a user who decided on a task is MASKED; anyone
    else is NONE, including a user whose task was Cancelled without a decision. A workflow
    manager role (Accounts Manager) alone grants nothing.
    """
    user = user or frappe.session.user
    if not company_access(instance_company(instance), user):
        return policy.NONE
    if admin_oversight(instance_company(instance), 'ASOUD Workflow Instance', user):
        from asoud_erp.services.security_audit import admin_read

        admin_read(instance.doctype, instance.name, company=instance_company(instance), user=user, category='workflow')
        return policy.FULL
    task_rows = [{"status": row.status, "acted": row.status == "Completed"}
                 for row in frappe.get_all(TASK, filters={"workflow_instance": instance.name, "assigned_to": user},
                                           fields=["status"], limit_page_length=0)]
    acted = bool(frappe.db.exists("ASOUD Workflow Activity", {
        "workflow_instance": instance.name, "actor": user, "action": ["in", list(DECISION_ACTIONS)]}))
    roles = RAW_PRIVILEGED_ROLES if raw else PRIVILEGED_ROLES
    privileged = bool(roles.intersection(effective_roles(user, instance_company(instance))))
    return policy.classify(instance.started_by == user, privileged, task_rows, acted)


def _unlinked_instance_of(doc):
    instance = doc if doc.doctype == "ASOUD Workflow Instance" else frappe.get_doc(
        "ASOUD Workflow Instance", doc.workflow_instance)
    return instance if unlinked(instance) else None


def _unlinked_permission(instance, user, permission_type, levels, raw=False):
    conf = getattr(frappe, "conf", None) or {}
    if user == conf.get("asoud_workflow_service_user"):
        return None if company_access(instance_company(instance), user) else False
    if permission_type not in (None, "read", "select"):
        return False
    return instance_level(instance, user, raw=raw) in levels


def workflow_read_allowed(doc, user=None, permission_type=None, *, for_creation=False):
    """Whether the masked whitelisted endpoints may show a task/instance/activity (PA-055).

    For a request instance this is FULL or MASKED: a previous assignee who acted (MASKED)
    reads their own task and the instance's history with confidential values masked. NONE is
    denied. This is the gate for the whitelisted runtime endpoints, which mask the output; it
    is deliberately looser than ``workflow_record_permission`` (the raw REST ``has_permission``
    hook), which stays FULL-only so a MASKED viewer cannot read the form task's response_json
    or the request's values_json through REST.
    """
    user = user or frappe.session.user
    decision, request = _workflow_read_base(doc, user, permission_type, for_creation=for_creation)
    if request is None:
        manual = _unlinked_instance_of(doc) if decision is None else None
        if manual is None:
            return decision
        return _unlinked_permission(manual, user, permission_type, (policy.FULL, policy.MASKED))
    conf = getattr(frappe, "conf", None) or {}
    if user == conf.get("asoud_workflow_service_user"):
        return None if company_access(request.company, user) else False
    if permission_type not in (None, "read", "select"):
        return False
    return request_level(request, user) in (policy.FULL, policy.MASKED)


def workflow_record_permission(doc, user=None, permission_type=None, ptype=None):
    """Raw REST ``has_permission`` for a task/instance/activity (PA-055).

    For a request instance this is FULL-only: a MASKED viewer must not read the form task's
    response_json or the request's values_json through REST. A MASKED previous assignee reads
    their own task and the instance's history through the masked whitelisted endpoints, which
    use ``workflow_read_allowed`` (via ``_assert_generic_access``), not this hook.
    """
    user = user or frappe.session.user
    reading = (permission_type or ptype) in READ_ACTIONS
    if not reading:
        # Runtime actions already use their validated service transactions. Native
        # raw writes must never turn a broad role into task approval authority.
        return False
    decision, request = _workflow_read_base(doc, user, permission_type, raw=reading)
    if request is None:
        # A manual instance follows the same FULL-only raw rule; before PA-055 reached it,
        # None handed the read to the doctype role (Accounts User/Manager read every task).
        manual = _unlinked_instance_of(doc) if decision is None else None
        if manual is None:
            return decision
        return _unlinked_permission(manual, user, permission_type, (policy.FULL,), raw=reading)
    return request_permission(request, user=user, permission_type=permission_type, raw=reading)


def _form_entry_instance(doc):
    """The instance behind a task/activity/instance doc, when it runs a Form Entry run."""
    if doc.doctype == "ASOUD Workflow Instance":
        instance = doc
    else:
        instance = frappe.db.get_value("ASOUD Workflow Instance", doc.get("workflow_instance"),
                                       ["name", "reference_doctype", "reference_name"], as_dict=True)
    return instance if instance and instance.reference_doctype == FORM_ENTRY else None


def workflow_document_permission(doc, user=None, permission_type=None, ptype=None):
    """``workflow_record_permission`` with a hard deny for a Form Entry-linked run.

    A False decision on such a document must throw, because a bare False lets the native
    Frappe fallback try DocShare again. It never adds read rights: allow stays whatever
    the existing predicate answers.
    """
    action = permission_type or ptype
    allowed = workflow_record_permission(doc, user, permission_type, ptype=ptype)
    if allowed is False and action in READ_ACTIONS and _form_entry_instance(doc) is not None:
        frappe.throw(DENIED, frappe.PermissionError)
    return allowed


def task_document_permission(doc, user=None, permission_type=None, ptype=None):
    allowed = workflow_record_permission(doc, user, permission_type, ptype=ptype)
    if (allowed is False and (permission_type or ptype) in (None, 'read', 'select')
            and (_guarded_task(doc) or _form_entry_instance(doc) is not None)):
        frappe.throw(DENIED, frappe.PermissionError)
    return allowed


def _instance_scope(user):
    """The raw instance scope, shared with the share guard so the guard cannot recurse."""
    from asoud_erp.services.directive_access import instance_clause
    from asoud_erp.services.secretariat_letter_access import workflow_clause
    from asoud_erp.services.workflow_secretariat_members import guarded_instance_clause
    from asoud_erp.services.workflow_submission_source import instance_clause as submitted_clause
    reference = "COALESCE(`tabASOUD Workflow Instance`.`reference_doctype`, '')"
    return ("((" + reference + " = 'ASOUD Workflow Request'"
        " AND `tabASOUD Workflow Instance`.`reference_name` IN (SELECT `name` FROM `tabASOUD Workflow Request` WHERE "
        + request_query(user) + ")) OR " + reference + " IN ('ASOUD Form Entry', 'ASOUD Internal Communication')"
        " OR (" + reference + " NOT IN ('ASOUD Workflow Request', 'ASOUD Form Entry', 'ASOUD Internal Communication')"
        " AND " + unlinked_instance_query(user) + ")) AND (" + instance_clause(user) + ") AND ("
        + submitted_clause(user) + ") AND (" + guarded_instance_clause() + ") AND (" + workflow_clause(user) + ")")


def _shared_form_entry_rows_outside_scope(user, doctype):
    """DocShare on a Form Entry-linked Instance/Task/Activity row outside the raw scope.

    Only rows whose instance runs a Form Entry are checked, against the same instance
    scope the raw list uses, so a legitimate share of an in-scope row is never denied.
    ``s`` is the ``tabDocShare`` alias, so the instance id comes from the joined document
    table (``name`` for Instance, ``workflow_instance`` for Task/Activity).
    """
    instance_id = (f"`tab{doctype}`.`name`" if doctype == "ASOUD Workflow Instance"
                   else f"`tab{doctype}`.`workflow_instance`")
    linked = (f"{instance_id} IN (SELECT `name` FROM `tabASOUD Workflow Instance`"
              f" WHERE `reference_doctype` = '{FORM_ENTRY}')")
    outside = (f"{instance_id} NOT IN (SELECT `name` FROM `tabASOUD Workflow Instance`"
               " WHERE " + _instance_scope(user) + ")")
    return f"({linked} AND {outside})"


def _deny_shared_form_entry_list(doctype, user):
    _deny_shared_protected_list(doctype, user, _shared_form_entry_rows_outside_scope(user, doctype))


def instance_query(user=None):
    return _instance_scope(user)


def workflow_instance_list_query(user=None):
    """The raw Instance list scope, with the Form Entry share guard (hook entry point)."""
    user = user or frappe.session.user
    if user == "Administrator":
        return ""
    _deny_shared_form_entry_list("ASOUD Workflow Instance", user)
    return _instance_scope(user)


def unlinked_instance_query(user=None):
    """The raw-list scope of an instance without a request, form entry or directive (PA-055).

    FULL only, like ``request_query``: the starter, the holder of an Open task, or a
    privileged manager, always inside an office the user may access. It only narrows the
    list; the ``has_permission`` hook stays the authority for a single document.
    """
    user = user or frappe.session.user
    if user == "Guest":
        return "1=0"
    allowed = [company for company in frappe.get_all("Company", pluck="name") if company_access(company, user)]
    if not allowed:
        return "1=0"
    office = ("`tabASOUD Workflow Instance`.`workflow_definition` IN (SELECT `name` FROM "
              "`tabASOUD Workflow Definition` WHERE `company` IN ("
              + ",".join(frappe.db.escape(company) for company in allowed) + "))")
    if allowed and all(admin_oversight(company, 'ASOUD Workflow Instance', user) for company in allowed):
        from asoud_erp.services.security_audit import admin_read

        admin_read('ASOUD Workflow Instance', user=user, category='workflow')
        return office
    privileged = [company for company in allowed
                  if RAW_PRIVILEGED_ROLES.intersection(effective_roles(user, company))]
    privileged_sql = ",".join(frappe.db.escape(company) for company in privileged) or "''"
    actor = frappe.db.escape(user)
    return ("(`tabASOUD Workflow Instance`.`started_by` = " + actor
            + " OR `tabASOUD Workflow Instance`.`name` IN (SELECT `workflow_instance` FROM "
            "`tabASOUD Workflow Task` WHERE `assigned_to` = " + actor + " AND `status` = 'Open')"
            + " OR `tabASOUD Workflow Instance`.`workflow_definition` IN "
            "(SELECT name FROM `tabASOUD Workflow Definition` WHERE company IN (" + privileged_sql + "))) AND " + office)


def task_query(user=None):
    from asoud_erp.services.directive_access import task_clause
    user = user or frappe.session.user
    _deny_shared_protected_list(TASK, user, _guarded_task_sql(f'`tab{TASK}`'))
    _deny_shared_form_entry_list(TASK, user)
    return "`tabASOUD Workflow Task`.`workflow_instance` IN (SELECT `name` FROM `tabASOUD Workflow Instance` WHERE " + instance_query(user) + ") AND (" + task_clause(user) + ")"


def activity_query(user=None):
    user = user or frappe.session.user
    _deny_shared_form_entry_list("ASOUD Workflow Activity", user)
    return ("`tabASOUD Workflow Activity`.`workflow_instance` IN (SELECT `name` FROM `tabASOUD Workflow Instance` WHERE " + instance_query(user) + ") AND ("
        "`tabASOUD Workflow Activity`.workflow_instance NOT IN (SELECT workflow_instance FROM `tabASOUD Internal Communication` WHERE communication_type='Directive' AND workflow_instance IS NOT NULL) OR "
        "`tabASOUD Workflow Activity`.actor=" + frappe.db.escape(user) + " OR "
        "`tabASOUD Workflow Activity`.workflow_instance IN (SELECT workflow_instance FROM `tabASOUD Internal Communication` WHERE sender=" + frappe.db.escape(user) + "))")
