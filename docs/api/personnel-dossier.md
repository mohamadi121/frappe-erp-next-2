# Personnel dossier integration

The employment page uses the existing personnel file and Employee Promotion. The employment type change accepts a native Employment Type, an effective date and a reason. No-op changes are refused. Future changes remain drafts. The standard HRMS promotion controller refuses an early submission from Desk as well. Existing employment history remains readable.

Contract and salary change order lists accept an optional native `employee`, `from_date` and `to_date` within the selected `company`. Contract ranges overlap the requested dates. The order date filter uses the effective date. Omit these parameters to retain the general HR lists. An employee selected through a dossier must remain the subject of any scoped draft.

`personnel_file.save_contract` accepts optional `external_number` and `signed_on` for registering an existing Contract and documenting its physical signature. The standard Contract owns the dates and submission state. Existing issued-template drafts stay on the HR contract editor. Physical signature metadata records a signature already obtained by the office.

`payroll.payroll_options` returns the approved structures visible in the selected company and a `salary_structure_state`. For an eligible employee, set `resume_draft=1` to obtain the existing draft and revision. The existing initial assignment write accepts that `draft` and `revision` to resume it. It saves only the initial draft. Salary component edits use the existing Additional Salary draft API with an optional reason. Native Version records capture reason and before/after fields within the same company and employee scope.

`payroll.create_salary_setup_draft(company, title, preset)` is an online-only option for authorized setup users. The Persian preset creates only missing native Salary Components and an inactive native Salary Structure draft. It keeps existing components intact and refuses a component whose existing rules conflict with the template. The selected company supplies its currency. Review, account mapping, activation, submission and assignment remain separate native operations.

A salary order can reference a final order of the same employee by sending `amends` on a new draft. The amended draft uses the existing form and stored template version. Review, approval and payroll application remain explicit transitions.

The optional fields `Employee.custom_asoud_planned_end_date`, `Contract.custom_asoud_external_number` and `Contract.custom_asoud_physical_signature` are fixture additions and require the normal approved ASOUD schema synchronization. Existing dates are never inferred from one another.
