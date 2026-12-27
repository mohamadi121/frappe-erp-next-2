"""Side-effect-free walk of a stored workflow graph.

Reuses the runtime's route selection: ``select_boolean_transition`` for Condition
stages and the same ``condition.action``/``transition_label`` match the runtime's
``_next_stage`` uses for decision stages. Condition stages are not evaluated
against data; the caller supplies True/False. Nothing is written.
"""
import json

from asoud_erp.services.workflow_routes import (
    action_code,
    allowed_actions,
    select_route,
    validate_destination,
)

MAX_STEPS = 200
# Persian labels for user-facing messages; the route/action fields stay English codes.
ACTION_LABELS = {
    'Approve': 'تأیید', 'Reject': 'رد', 'Return': 'بازگشت', 'Complete': 'انجام',
    'Success': 'موفق', 'Error': 'خطا', 'True': 'درست', 'False': 'نادرست',
}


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
            next_stage = select_route(edges_by_from.get(current, []), None, 'Start')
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
            action = action_code(decisions[pointer].get('action'))
            pointer += 1
        else:
            steps.append({'stage': current, 'title': title, 'stage_type': kind,
                          'action': None, 'next': None})
            waiting_stage = current
            status = 'needs_decision'
            break

        allowed = allowed_actions(kind, _stage_config(stage))
        if allowed and action not in allowed:
            return _error(steps, f'اقدام «{ACTION_LABELS.get(action, action)}» برای مرحلهٔ «{title}» معتبر نیست.')
        try:
            next_stage = select_route(edges_by_from.get(current, []), action, kind)
            if next_stage:
                validate_destination(stage, stages_by_name.get(next_stage), action,
                    completed_stages=[step['stage'] for step in steps if step.get('action')])
        except ValueError as error:
            return _error(steps, str(error))
        if not next_stage:
            if action in {'Reject', 'Error'}:
                steps.append({'stage': current, 'title': title, 'stage_type': kind,
                              'action': action, 'next': None})
                outcome = 'Rejected' if action == 'Reject' else 'Failed'
                status = 'finished'
                break
            if action == 'Return':
                next_stage = next((step['stage'] for step in reversed(steps)
                    if step['stage_type'] in {'User Task', 'Approval'} and step.get('action')), None)
            if not next_stage:
                return _error(steps, 'مسیر خروجی این مرحله تعریف نشده است.')
        steps.append({'stage': current, 'title': title, 'stage_type': kind,
                      'action': action, 'next': next_stage})
        current = next_stage
    else:
        return _error(steps, 'مسیر بیش از ۲۰۰ مرحله طول کشید؛ احتمالاً حلقه‌ای وجود دارد.')

    return {'steps': steps, 'status': status, 'waiting_stage': waiting_stage,
            'allowed_actions': allowed_actions(stages_by_name[waiting_stage].get('stage_type'), _stage_config(stages_by_name[waiting_stage]))
            if waiting_stage else [], 'outcome': outcome, 'errors': []}
