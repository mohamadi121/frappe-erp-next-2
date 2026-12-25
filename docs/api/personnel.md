# Personnel record editing — `asoud_erp.api.v1.personnel`

The personnel file and the general person form (`party.save_party`) edit one
`ASOUD Party Profile` and, once linked, one native `Employee`. Creation of the
Employee, validation and the accounting title are shared by both
(`services/personnel_employee.py`, `services/personnel_contract.py`).

| Method | HTTP | Purpose |
| --- | --- | --- |
| `list_personnel(company, limit_page_length?, after?, search?, branch?, status?, department?)` | GET | `{rows, can_edit, next_cursor}` |
| `get_personnel(name)` | GET | `{profile, records, can_edit, can_complete_employment, can_add_portrait, can_remove_portrait, revision}` |
| `get_profile_options(name)` | GET | pickers of the editor |
| `update_personnel(name, values, revision, request_id)` | POST | partial edit; returns `get_personnel` |
| `add_record`, `update_record`, `get_record` | POST/GET | records and documents, see [personnel file](personnel_file.md) |

Writers: `System Manager`, `HR Manager` (office grants apply). Company scope is
checked on every call.

## Directory and identifiers

The directory starts with authorized Employee records in the requested company, then
shows unmatched Employee-role profiles and registered administrator profiles as
`legacy_incomplete`. Native rows use `record_state: "employee"`. Search matches the
display name, Employee ID, native personnel number, or permitted shared person code.
`branch`, `status` and `department` match exact ids/native values. Legacy rows have
no native branch or status. Use the same filters and `next_cursor` as the next
`after` value until it is null. A page is capped at 200 rows.

The incomplete segment includes profiles whose Employee link is empty. A
non-empty historical link to a missing Employee or an Employee in another
company requires a data review. Identify it by comparing the profile's
`employee` and `company` with the Employee master. Resolve these exceptions
through the approved migration review.

The row's `id` remains the primary profile ID for linked and legacy profiles,
and is the Employee ID for native-only or additional employments. Use it as the
`name` argument. `employee_code` remains the legacy display alias.
Each row contains `employee_id`, `person_id`, `shared_person_code`,
`personnel_number`, `effective_personnel_number`, `profile_id`, `company_id`,
`branch_id`, `user_id`, `identity_link_conflict` and `revision`.
Unavailable identifiers are null. `personnel_number` is the raw native
`Employee.employee_number`. `effective_personnel_number` gives the dedicated
number or the current shared-code fallback for an employment. When the legacy
and explicit profile pointers disagree, `identity_link_conflict` is true on
the Employee route. Profile identifiers and the shared code are withheld until
the conflict is reviewed. The conflicting legacy personnel route is refused.
Existing number records are preserved. Pre-existing conflicts require manual
review and the server prevents a new assignment from reusing those numbers.

Personnel updates only write fields present in `values`. An explicit null or
empty string clears an optional field. Standard HR values come from Employee
after a link; deprecated profile columns are compatibility mirrors. Native changes
invalidate the same revision token as ASOUD changes.

## Profile fields

`values` accepts: `display_name`, `first_name`, `middle_name`, `last_name`, `national_id`,
`birth_date`, `employee_gender`, `father_name`, `alias_name`,
`birth_certificate_number`, `birth_certificate_issue_place`, `nationality`,
`birth_place`, `residence_country`, `mobile`, `phone`, `secondary_phone`,
`email`, `website`, `province`, `city`, `address_line`, `permanent_address`, `postal_code`, `region`,
`neighborhood`, `plaque`, `unit`, `latitude`, `longitude`, `date_of_joining`,
`job_title`, `department`, `employment_type`, `marital_status`, `blood_group`,
`emergency_contact_name`, `emergency_phone`, `emergency_relation`,
`company_email`, `branch`, `reports_to`, `final_confirmation_date`,
`contract_end_date`, `notice_number_of_days`, `scheduled_confirmation_date`,
`relieving_date`, `family_background`, `operational_roles`.
Bank fields are not accepted here.

`family_background`, `scheduled_confirmation_date`, and `relieving_date` are
native Employee values. Recording the relieving date in a personnel file does
not complete an approved exit or change employment-derived access by itself.

An Employee with no primary compatibility profile supports standard Employee
field edits and reads its own native history, contracts and private files. For an
additional employment, the shared identity extension can still appear in the
display. Uploading an ASOUD compatibility record or managing a compatibility
portrait requires that employment's own primary profile. Use
`can_add_records`, `can_add_portrait`, and `can_remove_portrait` to show these
actions. The detail response also includes `editable_fields` on these native
routes so clients can show only supported Employee edits. The primary profile
retains its existing documents, edits and history.

In a profile row the text fields are strings (`""` when empty). Exceptions:

- `latitude`, `longitude`: number or `null`. `(0, 0)` means not recorded; send
  `null` for both to clear.
- `operational_roles`: list from `صندوق`, `فروشنده`, `تنخواه‌گردان`, `بازاریاب`.
  Until first saved it shows those labels already present in `employee_roles`.
  Saving never changes `employee_roles` or any access right.
- `collaboration_status`: `{code, label}`; codes `active`, `inactive`,
  `suspended`, `left`, `retired`, `ended`, `unlinked`, `unknown`.
- `nationality_label`, `residence_country_label`: Persian; the ids do not change.
- `employment_type_label`: from the server map.

`get_personnel` adds `service_length` (`null` when unlinked), `office_label`,
`organization_label` (head office, or the office itself when it stands alone),
`manager_source` (`chart`, `manual` or `null`) and `manager_editable`.

## Completing employment

An unlinked profile gets its Employee when an edit includes at least one of
`employee_gender`, `birth_date`, `date_of_joining`, all three then have a value,
the profile is not waiting for identity review and the user may create an
Employee. `can_complete_employment` tells whether this is possible.

## Refusals (Persian messages)

- stale `revision` (`TimestampMismatchError`)
- clearing gender, birth date or joining date of a linked person
- invalid mobile, phone, second phone, email, postal code, national id, website,
  coordinates or operational role (changed values only)
- a designation the chart places in another unit; a separate message when the
  chosen unit has no positions
- changing the manager of a chart-placed person
- no access to the office or the person, unknown or reused request ID, fields
  outside the allowed list, a record of another person or of another kind

A rename updates the title of the person's own floating detail.
