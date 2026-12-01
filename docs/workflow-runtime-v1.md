# ASOUD workflow runtime v1

Workflow stages can target an ERPNext role, department, a specific Employee, the
user who initiated the workflow, every active Employee of the initiator's
department (`Initiator Department`), or the initiator's direct manager
(`Direct Manager`, the Employee `reports_to`). Initiator-relative assignments
always resolve from the immutable `started_by` value of the workflow instance
and the initiator's active Employee record in the workflow company; a missing
manager or an empty department stops the step with a validation error.
Specific Employee and department assignments resolve only to active Employees that
have an active ERPNext User account. The Employee identifier is persisted in the
workflow definition; display names are never used as relational identifiers.

Runtime records are stored in `ASOUD Workflow Instance` and `ASOUD Workflow Task`.
Users can list only their own tasks through the API and cannot complete another
user's task. Network failures may activate the Flutter in-memory preview, while
permission and validation failures remain visible and never become fake success.
Initiators can list their own sent instances and inspect the current stage, open
assignees, referenced ERPNext document, and ordered activity timeline. Instance
details are also available to task assignees and system/accounting managers.

Workflow assignments create standard Frappe v15 `Notification Log` records for
the assignee. Completion, approval, rejection, and return actions notify the
workflow initiator. The API exposes only the current user's workflow
notifications and validates ownership before marking one as read. This phase is
in-app only; external push delivery is intentionally deferred until production
server credentials and delivery infrastructure are available.

User Task and Approval stages may define a deadline in minutes, hours, or days,
an optional pre-deadline reminder, escalation roles, and explicit automatic
reassignment. New tasks persist their calculated due/reminder timestamps. An
hourly scheduler sends each reminder and overdue escalation once. Overdue tasks
remain with their original owner unless automatic reassignment was explicitly
enabled and at least one active user resolves from the configured escalation
roles; every reassignment is written to workflow activity history.

The runtime supports User Task, Approval, System Action, End, and safe Condition execution.
Condition values may come from a whitelisted field on the referenced ERPNext
document or from the latest completed workflow form. Supported operators are
`Is Set`, `Equals`, `Not Equals`, `Contains`, `Greater Than`, and `Less Than`.
Every condition requires exactly one true and one false transition; the selected
result is written to the immutable activity history before the destination task
is assigned. Arbitrary expressions are never evaluated. Wait execution remains
blocked until its scheduler-based executor is implemented.

## Decision routes

Approval destination settings use the existing `save_stage_routes` contract.
Approval route targets are current stage IDs from the same definition. Approve
cannot target an End whose outcome is not Completed. A direct Reject-to-End
always terminates this instance as Rejected, without modifying the End's shared
configuration. Reject may still target an existing handling stage. Empty Return
uses this instance's completed human-task history, including modern result forms;
no new request or station is created. Missing targets must be reselected.
Approval forward destinations cannot be preceding stages; an explicit correction
destination must be a preceding human stage of the same definition (User Task or
Approval), already completed in this execution when the decision is made.
Precedence follows existing forward connections, excluding
Reject/Return edges; it does not depend on canvas coordinates or sequence numbers.
All submitted destinations are validated before any connection is changed.
An empty Reject retains the existing Rejected outcome; empty Return retains the
existing history-based correction selection. No design stages are generated.
`comment_required` remains the backward-compatible setting, labelled in the app
as requiring an approval comment. Reject and Return always require a reason at
runtime, even when legacy `reject_comment_required` is false. No data migration
or runtime history rewrite is required.

`workflow.save_stage_routes(definition, stage, routes)` sets a stage's exits by
decision: `Approve`/`Reject`/`Return` for Approval, `Complete`/`Reject`/`Return`
for User Task and `Success`/`Error` for System Action. Each route is a standard
`ASOUD Workflow Transition` with `condition_json = {"action": ...}`; an empty
target removes it. Saving the main route (Approve, Complete, Success) replaces
the unlabeled default route the designer creates. Without its own route a
rejection ends the instance as Rejected and a return goes back to the latest
editable user task; only forward decisions fall back to a single default route.
A `Return` route must point at an earlier executable stage: the server refuses a
`Return` whose target is an `End` or `Wait` stage (a return is for correction, not
termination). `Reject` -> `End` stays allowed (the "end as rejected" path).

Stage settings stored with the configuration: `description`,
`reject_comment_required` (User Task and Approval), and for User Task
`allow_draft` (drafts rejected when off), `require_all_fields` (every form field
becomes required on completion) and `allow_edit_after_submit` (stored for the
client; not enforced yet).

