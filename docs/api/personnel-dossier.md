# Personnel dossier integration

The employment page uses the existing personnel file and Employee Promotion. The employment type change accepts a native Employment Type, an effective date and a reason. No-op changes are refused. Future changes remain drafts. Existing employment history remains readable.

Contract and salary change order lists accept an optional native `employee`, `from_date` and `to_date` within the selected `company`. Contract ranges overlap the requested dates. The order date filter uses the effective date. Omit these parameters to retain the general HR lists. An employee selected through a dossier must remain the subject of any scoped draft.
