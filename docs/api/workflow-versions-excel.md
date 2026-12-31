# Workflow versions and Excel

Workflow versions are native ASOUD Workflow Definition records. The version_no field remains the edit counter and published_version identifies a published revision. The version_root field links the records in a family. Site migration synchronizes these two additive fields. No historical graph or instance data is rewritten.

- workflow_versions.get_versions(definition) returns the visible family, draft edit counters, and the management capability.
- workflow_versions.create_draft(definition, source_modified, request_id) copies the chosen graph into an editable sibling. The existing workflow receipt endpoint recovers a version-draft request.
- workflow_versions.publish_version(definition, version_no) validates the graph and retires the previous version within the same transaction. Existing instances keep their original definitions and snapshots. Publishing a compatible form revision retains the existing graph of running snapshot-backed instances. A running legacy instance without a snapshot still blocks rebinding.

The existing form_excel endpoints accept optional mode workflow. Download and export use the same workbook envelopes and provenance controls. An export binds the source definition and its stage and route contents. Commit takes current graph locks before checking that signature. Workbooks use Workflows, Start, Stages, Routes, StageSettings, and Guide sheets. Existing stage and route references identify rows when editing an unpublished draft. In a sibling version, the same references identify their copies.

Preview reports the sheet, row, and column for invalid workflow configuration. It checks office-scoped bindings and role references and uses the existing automatic action validator with the proposed graph. Commit applies the existing workflow checks again, saves drafts and receipts atomically, and reports a relevant cell for stage and route write failures. An edit to a published workflow creates a sibling draft. Import does not publish or start instances.

Workflow workbooks require the existing asoud_form_excel_origin_key configuration and an authorized active office. The signing context is distinct from form workbooks. A committed file is recognized by its digest within the office and import history is visible to the importer.

A version draft carries the original form identity and revision before its
stages are copied. A historical binding may be retained in an inactive draft,
but a stale form revision must be updated before publication. Form metadata
used during a snapshotted execution is taken from its captured stage binding.
Excel stage references are remapped only in graph reference fields, not literal
values. Exported legacy Limited Edit settings remain valid on the same stage;
an explicit Edit/Read Only cell replaces them. New stages cannot introduce
Limited Edit, and existing v2 conditions cannot be downgraded by import.