## System actions

A System Action stage runs as soon as it is reached, in the transaction of the
decision that reached it, inside a savepoint:

| `action_type` | Configuration | Effect |
| --- | --- | --- |
| `Create Document` | `document_template`, `transfer_values`, `document_remark` | Inserts the ERPNext document of an [`ASOUD Document Template`](api/document_templates.md) (draft, or submitted when the template says so). |
| `Change Status` | `request_status` (label) | Sets `display_status` on the `ASOUD Workflow Request`; the request's own `status` is unchanged. |
| `Send Notification` | `target_roles`, `notify_initiator`, `message` (`{{RequestNo}}`-style placeholders) | In-app `Notification Log` to the role users and/or the initiator. |

Calling external APIs is not a system action. On failure the savepoint is rolled
back, a `System Action Failed` activity records the error, and the `Error` route
is followed; without one the instance becomes `Failed` and System Managers are
notified. A success writes `System Action Succeeded` with the created document in
`reference_doctype`/`reference_name`, then follows the `Success` route (or the
single unlabeled route).

## Request access

A generic request (`ASOUD Workflow Request`) is readable by its owner, System and
HR Managers, and any user holding a task on its workflow instance, so a
department colleague or direct manager can open the request they act on.

Task forms support server-side validation, drafts, private attachments up to 10 MB,
final responses, an immutable activity trail, rejection, and return to the previous
editable user task. Reviewers and approvers receive read-only context from completed
form stages. A return always requires a reason, preserves the latest submitted data
as the correction draft, and cancels sibling tasks before reassignment. Reject also
cancels sibling tasks to prevent a second decision. Flutter offline records are
explicitly local-only and are not treated as ERPNext transactions.

### Idempotent task completion and bounded history

`complete_workflow_task` accepts an optional `request_id` (8–64 chars of
`[A-Za-z0-9_-]`, validated like the start endpoint's). The id is stored on the
completion activity's `change_json`. If the client re-sends the same `request_id`
after the decision was already applied (a network retry), the server returns the
stored result instead of throwing "task already completed". A different or missing
`request_id` on a completed task is still rejected.

`get_workflow_task` and `get_workflow_instance` return at most the newest 200
`ASOUD Workflow Activity` rows (returned oldest-first for the timeline), so a long
history never loads unbounded rows into memory.

The cartable list endpoints (`list_my_workflow_tasks`, `list_my_workflow_instances`,
`list_my_workflow_notifications`) refuse a guest (no signed-in account) with a
permission error. `upload_workflow_attachment` verifies the file's actual bytes
(magic numbers) against its extension before storing it. A user who already acted on
an instance keeps read access to its detail and history after a task was reassigned
away from them.

### Shared open-task rule

The home counter (`dashboard.get_home_summary` → `open_documents.my_open_tasks`), the
cartable list (`list_my_workflow_tasks`) and "needs my action" all use **one** rule,
built in `services/open_tasks.py`. A task is counted when it is still assigned to the
user, still `Open`, visible under the cartable's directive-access rule, and (for an
office scope) belongs to that office. On top of that, an action stage whose authorised
assignees no longer include the user (the user lost the role/department/company access
after being assigned) is **not** actionable and is not counted. Done, cancelled and
reassigned-away tasks are never counted. The counter is a **task** counter, never a
request counter: a request with three actionable tasks for one user counts 3. Counters
are computed on read from the same query, never cached, so they update after
act/reassign/cancel/office change.

`list_my_workflow_tasks` and `get_home_summary` accept an optional office scope:

- `company=<office>` — one office; the task's office is its instance's workflow
  company (`task → instance → workflow_definition → company`). An office the user may
  not access is refused with the existing permission error, never silently ignored.
- `all_offices=1` — every office the user may access.
- neither — every office the user may access (backward compatible; the app passes the
  active office explicitly).

### Batch instance summaries and standard-document attachments

