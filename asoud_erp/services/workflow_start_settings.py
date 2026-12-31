"""Configure the existing Start node and reuse native form binding/permissions."""
import json

import frappe

from asoud_erp.services.request_access import require_company
from asoud_erp.services.workflow_start_policy import normalize_settings


def validate_selection(company, settings, definition=None, *, check_gate=True):
    from asoud_erp.api.v1 import forms

    require_company(company)
    workflow = None
    if definition:
        workflow = frappe.get_doc('ASOUD Workflow Definition', definition)
        require_company(workflow.company)
        workflow.check_permission('write')
        if workflow.company != company:
            frappe.throw('دفتر گردش‌کار با انتخاب فعلی سازگار نیست.')
    try:
        value = normalize_settings(frappe.parse_json(settings) if isinstance(settings, str) else settings)
    except (ValueError, TypeError):
        frappe.throw('تنظیمات شروع معتبر نیست؛ نحوهٔ شروع و انتخاب فرم را بررسی کنید.')
    roles = set(frappe.get_all('Role', filters={'name': ['in', value['initiator_roles'] or ['']], 'disabled': 0}, pluck='name'))
    if set(value['initiator_roles']) - roles:
        frappe.throw('یکی از نقش‌های مجاز شروع غیرفعال است یا وجود ندارد.')
    if value['submission_source']:
        source = value['submission_source']
        form = forms.load(source['form'], edit=True)
        if form.company != company or form.disabled or form.active_revision != source['revision']:
            frappe.throw('فرم انتخاب‌شده باید فعال و نسخهٔ منتشرشدهٔ همین دفتر باشد؛ انتخاب را تازه کنید.')
        schema = json.loads(forms.revision(form, source['revision']).schema_json)
        if schema.get('kind') not in {'Request', 'Document'}:
            frappe.throw('یک فرم درخواست یا سند منتشرشده انتخاب کنید.')
        if schema['kind'] == 'Document':
            forms.native_mapping(schema)
        if value.get('source_route') == 'Default':
            from asoud_erp.services.workflow_submission_source import (
                check_default_route,
                competing_definitions,
            )

            check_default_route(schema, competing_definitions(form.name, workflow))
    # PA-020: a Conditional start route needs a Condition gate immediately after
    # Start. Drafts may be saved before the gate exists (activation is guarded by
    # require_activation_ready), but an already-Active workflow must not be
    # switched to Conditional without one, or every submission would fail at
    # runtime. The preflight surfaces this on the design page before saving.
    if check_gate and value.get('source_route') == 'Conditional' and definition and workflow.status == 'Active':
        from asoud_erp.services.workflow_submission_source import conditional_gate

        if not conditional_gate(definition):
            frappe.throw('برای انتخاب مشروط، یک ایستگاه «شرط و مسیر» مستقیماً بعد از شروع قرار دهید.')
    return value


