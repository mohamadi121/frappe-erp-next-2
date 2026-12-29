"""Site preparation for the Playwright end-to-end suite.

Run through the bench environment Python:

    ~/frappe-dev/bench/env/bin/python e2e/support/py/site_prep.py <action> [--key value]

Actions
-------
``status``    report the current site state as JSON (no writes)
``ensure``    create the E2E users' Employee records, the E2E second company and
              the E2E native Frappe Workflows (idempotent), then print the state
``activate``  link a native Frappe Workflow to an ASOUD Workflow Definition and
              mark it Ready so ``set_workflow_status`` can activate it
``cleanup``   delete the E2E Journal Entries / ASOUD Workflow Requests of a run

Only records whose name starts with ``E2E-`` are touched.
"""

import json
import os
import sys

BENCH = os.environ.get("E2E_BENCH_PATH", os.path.expanduser("~/frappe-dev/bench"))
SITE = os.environ.get("E2E_SITE", "asoud.test")
PREFIX = "E2E-"

os.chdir(os.path.join(BENCH, "sites"))
for app in ("frappe", "erpnext", "hrms"):
    sys.path.insert(0, os.path.join(BENCH, "apps", app))

import frappe  # noqa: E402

E2E_USERS = {
    "e2e.admin@example.com": {"first_name": "E2E Admin", "roles": ["System Manager"]},
    "e2e.accounts@example.com": {"first_name": "E2E Accounts", "roles": ["Accounts Manager"]},
    "e2e.outsider@example.com": {"first_name": "E2E Outsider", "roles": ["Employee"]},
    "e2e.hr@example.com": {"first_name": "E2E HR", "roles": ["Employee", "HR Manager"]},
    "asoud.employee@example.com": {"first_name": "E2E Employee", "roles": []},
    "asoud.approver@example.com": {"first_name": "E2E Approver", "roles": []},
    "asoud.accountant@example.com": {"first_name": "E2E Accountant", "roles": []},
}
SECOND_COMPANY = "E2E Second Company"


def connect() -> None:
    frappe.init(site=SITE, sites_path=os.path.join(BENCH, "sites"))
    frappe.connect()
    frappe.set_user("Administrator")


def require_replay_test_site() -> None:
    if (SITE != "form-final-20261120.localhost" or not frappe.conf.allow_tests
            or os.path.realpath(BENCH) != os.path.expanduser("~/asoud-routing-test-20261111")
            or frappe.conf.get("db_host") not in (None, "127.0.0.1", "localhost")
            or frappe.conf.db_name in {"mysql", "mariadb", "production", "frappe"}):
        raise RuntimeError("Only the isolated replay pilot may change these fixtures")


def company() -> str:
    return frappe.db.get_single_value("Global Defaults", "default_company") or frappe.get_all(
        "Company", pluck="name", limit=1
    )[0]


def abbr() -> str:
    return frappe.get_cached_value("Company", company(), "abbr")


def fixture_records() -> dict:
    """The shared integration fixture users and their Employee records."""
    from asoud_erp.integration_tests.fixtures import setup_records

    return setup_records()


def ensure_user_roles(user: str, roles: list[str]) -> None:
    doc = frappe.get_doc("User", user)
    missing = [role for role in roles if role not in [row.role for row in doc.roles]]
    for role in missing:
        doc.append("roles", {"role": role})
    if missing:
        doc.save(ignore_permissions=True)


def ensure_employee(user: str, first_name: str, reports_to: str = "", company_name: str = "") -> str:
    existing = frappe.db.get_value("Employee", {"user_id": user}, "name")
    if existing:
        return existing
    return frappe.get_doc(
        {
            "doctype": "Employee",
            "first_name": first_name,
            "gender": "Male",
            "date_of_birth": "1990-01-01",
            "date_of_joining": "2020-01-01",
            "company": company_name or company(),
            "status": "Active",
            "user_id": user,
            "create_user_permission": 0,
            **({"reports_to": reports_to} if reports_to else {}),
        }
    ).insert(ignore_permissions=True).name


