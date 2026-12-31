app_name = "asoud_erp"
app_title = "ASOUD ERP"
app_publisher = "ASOUD"
app_description = "Iranian accounting extensions for ERPNext"
app_email = "dev@asoud.local"
app_license = "MIT"

required_apps = ["erpnext", "hrms"]

doc_events = {
    "User Permission": {"validate": "asoud_erp.services.site_operational_grants.guard_user_permission",
                        "on_trash": "asoud_erp.services.site_operational_grants.guard_user_permission"},
    "Role": {"validate": "asoud_erp.services.site_operational_grants.guard_native_role",
             "on_trash": "asoud_erp.services.site_operational_grants.guard_native_role",
             "before_rename": "asoud_erp.services.site_operational_grants.guard_native_role"},
    "Custom DocPerm": {"validate": "asoud_erp.services.site_operational_grants.guard_native_role",
                       "on_trash": "asoud_erp.services.site_operational_grants.guard_native_role",
                       "before_rename": "asoud_erp.services.site_operational_grants.guard_native_role"},
    "Contact": {"before_validate": "asoud_erp.services.party_related.guard_primary"},
    "Address": {"before_validate": "asoud_erp.services.party_related.guard_primary"},
    "Event": {"validate": "asoud_erp.services.calendar_access.guard_event",
              "on_trash": "asoud_erp.services.calendar_access.guard_event",
              "before_rename": "asoud_erp.services.calendar_access.guard_event"},
    "Comment": {"validate": "asoud_erp.services.correspondence_history.guard",
                "on_trash": "asoud_erp.services.correspondence_history.guard"},
    "Note": {"validate": "asoud_erp.services.announcement_access.validate"},
    "ASOUD Internal Communication": {"on_update": "asoud_erp.services.communication_access.notify_communication"},
    "File": {"validate": "asoud_erp.services.communication_access.guard_file",
             "on_trash": "asoud_erp.services.communication_access.guard_file"},
    "DocShare": {"validate": ["asoud_erp.services.communication_access.guard_share",
                              "asoud_erp.services.calendar_access.guard_share",
                              "asoud_erp.services.security_record_access.guard_share",
                              "asoud_erp.services.office_permission_scope.guard_personnel_share"]},
    "Notification Log": {"before_insert": "asoud_erp.services.communication_access.notification_guard"},
    "Email Queue": {"before_insert": ["asoud_erp.services.first_office_setup.block_internal_mail",
                                      "asoud_erp.services.notification_delivery.bind_notification"]},
    "*": {
        "validate": ["asoud_erp.services.setup_reset.guard_write", "asoud_erp.services.directive_access.guard_write", "asoud_erp.services.office_permission_scope.guard_write", "asoud_erp.services.secretariat_letter_workflow.guard"],
        "on_trash": ["asoud_erp.services.setup_reset.guard_write", "asoud_erp.services.directive_access.guard_write", "asoud_erp.services.office_permission_scope.guard_write", "asoud_erp.services.secretariat_letter_workflow.guard"],
        "before_submit": "asoud_erp.services.office_permission_scope.guard_write",
        "before_cancel": "asoud_erp.services.office_permission_scope.guard_write",
    },
    "Branch": {"validate": "asoud_erp.services.office_structure.validate_branch"},
    "Employee": {"validate": ["asoud_erp.services.site_operational_grants.prevent_auto_user_restriction",
                              "asoud_erp.services.office_structure.validate_employee_branch",
                              "asoud_erp.services.person_policy.check_employee_number",
                              "asoud_erp.services.personnel_employee.validate_employee_profile",
                              "asoud_erp.services.personnel_insurer_scope.validate_employee_insurers"],
                 "on_update": "asoud_erp.services.personnel_employee.refresh_profile_cache",
                 "before_print": "asoud_erp.services.native_bank_access.redact_bank_print"},
    "ASOUD Party Profile": {"before_print": "asoud_erp.services.native_bank_access.redact_bank_print"},
    "Salary Slip": {"before_print": "asoud_erp.services.native_bank_access.redact_bank_print"},
    "Bank Account": {"before_print": "asoud_erp.services.native_bank_access.redact_bank_print",
                     "before_validate": "asoud_erp.services.party_related.guard_primary"},
    "Bank Transaction": {"before_print": "asoud_erp.services.native_bank_access.redact_bank_print"},
    "Payment Entry": {"before_print": "asoud_erp.services.native_bank_access.redact_bank_print"},
    "Payment Request": {"before_print": "asoud_erp.services.native_bank_access.redact_bank_print"},
    "Department": {
        "validate": "asoud_erp.services.organization_units.guard_department",
        "on_trash": "asoud_erp.services.organization_units.guard_department",
        "before_rename": "asoud_erp.services.organization_units.guard_rename",
    },
    "User": {
        "validate": [
            "asoud_erp.services.role_assignment.validate_role_profile_assignment",
            "asoud_erp.services.role_assignment.attach_roles",
            # last: it judges the final role list after the role profile has been applied
            "asoud_erp.services.system_admin.guard_user_change",
        ],
        "on_update": "asoud_erp.services.user_audit.on_user_update",
        "on_trash": "asoud_erp.services.system_admin.guard_user_trash",
    },
    "ASOUD Role Definition": {"on_update": "asoud_erp.services.user_audit.on_role_definition_update"},
    "Activity Log": {"after_insert": "asoud_erp.services.user_audit.mirror_activity_log"},
    "Company": {
        "after_insert": ["asoud_erp.services.request_templates.seed.on_company_insert",
                         "asoud_erp.services.personnel_insurer_scope.initialize_office"],
        "validate": "asoud_erp.services.personnel_insurer_scope.protect_office_mode",
    },
    "Employee Health Insurance": {"validate": "asoud_erp.services.personnel_insurer_scope.validate_provider"},
    "ASOUD Office Insurance Provider": {"validate": "asoud_erp.services.personnel_insurer_scope.validate_office_link"},
    "ASOUD Workflow Instance": {"on_update": [
        "asoud_erp.services.secretariat_letter_workflow.on_update",
        "asoud_erp.services.request_templates.lifecycle.on_instance_update",
        "asoud_erp.services.personnel_introduction_letter_workflow.on_instance_update",
        "asoud_erp.services.employment_certificate_workflow.on_instance_update",
    ]},
    "Asset Movement": {"on_cancel": "asoud_erp.services.request_followup_runtime.cancel_open_tasks",
                       "on_trash": "asoud_erp.services.request_followup_runtime.cancel_open_tasks"},
    "Leave Application": {"validate": "asoud_erp.services.leave_balance.validate_leave_application"},
}