def save(definition, settings):
    try:
        values = normalize_settings(frappe.parse_json(settings) if isinstance(settings, str) else settings)
    except (ValueError, TypeError):
        frappe.throw('تنظیمات شروع معتبر نیست؛ نحوهٔ شروع، نقش‌ها و انتخاب فرم را بررسی کنید.')
    workflow = frappe.get_doc('ASOUD Workflow Definition', definition)
    require_company(workflow.company)
    workflow.check_permission('write')
    from asoud_erp.api.v1 import forms

    old_source = workflow.get('source_form')
    for name in sorted({name for name in (old_source, (values['submission_source'] or {}).get('form')) if name}):
        forms.load(name, edit=True, lock=True)
    workflow = frappe.get_doc('ASOUD Workflow Definition', definition, for_update=True)
    if workflow.get('source_form') != old_source:
        frappe.throw('تنظیمات شروع تغییر کرده است؛ صفحه را دوباره دریافت کنید.')
    active = set(frappe.get_all('Role', filters={'name': ['in', values['initiator_roles'] or ['']], 'disabled': 0}, pluck='name'))
    if set(values['initiator_roles']) - active:
        frappe.throw('یکی از نقش‌های شروع غیرفعال است یا وجود ندارد.')
    names = frappe.get_all('ASOUD Workflow Stage', filters={'workflow_definition': definition, 'stage_type': 'Start'},
        pluck='name', limit_page_length=2)
    if len(names) != 1:
        frappe.throw('گردش‌کار باید دقیقاً یک مرحلهٔ شروع داشته باشد.')
    start = frappe.get_doc('ASOUD Workflow Stage', names[0])
    start.check_permission('write')
    old_config = json.loads(start.config_json or '{}')
    if 'source_route' not in values:
        old_form = (old_config.get('submission_source') or {}).get('form')
        new_form = (values['submission_source'] or {}).get('form')
        if new_form and old_form == new_form and 'source_route' in old_config:
            values['source_route'] = old_config['source_route']
        elif not new_form:
            values['source_route'] = 'Available'
    new_mode = values.get('source_route', 'Default' if values['submission_source'] else 'Available')
    structural_changed = True  # Legacy (pre-v1) starts are always treated as structural.
    if old_config.get('start_settings_version') == 1:
        previous = normalize_settings({key: old_config[key] for key in ('trigger_type', 'initiator_roles',
            'submission_source', 'allow_manager_restart', 'require_manual_reason', 'source_route') if key in old_config})
        old_mode = previous.get('source_route', 'Default' if previous['submission_source'] else 'Available')
        source = values['submission_source'] or {}
        same_binding = (workflow.get('source_form') or None, workflow.get('source_revision') or None) == (
            source.get('form'), source.get('revision'))
        if same_binding and {**previous, 'source_route': old_mode} == {**values, 'source_route': new_mode}:
            return start  # A metadata-only save must not rewrite a live Start.
        # Structural = trigger type, bound form or routing mode; these change how
        # the workflow starts and must not race an in-flight instance. Initiator
        # roles and the manager-restart flag are metadata and do not.
        structural_changed = (not same_binding or previous.get('trigger_type') != values.get('trigger_type')
            or previous.get('submission_source') != values.get('submission_source')
            or old_mode != new_mode)
    # PA-020: a Conditional start route needs a Condition gate immediately after
    # Start. Drafts may be saved before the gate exists (activation is guarded by
    # require_activation_ready), but an already-Active workflow must not be
    # switched to Conditional without one, or every submission would fail at
    # runtime. save() does not re-run the activation guard, so check it here.
    if new_mode == 'Conditional' and workflow.status == 'Active':
        from asoud_erp.services.workflow_submission_source import conditional_gate

        if not conditional_gate(definition):
            frappe.throw('برای انتخاب مشروط، یک ایستگاه «شرط و مسیر» مستقیماً بعد از شروع قرار دهید.')
    if workflow.status == 'Archived':
        frappe.throw('نسخهٔ بایگانی‌شده قابل تغییر نیست؛ نسخهٔ جدید بسازید.')
    if not structural_changed:
        # Metadata-only change while an instance is Running: update only the
        # metadata keys (initiator roles, manager-restart flag) without rebinding
        # the source. The bound form/route are unchanged, so the stored
        # submission_source (which carries title/kind metadata) is preserved.
        config = json.loads(start.config_json or '{}')
        config['initiator_roles'] = values['initiator_roles']
        config['allow_manager_restart'] = values['allow_manager_restart']
        start.config_json = json.dumps(config, ensure_ascii=False)
        start.flags.start_metadata_service = True
        start.save()
        return start
    if workflow.get('published_version') or workflow.status == 'Archived' or frappe.db.exists(
            'ASOUD Workflow Instance', {'workflow_definition': definition, 'status': 'Running'}):
        frappe.throw('برای تغییر ساختار شروع، پیش‌نویس نسخهٔ جدید گردش‌کار را ویرایش کنید.')
    frappe.db.savepoint('workflow_start_settings')
    try:
        # Explicitly move only routing metadata, never the old task's form/content.
        stages = frappe.get_all('ASOUD Workflow Stage', filters={'workflow_definition': definition, 'stage_type': 'User Task'},
            fields=['*'], limit_page_length=201)
        if len(stages) > 200:
            frappe.throw('تعداد مراحل بیش از حد مجاز است.')
        for row in stages:
            config = json.loads(row.config_json or '{}')
            if config.pop('submission_source', None):
                # Batch-read the stage rows; native save retains permission,
                # timestamp and Version checks for each actual changed document.
                doc = frappe.get_doc({'doctype': 'ASOUD Workflow Stage', **dict(row)})
                doc.config_json = json.dumps(config, ensure_ascii=False)
                doc.save()
        config = {**json.loads(start.config_json or '{}'), **values}
        if 'source_route' not in values:
            config.pop('source_route', None)
        from asoud_erp.services.workflow_submission_source import bind

        bind(definition, start.name, config)
        start.config_json = json.dumps(config, ensure_ascii=False)
        start.configuration_status = 'Complete'
        start.save()
    except Exception:
        frappe.db.rollback(save_point='workflow_start_settings')
        raise
    return start


def restart_allowed(instance):
    """Read-only eligibility; the existing runtime rechecks under its locks."""
    if instance.status == 'Running' or not instance.reference_doctype or not instance.reference_name:
        return False
    try:
        workflow = frappe.get_doc('ASOUD Workflow Definition', instance.workflow_definition)
        require_company(workflow.company)
        if workflow.status != 'Active' or workflow.readiness_status != 'Ready' or not (
                {'System Manager', 'Accounts Manager'} & set(frappe.get_roles())) or not workflow.has_permission('write'):
            return False
        config = json.loads(frappe.db.get_value('ASOUD Workflow Stage',
            {'workflow_definition': workflow.name, 'stage_type': 'Start'}, 'config_json') or '{}')
        if not isinstance(config, dict) or config.get('start_settings_version') != 1 or not config.get('allow_manager_restart'):
            return False
        if frappe.db.exists('ASOUD Workflow Instance', {'workflow_definition': workflow.name,
                'reference_doctype': instance.reference_doctype, 'reference_name': instance.reference_name, 'status': 'Running'}):
            return False
        if instance.reference_doctype == 'ASOUD Form Entry':
            from asoud_erp.services.workflow_submission_source import assert_reference

            assert_reference(workflow, instance.reference_name, lock=False, restarting=True)
            return True
        if instance.reference_doctype != workflow.target_doctype or not frappe.db.exists(
                instance.reference_doctype, instance.reference_name):
            return False
        if instance.reference_doctype == 'ASOUD Workflow Request':
            from asoud_erp.services.request_access import request_permission

            request = frappe.get_doc(instance.reference_doctype, instance.reference_name)
            return bool(request.workflow_definition == workflow.name and request_permission(request))
        return bool(frappe.has_permission(instance.reference_doctype, 'read', instance.reference_name))
    except (frappe.PermissionError, frappe.DoesNotExistError, frappe.ValidationError, ValueError, TypeError):
        return False
