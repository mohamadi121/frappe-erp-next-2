# Personnel form selectors and visual baselines

The same Flutter `PartyFormPage` is used for registration, completion and
editing. The in-file section editor is a separate, narrower operation on that
same record and does not replace the shared form.

| Selector | Read source | Stored value and displayed label |
|---|---|---|
| Existing person / identity review | `party.list_parties`, `party.get_identity_review_options` | Existing Party Profile name; person's display name, shared code and masked review information |
| Person kind and roles | Existing form choices; `party.save_party` validates values | Stable system values; existing Persian labels |
| Detail group | Existing detail-group repository and role-mapped defaults | `ASOUD Detail Group.name`; group title and code |
| Gender | `party.get_form_options` / `personnel.get_profile_options` → `Gender` | `Gender.name`; known system values in Persian, custom names preserved |
| Employment type | Same APIs → `Employment Type` | Record name; known system values in Persian, custom names preserved |
| Department | Same APIs → active office departments | `Department.name`; department title |
| Position / direct manager | Chart data through those APIs and the existing organizational change form | Stable chart code and native Employee identifier; chart title and code, employee display name |
| Branch | `personnel.get_profile_options` → office-linked active branches | `Branch.name`; branch title |
| Bank | `party.get_form_options` → `Bank`, gated by financial access | `Bank.name`; registered title |
| Marital status and blood group | `personnel.get_profile_options` → native Employee field options | Native option value; known marital statuses in Persian |
| Nationality and country of residence | `personnel.get_profile_options` → `Country` | `Country.name`; country title |
| Province and city | No approved dependent master found in the local sources; the office wizard's small fixed list is not that master | Legacy text stays unchanged; no inferred link |
| Dates and financial status selectors | Shared Jalali date widget / existing form choices; opening balance is read-only here | ISO date / stable option; Jalali date or existing Persian label |
| Initial salary structure | `payroll.payroll_options(company, initial_employee)` | Name of a submitted active native salary structure in this office; configured title and currency |

This is a source inventory, not proof that all legacy field combinations have
passed an end-to-end round trip. No historical records or options were rewritten.

## Visual failures

At 390×844, the Personal Information test's reference depicts the personnel
information menu (six section cards, general edit button and bottom navigation).
The test captures the personal-information detail (gradient header and
individual fields). These are different routes, not merely a font difference.
For Evaluation, the sample title, evaluation period, date and score match in
the inspected open-form pair; vertical positions, input heights, focused
border color and cancel-button style differ. No golden was regenerated.