def ensure_second_company() -> str:
    if frappe.db.exists("Company", SECOND_COMPANY):
        return SECOND_COMPANY
    abbr_value = SECOND_COMPANY.split(" ")[0][:4].upper()
    frappe.get_doc(
        {
            "doctype": "Company",
            "company_name": SECOND_COMPANY,
            "abbr": abbr_value,
            "default_currency": "IRR",
            "country": "Iran",
        }
    ).insert(ignore_permissions=True)
    return SECOND_COMPANY


def ensure_native_workflow(title: str, document_type: str) -> str:
    """A minimal Frappe Workflow so an ASOUD definition can be activated.

    The native Workflow is the one thing no asoud_erp endpoint exposes, and
    activating a definition requires it.
    """
    existing = frappe.db.get_value("Workflow", {"workflow_name": title}, "name")
    if existing:
        return existing
    states = []
    for state in ("Pending Review", "E2E Final"):
        state_name = f"{PREFIX}{state} {document_type}"
        if not frappe.db.exists("Workflow State", state_name):
            frappe.get_doc(
                {"doctype": "Workflow State", "workflow_state_name": state_name}
            ).insert(ignore_permissions=True)
        states.append(
            {"state": state_name, "doc_status": "0", "allow_edit": "System Manager"}
        )
    return frappe.get_doc(
        {
            "doctype": "Workflow",
            "workflow_name": title,
            "document_type": document_type,
            "is_active": 0,
            "states": states,
        }
    ).insert(ignore_permissions=True).name


def native_workflow_for(definition: str) -> str:
    return ensure_native_workflow(
        f"{PREFIX}Native {definition}", "ASOUD Workflow Request"
    )


def drop_definition(definition: str) -> dict:
    """Remove a half-designed E2E definition so global setup can redesign it.

    Only an ``E2E-`` titled definition with no request instances is removed.
    """
    title = frappe.db.get_value("ASOUD Workflow Definition", definition, "workflow_title") or ""
    if not title.startswith(PREFIX):
        raise SystemExit(f"refusing to drop {definition}: title {title!r} is not {PREFIX}")
    used = frappe.db.count("ASOUD Workflow Request", {"workflow_definition": definition})
    used += frappe.db.count('ASOUD Workflow Instance', {'workflow_definition': definition})
    row = frappe.get_doc('ASOUD Workflow Definition', definition)
    if used or row.is_system_template or row.template_key or definition.upper().startswith('SYS-'):
        raise SystemExit(f"refusing to drop {definition}: {used} request(s) reference it")
    # Explicit test-fixture cleanup only. Production deletion must retain all
    # history; this bench helper accepts only unused E2E-prefixed fixtures.
    for doctype, names in (
        ('ASOUD Workflow Definition', [definition]),
        *[(kind, frappe.get_all(kind, filters={'workflow_definition': definition}, pluck='name'))
          for kind in ('ASOUD Workflow Stage', 'ASOUD Workflow Transition')],
    ):
        if names:
            frappe.db.delete('Version', {'ref_doctype': doctype, 'docname': ['in', names]})
    frappe.db.set_value('ASOUD Workflow Definition', definition,
        {'source_form': None, 'source_revision': None}, update_modified=False)
    frappe.delete_doc("ASOUD Workflow Definition", definition, ignore_permissions=True)
    frappe.db.commit()
    return {"dropped": definition}


def ensure_company_permission(user: str, company_name: str) -> None:
    """Restrict a user to one company, the way a real multi-company site does."""
    existing = frappe.get_all("User Permission", filters={"user": user, "allow": "Company"}, pluck="name")
    for name in existing:
        doc = frappe.get_doc("User Permission", name)
        if doc.for_value != company_name:
            frappe.delete_doc("User Permission", name, ignore_permissions=True)
    if not frappe.db.exists("User Permission", {"user": user, "allow": "Company", "for_value": company_name}):
        frappe.get_doc(
            {
                "doctype": "User Permission",
                "user": user,
                "allow": "Company",
                "for_value": company_name,
                "apply_to_all_doctypes": 1,
            }
        ).insert(ignore_permissions=True)
    frappe.clear_cache(user=user)


