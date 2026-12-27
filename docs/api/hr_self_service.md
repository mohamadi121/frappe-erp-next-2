# HR self-service — `asoud_erp.api.v1.hr_self_service`

Employee requests on HRMS documents act for the **active Employee linked to
the session user**. Check-in capture accepts the original company and Employee ID
only to verify the employment selected when the device recorded the event. The
Employee must belong to a company the session can access and must match the
session's selected office when one is set. A user without exactly one eligible
active Employee in the selected office gets `PermissionError`. Document operations also check the
document company when present. The HR review methods below use reviewer permissions
and an explicit company. HRMS keeps its own rules
(leave balances, holidays, approvers, accounting of advances and claims).

## Leave (مرخصی) — Leave Application

| Method | HTTP | Purpose |
| --- | --- | --- |
| `get_my_leave_summary(date?)` | GET | balances per leave type (HRMS `get_leave_details`), leave approver |
| `get_leave_days(leave_type, from_date, to_date, half_day=0, half_day_date?)` | GET | working days the leave would take (holidays excluded per Leave Type) |
| `create_leave_application(leave_type, from_date, to_date, reason?, half_day=0, half_day_date?)` | POST | an `Open` application addressed to the HRMS leave approver |
| `list_my_leave_applications(limit_start, limit_page_length≤50)` | GET | |
| `cancel_leave_application(name)` | POST | withdraw one's own application while still Open and unsubmitted (status `Cancelled`) |
| `list_leave_approvals()` | GET | open applications where the session user is the leave approver |
| `approve_leave_application(name)` · `reject_leave_application(name, reason?)` | POST | approver (or HR Manager) sets status and submits |

Balance row:
`{"leave_type": "Casual Leave", "total_leaves": 10, "expired_leaves": 0, "leaves_taken": 2, "leaves_pending_approval": 1, "remaining_leaves": 8}`.
Each row also carries `hourly_leaves_taken`, `available_leaves` (`remaining_leaves - hourly - pending`) and
`category` (`annual`, `sick`, `unpaid`, `other` or empty): HRMS does not see the hourly leave of the
[leave request form](leave_request.md), so its own keys are left as HRMS reports them.
The leave approver comes from the Employee (or Department approvers) in HRMS.

## Check-in — Employee Checkin

`create_checkin(log_type, latitude?, longitude?, device_id?, request_id?, occurred_at?, offline_replay=false, company?, employee_id?)`
accepts an ISO 8601 device timestamp with an explicit UTC offset and an optional UUID request identifier.
Direct online calls create a native Employee Checkin using the server receipt time. The device timestamp
does not determine the online Employee Checkin. Offline replay requires the original timestamp, UUID
and original company and Employee ID. Every replay is held for review before it reaches native attendance. Old queue entries
without an original timestamp are refused and remain available to their owner for manual resolution.
The same Employee and request identifier return the original result, including after a lost response.

Offline timestamps more than five minutes ahead of receipt are held with a visible clock warning.
Pre-employment timestamps are flagged. An HR Manager or System Manager of the company can inspect
pending rows using `list_checkin_reviews(company, limit_start?, limit_page_length?)` and resolve them
with `review_checkin(company, review_id, decision, reason)`. Approval creates exactly one native
Employee Checkin from the recorded device timestamp converted to the configured site time zone.
Times still in the future at review, more than five minutes ahead of receipt, or outside
employment require rejection and a corrected registration. The reviewer must have read access
to the Employee, may only review another employee's receipt, and needs native Employee Checkin
create permission to approve it.
`list_my_checkin_reviews(limit_start?, limit_page_length?)` exposes the user's own review state separately
from the confirmed native attendance list. Responses include `status`, `occurred_at`, `received_at`
and the linked Employee Checkin after approval. Review reasons and reviewer identities are audited in
the receipt. Receipt review and native check-in writes are atomic.

| Method | HTTP | Purpose |
| --- | --- | --- |
| `create_checkin(log_type, latitude?, longitude?, device_id?, request_id?, occurred_at?, offline_replay?, company?, employee_id?)` | POST | Record an online `IN` or `OUT`, or submit original offline evidence for review |
| `list_my_checkins(from_date?, to_date?, …)` | GET | newest first |
| `list_my_checkin_reviews(limit_start?, limit_page_length?)` | GET | employee's pending and rejected receipts |
| `list_checkin_reviews(company, limit_start?, limit_page_length?)` | GET | company's pending receipts restricted to Employees visible to the reviewer |
| `review_checkin(company, review_id, decision, reason)` | POST | approve or reject pending evidence as an authorized reviewer |