`get_workflow_instance_summaries(names)` returns the summary of up to 100 instances
in one call (the cartable's "missing summaries" batch). `names` is a list or a JSON
string of a list; each name is checked with the same per-instance access rule as
`get_workflow_instance`, and instances the caller cannot read (or that do not exist)
are **omitted** from the response. More than 100 names is refused with a Persian
error. This replaces the client's per-instance `get_workflow_instance` loop.

A task attachment on a workflow that references a standard ERPNext document (e.g.
Purchase Order) is readable by anyone with native read permission on that document
(`workflow_record_permission` delegates to `frappe.has_permission` on the reference),
instead of always being denied.
# Request types

A request type is an `ASOUD Workflow Definition` on `ASOUD Workflow Request`. Its
presentation metadata (short title, category, icon, list visibility) lives on the
definition and is edited through `update_request_type_info`. `allow_user_submission`
and the Start stage's `initiator_roles` are enforced by `create_request`, and
`request_options` lists only the types the current user may submit.

The form is the User Task directly after Start. Besides the scalar types, fields may
be `Multi Choice`, `User`, `Department` or `Item Table`. These never introduce new
masters: a User value must be the ERPNext user of an active Employee of the request
company, a Department must belong to that company, and item rows reference ERPNext
`Item` records. Item rows reuse ERPNext's end-of-life check and
`get_conversion_factor`; the stored row carries `item_name`, `stock_uom`,
`conversion_factor` and `stock_qty`. `request_field_options` returns the choices
for these fields from the same masters. Fields also keep an optional
`default_value`, `help_text` and `show_in_list` flag.

When the form stage's task goes to the requester (assignment `Initiator`),
`create_request` completes it with the submitted values, so the request moves on
to its next stage (for example the direct manager's approval) at once.
`get_request` also returns `requester_name`, `creation` and `display_status`.

The requester can still act on a request in progress:

| Method | Rule |
| --- | --- |
| `update_request(name, subject, values, attachments, remove_attachments)` | Allowed until a stage other than the form has been completed (otherwise `REQUEST_NOT_EDITABLE`). Files can be added and removed; an attachment key missing from `values` keeps its file. The form stage's response is updated, so later stages see the corrected values. Writes an `Edited` activity. |
| `cancel_request(name, reason?)` | Cancels open tasks, sets the instance and request to `Cancelled` and writes a `Cancelled` activity. |

## System request templates

Purchase, supply and leave requests are system templates of this same engine:
`ASOUD Workflow Definition` rows with `template_key`, `template_version` and
`is_system_template`, seeded per company by `request_templates.seed`
(`after_migrate` and `Company.after_insert`), and described in code by a
`TemplateSpec`. Request numbers, the `status_key` model, the filterable list,
comments, per-row attachments and the post-approval native documents are
documented in [request templates](api/request_templates.md). The form stage of a
system template is locked in the designer (`save_stage_settings` refuses it);
approvers can still be redesigned. The `status_key` of a request is mirrored from
its instance by a hook, and `complete_workflow_task` runs the template validation
when the requester corrects the form after a Return.

# Purchase request integration

> Legacy path for purchasing staff (Purchase User). It writes a `Material Request`
> directly. The employee-facing requisition form is the `purchase` request template.

`create_purchase_request` creates an ERPNext v15 `Material Request` with
`material_request_type = Purchase`, resolves the single active and ready ASOUD
purchase workflow for the company, and starts an ASOUD workflow instance that
references the created document. The whole request runs in the same Frappe
transaction, so failure to start the workflow prevents a partial committed
request.

`purchase_request_options` returns enabled purchase items and non-group
warehouses of the requested company. `list_my_purchase_requests` returns only
purchase requests owned by the current ERPNext user.

All three endpoints require `company` to be one the caller may read
(`request_access.require_company`), so a Company User Permission limits both the
option lists and the request list to that company; a foreign `company` raises
`PermissionError`. The item master is instance-wide (ERPNext keeps `Item`
without a company), so it is not filtered by company.

# Automatic action extension

Schema-2 automatic actions, their deployment prerequisites, restricted service
identity and limitations are documented in [automatic-actions-v2.md](automatic-actions-v2.md).
Legacy stage configuration remains supported; automatic execution now requires
the configured restricted service identity, and document creation observes native
permissions. The older permission-bypass description below is historical.

## Paged workflow lists (app contract)

`list_my_workflow_tasks` and `list_my_workflow_instances` return the legacy list
(`meta.total`) unless the caller sends `paged=1`. With `paged=1` the response is
`{items, next_cursor}`; send the returned `next_cursor` back as `start`.

- Each database page reads 200 rows. Access checks (`directive_for` and
  `workflow_permission`) run after that read, so `items` can hold fewer than 200 rows,
  or none, while `next_cursor` is still set.
- `next_cursor` is `null` only when the raw database page was shorter than 200 rows.
  It is never derived from the visible `items`.
- The client must keep requesting while `next_cursor` is not null, including after an
  empty page, and must stop only on `next_cursor: null`.
- Non-paged callers keep the full legacy list and are not affected.

The directive cartable (`directives.reports`, `directives.history`) uses 50-row pages
with access scope applied inside the query before `LIMIT`, so those pages are not short.
