"""Read-only routing inside ASOUD Workflow. No public API or saved dynamic route."""

from dataclasses import dataclass

import frappe

PARENT = 'ASOUD Secretariat'
REGISTER = 'ASOUD Secretariat Register'
DEFINITION = 'ASOUD Workflow Definition'


@dataclass(frozen=True)
class Context:
    """Server-derived context only, not an API payload or a stored schema."""

    company: str
    direction: str | None
    required: bool
    units: tuple[str, ...] = ()
    primary: str | None = None


@dataclass(frozen=True)
class Route:
    code: str
    destination: str | None = None
    options: tuple[str, ...] = ()
    registers: tuple[str, ...] = ()


def office_matches(company, user, *, lock=False):
    # The same persisted default that select_office updates, not a session cache.
    offices = frappe.db.sql(
        "select defvalue from `tabDefaultValue` where parent=%s and defkey='company'"
        + (" for update" if lock else ""), user, pluck=True)
    return set(offices) == {company}


def _office_exists(company):
    return company and frappe.db.exists('ASOUD Company Setup', {'company': company, 'office_saved': 1})


def _unit(context, *, lock=False):
    ids = tuple(dict.fromkeys(context.units))
    if any(not name for name in ids) or (context.primary and context.primary not in ids):
        return 'INVALID_CONTEXT', None
    if ids:
        units = frappe.db.sql(
            "select name from `tabDepartment` where company=%s and disabled=0 and name in %s"
            + (" for update" if lock else ""), (context.company, ids), pluck=True)
        if set(ids) != set(units):
            return 'INVALID_CONTEXT', None
    if len(ids) > 1 and not context.primary:
        return 'AMBIGUOUS_UNIT', None
    return None, context.primary or (ids[0] if ids else None)


def _covers(parent, unit, *, lock=False):
    if parent.coverage == 'Company':
        return True
    if parent.coverage != 'Selected' or not unit:
        return False
    # Exact Department only. Neither a parent Department nor a historic Branch
    # row is a grant. When locked, the Secretariat row is held before its rows.
    return bool(frappe.db.sql(
        "select name from `tabASOUD Secretariat Coverage` where parent=%s and parenttype=%s"
        " and parentfield='coverage_items' and department=%s and coalesce(branch,'')='' limit 1"
        + (" for update" if lock else ""), (parent.name, PARENT, unit), pluck=True))


def _active_registers(secretariat, direction, *, lock=False):
    return tuple(frappe.db.sql(
        "select name from `tabASOUD Secretariat Register` where secretariat=%s and register_type=%s and is_active=1"
        " order by name" + (" for update" if lock else ""), (secretariat, direction), pluck=True))


def _validate_destination(context, unit, destination, policy, register, *, lock=False):
    # Same parent-first order as coverage and register mutations.
    parent = frappe.db.get_value(PARENT, destination, ['name', 'company', 'active', 'coverage'],
                                as_dict=True, for_update=lock)
    if (not parent or parent.company != context.company or not parent.active
            or not _covers(parent, unit, lock=lock)):
        return Route('INVALID_DESTINATION')
    if policy == 'Fixed' and register:
        row = frappe.db.get_value(REGISTER, register, ['secretariat', 'is_active', 'register_type'],
                                  as_dict=True, for_update=lock)
        if row and row.secretariat == destination and row.is_active and row.register_type == context.direction:
            return Route('EXPLICIT_VALID', destination, registers=(register,))
        return Route('INVALID_REGISTER')
    if policy != 'DuringAction' or register is not None:
        return Route('INVALID_CONTEXT')
    options = _active_registers(destination, context.direction, lock=lock)
    # Register candidates do not establish numbering readiness or select a register.
    return Route('EXPLICIT_VALID', destination, registers=options) if options else Route('NO_REGISTER')