def state() -> dict:
    employees = frappe.get_all(
        "Employee",
        filters={"user_id": ["in", list(E2E_USERS)]},
        fields=["name", "employee_name", "user_id", "reports_to", "company", "status"],
        order_by="name asc",
        limit_page_length=0,
    )
    accounts = {}
    for account_type in ("Cash", "Payable", "Equity", "Expense", "Fixed Asset"):
        names = frappe.get_all(
            "Account",
            filters={"company": company(), "is_group": 0, "account_type": account_type},
            fields=["name"],
            order_by="name asc",
            limit_page_length=0,
        )
        if names:
            accounts[account_type] = [row["name"] for row in names]
    return {
        "site": SITE,
        "company": company(),
        "abbr": abbr(),
        "second_company": SECOND_COMPANY if frappe.db.exists("Company", SECOND_COMPANY) else "",
        "employees": employees,
        "accounts": accounts,
        "definitions": frappe.get_all(
            "ASOUD Workflow Definition",
            filters=[["workflow_title", "like", f"%{PREFIX}%"]],
            fields=["name", "workflow_title", "status", "readiness_status", "frappe_workflow", "company"],
            order_by="creation asc",
            limit_page_length=0,
        ),
        "templates": frappe.get_all(
            "ASOUD Document Template",
            filters=[["template_title", "like", f"%{PREFIX}%"]],
            fields=["name", "template_title", "status", "document_type", "company"],
            order_by="creation asc",
            limit_page_length=0,
        ),
    }


def ensure() -> dict:
    from asoud_erp.api.v1.detail_group import seed_default_detail_groups

    records = fixture_records()
    # ERPNext's test company is shared by HTTP fixtures that need an ASOUD office.
    selected_company = company()
    if not frappe.db.exists("ASOUD Company Setup", selected_company):
        frappe.get_doc({"doctype": "ASOUD Company Setup", "company": selected_company,
                        "office_type": "Legal", "office_saved": 1}).insert()
    seed_default_detail_groups()
    approver = frappe.db.get_value("Employee", {"user_id": "asoud.approver@example.com"}, "name")
    ensure_user_roles("e2e.admin@example.com", ["System Manager"])
    ensure_user_roles("e2e.accounts@example.com", ["Accounts Manager"])
    ensure_user_roles("e2e.outsider@example.com", ["Employee"])
    ensure_user_roles("e2e.hr@example.com", ["Employee", "HR Manager"])
    ensure_employee("e2e.accounts@example.com", "E2E Accounts")
    ensure_employee("e2e.outsider@example.com", "E2E Outsider")
    ensure_employee("e2e.hr@example.com", "E2E HR")
    ensure_second_company()
    # System Manager is not office membership. This fixture manages its own
    # explicitly assigned office, not every company created on the test site.
    ensure_company_permission('e2e.admin@example.com', selected_company)
    ensure_company_permission("e2e.accounts@example.com", selected_company)
    ensure_company_permission("e2e.hr@example.com", selected_company)
    frappe.db.commit()
    result = state()
    result["fixture_approver"] = approver
    result["fixture_employee"] = records.get("employee")
    return result


def mark_active(definition: str) -> dict:
    """Set status Active directly.

    Only used when `set_workflow_status` refuses activation because the site has
    no `asoud_workflow_service_user` (a documented prerequisite, see
    docs/automatic-actions-v2.md). Site config is never edited by the suite.
    """
    frappe.db.set_value("ASOUD Workflow Definition", definition, "status", "Active", update_modified=False)
    frappe.db.commit()
    return {"definition": definition, "status": "Active"}


def activate(definition: str) -> dict:
    native = native_workflow_for(definition)
    frappe.db.set_value(
        "ASOUD Workflow Definition",
        definition,
        {
            "frappe_workflow": native,
            "readiness_status": "Ready",
            "missing_requirements_json": "[]",
        },
        update_modified=False,
    )
    frappe.db.commit()
    return {
        "definition": definition,
        "frappe_workflow": native,
        "status": frappe.db.get_value("ASOUD Workflow Definition", definition, "status"),
    }


