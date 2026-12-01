"""The ten trusted HR forms are usable standalone and can be connected to a workflow.

Pure: no Frappe site. ``request_mode`` is the mode gate that ``validate_schema`` runs
first, and ``validate_execution`` is the pure execution-mapping validator, so together
they prove each preset is a valid standalone (RecordOnly) form, accepts a Fixed or
Conditional workflow, and can have its executor parameters configured.
"""
from copy import deepcopy

import pytest

from asoud_erp.services.form_execution import EXECUTORS
from asoud_erp.services.form_execution.schema import compatible_type, validate_execution
from asoud_erp.services.hr_form_catalog import catalog
from asoud_erp.services.workflow_submission_policy import request_mode

# The executor that matches each preset's domain.
EXECUTOR_FOR = {
    'traffic_correction': 'attendance_correction',
    'employment_certificate': 'certificate_issue',
    'shift_change': 'shift_request',
    'training': 'training_enrollment',
    'equipment': 'asset_movement',
    'leave': 'leave_application',
    'mission': 'mission',
    'overtime': 'overtime',
    'salary_advance': 'employee_advance',
    'settlement': 'exit',
}


def _fields(schema):
    return [field for section in schema.get('sections', []) for field in section.get('fields', [])]


def _map_required(schema, kind):
    """Assign an execution_key to every required parameter of ``kind`` on a compatible field."""
    schema = deepcopy(schema)
    for field in _fields(schema):
        field.pop('execution_key', None)
    used = set()
    for name, spec in EXECUTORS[kind].PARAMETERS.items():
        if not spec.get('required'):
            continue
        candidates = [field for field in _fields(schema)
                      if field['key'] not in used and compatible_type(field['type'], spec['types'])]
        # Prefer a field whose key matches the parameter name, then any compatible field.
        candidates.sort(key=lambda field: field['key'] != name)
        assert candidates, f'{kind}: no compatible field for required parameter {name!r}'
        field = candidates[0]
        field['execution_key'] = name
        used.add(field['key'])
    return schema


@pytest.mark.parametrize('key', sorted(catalog()))
def test_hr_form_is_a_valid_request_schema(key):
    schema = catalog()[key]
    assert schema['kind'] == 'Request'
    assert 1 <= len(str(schema.get('title', '')).strip()) <= 140
    assert _fields(schema), f'{key}: the preset has no fields'


@pytest.mark.parametrize('key', sorted(catalog()))
def test_hr_form_is_usable_standalone_and_with_a_workflow(key):
    schema = catalog()[key]
    # Standalone: an explicit RecordOnly is accepted and needs no workflow.
    assert request_mode({**schema, 'workflow_mode': 'RecordOnly'}) == 'RecordOnly'
    # A workflow can be connected later: Fixed names one, Conditional needs none.
    assert request_mode({**schema, 'workflow_mode': 'Fixed', 'workflow': 'wf'}) == 'Fixed'
    assert request_mode({**schema, 'workflow_mode': 'Conditional'}) == 'Conditional'


@pytest.mark.parametrize('key', sorted(catalog()))
def test_hr_form_executor_mapping_is_configurable(key):
    kind = EXECUTOR_FOR[key]
    assert kind in EXECUTORS
    schema = _map_required(catalog()[key], kind)
    schema['execution'] = {'kind': kind}
    # A complete required-parameter mapping is accepted.
    assert validate_execution(schema) is None
    # The mapping is real: dropping one required parameter is refused.
    broken = _map_required(catalog()[key], kind)
    broken['execution'] = {'kind': kind}
    for field in _fields(broken):
        if field.get('execution_key'):
            del field['execution_key']
            break
    with pytest.raises(ValueError, match='نگاشت پارامتر الزامی'):
        validate_execution(broken)
