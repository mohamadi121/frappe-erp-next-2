# Personnel registration

`asoud_erp.api.v1.hr_onboarding.search_verified_personnel(company, search)`
lists up to 30 verified individual profiles in the selected company for its HR
managers. Search uses the display name or an exact national ID. Each result
contains `profile_id`, `display_name`, `first_name`, `last_name`, `gender`,
`birth_date` and `employee_id`. Missing employment and name details are null.
The response contains no national ID, contacts, user account, or accounting data.

`register_personnel` accepts optional `branch`, `employment_type`,
`personnel_number`, and `manual_person_code`. The branch must be scoped to
the selected company. The employment type is a standard HRMS ID from
`party.get_form_options(company)`, which advertises `personnel_registration`
and `personnel_registration_version: 2` for the hardened contract.

`personnel_number` is the optional Employee-specific number. It accepts 1–40
letters, digits, hyphens or underscores. The server normalizes Persian digit
glyphs and preserves leading zeros. It is allowed when
`coding_policy.allow_override` is enabled and `can_assign_manual` is true.
When omitted, a primary employment can use the shared person code. An additional
employment requires override to be enabled and receives a stable dedicated
number automatically if the caller omits it. The shared and dedicated number
spaces are checked together within each company. `manual_person_code` is a separate accounting code
accepted only when registering a new person under a manual allocation policy
and only for an authorized allocator. Both inputs are covered by the
registration receipt. They never renumber an existing employment.

The registration response includes the raw `personnel_number`,
`effective_personnel_number` and `employment_type`.
Use `employee_id` for opening the newly created employment and managing an
optional user account. Existing response keys and account mode defaults
remain compatible. An ambiguous retry should reuse the original request key
and the same input values.

When using a selected profile, version 2 permits omission of `first_name` and
other unknown identity facts. An explicitly supplied name, birth date, gender
or national ID that conflicts with known facts requires review. The API never
propagates changes to other employments.
If an existing Employee points to the chosen profile while its primary
employment pointer is missing, registration requires review of that link first.