before_request = ["asoud_erp.services.setup_reset.guard_request", "asoud_erp.services.session_guard.enforce_password_change"]
auth_hooks = [
    "asoud_erp.services.personnel_representation.authenticate",
    "asoud_erp.services.personnel_representation.audit_request",
]
on_login = ["asoud_erp.services.session_guard.on_login"]
before_job = ["asoud_erp.services.setup_reset.guard_job"]

after_install = "asoud_erp.install.after_install"
after_migrate = "asoud_erp.install.after_migrate"

fixtures = [
    {
        "dt": "Custom Field",
        "filters": [["module", "=", "ASOUD ERP"]],
    }
]

scheduler_events = {
    "daily": ["asoud_erp.api.v1.calendar.refresh_official_holidays"],
    "cron": {"* * * * *": ["asoud_erp.services.automatic_action_runtime.dispatch",
                            "asoud_erp.services.workflow_wait.dispatch",
                            "asoud_erp.api.v1.calendar.dispatch_reminders",
                            "asoud_erp.services.announcement_access.dispatch",
                            "asoud_erp.api.v1.directives.dispatch_reminders",
                            "asoud_erp.api.v1.workflow_runtime.process_workflow_deadlines"]},
}

has_permission = {
    "Event": "asoud_erp.services.calendar_access.event_permission",
    "ASOUD Calendar Scope": "asoud_erp.services.calendar_access.technical_permission",
    "ASOUD Calendar Holiday": "asoud_erp.services.calendar_access.technical_permission",
    "Note": "asoud_erp.services.announcement_access.permission",
    "*": "asoud_erp.services.office_permission_scope.permission",
    "ASOUD Access Assignment": "asoud_erp.services.office_permission_scope.access_record_permission",
    "ASOUD Role Definition": "asoud_erp.services.office_permission_scope.access_record_permission",
    "ASOUD Secretariat": "asoud_erp.services.secretariat_scope.document_permission",
    "ASOUD Secretariat Coverage": "asoud_erp.services.secretariat_scope.coverage_permission",
    "ASOUD Internal Communication": "asoud_erp.services.communication_access.permission",
    "ASOUD Communication Recipient": "asoud_erp.services.directive_access.recipient_permission",
    "ASOUD Action Execution": "asoud_erp.services.automatic_action_metadata.execution_permission",
    "ASOUD Personnel Catalog Option": "asoud_erp.services.personnel_catalog.catalog_permission",
    "Employee Health Insurance": "asoud_erp.services.personnel_insurer_scope.provider_permission",
    "ASOUD Office Insurance Provider": "asoud_erp.services.personnel_insurer_scope.office_link_permission",
    "ASOUD Workflow Request": "asoud_erp.services.request_access.request_rest_permission",
    "File": "asoud_erp.services.request_access.file_document_permission",
    "Notification Log": "asoud_erp.services.communication_access.notification_permission",
    "ASOUD Workflow Instance": "asoud_erp.services.request_access.workflow_document_permission",
    "ASOUD Workflow Task": "asoud_erp.services.request_access.task_document_permission",
    "ASOUD Workflow Activity": "asoud_erp.services.request_access.workflow_document_permission",
    "ASOUD Form Entry": "asoud_erp.services.request_access.form_entry_permission",
    "Prepared Report": "asoud_erp.services.native_bank_reports.prepared_report_permission",
    "Version": "asoud_erp.services.native_bank_access.protect_bank_version",
    "Comment": "asoud_erp.services.directive_history_access.comment_permission",
}
permission_query_conditions = {
    "Event": "asoud_erp.services.calendar_access.event_query",
    "ASOUD Calendar Scope": "asoud_erp.services.calendar_access.technical_query",
    "ASOUD Calendar Holiday": "asoud_erp.services.calendar_access.technical_query",
    "Note": "asoud_erp.services.announcement_access.raw_query",
    "*": "asoud_erp.services.office_permission_scope.query",
    "ASOUD Access Assignment": "asoud_erp.services.office_permission_scope.assignment_query",
    "ASOUD Security Audit": "asoud_erp.services.security_record_access.audit_query",
    "ASOUD API Request": "asoud_erp.services.security_record_access.receipt_query",
    "Version": "asoud_erp.services.native_bank_access.bank_version_query",
    "Comment": "asoud_erp.services.directive_history_access.comment_query",
    "ASOUD Role Definition": "asoud_erp.services.office_permission_scope.role_definition_query",
    "ASOUD Secretariat": "asoud_erp.services.secretariat_scope.permission_query",
    "ASOUD Secretariat Coverage": "asoud_erp.services.secretariat_scope.coverage_query",
    "ASOUD Internal Communication": "asoud_erp.services.directive_access.raw_communication_query",
    "ASOUD Communication Recipient": "asoud_erp.services.directive_access.recipient_query",
    "ASOUD Action Execution": "asoud_erp.services.automatic_action_metadata.execution_query",
    "ASOUD Personnel Catalog Option": "asoud_erp.services.personnel_catalog.catalog_query",
    "Employee Health Insurance": "asoud_erp.services.personnel_insurer_scope.provider_query",
    "ASOUD Workflow Request": "asoud_erp.services.request_access.request_query",
    "File": "asoud_erp.services.request_access.file_query",
    "Notification Log": "asoud_erp.services.communication_access.notification_query",
    "ASOUD Workflow Instance": "asoud_erp.services.request_access.workflow_instance_list_query",
    "ASOUD Workflow Task": "asoud_erp.services.request_access.task_query",
    "ASOUD Workflow Activity": "asoud_erp.services.request_access.activity_query",
    "ASOUD Form Entry": "asoud_erp.services.request_access.form_entry_query",
}

