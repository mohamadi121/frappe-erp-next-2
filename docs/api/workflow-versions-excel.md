# Workflow versions and Excel

Workflow versions are native ASOUD Workflow Definition records. The version_no field remains the edit counter and published_version identifies a published revision. The version_root field links the records in a family. Site migration synchronizes these two additive fields. No historical graph or instance data is rewritten.

- workflow_versions.get_versions(definition) returns the visible family, draft edit counters, and the management capability.
- workflow_versions.create_draft(definition, source_modified, request_id) copies the chosen graph into an editable sibling. The existing workflow receipt endpoint recovers a version-draft request.
- workflow_versions.publish_version(definition, version_no) validates the graph and retires the previous version within the same transaction. Existing instances keep their original definitions and snapshots. Publishing a compatible form revision retains the existing graph of running snapshot-backed instances. A running legacy instance without a snapshot still blocks rebinding.

The existing form_excel endpoints accept optional mode workflow. Download and export use the same workbook envelopes and provenance controls. An export identifies the source workflow and its edit stamp. New workbooks use Workflows, Start, Stages, Routes, StageSettings, and Guide sheets. Preview reports the sheet, row, and column of invalid data. Commit creates a draft or updates an eligible draft and saves receipts atomically. An edit to a published workflow creates a sibling draft. The workbook never publishes or starts instances.

Workflow workbooks require the existing asoud_form_excel_origin_key configuration and an authorized active office. The signing context is distinct from form workbooks. A committed file is recognized by its digest within the office and import history is visible to the importer.
