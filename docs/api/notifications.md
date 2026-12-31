# Notifications and native announcements

All paths below start with `asoud_erp.api.v1.`. Authentication is required. Native
Notification Log, Note, Event, Notification Settings and Email Queue remain the stores.
No external push service or new business queue is introduced.

## Notification APIs

| Method | Arguments | Response / access |
| --- | --- | --- |
| `workflow_runtime.list_my_workflow_notifications` GET | `company?`, `unread_only=0`, `cursor?`, `paged=0` | Legacy list stays supported (up to 200 rows); paged mode includes items, unread count and cursor. Only current recipient, active office and current document access. |
| `workflow_runtime.mark_workflow_notification_read` POST | `notification`, `company?` | Rechecks current target access, including an already-read row. Unknown/foreign targets return a generic permission error. Existing replay uses the same policy. |
| `workflow_runtime.mark_all_workflow_notifications_read` POST | `company?`, `cutoff?`, `cursor?` | `{marked, cutoff, next_cursor}`; first call fixes server cutoff, further calls preserve it. At most 200 writes per call. Newer notices stay unread. Online only. |
| `hr.list_notifications` GET | `limit_start=0`, `limit_page_length=30`, `company?` | Same authorized projection and count policy; correspondence retains its generic legacy shape. |
| `calendar.read_alert` POST | `company`, `name` | Existing `{saved:true}` shape, delegated to the shared read check. |

Additional target metadata selects existing workflow, form, directive, calendar and
native document pages. FULL exposes authorized text; MASKED exposes only a generic
notification and authorized destination; NONE contributes neither items nor count.
The unread count is independent of page size, cursor and unread display filter.

## Announcement APIs

| `personnel_file` method | Arguments | Response / access |
| --- | --- | --- |
| `list_announcements` GET | `company?`, `start=0` | Up to 50 authorized rows in modified/name order, with important/read/scope/company. Publication and audience filters precede the limit. |
| `get_announcement` GET | `name` | `{name,title,content,revision,important}` with full plain text, after current visibility check. |
| `mark_announcement_read` POST | `name` | `{name,read:true}` using idempotent native Note Seen By. Online only. |
| `create_announcement` POST | Existing title/content/expire_on; optional company/scope/department/roles/users/starts_on/status/important | Existing list response plus meta.created_note and meta.revision. Roles/users may be JSON arrays, each at most 200. |
| `update_announcement` POST | `name`, whitelisted `payload`, `revision` | `{name,revision,status}`. Stale revision is rejected. Online only. |

Company notes require the selected office and existing Note grants: create/write,
share for publication, read for viewing. Only the designated system administrator
may manage global notes. Department, role and selected-user audiences are alternatives
within the scope. Published notes respect inclusive end date and start datetime;
draft/cancelled/future/expired notes are invisible through reader APIs. Missing or
inaccessible notes return a generic Persian permission error. Invalid fields/dates
and stale revisions return validation errors without document contents.

Run the normal site migration before enabling these APIs. The idempotent
`v0_22.note_announcements` patch adds custom fields and an index to native Note.
Existing public notes remain global, without guessed company backfill. Scoped
notes disable native global login popups, which do not apply audience filtering.

## Delivery and preferences

Native Notification Settings keep optional native email preferences; existing calendar
phone reminder preferences remain unchanged. Mandatory business tasks and their
notification history are not deleted when optional email is disabled. Send Notification
honors its configured channels: an in-app receipt does not also trigger implicit native
email. Explicit email is queued once under its Action Execution receipt; queued does
not mean delivered. Native queue status remains the delivery audit.

Immediately before transport, notification mail rechecks enabled recipient, source
office access and current FULL source access. A revoked recipient leaves an Error queue row
with a generic explanation. Retry rechecks access; no protected content is logged.
Native after-commit realtime callbacks and transaction rollback behavior are preserved.

## Validation and known performance boundary

Regression sources cover paging/count/cutoff, role/office/current-access boundaries,
native Note lifecycle/read state and late session responses. No tests, builds, lint,
analyze or bench commands are run locally; execution belongs to GitHub CI.

Notification scans use bounded batches. Note audiences, ordinary correspondence and calendar targets are authorized in batches using their existing source rules; repeated workflow targets are cached per batch. Existing
source ACLs still perform record-specific checks for distinct workflow targets; this
is not a claim that all source-specific permission queries are fully batched. Removing
those queries requires a shared batch projection in the existing access services,
with parity coverage for secretariat and masked-history rules.

## Final notification corrections

Creation and transport resolve the source office independently of the recipient's
selected office. Read/list/count/read-replay remain selected-office scoped. Managed
role recipients must hold the requested effective native role in the source office.
Task assignment/deadline notices reference the actual task; request events reference
the actual request. A reminder success timestamp requires a persisted notification.
Background mobile refresh revalidates the loaded window without discarding pagination.
`hr.list_notifications` accepts optional `company`; the existing response is unchanged.

### Announcement editor and delivery