override_doctype_class = {
    "Notification Log": "asoud_erp.services.notification_delivery.ASOUDNotificationLog",
    "Email Queue": "asoud_erp.services.notification_delivery.ASOUDNotificationEmailQueue",
    "File": "asoud_erp.services.private_file.ASOUDPrivateFile",
    "Report": "asoud_erp.services.native_bank_reports.ASOUDPayrollBankReport",
}
override_whitelisted_methods = {
    "frappe.core.page.permission_manager.permission_manager.add": "asoud_erp.api.v1.access_profiles.native_permission_add",
    "frappe.core.page.permission_manager.permission_manager.update": "asoud_erp.api.v1.access_profiles.native_permission_update",
    "frappe.core.page.permission_manager.permission_manager.remove": "asoud_erp.api.v1.access_profiles.native_permission_remove",
    "frappe.core.page.permission_manager.permission_manager.reset": "asoud_erp.api.v1.access_profiles.native_permission_reset",
    "frappe.core.doctype.user_permission.user_permission.clear_user_permissions": "asoud_erp.api.v1.access_profiles.native_clear_user_permissions",
    "frappe.core.doctype.user_permission.user_permission.add_user_permissions": "asoud_erp.api.v1.access_profiles.native_add_user_permissions",
    "frappe.client.get": "asoud_erp.services.native_bank_access.get_document",
    "frappe.desk.form.load.getdoc": "asoud_erp.services.desk_attachment_access.getdoc",
    "frappe.desk.form.load.get_docinfo": "asoud_erp.services.desk_attachment_access.get_docinfo",
    "frappe.desk.query_report.run": "asoud_erp.services.native_bank_reports.run",
    "frappe.desk.query_report.export_query": "asoud_erp.services.native_bank_reports.export_query",
    "erpnext.accounts.doctype.bank_account.bank_account.get_bank_account_details":
        "asoud_erp.services.native_bank_access.get_bank_account_details",
    "erpnext.accounts.doctype.payment_entry.payment_entry.get_payment_entry":
        "asoud_erp.services.native_bank_access.get_payment_entry",
    "erpnext.accounts.doctype.payment_request.payment_request.make_payment_request":
        "asoud_erp.services.native_bank_access.make_payment_request",
    "erpnext.accounts.doctype.payment_request.payment_request.make_payment_entry":
        "asoud_erp.services.native_bank_access.make_payment_entry_from_request",
}
