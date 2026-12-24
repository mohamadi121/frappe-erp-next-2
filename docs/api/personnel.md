# Personnel record editing — `asoud_erp.api.v1.personnel`

The personnel file and the general person form (`party.save_party`) edit one
`ASOUD Party Profile` and, once linked, one native `Employee`. Creation of the
Employee, validation and the accounting title are shared by both
(`services/personnel_employee.py`, `services/personnel_contract.py`).

| Method | HTTP | Purpose |
| --- | --- | --- |
| `list_personnel(company, limit_page_length?, after?)` | GET | `{rows, can_edit, next_cursor?}` |
| `get_personnel(name)` | GET | `{profile, records, can_edit, can_complete_employment, can_add_portrait, can_remove_portrait, revision}` |
| `get_profile_options(name)` | GET | pickers of the editor |
| `update_personnel(name, values, revision, request_id)` | POST | partial edit; returns `get_personnel` |
| `add_record`, `update_record`, `get_record` | POST/GET | records and documents, see [personnel file](personnel_file.md) |

Writers: `System Manager`, `HR Manager` (office grants apply). Company scope is
checked on every call.

## Profile fields

`values` accepts: `display_name`, `first_name`, `last_name`, `national_id`,
`birth_date`, `employee_gender`, `father_name`, `alias_name`,
`birth_certificate_number`, `birth_certificate_issue_place`, `nationality`,
`birth_place`, `residence_country`, `mobile`, `phone`, `secondary_phone`,
`email`, `website`, `province`, `city`, `address_line`, `postal_code`, `region`,
`neighborhood`, `plaque`, `unit`, `latitude`, `longitude`, `date_of_joining`,
`job_title`, `department`, `employment_type`, `marital_status`, `blood_group`,
`emergency_contact_name`, `emergency_phone`, `emergency_relation`,
`company_email`, `branch`, `reports_to`, `final_confirmation_date`,
`contract_end_date`, `notice_number_of_days`, `operational_roles`.
Bank fields are not accepted here.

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
