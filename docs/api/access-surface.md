# Mobile access inventory

The scan covers 524 Dart files in lib, 19 feature directories and 538 whitelisted API functions across 67 modules. 533 functions appear in the generated application manifest.

Feature directories include accounting, auth, base_setup, calendar, dashboard, directives, employee, form_builder, hr, office_setup, parties, purchase, reports, request_templates, request_types, roles, secretariats, vouchers, workflows.

The technical endpoints outside the application manifest are account_security.activate_account, account_security.confirm_password_reset, account_security.recovery_status, account_security.request_password_reset, sync.execute_mutation.

A literal is a fully qualified name in mobile source. A name match only finds the method token, which may be ambiguous. Dynamic dispatch, technical calls and personal operations do not justify new profile switches. Neither count proves authorization or live reachability.

| API module | Methods | Full literal | Name match including literals | Decision point |
| --- | ---: | ---: | ---: | --- |
| access_profiles | 12 | 0 | 10 | Office profiles, bounded delegation and protected administrator |
| account | 8 | 7 | 7 | Company, chart action and Account permission |
| account_security | 5 | 0 | 5 | Identity, recovery, current office, API metadata or transport |
| api_contract | 1 | 0 | 0 | Identity, recovery, current office, API metadata or transport |
| auth | 9 | 2 | 4 | Identity, recovery, current office, API metadata or transport |
| automatic_actions | 2 | 2 | 2 | Workflow design, native definition and linked stages |
| buying | 10 | 0 | 0 | Existing native or legacy gates, no new mobile profile switch |
| calendar | 7 | 0 | 6 | Personal event, work calendar or office holiday authority |
| correspondence | 8 | 3 | 8 | Internal communication, sender, recipient and record rules |
| dashboard | 2 | 0 | 2 | Dashboard projection and underlying record access |
| detail_group | 6 | 4 | 4 | Shared masters and linked document restrictions |
| directives | 25 | 4 | 25 | Directive actions and named participants |
| document_templates | 6 | 0 | 6 | Company document designer and target document restrictions |
| employment_certificates | 8 | 0 | 8 | HR template, issuance and employee scope |
| employment_contracts | 11 | 10 | 10 | HR template, issuance and employee scope |
| financial_reports | 2 | 0 | 1 | Report source, office and permitted records |
| first_office_setup | 3 | 1 | 3 | Office owner, site administration and setup restrictions |
| floating_detail | 5 | 4 | 4 | Shared masters and linked document restrictions |
| form_excel | 6 | 0 | 6 | Form design, publication, lifecycle, specialty or explicit per-form rights |
| forms | 17 | 0 | 17 | Form design, publication, lifecycle, specialty or explicit per-form rights |
| hiring_orders | 11 | 0 | 11 | HR template, issuance and employee scope |
| hr | 11 | 4 | 11 | Company, employee record and personnel actions |
| hr_onboarding | 5 | 4 | 4 | Company, employee record and personnel actions |
| hr_operations | 15 | 1 | 15 | Native HR operations, employee scope and check-in review |
| hr_self_service | 24 | 2 | 6 | Self-service, owner or assigned approver |
| leave_request | 2 | 0 | 2 | Self-service, owner or assigned approver |
| onboarding | 3 | 1 | 3 | Identity, recovery, current office, API metadata or transport |
| organization | 14 | 0 | 14 | Organization tree and chart permissions |
| party | 14 | 14 | 14 | Party action, company record and financial field restrictions |
| payments | 7 | 0 | 0 | Existing financial document, role and approval gates |
| payroll | 13 | 3 | 8 | Payroll and salary document authority with separate decisions |
| personnel | 9 | 4 | 9 | Company, employee record and personnel actions |
| personnel_bank | 4 | 1 | 4 | Employee, native records, field and attachment rules |
| personnel_file | 20 | 7 | 20 | Employee, native records, field and attachment rules |
| personnel_introduction_letters | 9 | 0 | 8 | HR template, issuance and employee scope |
| pos | 7 | 0 | 0 | Existing native or legacy gates, no new mobile profile switch |
| projects | 10 | 0 | 0 | Existing native or legacy gates, no new mobile profile switch |
| purchase_request | 3 | 3 | 3 | Existing native or legacy gates, no new mobile profile switch |
| report | 2 | 2 | 2 | Report source, office and permitted records |
| request_followup | 3 | 0 | 2 | Request, participant, current task and record rules |
| role_access | 3 | 0 | 0 | Legacy role administration and privileged account operations |
| role_management | 6 | 0 | 2 | Legacy role administration and privileged account operations |
| salary_change_orders | 13 | 0 | 13 | Payroll and salary document authority with separate decisions |
| sales_orders | 9 | 0 | 0 | Existing native or legacy gates, no new mobile profile switch |
| secretariat_correspondence | 16 | 0 | 16 | Official correspondence, action, membership, state and confidentiality |
| secretariat_coverage | 3 | 0 | 3 | Secretariat management, native records and membership |
| secretariat_members | 7 | 0 | 6 | Secretariat management, native records and membership |
| secretariat_registers | 11 | 0 | 10 | Secretariat management, native records and membership |
| secretariat_workflows | 5 | 0 | 5 | Secretariat management, native records and membership |
| secretariats | 8 | 2 | 8 | Secretariat management, native records and membership |
| selling | 8 | 0 | 0 | Existing native or legacy gates, no new mobile profile switch |
| session | 4 | 4 | 4 | Identity, recovery, current office, API metadata or transport |
| setup | 17 | 12 | 12 | Office owner, site administration and setup restrictions |
| setup_reset | 3 | 0 | 3 | Office owner, site administration and setup restrictions |
| stock | 10 | 0 | 1 | Existing native or legacy gates, no new mobile profile switch |
| support | 7 | 0 | 0 | Existing native or legacy gates, no new mobile profile switch |
| sync | 1 | 1 | 1 | Identity, recovery, current office, API metadata or transport |
| user_access | 4 | 0 | 3 | Legacy role administration and privileged account operations |
| voucher | 5 | 5 | 5 | Existing financial document, role and approval gates |
| workflow | 19 | 19 | 19 | Workflow design, native definition and linked stages |
| workflow_operations | 1 | 1 | 1 | Workflow design, native definition and linked stages |
| workflow_paths | 3 | 0 | 3 | Workflow design, native definition and linked stages |
| workflow_request | 14 | 4 | 14 | Request, participant, current task and record rules |
| workflow_runtime | 15 | 12 | 15 | Request, participant, current task and record rules |
| workflow_templates | 2 | 2 | 2 | Workflow design, native definition and linked stages |
| workflow_versions | 3 | 0 | 3 | Workflow design, native definition and linked stages |
| workflow_wait | 2 | 0 | 2 | Workflow design, native definition and linked stages |

Regenerate with `python3 scripts/audit_access_surface.py --mobile ../flutter-asoud-erp/lib`. Review changes in both repositories together. Exercise granted, revoked, cross-office and protected-account cases in a test site before release.
# Notification self-service additions

`workflow_runtime.get_notification_preferences` and
`workflow_runtime.save_notification_preferences` are authenticated personal technical
exceptions: only the enabled session user's native Notification Settings record is
addressed. They grant no office or other-account access. Existing Note catalog
create/write/share grants govern announcement management and publication; editor
capabilities are derived from those same checks. See [notifications](notifications.md).
