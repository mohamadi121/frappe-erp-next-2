# Parties — `asoud_erp.api.v1.party`

`ASOUD Party Profile` is the master record for customers, suppliers, employees
and shareholders. `Employee` stays authoritative for the HR master fields of a
person; the profile carries the party view of the same person (roles, contact,
address, bank details).

| Method | HTTP | Purpose |
| --- | --- | --- |
| `list_parties(company, search?, role?)` | GET | profiles of one company, newest first (max 200) |
| `save_party(party_type, display_name, roles, …)` | POST | creates or updates a profile; `name` updates, otherwise creates |
| `disable_party(name)` | POST | sets `disabled = 1`; never deletes |
| `get_form_options(company)` | GET | office Department IDs/labels and `chart_jobs` rows (title, department ID), among existing form options |
| `get_geo_options()` | GET | `{source, provinces: [{name, cities: [...]}]}`; also `HR Manager` |

Roles: `System Manager`, `Accounts Manager`, `Accounts User`.

### Company scope on writes

`save_party` and `disable_party` check the company of the profile they act on
with `request_access.require_company`, so a foreign profile is refused with
`PermissionError` before the document is touched. `company` is optional on
`save_party`, and omitting it keeps the profile in the company it already belongs
to — it never moves a profile to another company or to none. A profile may be
created without a company; such a profile is not listed by `list_parties`, which
is always company filtered.

### Personnel parties

With only the name and the office, the form can save an initial personnel
profile. It is marked as needing completion in the personnel list and is not an
operational Employee. Supplying gender, birth date and joining date on the same
profile creates the native Employee through the existing controller. No placeholder
values are invented and permissions are unchanged. A title selected from the
office chart is not an appointment; without a native Designation mapping it is
retained as a display title on the profile.

A profile whose `roles` contain `Employee` is a personnel record: it owns the
linked ERPNext `Employee`. `save_party` therefore refuses it unless the caller
holds `System Manager` or `HR Manager` — the same roles
[`personnel.update_personnel`](personnel_file.md) accepts — and it raises
`PermissionError` before applying anything. This is the separation-of-duties
rule: an accountant maintains customers and suppliers, an HR manager maintains
people. An accounting role keeps editing non-personnel parties; to change an
employee's designation, department, birth date, date of joining or contact data,
use `update_personnel`, whose `PERSONAL_FIELDS` allow-list is the only sanctioned
path onto `Employee`.

Only `PERSONAL_FIELDS` are mirrored from the profile onto the Employee; every
other party argument stays on the profile. The Employee write itself goes
through Frappe's own permission check, so the caller's Employee write right and
Company User Permission apply as well.

## Shared person rules

- `save_party` accepts an optional `revision` (the `profile_revision` returned by
  `list_parties` and by the save). A stale value is refused with
  `TimestampMismatchError` and nothing is saved. Without it, the old behaviour
  applies.
- For a person linked to an Employee, `department`, `job_title`,
  `employment_type`, `date_of_joining` and `position_code` are ignored. Those are
  edited in the [personnel file](personnel.md). Omitted gender or birth date keep
  the Employee values; an empty string is refused.
- A linked person keeps the `Employee` role even when it is not sent; leaving the
  company is the exit flow's job. Persons without an Employee are not changed.
- The response, including a replayed registration, always has `ignored_fields`:
  `[]`, or the keys that were not applied. A key of the list above is named only
  when a non-empty value was sent that differs from the stored one (ids, titles
  and digit styles are compared as equal); `roles` when `Employee` was left out.
- Individuals are validated like `personnel.update_personnel` (changed values
  only); Iranian mobile spellings are stored as `09xxxxxxxxx`.
- A profile waiting for identity review never gets an Employee.
- `operational_roles` (optional list) is stored apart from `employee_roles`.
- Unset coordinates are returned as `null`.
- `get_form_options` adds `chart_jobs_state` (`ok`, `empty`, `not_permitted`),
  `chart_jobs_unlinked`, `employment_type_labels`; its department list includes
  group units that have positions.

## Current directory contract

The paired completion release is specified in [parties-completion.md](parties-completion.md).
That contract supersedes the older deferred-scope notes below where they conflict:
current individual identity/code behavior follows `person_identity.md`, edits require
`revision`, and status changes require `reason` and `revision`. Legacy response
envelopes remain; the new directory uses the paged endpoint and explicit actions.

## Listing

`company` is **required** on `list_parties` and is checked with
`request_access.require_company`, so a User Permission on `Company` limits the
list to that company. There is no site-wide party list; a caller that may read
several companies calls the endpoint once per company.

`role` is one of `Customer`, `Supplier`, `Employee`, `Shareholder`, `Other`;
`search` matches `display_name`, `national_id` or `mobile`.