def attach(request_name: str, filename: str = "receipt.txt", content: str = "e2e receipt content") -> dict:
    file_doc = frappe.new_doc("File")
    file_doc.file_name = f"{PREFIX}{filename}"
    file_doc.attached_to_doctype = "ASOUD Workflow Request"
    file_doc.attached_to_name = request_name
    file_doc.is_private = 1
    file_doc.content = content
    file_doc.save(ignore_permissions=True)
    frappe.db.commit()
    return {"name": file_doc.name, "file_url": file_doc.file_url}


def mark_native_failed(request_name: str, error: str) -> dict:
    frappe.db.set_value("ASOUD Workflow Request", request_name, {
        "template_key": "leave", "native_status": "Failed", "native_error": error}, update_modified=False)
    # The state production reaches after an approval whose native document failed.
    instance = frappe.db.get_value("ASOUD Workflow Request", request_name, "workflow_instance")
    frappe.db.set_value("ASOUD Workflow Instance", instance, "status", "Completed", update_modified=False)
    frappe.db.commit()
    return {"name": request_name}


def cleanup() -> dict:
    removed = []
    for doctype, filters in (
        ("File", {"file_name": ["like", f"{PREFIX}%"]}),
        ("ASOUD Workflow Request", {"name": ["like", f"{PREFIX}%"]}),
        ("ASOUD Document Template", {"name": ["like", f"{PREFIX}%"]}),
        ("ASOUD Workflow Definition", {"name": ["like", f"{PREFIX}%"]}),
        ("Journal Entry", {"name": ["like", f"{PREFIX}%"]}),
    ):
        for name in frappe.get_all(doctype, filters=filters, pluck="name", limit_page_length=0):
            if frappe.db.exists(doctype, name):
                frappe.delete_doc(doctype, name, ignore_permissions=True, force=True)
                removed.append(f"{doctype}:{name}")
    frappe.db.commit()
    return {"removed": removed}


