"""Side-effect-free walk of a stored workflow graph.

Reuses the runtime's route selection: ``select_boolean_transition`` for Condition
stages and the same ``condition.action``/``transition_label`` match the runtime's
``_next_stage`` uses for decision stages. Condition stages are not evaluated
against data; the caller supplies True/False. Nothing is written.
"""
import json

from asoud_erp.services.stage_supplementary_form import read_binding
from asoud_erp.services.workflow_condition import select_boolean_transition
from asoud_erp.services.workflow_history import select_return_stage
from asoud_erp.services.workflow_paths import (
    ACTION_LABELS,
    allowed_decisions,
    normalize_decision,
    select_decision_transition,
    validate_decision_destination,
)

MAX_STEPS = 200

def _as_dict(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _stage_config(stage):
    return _as_dict(stage.get('config', stage.get('config_json')))


def _select_route(edges, action, stage_type=None):
    selected = select_decision_transition(edges, action, stage_type)
    return selected['to_stage'] if selected else None


def _allowed_actions(stage):
    return allowed_decisions(stage)


def _error(steps, message):
    return {'steps': steps, 'status': 'error', 'waiting_stage': None,
            'allowed_actions': [], 'outcome': None, 'errors': [message]}


def simulate_workflow(stages, transitions, decisions):
    stages_by_name = {row['name']: row for row in stages}
    edges_by_from = {}
    for edge in transitions:
        edges_by_from.setdefault(edge['from_stage'], []).append(edge)
    for name in edges_by_from:
        edges_by_from[name].sort(key=lambda e: e.get('sequence_no') or 0)
    decisions = [d for d in (decisions or []) if isinstance(d, dict)]

    starts = [row for row in stages if row.get('stage_type') == 'Start']
    if len(starts) != 1:
        return _error([], 'گردش‌کار باید دقیقاً یک مرحلهٔ شروع داشته باشد.')

    steps = []
    current = starts[0]['name']
    pointer = 0
    outcome = None
    status = 'needs_decision'
    waiting_stage = None

    for _ in range(MAX_STEPS):
        stage = stages_by_name.get(current)
        if stage is None:
            return _error(steps, 'مرحله‌ای در این گردش‌کار یافت نشد.')
        kind = stage.get('stage_type')
        title = stage.get('stage_title') or current
        if kind == 'End':
            steps.append({'stage': current, 'title': title, 'stage_type': kind,
                          'action': None, 'next': None})
            outcome = _stage_config(stage).get('outcome')
            status = 'finished'
            break
        if kind == 'Start':
            try:
                next_stage = _select_route(edges_by_from.get(current, []), None)
            except ValueError as error:
                return _error(steps, str(error))
            if not next_stage:
                return _error(steps, 'مسیر خروجی مرحلهٔ شروع تعریف نشده است.')
            steps.append({'stage': current, 'title': title, 'stage_type': kind,
                          'action': None, 'next': next_stage})
            current = next_stage
            continue
        if kind == 'Wait':
            if _stage_config(stage).get('wait_version') == 1:
                steps.append({'stage': current, 'title': title, 'stage_type': kind,
                    'action': None, 'next': None})
                waiting_stage, status = current, 'waiting'
                break
            return _error(steps, 'اجرای مرحلهٔ انتظار هنوز پشتیبانی نمی‌شود؛ آن را جایگزین کنید.')

        if pointer < len(decisions) and decisions[pointer].get('stage') == current:
            action = normalize_decision(decisions[pointer].get('action'))
            pointer += 1
        else:
            steps.append({'stage': current, 'title': title, 'stage_type': kind,
                          'action': None, 'next': None})
            waiting_stage = current
            status = 'needs_decision'
            break

        allowed = _allowed_actions(stage)
        if allowed and action not in allowed:
            return _error(steps, f'اقدام «{ACTION_LABELS.get(action, action)}» برای مرحلهٔ «{title}» معتبر نیست.')
        if kind == 'Condition':
            result = action == 'True'
            try:
                next_stage = select_boolean_transition(
                    [{'to_stage': e['to_stage'], 'condition': _as_dict(e.get('condition', e.get('condition_json')))}
                     for e in edges_by_from.get(current, [])], result)
            except ValueError:
                return _error(steps, 'مسیر خروجی مرحلهٔ شرط کامل نیست.')
        else:
            try:
                next_stage = _select_route(edges_by_from.get(current, []), action, kind)
            except ValueError as error:
                return _error(steps, str(error))
            if not next_stage:
                if action == 'Reject':
                    # The runtime ends the instance as Rejected when Reject has no route.
                    steps.append({'stage': current, 'title': title, 'stage_type': kind,
                                  'action': action, 'next': None})
                    outcome = 'Rejected'
                    status = 'finished'
                    break
                if action == 'Return':
                    history = []
                    for step in reversed(steps):
                        if step.get('action') not in {'Complete', 'Approve'}:
                            continue
                        prior = stages_by_name[step['stage']]
                        config = _stage_config(prior)
                        history.append({'workflow_stage': step['stage'],
                            'stage_type': prior.get('stage_type'),
                            'has_form_fields': bool(config.get('form_fields') or config.get('result_schema')
                                or config.get('action_contract_version') == 1),
                            'has_supplementary_form': bool(read_binding(config))})
                    try:
                        next_stage = select_return_stage(history)
                    except ValueError as error:
                        return _error(steps, str(error))
                else:
                    return _error(steps, 'مسیر خروجی این مرحله تعریف نشده است.')

        try:
            validate_decision_destination(stage, stages_by_name.get(next_stage), action,
                completed_stages={step['stage'] for step in steps if step.get('action') in {'Complete', 'Approve'}})
        except ValueError as error:
            return _error(steps, str(error))
        steps.append({'stage': current, 'title': title, 'stage_type': kind,
                      'action': action, 'next': next_stage})
        current = next_stage
    else:
        return _error(steps, 'مسیر بیش از ۲۰۰ مرحله طول کشید؛ احتمالاً حلقه‌ای وجود دارد.')

    return {'steps': steps, 'status': status, 'waiting_stage': waiting_stage,
            'allowed_actions': _allowed_actions(stages_by_name[waiting_stage])
            if waiting_stage else [], 'outcome': outcome, 'errors': []}
