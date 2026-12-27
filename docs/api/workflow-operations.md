# Workflow lists and operation recovery

`workflow.list_workflows` accepts `search`, `status`, `company`, and the existing
`order_by` choices. The legacy call returns a list. Pass `paged=1` with `start`
and `page_length` (maximum 200) for `{items,next_cursor,total}`. An omitted office
covers current authorized companies only.

`workflow_runtime.list_my_workflow_tasks` and `list_my_workflow_instances` accept
`document_type` (`__no_document__` for runs without a reference) and
`sort_order` (`newest`, `oldest`, `priority`). The paged
response retains `items`, `next_cursor`, and `total`. Permission, search, type
and status filtering precede the page boundary. Optional cartable totals describe
the whole scoped inbox, independently of the visible page.

Use `workflow_operations.get_receipt` via GET or POST with `company`, `request_id`,
and `operation`. Pass the definition as `target` for `start`, or the task as
`target` for `task`, including reassignment and follow-up actions. Use
`draft`, `template` or `version-draft` for the corresponding design operation.
Results are bound to the current account and office. A successful response is
`{state:"completed",result:{...}}` or `{state:"unknown"}`. Unknown means no
committed result was found. Reading a receipt never executes or schedules an
operation. The original request identifier remains valid for a manual retry
with the same input. A known identifier with changed input is refused.

Instance stage titles, history labels and runtime configuration use the stored
graph. Runs that predate snapshots can read the original live definition.
A corrupt saved graph raises a validation error for review.
