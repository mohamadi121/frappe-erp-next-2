# Bank reference and personnel bank details

All under `asoud_erp.api.v1.personnel_bank`. Responses use the usual `{data, meta}` envelope.

## Reference list

ERPNext `Bank` (the docname is the Persian name) with `asoud_*` custom fields, seeded from
`services/iran_banks.json` on install, migrate and patch `v0_21.seed_banks`. Existing rows are matched and
completed, never renamed or deleted; only empty fields are filled. The data is compiled from public lists and is
**not confirmed by the central bank** (`meta.officially_confirmed: false`). Account number lengths are empty for
every bank because no documented rule was found.

`list_banks(search=None, include_inactive=1)` — roles System Manager, HR Manager, HR User, Accounts Manager,
Accounts User, Employee. Row keys: `id`, `label`, `key`, `name_en`, `iban_code`, `card_bins`, `former_names`,
`active`, `merged_into`, `account_lengths`, `data_confidence`.

## One person's bank details

| Person | Stored on |
| --- | --- |
| linked to an Employee | `Employee.bank_name`, `iban`, `bank_ac_no`, `asoud_card_number`, `asoud_account_holder` |
| not linked | Party Profile `bank_name`, `iban`, `account_number`, `card_number`, `account_holder` |

Party values are never copied to the Employee. The form's Employee bank fields
represent its single existing payout account. `salary_mode` is read as context
and is not changed. The read response exposes `payment_account` with
`salary_mode` and `state` (`not_applicable`, `not_designated`,
`needs_review`, or `default`). A `default` means native Bank mode and a
format-valid selected account, not proof of ownership or proof of payment.

| Caller | `get_bank_details` | `get_full_bank_details` | `save_bank_details` |
| --- | --- | --- | --- |
| financial grant of the personnel file (+ office write to save) | masked | full, audited | yes |
| the person themself | masked | refused | refused |
| anyone else who can open the profile | `state: not_permitted` | refused | refused |
| no access to the profile or office | PermissionError | PermissionError | PermissionError |

- `get_bank_details(name)` — keys `profile_id`, `state` (`ok` | `not_recorded` | `not_permitted`), `masked`,
  `can_edit`, `can_reveal`; and, unless `not_permitted`: `source` (`employee` | `party`), `bank_name`,
  `account_holder`, `iban`, `account_number`, `card_number`, `revision`, `party_mismatch`, `mismatch_fields`,
  `warnings` (`{field, code, message}`; codes `iban_bank_mismatch`, `card_bank_mismatch`, `bank_inactive`).
  `verification_state` reports `not_recorded`, `incomplete`, `needs_review`
  or `valid_format`. Formatting errors include only `field`, `code` and
  `message`. The masked response contains no full account numbers.
- `get_full_bank_details(name)` (POST) — full values. Each call writes `ASOUD Security Audit`
  `personnel.bank_reveal`; a refusal is written with result `denied`.
- `save_bank_details(name, bank_name, account_holder, iban, account_number, card_number, revision)` (POST) —
  send only changed fields; `""` clears one. Returns the `get_bank_details` shape. Values are strings; Persian and
  Arabic digits, spaces and direction marks are normalised; `iban` may be 24 digits without `IR`.

Refusals (Persian): IBAN not `IR` + 24 digits or MOD-97 wrong; card not 16 digits or Luhn wrong; account number
with other characters than digits and `- . /` or longer than 34; bank not in the list; a masked value sent back;
stale or missing `revision`; `cvv`, `cvv2`, `pin`, `pin2`, `otp`, `password`, `dynamic_password`, `card_expiry`.
A code or card prefix of another bank is only a warning; merged banks count as one; an unknown prefix is accepted.
Only changed values are validated. None of this proves who owns the account.

Changes write a masked `Version` row. Audit events record field names, without banking values.

Bank writes and full-number reveals require a live request. The mutation
dispatcher refuses these calls, preventing banking data from entering the
generic replay receipts. The app does not cache bank details on disk.

## Native Desk, REST, reports and payments

- Site install and `bench migrate` synchronize native property metadata for Employee,
  Party Profile, Salary Slip and the bank fields carried by standard accounting payment
  records. Personnel and salary-slip details use a reserved field permission level.
  Generic Desk, REST, list and print projections for ordinary HR users still return general
  personnel fields. Native document lookups and list filters also require read access
  to the filtered bank field. Full numbers are available through the scoped audited API.
- The general-party API retains authorized supplier and customer bank access. Personnel
  bank fields are omitted from bulk responses and linked Employee details are maintained
  through the personnel banking API. Historical native versions are masked in Desk and
  sensitive raw versions are excluded from ordinary native query results.
- HRMS Bank Remittance and Salary Payments via ECS require an explicit permitted
  company, the applicable native report permission and the existing ASOUD financial
  grant. Prepared results require the same current rights. Bank transfer fields remain
  strings. Report exports are downloaded directly;
  the system does not generate an unscoped bank report email attachment.
- Standard ERPNext payment mapping still runs on native Bank Account, Payment Entry
  and Payment Request, including the draft Payment Entry created from a Payment Request.
  Existing authorized accounting roles keep their native payment and bank reconciliation
  field access inside the permitted office. Company, Employee and linked Bank Account
  references are checked independently of native sharing. Standard salary-slip and payroll calculations remain
  in HRMS. Existing data, including account values and transactions, stays on its native
  documents.

The role level is configured on the site through Frappe customization metadata. Resolve
existing personnel grants at reserved `permlevel` 9 before applying this change. Review
preexisting public exports and administrator-authored custom SQL reports separately.
Rehearse field permissions, report downloads and payment creation on the approved
synthetic site before deployment. [Native field permission model](https://docs.frappe.io/erpnext/perm-levels)
