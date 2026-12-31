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
| `hr.list_notifications` GET | `limit_start=0`, `limit_page_length=30` | Same authorized projection and count policy; correspondence retains its generic legacy shape. |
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
