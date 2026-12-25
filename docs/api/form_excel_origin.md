# Form Excel origin ticket (internal, not a public endpoint)

Definition workbooks use a server origin ticket, not a company string in a spreadsheet,
for downloadable templates and exports. The ticket is issued for the current trusted
Site and authorized Company and validated against those same trusted server values.
Do not pass Manifest fields as the trusted context. A successful check is not a
role grant, preview confirmation, or permission to write.

The authenticated envelope retains its original v0.2 audience/profile for compatibility.
It is a provenance protocol, separate from the workbook Manifest version (0.2 or 0.3).
It carries the issuer
scope, purpose (template or export), expiry and an opaque issue ID. Each export source
records a server-assigned workbook ref, source Form ID, source draft version or revision,
not the destination record name. A template has no source records. No schema body,
role grants, samples, employees or financial data belong in the ticket. Inspectability
of the envelope does not confer authority. Use a configured stable site secret of at
least 32 bytes, separated for this purpose; do not generate or log a key in a request.
The existing application roles and office authorization must run separately on every
request. Cleanly fail if the configuration or provenance is unavailable.

The XLSX data remains editable: origin verification authenticates the envelope, not
the current worksheet bytes or copied content. A different, short-lived preview
receipt must bind canonical definition content, actor, Site, and Company; neither
token replaces final validation or atomic transaction/idempotency checks.

No public API is attached to this module. The current workbook samples do not contain
a live ticket and cannot be treated as exports bound to a real office.