### Input normalisation

Identifier and number inputs (`national_id`, `economic_code`, `registration_number`,
`postal_code`, `phone`, `secondary_phone`, `mobile`, `iban`, `account_number`,
`card_number`, `birth_certificate_number`) are normalised before validation and
storage: Persian (۰-۹) and Arabic-Indic (٠-٩) digits become ASCII and surrounding
whitespace is trimmed. Free text is untouched. The same rule applies to
`setup.save_office` (office `national_id`, `economic_code`, `registration_number`,
`postal_code`, `phone`, `fiscal_year`) and to `personnel.update_personnel` /
`personnel_file` (Personnel `national_id`, `mobile`, `phone`, `postal_code`,
`emergency_phone`, record `document_number`). Existing rows are converted once by
the `v0_15_3.normalize_persian_digits` patch.

### Office identity/contact validation

`setup.save_office` (including `onboarding.create_first_office`, which delegates
to it) validates nonempty identity/contact values before any Company write.
Personal national ID: exactly 10 digits and mod-11 checksum. Legal national ID:
exactly 11 digits, not repeated or zero middle serial; offset = digit 10 + 2,
weights 29,27,23,19,17 repeated over the first ten digits, sum modulo 11
(10 becomes 0) must equal the last digit. Algorithm reference:
https://gist.github.com/MajideND/3edbd6f9b67cb108b66f133be6dd3640
These are format/checksum checks, not government identity verification.
`phone` in the office form is a mobile: exactly 11 digits starting with 09;
`postal_code` is exactly 10 digits. Persian/Arabic digits are accepted and stored
as ASCII; other characters are rejected, not stripped. All remain optional.
`website` accepts an HTTP(S) URL with a dotted ASCII hostname (punycode allowed),
no credentials/whitespace and an optional valid port; a bare domain gets https://.
Invalid values return Persian validation errors. Existing stored records are not
migrated. Financial/accounting settings remain separate and are not removed from
the API or database when their controls are removed from the office form.

### Bank details

`bank_name`, `iban`, `account_number`, `card_number` and `account_holder` are
returned **only** to `System Manager` and `Accounts Manager`, the roles that own
the party master and pay from it. For every other role (`Accounts User`, and all
personnel roles) those keys are absent from the response — the rest of the
profile is unaffected. This follows the personnel contract: bank data is
manager-only, and the bank account of an employee is never part of any party
API response.

## Shared form refinements (compatibility mode)

- `get_form_options(company)` returns native `gender`, `employment_type`,
  `job_title`, `department`, `bank` lists, `can_edit_financial` and
  `warnings`. IDs are native names. `job_title` uses the same office-scoped
  `organization_designations.options` source as the organization and personnel
  forms; `job_title_labels` maps those IDs to native Designation labels.
  `chart_jobs` additionally returns `available_capacity` (nonnegative integer)
  and `department_disabled` (true for disabled, missing or foreign departments).
  Full positions stay in the response to preserve current assignments; clients
  exclude them only from new-assignment candidates. Department is company-filtered; no position
  assignment is created by this form. Each list is limited to 300 rows.
- A changed `iban`, `card_number` or `account_number` is normalised and checked
  with the rules and messages of [`save_bank_details`](personnel_bank.md)
  (spaces, dashes in IBAN/card and Persian digits are accepted). The same number
  in another spelling is not a change: the stored value is neither checked nor
  rewritten. `bank_name` is not checked here.
- Currency input is validated using Decimal before native Currency storage.
  Credit needs the existing financial-manager gate. Existing opening-balance
  metadata is preserved; this endpoint cannot create/change an opening amount
  without an accounting period/document. Use the existing accounting workflow.
- Existing profile company cannot be moved through a normal edit.
- Historical identity uniqueness, global floating-detail codes and Employee/User
  links are unchanged. Shared per-office codes and shared-login HR membership
  remain explicitly deferred. No migration or backfill is introduced here.

### Deferred scope, explicitly frozen by owner

The existing global `national_id` uniqueness, global `ASOUD Floating Detail.detail_code`
primary identity, multiple details per party, Employee/User relationship and old
personnel creation role gates remain unchanged. Shared-login office/Employee
membership and the proposed shared display code/migration are NOT implemented.
No data migration, identity merge, code reassignment or production mutation was run.

The UI offers reuse of a visible existing same-office profile through
`list_parties(company, search)`; it opens the existing edit flow and adds the
chosen relationship without creating another profile. It does not infer an
identity across offices. Financial/bank values remain on the party master and are
not added to personnel self-service APIs. No new operational role grants login
or permissions during this form's save.
