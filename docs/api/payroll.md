# Payroll — `asoud_erp.api.v1.payroll`

Payroll processing on HRMS. What each person earns and what is deducted
(insurance, tax, allowances) is configured in HRMS **Salary Components** and
**Salary Structures**; this module runs the process. Employees read their own
results through [`hr_self_service`](hr_self_service.md#payslips-attendance-and-holidays-read-only).

Roles: HR Manager (and System Manager) run payroll; HR User may also assign
structures.

```
Salary Structure (HRMS) ─▶ create_salary_structure_assignment ─▶ create_payroll_entry ─▶ draft Salary Slips
                                                                   submit_payroll_salary_slips ─▶ submitted slips + accrual Journal Entry
```

| Method | HTTP | Purpose |
| --- | --- | --- |
| `payroll_options(company)` | GET | active submitted salary structures, frequencies, payroll payable account, cost center, currency |
| `list_salary_structure_assignments(company, employee?, …)` | GET | |
| `create_salary_structure_assignment(employee, salary_structure, from_date, base, variable=0, payroll_payable_account?, submit=1)` | POST | `base`/`variable` feed the structure formulas |
| `create_payroll_entry(company, start_date, end_date, posting_date?, payroll_frequency=Monthly, department?, branch?, designation?, validate_attendance=0)` | POST | selects employees with a matching assignment and creates draft slips; above 30 employees HRMS queues it (status `Queued`) |
| `submit_payroll_salary_slips(payroll_entry)` | POST | submits the draft slips; HRMS books the accrual journal entry |
| `list_payroll_entries(company, …)` · `get_payroll_entry(name)` | GET | entry with its slips (`gross_pay`, `total_deduction`, `net_pay`) and totals |

From the personnel file, call `payroll_options(company, initial_employee)`
for permitted structures and the native Employee's earliest date. Save via
`create_salary_structure_assignment(..., initial_only=1, submit=0)`. This
mode permits only a new native draft, always uses the company's payable
account and the selected structure's currency, and serializes repeated
initial requests on the Employee record. Any existing non-cancelled
assignment (including a draft or future assignment) blocks this initial path.
Submission and payroll calculation remain in HRMS. This does not create a
payslip, journal entry or payment.

## Site configuration HRMS needs

- Company: *Default Payroll Payable Account* and a default *Cost Center*.
- Every Salary Component: an account per company (used by the accrual entry).
- Employees are matched by company, currency, frequency and the assignment's
  payroll payable account; `create_salary_structure_assignment` defaults it to
  the company's.
- With `validate_attendance=1`, attendance must be marked for the period.

Example (tested): structure with `ASOUD Basic = base` and `ASOUD Insurance = base * 0.07`,
base 30,000,000 → gross 30,000,000, deductions 2,100,000, net 27,900,000.
# Salary and benefit records (Phase 4)

`payroll.get_employee_compensation_records(company, employee, limit_start?, limit_page_length?)`
returns an office-scoped list of the Employee's native Additional Salary records
and the approved Salary Structure component definitions attached to their latest
non-cancelled Salary Structure Assignment. The response includes `company_id`,
`employee_id`, `can_edit`, `currency`, `components` for the draft picker,
`references` for available authorized contracts and orders,
`assignment` (current configuration, or null), `structure_components`,
and `records`. The response identifies the native source of each amount.
Stored formulas, conditions and payment-day rules are not evaluated. A row
using such rules has a null amount and a `variable` definition flag.
Each record can include recent ASOUD draft activity in `history` with `by` and
`at` only. The response caps this activity at 250 events across the current
page. Edits from other clients and previous amount values are outside this
activity view.

`payroll.save_employee_compensation_record(company, employee, values, request_id, name?, revision?)`
creates or updates an Additional Salary **draft** under native write permission.
`values` accepts `salary_component`, `amount`, `payroll_date`, `is_recurring`,
`from_date`, `to_date`, `ref_doctype`, `ref_docname` and an optional expected `currency`. Omit a key to keep
an existing value. A one-time entry has a payroll date. A recurring entry has
a start and end date. Currency comes from the same company's submitted
Salary Structure Assignment effective at that date. A currency mismatch
requires explicit review before saving. A permitted reference pair is optional.
Submitted and cancelled records remain read-only. Send the original request
ID and revision when retrying, and use a new request ID after a revision
conflict and reload. The endpoint creates no Payroll Entry or Salary Slip and
does not submit the draft.


### Native fixed-pay draft (additive)
The compensation read response additionally returns `can_edit_fixed` and `fixed_drafts`.
Each draft has name, salary_structure, from_date, base, variable, currency, revision,
can_edit and components [{salary_component,type,amount,variable}]. A null amount is
unknown/formula-based; a numeric string `0` is a recorded zero.
The existing save method accepts values `{record_type:"fixed",from_date,base,variable,
components:[{salary_component,amount}]}` plus request_id and a required change reason;
name/revision edit only a draft in the same employment. Amounts are nonnegative strings.
The service uses the effective submitted assignment as its source and clones a
submitted/shared structure into a private draft only when detail amounts actually change. Existing formulas and unrelated
components remain intact. Formula components cannot be overwritten with constants.
Native Company, Employee and Salary Structure/Assignment permissions and HRMS
validation remain authoritative. Nothing is submitted, paid or posted. Existing
Additional Salary receipts and old records keep their contract; new writes require a reason. Initial setup is
still performed through the existing standard payroll configuration flow.


Compensation reads accept optional `effective_date` (ISO date) and return that date, the native effective `assignment`, `structure_components`, and `fixed_source_revision`. New fixed drafts require an initial effective assignment. Fixed writes may omit unchanged base/variable/components; `source_revision`, when provided, detects a stale effective assignment/structure. Existing draft revision, native documents, formulas and zero amounts remain intact. Duplicate effective dates are rejected. No payroll calculation or submission is added.

## Salary settings and draft lifecycle (additive)

No monthly payroll calculation is performed by these operations.
`get_salary_setup(company, kind="structure", name=None, search="", state="", start=0,
page_length=50)` reads native structures (including drafts/inactive/submitted) or
shared components. It returns `company_id`, `rows`, `next_start`, `permissions` and
an optional `record`. Each record has `revision` and effective operation flags.
`save_salary_setup(company, kind, values, name=None, revision=None)` creates/edits
native drafts; component identity, type and abbreviation are immutable on edit.
Global component mutations require site authority and native permission; office
profiles can read components, never mutate shared global definitions.
`change_salary_record_state(company, kind, name, revision, action, reason)` supports
native submit/cancel and supported enable/disable operations, with a record lock,
revision check and atomic audit. Kinds: structure, component, assignment, additional.
Assignment submission here is initial allocation only; official later changes
continue through approved salary orders. No deletion, formula authoring or payment.

Initial assignment accepts optional `components` (component/amount pairs),
`structure_revision` and `currency`; only changed fixed values create a private
structure. Draft edits need write rather than create. Existing callers omitting
new fields keep their former contract. A private initial structure must be approved
before its assignment can be submitted. New fixed-pay edits return a revision that
includes both assignment and structure, reject no-op changes and preserve nulls.
New compensation mutations require `reason`; previously completed receipts can
still be read with their original payload. Component selection checks native read
permission, activity and the effective assignment currency. Read APIs additionally
accept `search` and expose component pagination via `get_salary_setup`.


Compensation responses add `records_state`, `future_assignments`, `fixed_history`,
`state_revision` and per-record lifecycle `permissions`. Drafts include `draft_kind`
(initial/change) and `can_submit`. Fixed history uses existing Version and operation
records, never a separate history store. `history_start` pages 50 Version events
and `fixed_history_next_start` identifies the next page; native permitted
assignment identities constrain every history page.
Only initial assignments may submit through the new lifecycle endpoint; later
submitted assignments through the legacy create API are now rejected in favor of
approved-order application. Existing draft/create arguments remain accepted.

Salary order application shares fixed-pay validation and persistence. Exact
component identities, `component.<native name>` and the existing housing/food
aliases are resolved; unknown mappings, duplicates and nonmonthly proposals fail
explicitly. An order is marked applied only after the entire native operation and
audit succeed. Replaying a completed order creates nothing. Comparison amounts
remain JSON numbers, now preserving fractions; null remains unknown. Partial or
duplicate monthly comparison rows do not produce a misleading complete total.

Native limitations: zero with a conflicting nonzero Salary Component default is
rejected if HRMS replaces it during validation; the global default must be reviewed
by the authorized administrator. No core override or artificial formula is used.
Nonmonthly awards remain Additional Salary entries, not silently mapped to fixed pay.
The current_user permission list adds salary.settings.read and salary.orders.*
(view, issue, design, apply_financial) for the active office; UI uses these flags.

Validation status for this delivery: tests, analyze and builds were deliberately
not run locally, per request. Regression changes are submitted for existing CI;
no CI success is claimed before its execution. Existing workflow issuance/design
still uses its published HR authorization. Fixed history requires native assignment
read + report (report is now selectively grantable); Additional Salary audit history
requires its report permission. Existing personal history remains available to its
owner. Fixed Version history uses the independent paging cursor described above.

The integration module inventory now includes the existing personnel compensation
module so its regressions actually run in CI; workflow configuration, SDK and
dependencies are unchanged. New salary orders capture `payroll_source_revision`;
application refuses a stale source. Legacy orders lacking that field retain their
published contract. `fixed_total` sums only distinct known Salary Detail rows,
subtracting deductions; base/variable inputs are not counted a second time.
