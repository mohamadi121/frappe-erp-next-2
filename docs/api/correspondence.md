# Ordinary internal correspondence

This API uses the existing `ASOUD Internal Communication`, recipient child table,
private `File` ACL and `ASOUD API Request` receipt table. It does not activate the
Secretariat registration runtime, allocate official numbers or handle directives.
No schema migration is required for these methods.

Prefix: `asoud_erp.api.v1.correspondence`. Every method takes `company`, checks the
signed-in enabled account, selected office, current company access and the central
native grant for `ASOUD Internal Communication`. Secretariat membership alone
grants nothing. All responses use the existing `success(data, meta)` envelope.

| Method | Inputs besides company | Result |
| --- | --- | --- |
| `list_correspondence` | `box=inbox/sent/drafts/archive`, `search`, `start` | `items,total,next_start,can_create,company`; 30 rows, modified/name descending |
| `get_correspondence` | `name` | `id,revision,subject,content,content_text,sender,recipients,priority,confidential,status,due_date,attachments,can_edit,can_archive,company` |
| `list_recipients` | `search,start` | Native permission-filtered active Employee choices, enabled linked accounts in the office, `items,next_start,company` |
| `save_correspondence` | `payload,request_key` | Current authorized detail; new draft or sent letter, or revision-checked draft update |
| `mark_correspondence_read` | `name` | `id,company`; only the caller's recipient timestamp changes |
| `archive_correspondence` | `name,revision` | Current authorized detail; sender-only archive without deletion |

The three writes are POST and online-only on both sides. Generic offline sync
cannot replay them. `payload` contains `subject,content,priority,confidential`,
`recipients:[{user,kind:To/CC}]`, optional `send` and, for an edit, `id,revision`.
At least one To recipient is required; at most 100 unique, enabled, current-office
recipients are accepted. Drafts are visible only to the sender.

An actor lock serializes receipt creation; a document lock and revision serialize
edits. The same key and payload return the original document after checking current
access. A reused key with different inputs is rejected. Receipt insertion, document
save and native notification insertion are one transaction. A lost response does
not imply delivery; the client retries the unchanged request key.

Sent content, subject, priority, confidentiality, due date, recipient identities
and To/CC roles cannot be changed through either the app or native document writes.
Sent letters cannot return to Draft or be physically deleted. Recipient read state
cannot be forged through document writes. Existing native notification hooks remain
responsible for a single generic notice on the initial sent transition.

File visibility remains independent of letter visibility; detail only projects
private files returned by the existing File query permissions. This phase does not
add attachment upload, automatic sharing, response chains, delivery records,
official incoming/outgoing registration or a new reporting model.

Regression coverage is authored in the existing communication and secretariat
integration modules and Flutter widget tests. No local execution was performed.
