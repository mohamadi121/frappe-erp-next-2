# Workflow lists and operation recovery

`workflow.list_workflows` accepts `search`, `status`, `company`, and the existing
`order_by` choices. The legacy call returns a list. Pass `paged=1` with `start`
and `page_length` (maximum 200) for `{items,next_cursor,total}`. An omitted office
covers current authorized companies only.

`workflow_runtime.list_my_workflow_tasks` and `list_my_workflow_instances` accept
`document_type` (`__no_document__` for runs without a reference) and
`sort_order` (`newest`, `oldest`, `priority`). The paged
response retains `items`, `next_cursor`, and `total`. Permission, search, type
and status filtering precede the page boundary. Optional cartable totals describe
the whole scoped inbox, independently of the visible page.

Use `workflow_operations.get_receipt` via GET or POST with `company`, `request_id`,
and `operation`. Pass the definition as `target` for `start`, or the task as
`target` for `task`, including reassignment and follow-up actions. Use
`draft`, `template` or `version-draft` for the corresponding design operation.
Results are bound to the current account and office. A successful response is
`{state:"completed",result:{...}}` or `{state:"unknown"}`. Unknown means no
committed result was found. Reading a receipt never executes or schedules an
operation. The original request identifier remains valid for a manual retry
with the same input. A known identifier with changed input is refused.

Instance stage titles, history labels and runtime configuration use the stored
graph. Runs that predate snapshots can read the original live definition.
A corrupt saved graph raises a validation error for review.

## Cartable mutation consistency

Both legacy and versioned task draft/attachment writes authorize before locking,
lock Instance then Task, and recheck owner, read access, Open status and the
Running instance/current stage under those locks. Payloads and response keys are
unchanged. Closed or reassigned tasks cannot receive drafts or new private files.
Approval comments are optional unless the stage requires them; a nonempty comment
is sent for every approval type. Reject and Return always require a reason.

`get_workflow_instance(instance, history_cursor=None)` now accepts an optional
activity-name cursor and returns `history_next_cursor` (string or null). Each
page is at most 200 visible activities in chronological order; prepend older
pages. Cursor anchors must belong to this instance and the current viewer's
authorized activity subset. An exactly full last page can yield one empty final
page. MASKED and restricted secretariat views filter by actor before the limit,
including the task detail history. Existing callers retain the newest page.

`directives.list_directives` adds `all_offices=false` and `summary=false`.
With all offices, only effective company grants with the existing directive
Employee/administrator eligibility are included. Summary lists omit body, files
and transfer candidates; each item retains its real company. File-office policy
is unchanged. Existing single-office calls and full-detail default are preserved.

`list_my_workflow_notifications` adds `paged=false,cursor=null`. Paged output is
`{items,next_cursor,unread}`; unread counts all currently permitted notifications
in the selected company (omitting company means all permitted companies). Cursors
are existing notifications owned by the caller and reauthorized against the office
and instance. The legacy list output is unchanged.

Cartable lists accept optional `view`: `all`, `active`, `archive`, `mine`,
`others`, `done`, `drafts`, `referrals`, `overdue`. These are presentation
filters applied before paging and do not mutate official status. Task `status=Any`
selects all existing task statuses. `can_act` is an additive boolean, distinct
from read permission. `due` is an additional stable sort order. Existing status
values and default view remain unchanged.

Lists add `filters` (object or JSON object) with `priority`, `date_from`,
`date_to`, `due_from`, `due_to`, `status`; dates are canonical ISO dates and bounds
are inclusive. Text search normalizes Arabic/Persian letter variants, ZWNJ and
Persian/Arabic digits on both SQL values and input. `document_type=form:<id>`
filters the stable ASOUD Form identity, including referenced request entries.
`document_catalog` contains published revision titles (`key,label,module`) for
the authorized candidate set, independently of the visible page. Summary fields
`document_type_key`, `document_type_label`, `started_by_name` and
`current_assignee_names` are additive; original identifier fields remain intact.

`keyset=1` opts into `next_cursor=after:<record-name>`; pass that as `cursor` on
the next call. The anchor must remain in the currently authorized and filtered
ordered set. New insertions before the anchor do not shift page boundaries; a
removed/revoked anchor causes an explicit refresh error. Legacy numeric `start`
paging is unchanged. History and notifications use their timestamp/name cursors.