def main() -> None:
    action = sys.argv[1] if len(sys.argv) > 1 else "status"
    options = dict(arg.split("=", 1) for arg in sys.argv[2:] if "=" in arg)
    connect()
    if action == "ensure":
        result = ensure()
    elif action == "status":
        result = state()
    elif action == 'native-task-scope-prepare':
        from asoud_erp.api.v1 import projects

        assert frappe.conf.allow_tests
        assert options['company'] == company()
        assert options['title'].startswith('E2E-native-task-')
        frappe.set_user('Administrator')
        result = {}
        for key in ('company', 'second_company'):
            project = projects.create_project(options[key], options['title'] + '-' + key)['data']
            task = projects.create_task(project['name'], options['title'], assign_to=[options['employee']])['data']
            result[key] = task['name']
        frappe.db.commit()
    elif action == 'native-task-scope-cleanup':
        assert frappe.conf.allow_tests
        title = options['title']
        assert title.startswith('E2E-native-task-')
        frappe.set_user('Administrator')
        names = frappe.get_all('Task', filters={'subject': title}, pluck='name')
        for name in names:
            frappe.db.delete('ToDo', {'reference_type': 'Task', 'reference_name': name})
            frappe.delete_doc('Task', name, ignore_permissions=True)
        for suffix in ('company', 'second_company'):
            name = frappe.db.get_value('Project', {'project_name': title + '-' + suffix}, 'name')
            if name:
                frappe.delete_doc('Project', name, ignore_permissions=True)
        frappe.db.commit()
        result = {'removed': len(names)}
    elif action in {"person-identity-http-prepare", "person-identity-http-cleanup"}:
        from asoud_erp.services.person_identity import IDENTITY, PARTY

        assert frappe.conf.allow_tests
        selected = options["company"]
        assert selected == company()
        existing = frappe.db.exists("ASOUD Company Setup", selected)
        if action == "person-identity-http-prepare":
            if not existing:
                frappe.get_doc({"doctype": "ASOUD Company Setup", "company": selected,
                                "office_type": "Legal"}).insert()
            result = {"setup_created": not bool(existing)}
        else:
            title = options["title"]
            assert title.startswith("E2E- person-identity ")
            people = frappe.get_all(PARTY, filters={"company": selected, "display_name": title},
                                    fields=["name", "person_identity"])
            for record in people:
                frappe.db.delete("ASOUD Floating Detail", {
                    "linked_doctype": PARTY, "linked_document": record.name,
                })
                frappe.db.delete(PARTY, {"name": record.name})
                if record.person_identity and not frappe.db.exists(PARTY, {"person_identity": record.person_identity}):
                    frappe.db.delete(IDENTITY, {"name": record.person_identity, "organization": selected})
            if options["setup_created"] == "1":
                frappe.delete_doc("ASOUD Company Setup", selected, ignore_permissions=True)
            result = {"cleaned": len(people)}
        frappe.db.commit()
    elif action == "replay-pilot-snapshot":
        require_replay_test_site()
        key, kind, source = options["key"], options["kind"], options["source"]
        if not key.startswith("E2E-B121-"):
            raise ValueError("Only a B1.2.1 test receipt can be inspected")
        receipt = frappe.db.get_value("ASOUD API Request", key,
            ["status", "method", "payload_hash", "modified"], as_dict=True)
        if kind == "draft" and source.startswith("E2E-B121-"):
            effect = frappe.db.count("ASOUD Workflow Definition", {"workflow_title": source})
        elif kind == "note" and (frappe.db.get_value("Notification Log", source, "subject") or "").startswith(
                "E2E-Replay-Note "):
            effect = frappe.db.get_value("Notification Log", source, ["read", "modified"])
        elif kind == "task" and frappe.db.exists("ASOUD Workflow Task", source):
            instance = frappe.db.get_value("ASOUD Workflow Task", source, "workflow_instance")
            definition = frappe.db.get_value("ASOUD Workflow Instance", instance, "workflow_definition")
            title = frappe.db.get_value("ASOUD Workflow Definition", definition, "workflow_title") or ""
            if not title.startswith("E2E-Replay-Action "):
                raise ValueError("Only a synthetic task can be inspected")
            effect = {
                "saved": bool(frappe.db.get_value("ASOUD Workflow Task", source, "draft_json")),
                "modified": frappe.db.get_value("ASOUD Workflow Task", source, "modified"),
                "activities": frappe.db.count("ASOUD Workflow Activity", {"workflow_task": source}),
            }
        else:
            raise ValueError("Unknown synthetic fixture")
        result = {"receipt": receipt, "effect": effect, "count": frappe.db.count("ASOUD API Request", {"name": key})}
    elif action in {"replay-pilot-revoke", "replay-pilot-restore", "replay-pilot-make-note", "replay-pilot-make-task",
                    "replay-pilot-transfer-note", "replay-pilot-drop-note"}:
        require_replay_test_site()
        if action == "replay-pilot-make-task":
            from asoud_erp.api.v1 import workflow, workflow_runtime
            from asoud_erp.integration_tests.fixtures import EMPLOYEE_USER
            from asoud_erp.integration_tests.request_fixtures import make_definition

            title = "E2E-Replay-Action " + options["suffix"]
            definition, stages = make_definition(company(), approvals=0, fields=[])
            stage = next(item for item in stages.values() if item.stage_type == "User Task")
            frappe.db.set_value("ASOUD Workflow Definition", definition,
                                {"status": "Inactive", "workflow_title": title})
            workflow.save_stage_settings(definition, stage.name, {
                "title": title, "activity_type": "Data Entry", "task_purpose": "Existing",
                "assignment_type": "Initiator", "action_contract_version": 1, "result_mode": "Simple",
                "allow_draft": True, "assignment_rule": {"basis": "Subject", "subject": "Initiator"},
            })
            workflow.save_start_settings(definition, "Manual", ["Employee"], "General Subject",
                settings={"trigger_type": "Manual", "initiator_roles": ["Employee"]})
            frappe.db.set_value("ASOUD Workflow Definition", definition, "status", "Active")
            frappe.set_user(EMPLOYEE_USER)
            instance = workflow_runtime.start_workflow_instance(definition, title, reason="آزمون")["data"]["name"]
            task = frappe.db.get_value("ASOUD Workflow Task", {"workflow_instance": instance, "assigned_to": EMPLOYEE_USER})
            frappe.set_user("Administrator")
            result = {"definition": definition, "task": task}
        elif action == "replay-pilot-make-note":
            note = frappe.get_doc({"doctype": "Notification Log", "subject": "E2E-Replay-Note " + options["suffix"],
                "type": "Alert", "for_user": "asoud.employee@example.com",
                "document_type": "ASOUD Workflow Instance"}).insert(ignore_permissions=True)
            result = {"notification": note.name}
        elif action in {"replay-pilot-transfer-note", "replay-pilot-drop-note"}:
            name = options["notification"]
            title = frappe.db.get_value("Notification Log", name, "subject") or ""
            if not title.startswith("E2E-Replay-Note "):
                raise ValueError("Only a synthetic pilot notification can be changed")
            if action == "replay-pilot-transfer-note":
                frappe.db.set_value("Notification Log", name, "for_user", "e2e.outsider@example.com")
            else:
                frappe.delete_doc("Notification Log", name, ignore_permissions=True)
            result = {"changed": True}
        else:
            user = frappe.get_doc("User", "e2e.accounts@example.com")
            if action == "replay-pilot-revoke":
                user.remove_roles("Accounts Manager")
            else:
                user.add_roles("Accounts Manager")
            result = {"changed": True}
        frappe.db.commit()
    elif action == "secretariat-fixture":
        from asoud_erp.services.secretariat_create import secretariat_insert

        first, second = company(), ensure_second_company()
        for owner in (first, second):
            doc = (frappe.get_doc("ASOUD Company Setup", owner)
                   if frappe.db.exists("ASOUD Company Setup", owner)
                   else frappe.new_doc("ASOUD Company Setup"))
            doc.company, doc.office_saved = owner, 1
            doc.save(ignore_permissions=True)
            if not frappe.db.exists("ASOUD Secretariat", {"company": owner, "code": "E2E-SECRETARIAT"}):
                with secretariat_insert():
                    frappe.get_doc(dict(doctype="ASOUD Secretariat", company=owner, code="E2E-SECRETARIAT",
                                        title="دبیرخانه آزمایشی HTTP")).insert()
        frappe.db.commit()
        result = {"company": first, "foreign": second}
    elif action == "secretariat-register-fixture":
        from asoud_erp.services.secretariat_create import secretariat_insert
        from asoud_erp.services.secretariat_registers import REGISTER

        first, second = company(), ensure_second_company()
        parents, records = [], []
        for i, owner in enumerate((first, first, second), start=1):
            code = f"E2E-REGISTER-PARENT-{i}" + options.get("suffix", "")
            parent = frappe.db.get_value("ASOUD Secretariat", {"company": owner, "code": code}, "name")
            if not parent:
                with secretariat_insert():
                    parent = frappe.get_doc(dict(doctype="ASOUD Secretariat", company=owner, code=code,
                                                 title="دبیرخانه آزمون دفاتر ثبت", active=int(i != 1))).insert().name
            parents.append(parent)
            code = "E2E-REG-001"
            name = frappe.db.get_value(REGISTER, {"secretariat": parent, "register_code": code}, "name")
            if not name:
                row = frappe.get_doc(dict(doctype=REGISTER, name=frappe.generate_hash(length=10),
                                          secretariat=parent, register_name="دفتر آزمون HTTP",
                                          register_code=code, register_type="Incoming", is_active=1))
                row.db_insert()  # Isolated fixture: no application write path or series.
                name = row.name
            records.append(name)
        frappe.db.commit()
        columns = frappe.db.sql("show full columns from `tabASOUD Secretariat Register`", as_dict=True)
        result = {"company": first, "foreign": second, "parents": parents, "records": records,
                  "code_collation": next(row.Collation for row in columns if row.Field == "register_code")}
    elif action == 'secretariat-workflow-fixture':
        from asoud_erp.api.v1 import workflow
        from asoud_erp.integration_tests.request_fixtures import make_definition

        if SITE != 'form-final-20261120.localhost' or not BENCH.endswith('/asoud-routing-test-20261111'):
            raise RuntimeError('Secretariat workflow fixture requires the isolated ASOUD site.')
        office = company()
        definition, stages = make_definition(office, approvals=0, fields=[])
        stage = next(s.name for s in stages.values() if s.stage_type == 'User Task')
        frappe.db.set_value('ASOUD Workflow Definition', definition,
                            {'status': 'Inactive', 'readiness_status': 'Pending'})
        workflow.save_start_settings(definition, 'Manual', ['System Manager'], 'General Subject',
                                     settings={'trigger_type': 'Manual', 'initiator_roles': ['System Manager']})
        workflow.save_stage_settings(definition, stage, {
            'title': 'ثبت دبیرخانه', 'activity_type': 'Data Entry', 'task_purpose': 'Existing',
            'assignment_type': 'Initiator', 'action_contract_version': 1, 'result_mode': 'Simple',
            'assignment_rule': {'basis': 'Subject', 'subject': 'Initiator'},
        })
        frappe.db.commit()
        result = {'definition': definition, 'stage': stage}
    elif action == "secretariat-numbering-test-policy":
        from frappe.installer import update_site_config

        if SITE != "form-final-20261120.localhost" or not BENCH.endswith("/asoud-routing-test-20261111"):
            raise RuntimeError("This temporary policy is restricted to the isolated ASOUD checkout.")
        key = "asoud_secretariat_numbering_office_timezones"
        path = frappe.get_site_path("site_config.json")
        with open(path, encoding="utf-8") as config_file:
            config = json.load(config_file)
        if "restore" in options:
            before = json.loads(options["restore"])
            update_site_config(key, before.get("value") if before.get("present") else "None", site_config_path=path)
            result = {"restored": True}
        else:
            current = config.get(key) or {}
            update_site_config(key, {**current, company(): "Asia/Tehran"}, site_config_path=path)
            result = {"present": key in config, "value": config.get(key)}
    elif action == "secretariat-register-series-snapshot":
        result = {"series": dict(frappe.db.sql("select name,current from `tabSeries` order by name"))}
    elif action == "secretariat-coverage-unit":
        filters = {"company": company(), "department_name": "E2E-Secretariat Coverage"}
        unit = frappe.db.exists("Department", filters)
        if not unit:
            unit = frappe.get_doc(dict(doctype="Department", **filters)).insert().name
        frappe.db.commit()
        result = {"unit": unit}
    elif action in {"secretariat-grant-test-hr", "secretariat-revoke-test-hr",
                    "person-identity-grant-test-hr", "person-identity-revoke-test-hr"}:
        user = frappe.get_doc("User", "e2e.admin@example.com")
        role = next((row for row in user.roles if row.role == "HR Manager"), None)
        added = False
        if action.endswith("-grant-test-hr") and role is None:
            user.add_roles("HR Manager")
            added = True
        elif action.endswith("-revoke-test-hr") and role is not None:
            user.remove_roles("HR Manager")
        frappe.db.commit()
        result = {"added": added}
    elif action in {"secretariat-grant-second-office", "secretariat-revoke-second-office",
                    "hr-manager-grant-second-office", "hr-manager-revoke-second-office"}:
        rule = {"user": "e2e.admin@example.com", "allow": "Company", "for_value": ensure_second_company(),
                "apply_to_all_doctypes": 1}
        name = frappe.db.exists("User Permission", rule)
        if action.endswith("-grant-second-office") and not name:
            name = frappe.get_doc(dict(doctype="User Permission", **rule)).insert(ignore_permissions=True).name
        elif action.endswith("-revoke-second-office") and name and name == options.get("grant"):
            frappe.delete_doc("User Permission", name, ignore_permissions=True)
        else:
            name = None
        frappe.db.commit()
        result = {"grant": name}
    elif action == 'office-access-fixture':
        import secrets

        from asoud_erp.services import office_permission_profiles as access

        ensure_user_roles('e2e.admin@example.com', ['System Manager', 'Accounts Manager', 'ASOUD Role Assigner'])
        employee = frappe.get_doc({'doctype': 'Employee', 'first_name': 'E2E Access',
            'gender': 'Male', 'date_of_birth': '1990-01-01', 'date_of_joining': '2020-01-01',
            'company': company(), 'status': 'Active', 'create_user_permission': 0}).insert(ignore_permissions=True)
        account = access.create_account(company(), employee.name,
            '09' + str(secrets.randbelow(10**9)).zfill(9), method='mobile')
        own = frappe.get_doc({'doctype': 'Journal Entry', 'company': company(), 'posting_date': frappe.utils.nowdate(),
            'accounts': []})
        # HTTP direct-read fixtures need no business posting: DB insert creates
        # isolated drafts only, never ledger entries or submitted documents.
        own.set_new_name()
        own.db_insert()
        foreign = frappe.get_doc({'doctype': 'Journal Entry', 'company': ensure_second_company(),
            'posting_date': frappe.utils.nowdate(), 'accounts': []})
        foreign.set_new_name()
        foreign.db_insert()
        frappe.db.commit()
        assignment = frappe.db.get_value('ASOUD Access Assignment',
            {'employee': employee.name, 'company': company()}, 'name')
        result = {'employee': employee.name, 'user': account['user'], 'token': account['token'], 'assignment': assignment,
            'own': own.name, 'foreign': foreign.name}
    elif action == "activate":
        result = activate(options["definition"])
    elif action == "mark-active":
        result = mark_active(options["definition"])
    elif action == "drop-definition":
        result = drop_definition(options["definition"])
    elif action in {'drop-wait-test', 'drop-end-test', 'drop-replay-pilot-test'}:
        if action == 'drop-replay-pilot-test':
            require_replay_test_site()
        definition = options['definition']
        title = frappe.db.get_value('ASOUD Workflow Definition', definition, 'workflow_title') or ''
        expected = {'drop-wait-test': 'E2E-Wait ', 'drop-end-test': 'E2E-End ',
                    'drop-replay-pilot-test': 'E2E-Replay-Action '}[action]
        if not title.startswith(expected):
            raise ValueError('Only the explicitly scoped isolated test definitions may be cleaned')
        instances = frappe.get_all('ASOUD Workflow Instance', filters={'workflow_definition': definition},
            fields=['name', 'reference_name'], limit_page_length=0)
        if any(row.reference_name for row in instances):
            raise ValueError('Business references must never be removed by Wait-test cleanup')
        for row in instances:
            for kind in ('ASOUD Workflow Activity', 'ASOUD Workflow Task'):
                for name in frappe.get_all(kind, filters={'workflow_instance': row.name}, pluck='name', limit_page_length=0):
                    frappe.delete_doc(kind, name, ignore_permissions=True)
            frappe.delete_doc('ASOUD Workflow Instance', row.name, ignore_permissions=True)
        result = drop_definition(definition)
    elif action == "run-wait":
        from asoud_erp.services.workflow_wait import run

        instance = frappe.get_doc('ASOUD Workflow Instance', options['instance'])
        title = frappe.db.get_value('ASOUD Workflow Definition', instance.workflow_definition, 'workflow_title')
        if not title or not title.startswith(PREFIX):
            raise ValueError('Only isolated E2E workflows may be resumed by this helper')
        run(instance.name)
        frappe.db.commit()
        instance.reload()
        result = {'status': instance.status, 'wait': json.loads(instance.wait_snapshot_json or '{}'),
            'completed_waits': frappe.db.count('ASOUD Workflow Activity', {
                'workflow_instance': instance.name, 'action': 'Wait Completed'})}
    elif action == "attach":
        result = attach(options["request"], options.get("filename", "receipt.txt"), options.get("content", "e2e receipt content"))
    elif action == "mark-native-failed":
        result = mark_native_failed(options["request"], options["error"])
    elif action == "cleanup":
        result = cleanup()
    else:
        raise SystemExit(f"unknown action {action}")
    print("@@E2E_JSON@@" + json.dumps(result, default=str))


if __name__ == "__main__":
    main()
