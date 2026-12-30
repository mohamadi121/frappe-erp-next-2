# ASOUD ERP API v1 — conventions

[ASOUD-ARCH-01](arch01.md)

[Office permissions and mobile navigation](operational-access.md) · [Access inventory](access-surface.md) · [Access profiles](access-profiles.md)

Personal calendar, display holidays, import preview and source coverage: [calendar](calendar.md).

Office cards and selection: [shared authorised scope and contact validation](offices.md).

General request and document definitions: [batch Excel import/export](form_excel.md).

Workflow lists, scope and online operation recovery: [workflow operations](workflow-operations.md).

Person registration and personnel code: [shared person identity](person_identity.md).
Party directory, native related records and workbook operations: [party completion contract](parties-completion.md).
Personnel registration and verified identity search: [HR onboarding](hr_onboarding.md).
Office-scoped HR home and personal employment: [HR home](hr.md).

Organisation settings: [secretariat directory](secretariats.md).
Formal letters: [registration, workflow, delivery, history and reports](secretariat-correspondence.md).
Ordinary HR letters: [paged correspondence, drafts and confirmed sending](correspondence.md).
Directives: [revision, permission and reminder delivery contract](directives.md).
For directives, completed mutation receipts return a minimal acknowledgement only
after verifying the account, selected office and current directive access.
Attachment acknowledgements are rebuilt with the current private-file policy.
An unavailable acknowledgement returns `REPLAY_RESULT_UNAVAILABLE`; the original
operation is not rerun. Ordinary correspondence acknowledgements are not
replayed through the generic sync endpoint. This does not classify the saved
responses of unrelated mutation endpoints or enable the Secretariat runtime.

Private directive attachments also require a currently selected office. This
applies to the directive API, native private URLs (including inline previews) and
REST File reads. The storage locator is not an entitlement. The stricter check
is specific to directive sources; it does not change public file exposure,
regenerate old URLs, or migrate existing attachments. Flutter opens the bytes
returned by the directive API, without a separate preview authorization path.

Workflow user actions: [result forms and shared assignment](workflow-user-actions.md).
- [Confidential data in manually started workflows](workflow-confidentiality.md)

Draft path editing: [native insertion, cancellation and safe deletion](workflow-paths.md).

Wait & Scheduling: [persistent server-side waits and the mobile editor](workflow-wait.md).

Approval output destinations: [existing routes and correction history](workflow-approval-routes.md).

Workflow card operations: [status and safe native deletion](workflow-card-actions.md).

The Flutter client talks to this app only through whitelisted methods under
`asoud_erp.api.v1.*`. Each module wraps standard ERPNext/HRMS DocTypes and
controller functions; it adds Iranian localization, company scoping, and a stable
contract, never a parallel ledger or master (see `AGENTS.md`).