def frozen_route(instance, link, *, lock=False):
    """Validate the explicit route already extracted from the engine's Snapshot."""
    company = frappe.db.get_value(DEFINITION, instance.workflow_definition, 'company')
    kind, ref = instance.reference_doctype, instance.reference_name
    if not _office_exists(company) or not kind or not ref:
        return company, Route('INVALID_CONTEXT')
    if kind != 'Department' and (not frappe.db.exists('DocType', kind)
            or not frappe.get_meta(kind).has_field('company') or frappe.db.get_value(kind, ref, 'company') != company):
        return company, Route('INVALID_CONTEXT')
    # A Department reference explicitly names the responsible unit. Employee
    # references, submitter identity and arbitrary form values do not do so.
    reference_name = ref if kind == 'Department' else None
    context = Context(company, link['direction'], True, (reference_name,) if reference_name else ())
    error, unit = _unit(context, lock=lock)
    if error:
        return company, Route(error)
    return company, _validate_destination(context, unit, link['secretariat'], link['policy'],
                                         link.get('register'), lock=lock)


def design_route(definition, context, *, stage_name=None, choice=None, policy=None, register=None):
    """Validate a design proposal only; it does not record a dynamic selection."""
    from asoud_erp.services.secretariat_scope import current_office
    from asoud_erp.services.secretariat_workflows import (
        _design_reason,
        _eligible,
        _link,
        _may_edit,
        _workflow_allowed,
    )

    if not context.required:
        return Route('NOT_REQUIRED')
    try:
        current_office(context.company, 'write' if choice else 'read',
                       capability='workflow.configure' if choice else 'settings.read')
        if not office_matches(context.company, frappe.session.user):
            return Route('NOT_AUTHORIZED')
        if not frappe.db.exists(DEFINITION, {'name': definition, 'company': context.company}):
            return Route('NOT_AUTHORIZED')
        workflow = frappe.get_doc(DEFINITION, definition)
    except (frappe.PermissionError, frappe.ValidationError, frappe.DoesNotExistError):
        return Route('NOT_AUTHORIZED')
    if workflow.company != context.company or not _workflow_allowed(workflow, 'read'):
        return Route('NOT_AUTHORIZED')
    if context.direction not in ('Incoming', 'Outgoing'):
        return Route('INVALID_CONTEXT')
    error, unit = _unit(context, lock=bool(choice))
    if error:
        return Route(error)
    if unit and not frappe.has_permission('Department', 'read', doc=unit):
        return Route('NOT_AUTHORIZED')
    rows = frappe.get_list(PARENT, filters={'company': context.company},
                           fields=['name', 'coverage', 'active'], order_by='name', limit_page_length=0)
    if choice:
        # The read list prevents revealing inaccessible or cross-office records.
        # Do not consult alternatives if this explicit proposal is invalid.
        if choice not in {row.name for row in rows}:
            return Route('NOT_AUTHORIZED')
        try:
            parent = frappe.get_doc(PARENT, choice, for_update=True)
            workflow = frappe.get_doc(DEFINITION, definition, for_update=True)
            stage = (frappe.get_doc('ASOUD Workflow Stage', stage_name, for_update=True)
                     if stage_name else None)
        except frappe.DoesNotExistError:
            return Route('NOT_AUTHORIZED')
        if (workflow.company != context.company or parent.company != context.company
                or not parent.has_permission('read') or not _may_edit(parent, workflow)
                or not stage or stage.workflow_definition != definition or not stage.has_permission('write')
                or not _eligible(stage) or _design_reason(workflow)):
            return Route('NOT_AUTHORIZED')
        if _link(stage).get('secretariat') not in (None, choice):
            return Route('INVALID_DESTINATION')
        result = _validate_destination(context, unit, choice, policy, register, lock=True)
        if not office_matches(context.company, frappe.session.user, lock=True):
            return Route('NOT_AUTHORIZED')
        return (Route('SELECTED_VALID', result.destination, registers=result.registers)
                if result.code == 'EXPLICIT_VALID' else result)
    options = tuple(row.name for row in rows if row.active and _covers(row, unit))
    return Route({0: 'NO_DESTINATION', 1: 'ONE_OPTION'}.get(len(options), 'MANY_OPTIONS'), options=options)


def numbering_readiness(company, register):
    """Metadata-only diagnostic for a previously validated register/context."""
    from asoud_erp.services.secretariat_numbering import DOCTYPE, _period

    year, _, _ = _period(company)
    if year is None:
        return 'TIMEZONE_UNVERIFIED'
    if frappe.db.table_exists(DOCTYPE) and frappe.db.exists(DOCTYPE, {'register': register, 'jalali_year': year}):
        return 'PERIOD_CONFIGURED'
    return 'PERIOD_MISSING'
