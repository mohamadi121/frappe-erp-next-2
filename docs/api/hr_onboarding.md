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
`party.get_form_options(company)`, which also provides the
`personnel_registration` capability flag.

`personnel_number` is the optional Employee-specific number. It accepts 1–40
letters, digits, hyphens or underscores. The server normalizes Persian digit
glyphs and preserves leading zeros. It is allowed when
`coding_policy.allow_override` is enabled. Omit it to use the shared person code
as the display fallback. `manual_person_code` is a separate accounting code
accepted only when registering a new person under a manual allocation policy
and only for an authorized allocator. Both inputs are covered by the
registration receipt. They never renumber an existing employment.

The registration response adds `personnel_number` and `employment_type`.
Use `employee_id` for opening the newly created employment and managing an
optional user account. Existing response keys and account mode defaults
remain compatible. An ambiguous retry should reuse the original request key
and the same input values.
