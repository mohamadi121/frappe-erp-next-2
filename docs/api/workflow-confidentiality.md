# Confidential data in manually started workflows (PA-055)

A workflow instance that was started by hand (`start_workflow_instance` without a reference
document, so `reference_doctype` is empty) follows the same confidential-data policy as a
request instance. The access level of a user is decided per instance:

| Level | Who | `get_workflow_task` / `get_workflow_instance` | Raw REST (`/api/resource`, `frappe.get_list`) |
|---|---|---|---|
| FULL | the starter; a System Manager or HR Manager of the instance's office; the holder of an Open task | everything, full history | read allowed |
| MASKED | a user who decided on a task (Approve, Reject, Return, Complete, Follow Up, Blocked, Reassigned, Resubmitted) | own task only; `previous_data` with every `sensitive` field of a legacy stage replaced by `محرمانه` and files only those fields point to removed; history limited to the user's own rows | denied |
| NONE | everyone else, including a holder whose task was Cancelled without a decision, an unrelated employee, another office, and an Accounts User or Accounts Manager who is not part of the run | `PermissionError` | denied |

A holder whose task was Cancelled without a decision is denied reads (as above), but an
action on that task (`complete_workflow_task`, `save_workflow_task_draft`) is refused with a
validation error saying the task was taken by a colleague, not a generic access denial.

The office of an instance is the `company` of its workflow definition. A workflow manager
role (Accounts Manager) does not grant access to the content of runs by itself.

## Endpoints

- `asoud_erp.api.v1.workflow_runtime.get_workflow_task(task)`: unchanged arguments and keys.
  For a manual instance, `previous_data` is masked for MASKED and `history` keeps only the
  caller's rows. A NONE holder gets `مشاهدهٔ این وظیفه برای شما مجاز نیست.` and an
  `ASOUD Security Audit` row (`task.read_denied`, details `instance`).
- `asoud_erp.api.v1.workflow_runtime.get_workflow_instance(instance)`: unchanged keys;
  `activities` keeps only the caller's rows for MASKED; NONE gets
  `شما به گردش‌کار این درخواست دسترسی ندارید.`
- Raw REST on `ASOUD Workflow Task`, `ASOUD Workflow Instance`, `ASOUD Workflow Activity`
  (and private files attached to such a task) is FULL only. The list scope
  (`request_access.unlinked_instance_query`) also applies to instances started from a
  standard document: starter, holder of an Open task, or a System/HR Manager of the office.

Versioned action stages (`action_contract_version = 1`) and form-entry starts already drop
sensitive and file values from `previous_data` for every viewer; they are unchanged.

## Not changed

- Request instances (`ASOUD Workflow Request`) keep their PA-055 behaviour, with one addition: for a MASKED viewer, `previous_data` also masks the `sensitive` fields of later legacy User Task stages (each stage by its own `form_fields`), not only the request form fields.
- A System Manager of the office is FULL through the workflow endpoints, but not through raw REST (see below).
- Instances started from a form entry or an internal communication keep their own rules.

## Runs started from a document

A run whose reference is a standard document (not a request, form entry or communication) uses the same levels as a manual run. The user must also be able to read the reference document; reading it is no longer enough to see task content, attachments or history.
In the raw document/REST layer (`get_list`, `get_doc`, File download) a System Manager is not a privileged reader: only the starter, the holder of an Open task and an HR Manager of the office read raw. The workflow endpoints still give the office System Manager FULL.