`personnel_file.list_announcements(management=1, company?, start=0, search='', option_start=0)`
returns `{items, can_create, can_write, can_publish, can_global, company, options}`.
Only this opt-in mode changes the response shape. Items contain `name,title,revision`;
options contain `department,roles,users`, with `{name,label}` rows and 50-row paging.
Create/write/share are the existing Note grants in the selected office. A user without
management rights receives empty editor data and false capabilities. Only the designated
site administrator gets global publication. There is no new assignable permission.

`get_announcement(name, management=1)` requires Note write access and returns the normal
detail plus `scope,company,department,roles,users,starts_on,expire_on,status,can_write,can_publish,delivery_failed`.
The arrays and revision are passed back to existing `update_announcement`. Normal reader
calls still cannot see drafts/cancelled/expired records. `create_announcement` is online-only
on both sides, so retrying an offline queue cannot unexpectedly publish a second note.

Migration `v0_22.announcement_delivery` adds hidden, read-only delivery/cursor/attempt/retry fields to
native Note. Only a new note or an explicit transition to Published opts into delivery.
The existing minute scheduler locks each note and processes 200 candidate recipients at
a time, with native audience checks, per-note savepoints and Notification Log deduplication.
A failed chunk rolls back its logs and cursor; other notes continue. Failures use backoff
and stop after five attempts, exposing `delivery_failed` to the editor. After resolving
the cause, the publisher can return the note to Draft and publish again; existing logs
still deduplicate delivery. Editing content does
not replay the event. Native legacy notes are not opted in or backfilled. Reading a Note
marks that recipient's related logs read; reading a log remains reflected in Note listing.

### Self-service preferences

`workflow_runtime.get_notification_preferences()` returns
`{enabled: bool, enable_email_notifications: bool}` from native Notification Settings.
`save_notification_preferences(payload)` accepts only those two boolean switches and
returns the same shape. These are authenticated self-service exceptions, not office-wide
permissions: the target is always the enabled session user and cannot be supplied by a caller.
Native write permission is rechecked. Writes are online-only. Invalid payloads return
«تنظیمات اعلان معتبر نیست.»; an inactive/guest account is denied.

Optional announcement, calendar and automatic-action in-app channels honor `enabled`.
Explicit automatic-action email and queued notification mail honor `enable_email_notifications`.
Skipped automatic channels are recorded as `status=skipped, reason=recipient_preference`,
not as sent. Required workflow notifications, tasks and existing history remain intact.
The calendar's existing per-device preference remains independent and is not modified.
The implementation reuses the [native Frappe v15 settings](https://github.com/frappe/frappe/blob/version-15/frappe/desk/doctype/notification_settings/notification_settings.py).

### Reminder outcomes and deployment

Calendar Scope gains `delivery_attempts`, `delivery_retry_after`, and `skipped_version`.
Ineligible event versions are skipped without changing `notified_version`. Transient
failures retry with backoff, at most five attempts per version; editing the personal event
resets delivery bookkeeping. The scheduler processes at most 200 candidates per run.
Workflow reminder failures keep `reminder_sent_on` empty and remain retryable only within
the existing pre-deadline window. A successful insert and the success marker share the
same savepoint/transaction. `escalated_on` still describes the existing escalation action,
including reassignment; it is not an email-delivery receipt.

Run the normal site migration before enabling the matching frontend. No core framework
or CI changes are included. These changes have static review and unexecuted regression
sources only; no local test/build/analyze/lint/bench success is claimed.

### Follow-up: effective access, reminder attempts, audience edits

- `personnel_file.list_announcements(management=1, audience_scope="Company"|"Global")`
  accepts an optional scope for the existing audience picker. Global options are available only
  to the designated site administrator; Company options and submitted explicit users must
  be eligible for that office. The response shape is unchanged.
- Published audience changes restart the existing Note recipient cursor, preserving existing
  Notification Log deduplication. Content-only edits and migration do not replay publication.
- Workflow reminders use two hidden Task fields, `reminder_attempts` and `reminder_retry_after`;
  both workflow/directive scheduler paths respect five attempts, exponential delay and the
  original deadline. A successful insert alone sets `reminder_sent_on`. Editing the assignee
  or deadline resets failed-attempt bookkeeping. Existing success markers remain untouched.
- The current-office notification list batches ordinary request, unlinked-run, task and
  unreferenced submitted-form PA-055 projections. Guarded, formal, directive and native-document
  source rules remain on their authoritative record checks; audit writes and rare submitter
  history checks remain record-specific. No persistent authorization cache is introduced.
- Source-office creation for formal-letter workflows uses the same content, membership,
  company and action checks; the read/list path stays selected-office scoped. Managed role
  privileges use the existing effective native roles of that company. Old unmanaged accounts
  retain the existing legacy role policy.
- Overdue task notices point to the task, with recipient authorization revalidated.
- The Flutter refresh window compares the exact `(creation, name)` order rather than
  only the timestamp, and the publication editor supplies the selected audience scope.

Migration: sync Task fields and apply `asoud_erp.patches.v0_22.workflow_reminder_retry`
before using the new schedulers; the patch initializes old retry counters and adds participant/source lookup indexes. No migration or application tests were run for this follow-up.