Module references: [module map](../backend-roadmap.md) ·
[Persian organization labels](organization-localization.md) ·
[first-office bootstrap](first-office-bootstrap.md) ·
[dashboard](dashboard.md) · [selling](selling.md) · [sales pipeline](sales_orders.md) · [payments](payments.md) ·
[stock](stock.md) · [buying](buying.md) · [HR self-service](hr_self_service.md) · [leave requests](leave_request.md) ·
[projects](projects.md) · [financial reports](financial_reports.md) · [ledger reports](report.md) · [chart of accounts](account.md) · [parties](party.md) · [payroll](payroll.md) · [POS](pos.md) · [personnel record editing](personnel.md) · [personnel file](personnel_file.md) · [personnel documents](personnel_documents.md) · [bank reference and bank details](personnel_bank.md) · [account operations](account_ops.md) · [document templates](document_templates.md) · [organization units and import](organization.md) ·
[support](support.md) · [request types](../workflow-runtime-v1.md#request-types) · [request templates](request_templates.md) ·
[login, onboarding and roles](login-onboarding.md) · [form execution](form-execution.md) · [form builder](forms.md) · [employment contracts](employment_contracts.md) · [directives](../directives-implementation.md) · [گواهی‌های اشتغال](employment_certificates.md) · [احکام استخدام](hiring_orders.md) · [personnel introduction letters](personnel_introduction_letters.md) · [salary change orders](salary_change_orders.md) · [method classification registry](registry.md)
[login, onboarding and roles](login-onboarding.md) · [form execution](form-execution.md) · [form builder](forms.md) · [employment contracts](employment_contracts.md) · [directives](../directives-implementation.md) · [گواهی‌های اشتغال](employment_certificates.md) · [احکام استخدام](hiring_orders.md) · [personnel introduction letters](personnel_introduction_letters.md) · [salary change orders](salary_change_orders.md) · [دستیار هوشمند (LLM layer)](ai_assistant.md)

## Calling a method

See [personnel dossier integration](personnel-dossier.md) for employment, external contracts, and salary drafts.

```
POST /api/method/asoud_erp.api.v1.<module>.<method>
Content-Type: application/json
Cookie: sid=...            (or Authorization: token <api_key>:<api_secret>)

{"company": "Tabaan", ...}
```

Read methods also accept `GET` with query parameters. List and object parameters
(`items`, `references`, ...) may be sent as JSON values or JSON-encoded strings.

## Response envelope

Final HR document prints share the [historical letterhead fallback](hr-document-print.md), including the additive `letterhead_missing` flag.

Frappe wraps the return value in `message`:

```json
{"message": {"ok": true, "data": {...}, "meta": {"api_version": "v1"}}}
```

`meta` may add `total`, `limit_start`, and `limit_page_length` for lists.

## Errors

See [the error contract](errors.md) for the full table, the stable `title` codes and
the additive `retryable`/`field`/`hint` keys. In short, validation and permission
failures are raised with `frappe.throw` and reach the client as standard Frappe
errors, never as `ok: true`:

| HTTP | `exc_type` | Meaning for the client |
| --- | --- | --- |
| 403 | `PermissionError` | The user's ERPNext roles or company access do not allow it. `title` is `ROLE_REQUIRED` or `COMPANY_ACCESS_DENIED`. Do not retry, do not fall back to cache. |
| 417 | `ValidationError` (and subclasses) | Input was rejected; `_server_messages` carries the translated message to show. |
| 404 | `DoesNotExistError` | The referenced record does not exist or is hidden. |
| 5xx / network | — | Transient; the client may keep the mutation in its outbox and retry. |

`sync.execute_mutation` returns `{"ok": false, "error": {"code", "message"}}`
only for its own protocol errors (`INVALID_REQUEST_KEY`, `METHOD_NOT_ALLOWED`,
`REQUEST_KEY_CONFLICT`, `REQUEST_IN_PROGRESS`).

## Machine-readable contract

`api_contract.manifest()` (and the committed [manifest](manifest.json)) lists every
public method with its read/write classification, effectful flag, pilot flag, HTTP
methods and parameter schema. It is discovery metadata, not authorization, and lists
methods only — never business data.

## Authorization

The shared [HR document role matrix](hr-documents-lifecycle.md) covers document lifecycle permissions and replay semantics.

- ERPNext roles and DocType permissions are the authority. Modules check the
  roles listed in each doc with `services.erp_documents.require_roles` (unlike
  `frappe.only_for`, it is also enforced under tests) and create/submit
  documents *without* `ignore_permissions`, so ERPNext's own permission rules,
  User Permissions and workflow states still apply.
- `company` is required on company-scoped methods and is checked with
  `services.request_access.require_company`: managers need read access to the
  Company; everyone else needs an active Employee in it.
- Self-service methods (leave, check-in, advances, issues) always act for the
  Employee linked to the session user; an `employee` argument is never accepted.

## Idempotent writes (offline outbox)

The offline outbox accepts a method when the
[method classification registry](registry.md) marks it a queued mutation: a
write-verb prefix (`create_`, `submit_`, `cancel_`, ...) or one of the exact names
in `registry.QUEUED_EXACT` (`directives.issue`/`start`/`report`/`review`/`transfer`/`close`,
`setup.set_default_office`, `workflow_request.void_native_document`,
`workflow_request.reissue_native_document`). `sync._is_mutation` reads from the
registry, so the outbox and the read/write classification live in one place. To
make a write safe to retry, call it through:

```
POST /api/method/asoud_erp.api.v1.sync.execute_mutation
{"request_key": "<uuid from the client outbox>",
 "target_method": "asoud_erp.api.v1.selling.create_sales_invoice",
 "payload": {...same arguments...}}
```

The first call runs the method and stores its envelope in `ASOUD API Request`;
later calls with the same key, method and payload by the same user return the
stored envelope. A key already used by another user is rejected with
`INVALID_REQUEST_KEY`; the same user reusing a key for a different method or
payload is rejected with `REQUEST_KEY_CONFLICT`.

## Dates, numbers and money

- Dates are ISO `YYYY-MM-DD` (Gregorian) on the wire; the client converts to and
  from Jalali for display.
- Amounts are numbers in the company currency unless a field is named `*_currency`.
- Documents keep ERPNext `docstatus`: `0` draft, `1` submitted, `2` cancelled.
  Lists also return ERPNext's own `status` text (e.g. `Unpaid`, `Paid`, `Overdue`).

## Tests

- [Temporary authenticated setup reset](setup-reset.md)

- [User-task form binding — superseded, not shipped](workflow-stage-form-binding.md)
- [Submitted request/document workflow source](workflow-submission-source.md)

- [Independent workflow template copies](workflow-templates.md)
- [Condition stage version 2](workflow-condition.md)
- [Workflow validity check and side-effect-free simulation](workflow-check.md)
- [Approval stage supplementary form](workflow-stage-supplementary-form.md)

- `asoud_erp/tests/` — pure unit tests, run anywhere:
  `uvx --with pytest pytest -q asoud_erp/tests`.
- `asoud_erp/integration_tests/` (API modules) and `asoud_erp/asoud_erp/doctype/*/test_*.py`
  (DocTypes) — Frappe integration tests on a site with ERPNext and HRMS, one module at a time:
  `bench --site <test-site> run-tests --module asoud_erp.integration_tests.test_selling_payments`.
  See [the roadmap](../backend-roadmap.md#development-bench) for creating such a site.

- [Form execution after approval](form-execution.md)
# Workflow start configuration

See [workflow start settings](workflow-start-settings.md) for the additive start-mode,
source-selection and start-audit contract on the existing APIs.

End stage: [existing settings, terminal outcomes and history](workflow-end.md).

Access profiles: [office-bound templates, account grants and open limitations](access-profiles.md).


- [Notifications and native announcements](notifications.md) — scoped inbox, bulk read, publication, read state and delivery.

- [Essential HR operations](hr_operations.md)
