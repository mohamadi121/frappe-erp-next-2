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
submitted/shared structure into a private draft. Existing formulas and unrelated
components remain intact. Formula components cannot be overwritten with constants.
Native Company, Employee and Salary Structure/Assignment permissions and HRMS
validation remain authoritative. Nothing is submitted, paid or posted. Existing
Additional Salary requests and old records keep their contract. Initial setup is
still performed through the existing standard payroll configuration flow.


Compensation reads accept optional `effective_date` (ISO date) and return that date, the native effective `assignment`, `structure_components`, and `fixed_source_revision`. New fixed drafts require an initial effective assignment. Fixed writes may omit unchanged base/variable/components; `source_revision`, when provided, detects a stale effective assignment/structure. Existing draft revision, native documents, formulas and zero amounts remain intact. Duplicate effective dates are rejected. No payroll calculation or submission is added.