Directive lists also accept `query,view,filters,sort_order,box,cursor`. Their
`cartable_counts` (`open,action,overdue`) cover every authorized directive in the
office scope, independently of the current list filter or page. Authorization is
applied before totals. Only lightweight native metadata is scanned; bodies/files
are loaded for detail. `summary=1` returns `after:<name>` cursors; the legacy full
list retains numeric paging. Closed and Archived directives belong to archive.
Action drafts exclude directive/request drafts. Names in search use User.full_name.


`filters.module` uses the published form revision module key and is checked before
paging/counting; directives use the existing HR catalog classification. Task detail
adds optional `draft_saved_on` from the caller's native Draft Saved activity.

Notification cursor regression: permission-error message cleanup must not overwrite the
(timestamp, name) page boundary. Unread totals remain independent of that boundary.

### Shared native notification projection

The existing notification list adds `document_type` and a permission-checked
`target: {doctype,name,company,full}`. Existing keys remain. HR and daily work use
this projection. Ordinary correspondence keeps generic titles; the legacy HR
fields remain null for its document identifiers and email content.

`mark_workflow_notification_read(notification, company=null)` rechecks current
recipient, office and target access, including offline replay.

`mark_all_workflow_notifications_read(company=null, cutoff=null, cursor=null)` is an
online POST. Omitted company resolves the active office; an unresolved office is denied. It marks at most 200 authorized unread rows per call. The first call
captures server time in `cutoff`; subsequent calls must pass the returned cutoff
and `next_cursor`. Newer notifications are excluded. Results are
`{marked,cutoff,next_cursor}`. Concurrent batches serialize on the caller's User
row; already-read rows are harmless. No business schema migration is required.


### Native Note announcement rollout

Run the normal site migration before deploying the client: patch
`asoud_erp.patches.v0_22.note_announcements` adds only custom fields and an index to
native Note. It is idempotent; existing public notes remain global, with no company
backfill. Scoped notes disable native global login popups and use the shared app list.

`personnel_file.list_announcements(company?, start=0)` retains its list response
(up to 50 authorized rows). `create_announcement` accepts optional scope, company,
department, roles/users JSON arrays, starts_on, status and important. An omitted
scope uses the active company, or the legacy administrator-only global publication.
`get_announcement(name)` rechecks visibility and returns full plain text and revision.
`mark_announcement_read(name)` is idempotent using native Note Seen By.
`update_announcement(name,payload,revision)` rejects stale revisions and requires
current office write rights; publishing additionally requires the native Note share
grant. Only the designated system administrator can manage global announcements.
Draft, cancelled, future and expired notes are excluded before pagination. Explicit
user, role and department audiences are alternatives within the selected scope.


Notification email continues through native Notification Settings and Email Queue.
The Notification Log subclass delegates its native after-insert behavior and binds the
resulting mail to the log. The Email Queue subclass rechecks the recipient and current
FULL access before native transport. Revoked or masked targets retain an Error queue
row with a generic explanation; a manual retry repeats authorization. Other native
mail is unchanged. Automatic-action email references its existing Action Execution
receipt, whose instance resolves the source for this same check. Queued is never
reported as delivered; successful per-channel receipts remain intact.

Typed notification targets may additionally include `route_type`, `route_name`,
`kind`, `calendar_id` and `date`. These select the existing workflow/form, directive
and calendar detail pages; original `document_type` and IDs remain compatible.
Announcement update/read-state writes are online-only in the existing registry.

### Bounded cartable continuation

New clients may opt into `windowed=1` with `paged=1,keyset=1`. The unfiltered
first page still returns the exact authorized total and document catalog.
Continuation pages (and first pages for a selected document type) authorize
candidate chunks until a full visible page plus lookahead is available. The
anchor is reauthorized at every continuation. These pages return `total: null`
rather than rescan all candidates for an exact total; the app retains a prior
total when available. Global metric counts remain exact when requested on the
first page. Without the option, existing total and cursor behavior is unchanged.
The database still ranks/sorts the filtered candidate set; no constant-time
performance guarantee is implied.

`cartable_due_on` is the minimum open deadline for the initiator's instance or
the caller's own open tasks on an instance started by someone else; null means
no visible deadline. The card sort and due-range filter use the same minimum.
Older instance summaries without this key retain the app's local task fallback.
