# Directives — revision and delivery contract

The existing Internal Communication / Workflow Task adapter remains authoritative.
All methods use `asoud_erp.api.v1.directives` and the existing success envelope.
Company access, active employment (or the designated site administrator), native
office document grants and sender/recipient eligibility remain cumulative.

## Issuing a draft

`issue(company, directive, request_key, version)` is POST-only. `version` is the
integer returned by `save_draft` or `get_directive`. It is mandatory: a missing,
invalid or stale version fails before creating a workflow or tasks with
«پیش‌نویس تغییر کرده است؛ دوباره دریافت کنید.» A repeated request key with the
same version replays the receipt, subject to current access. Deploy the backend
and matching client together; old clients must refresh before issuing.

## Reminders and deadlines

Only executor Report tasks inherit the execution deadline. Review and Close
tasks do not inherit it: no manager review deadline policy has been defined.
Existing manager task dates are not silently rewritten.

Notification creation checks the recipient's actual directive/office permission,
independently of their currently selected office. Reading or opening the notice
still checks the selected office. The reminder/escalation marker is written only
after a native Notification Log row was inserted successfully, in the same
transaction. Existing task locks prevent duplicate notices.

`get_directive.reminder_at` includes the server timezone offset. The client
preserves an unedited value instead of interpreting server wall time as device
wall time. `archived` is true only for Archived, never merely Closed.

## File validation

Uploads retain the existing private File store, extension/size/count policy and
request receipts. Bytes must match the existing workflow attachment content
validator. Malformed base64, wrong input types and mismatched content fail with
a Persian validation message before creating a File.

No local tests, analyzer, lint, build or E2E are run for this change, at the user's
request. Regression cases are authored for the existing GitHub jobs; no passing
CI result is asserted here. No schema migration is required for these fixes.
