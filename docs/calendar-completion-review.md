# Calendar correction review — 2026-12-29

This is a partial implementation of the requested 18-item mission, not a release approval.
Nine items have their requested code paths implemented; nine remain incomplete or blocked.
“Implemented” below means inspected code/contracts, not successful execution on a site or device.
No item is reported as wholly fixed by the previous audit: healthy existing paths were reused.

Bases: backend `c12acd5e9200f9cae996e90c4c0a2fdfefe6d85f`, frontend
`8f56c4d81e5c550e414132fb9f799478594a1d8c`, branch `fix/calendar-completion` in each repository.
Paths beginning `lib/` or `test/` below belong to Flutter; other code paths belong to the backend.

| # | Requirement | Status | Changed files and static finding |
|---|---|---|---|
| 01 | Working-calendar impact preview | Implemented | `services/working_calendar.py`, `api/v1/calendar.py`, `lib/features/calendar/working_calendar_page.dart`, repository: previews office/list, before/after, permitted employees/shifts and counts; fingerprint binds input, list version and native assignments. Final validation repeats processed-date checks and strict audit. Legacy callers retain the original version contract; new UI always supplies the preview revision. |
| 02 | Independent permissions | Incomplete | `services/permission_catalog.py`, `office_permission_profiles.py`: expose existing enforced gates without automatic grants. Independent assignable actions for each requested calendar/meeting operation are not implemented. |
| 03 | Direct-path security | Incomplete | `hooks.py`, `services/working_calendar.py`: bound native Holiday List validate/delete/rename paths now enforce office/shared/history constraints. Existing private Event/DocShare policies remain. Full target-version REST/Desk/private File coverage is not established. |
| 04 | Offline cache | Implemented | `calendar_cache.dart`, `calendar_repository.dart`, cache regression file: per-day/per-source coverage, unknown versus empty, stale retention, global denial purge, valid timestamps and scoped identity. Multi-day reconciliation remains based on overlap. |
| 05 | Conflict resolution | Implemented | `api/v1/calendar.py`, repository/page, repository privacy regression: fetch authoritative own binding outside visible range; compare, accept or edit against current version. New content receives a new mutation ID; uncertain sends retain their ID. Changed local mutations invalidate an open comparison. |
| 06 | Server reminders | Implemented | `calendar.py`, `calendar_access.py`, `daily_work.py`, `communication_access.py`, Calendar Scope schema/patch, editor: independent advance/due markers, supported minute settings, account/ownership/company rechecks and cross-office creation policy. Viewing remains office-scoped. Editing clears prior logs. Delivery has not been observed. |
| 07 | Cache/notification privacy | Implemented | `session_preferences.dart`, repository, `frappe_client.dart`, `setup_reset_cache.dart`: migrate to existing secure storage before plaintext removal, seven-day remote expiry, scoped logout cleanup, pending preservation and existing generic local notification lifecycle. |
| 08 | Official holidays | Implemented manual path | `official_holiday_import.dart`, repository/page: reviewed source/date input, preview/diff/revision and explicit removal confirmation use existing API. Coverage remains honestly unknown; a validated live provider remains unresolved, as permitted by the request. |
| 09 | Organization overlaps | Implemented | `calendar.py`, `calendar_payload.py`, page/repository: scoped overlap preview, duplicate rejection, revision confirmation and strict audit preserve receipt/version rules. Different titles are not silently merged. |
| 10 | Native meetings | Blocked | No speculative meeting schema added. Exact deployed Frappe Event schema/behavior is unavailable locally; invitation response, recurrence and complete create/edit/cancel UI remain unimplemented. |
| 11 | Independent sources | Implemented | `calendar.py`, cache/page/repository: source-specific failures and unavailable/denied states, visible stale data, refresh and merged-range coverage. Refresh currently retries the feed; it does not introduce a new single-source API. |
| 12 | Overnight/all-day intervals | Incomplete | `calendar_payload.py`, `calendar.py`, pure regression file: overnight end date, original work date, preceding-day crossing shift and real hourly intervals implemented. General native Event all-day end semantics still require deployed-version verification. |
| 13 | Backend efficiency | Incomplete | `calendar.py`: batch scope exclusion and directive classification, reuse authoritative paged task visibility. Workflow/reference permission reads and some native Event reads remain per instance/record; no performance measurement claimed. |
| 14 | Tasks/directives | Incomplete | `workflow_runtime.py`, `calendar.py`, page/repository: completed/open/overdue items, status/priority/category filters and paged undated task list. Directive priority and full reference projection remain incomplete; no synthetic due dates or SLA calculations. |
| 15 | Create/assign working calendar | Blocked/incomplete | Existing page/service gained effect confirmation only. Full creation, weekly pattern/exception management, company/shift/employee/group assignment and reassignment previews remain absent. Deployed HRMS schema/version and native assignment behavior must be verified before expanding writes. |
| 16 | Original-record details/links | Implemented | `calendar.py`, `calendar_page.dart`: actual identifiers and allowlisted native DocTypes for Event/leave/travel/shift/holiday; internal workflow task route reused. Blank identifiers do not generate links; missing times stay blank. |
| 17 | UI/UX verification | Incomplete | Calendar/working-calendar/import/queue widgets: scrolling dialogs, busy guards, readable statuses and existing RTL/Jalali style. Width/text-scale regression cases authored for 320/390/430/1200; no render/device checks executed, and the complete 18-item UI cannot be certified while features remain absent. |
| 18 | Sync center/reset | Incomplete | `sync_queue_page.dart`, repository, `setup_reset_cache.dart`, backend `setup_reset.py`: dedicated calendar queue count/status/retry/link, no general replay. Reset previews/counts calendar dependencies and blocks deletion; full dependency-ordered cleanup is not implemented. |

## Compatibility, deployment and verification limits

- Project CI pins Flutter 3.47.1 / Dart 3.13.1. Backend declares Python >=3.10,
  with Python 3.11 in CI. CI uses Frappe/ERPNext/HRMS `version-15` branches;
  the local ERPNext reference reports 15.117.0. These are not proof of the deployed
  Frappe or HRMS commit. The user was asked for the installed version/source path.
- Deploy backend first, take the normal backup, run `bench --site <site> migrate`
  for Calendar Scope `reminder_minutes` and `advance_notified_version`, restart
  scheduler/workers, then deploy frontend. No dependencies or core apps changed.
- Existing `get_personal` lookup is additive to the calendar module; new arguments
  on `save_work_holiday` are optional for old callers. API manifest and docs updated.
- Tests were authored in the existing cache/payload/integration/HTTP suites and
  new targeted Flutter privacy/widget files. No tests, builds, analyzer, lint or
  site migration were run locally, per request. No passing CI is claimed.
- CI files remain unchanged. `test_calendar` is not named in the current backend
  integration workflow loop; its presence alone does not mean that workflow runs
  it. Existing employee-schedule HTTP coverage includes the added cases.
- Static diff and whitespace review are the only verification performed. This does
  not establish SQL behavior on the target site, permission interoperability,
  rendering, notification delivery or absence of CI failures.