## Mission (مأموریت) — Travel Request

| Method | HTTP | Purpose |
| --- | --- | --- |
| `mission_options()` | GET | travel types, purposes (`Purpose of Travel`), expense types |
| `create_travel_request(travel_type, purpose_of_travel, itinerary, description?, costings?)` | POST | a draft for the session user's Employee |
| `list_my_travel_requests(…)` | GET | |

`itinerary`: `[{"travel_from", "travel_to", "departure_date", "arrival_date"?, "mode_of_travel"?}]`
(mode ∈ Air, Rail, Bus, Taxi, Car, Other). `costings`:
`[{"expense_type", "total_amount", "comments"?}]`.

## Salary advance (مساعده) — Employee Advance

| Method | HTTP | Purpose |
| --- | --- | --- |
| `create_employee_advance(amount, purpose, posting_date?)` | POST | a draft in company currency; the expense approver submits it |
| `list_my_employee_advances(…)` | GET | with paid and claimed amounts and HRMS status |

Paying the advance is an accounts task:
[`payments.create_payment_entry`](payments.md) with `party_type=Employee` and a
reference to the Employee Advance.

## Expense claim — Expense Claim

| Method | HTTP | Purpose |
| --- | --- | --- |
| `create_expense_claim(expenses, remark?)` | POST | a draft; `expenses`: `[{"expense_type", "expense_date", "amount", "description"?}]` |
| `list_my_expense_claims(…)` | GET | |

The expense approver approves the claim in HRMS.

## Payslips, attendance and holidays (read-only)

| Method | HTTP | Purpose |
| --- | --- | --- |
| `list_my_salary_slips(limit_start, limit_page_length≤50)` | GET | issued (submitted) salary slips, newest period first |
| `get_my_salary_slip(name)` | GET | one issued slip with `earnings` and `deductions` (`component`, `abbr`, `amount`), payment days and totals |
| `list_my_attendance(from_date, to_date)` | GET | submitted Attendance in a range of at most 100 days: status, leave type, shift, working hours, in/out, late/early flags |
| `get_my_holidays(from_date, to_date)` | GET | holidays and weekly offs of the Holiday List that applies to the employee |

Payroll itself (Salary Structure, Payroll Entry) stays in HRMS; these methods only
show employees their own results.

## Where this module steps outside standard HRMS permissions

Both exceptions fix the employee to the session user before writing:

- **Travel Request**: HRMS grants it to System Manager only, so
  `create_travel_request` inserts on the employee's behalf. Lists and reads are
  limited to the caller's own Employee.
- **Withdrawing a leave**: HRMS keeps `status` writable only by approvers;
  `cancel_leave_application` sets `Cancelled` for the owner of an open, unsubmitted
  application.

## Site configuration HRMS needs

- A **Holiday List** on the Employee or Company (leave day counts).
- A **Leave Allocation** per employee and leave type (balances).
- A **leave approver** on the Employee or its Department.
- For advances: the company's *Default Employee Advance Account*, of type
  **Receivable**.
- For expense claims: a default account per company on each **Expense Claim Type**.

Missing configuration comes back as a `ValidationError` with HRMS's message.


`list_my_attendance(from_date, to_date, report=0)` preserves the legacy list by default.
With `report=1`, it returns the same dossier attendance report documented in
[personnel_file.md](personnel_file.md#monthly-work-report-additive), authorized solely
for the active session Employee. The app requests the Jalali month and displays the
server minute summary. Network failures are errors with retry, not empty attendance.


Personal attendance and check-in reads enforce native Employee/document permissions and existing office/branch subject scope. `list_my_checkin_reviews` includes approved receipts as well as pending/rejected ones; native check-ins add the receipt `status` alongside `request_id`. Consumers deduplicate by `request_id` and use native `attendance` to distinguish processed logs. `list_my_attendance(report=1)` shares the dossier report, including per-metric partial totals and explicit state. No new queue or storage is introduced.
