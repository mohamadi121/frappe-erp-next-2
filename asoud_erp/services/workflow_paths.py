"""Pure path selection, destination validation and safe transition editing plans."""
import json


def references_any(value, names):
    if isinstance(value, str):
        return value in names
    if isinstance(value, dict):
        return any(references_any(item, names) for item in value.values())
    return isinstance(value, list) and any(references_any(item, names) for item in value)


def removal_plan(stages, transitions, transition):
    nodes = {row['name']: row for row in stages}
    edge = next((row for row in transitions if row['name'] == transition), None)
    if not edge or edge['from_stage'] not in nodes or edge['to_stage'] not in nodes:
        raise ValueError('مسیر انتخاب‌شده دیگر موجود یا معتبر نیست؛ نمودار را تازه کنید.')

    def reachable(seeds, edges):
        following = {}
        for row in edges:
            following.setdefault(row['from_stage'], []).append(row['to_stage'])
        seen, pending = set(seeds), list(seeds)
        while pending:
            for target in following.get(pending.pop(), []):
                if target in nodes and target not in seen:
                    seen.add(target)
                    pending.append(target)
        return seen

    candidates = reachable([edge['to_stage']], transitions)
    remaining = [row for row in transitions if row['name'] != transition]
    # Even a disconnected, pre-existing other branch owns its shared targets.
    protected = (set(nodes) - candidates) | {edge['from_stage']}
    protected |= {name for name, row in nodes.items() if row['stage_type'] == 'Start'}
    removed = candidates - reachable(protected, remaining)
    links = {row['name'] for row in transitions if row['name'] == transition
        or row['from_stage'] in removed or row['to_stage'] in removed}
    return {'stages': sorted(removed), 'transitions': sorted(links)}


ACTION_LABELS = {
    'Approve': 'تأیید', 'Reject': 'رد', 'Return': 'بازگشت', 'Complete': 'انجام',
    'Success': 'موفق', 'Error': 'خطا', 'True': 'درست', 'False': 'نادرست',
}
ALLOWED_ACTIONS = {
    'User Task': ['Complete', 'Reject', 'Return'],
    'Approval': ['Approve', 'Reject', 'Return'],
    'System Action': ['Success', 'Error'],
    'Condition': ['True', 'False'],
}


def normalize_decision(value):
    text = str(value or '').strip()
    aliases = {label: key for key, label in ACTION_LABELS.items()}
    aliases.update({'تایید': 'Approve', 'ادامه': 'Complete', 'بازگشت برای اصلاح': 'Return'})
    return aliases.get(text, {key.casefold(): key for key in ACTION_LABELS}.get(text.casefold(), text))


def route_action(edge):
    raw = edge.get('condition', edge.get('condition_json')) or {}
    condition = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(condition, dict):
        raise ValueError('شرط مسیر گردش کار معتبر نیست.')
    return normalize_decision(condition.get('action') or edge.get('transition_label'))


def select_decision_transition(edges, action, stage_type=None):
    action = normalize_decision(action)
    def canonical(value):
        return 'Success' if stage_type == 'System Action' and value == 'Complete' else value
    action = canonical(action)
    for edge in edges:
        if action and canonical(route_action(edge)) == action:
            return edge
    defaults = [edge for edge in edges if not route_action(edge)]
    if len(defaults) == 1 and (
            (len(edges) == 1 and action in {'', 'Complete', 'Approve'})
            or (stage_type == 'System Action' and action == 'Success')):
        return defaults[0]
    return None


def validate_decision_destination(source, target, action, *, completed_stages=None):
    if not target:
        raise ValueError('مرحلهٔ مقصد در نسخهٔ این اجرا موجود نیست.')
    if (target.get('stage_type') == 'Start' or (target.get('name') == source.get('name') and source.get('stage_type') != 'System Action')
            or (source.get('workflow_definition') and target.get('workflow_definition') != source.get('workflow_definition'))):
        raise ValueError('مقصد مسیر معتبر نیست؛ تنظیمات گردش کار باید بازبینی شود.')
    action = normalize_decision(action)
    if source.get('stage_type') == 'Approval':
        config = target.get('config', target.get('config_json')) or {}
        config = json.loads(config) if isinstance(config, str) else config
        if action == 'Approve' and target.get('stage_type') == 'End' and config.get('outcome', 'Completed') != 'Completed':
            raise ValueError('مسیر تأیید نمی‌تواند به پایان رد یا توقف فرایند متصل شود.')
        if action == 'Return' and (target.get('stage_type') not in {'User Task', 'Approval'}
                or (completed_stages is not None and target.get('name') not in completed_stages)):
            raise ValueError('مقصد اصلاح باید مرحلهٔ انسانی قبلی در همین اجرای درخواست باشد.')
    if source.get('stage_type') == 'System Action' and action == 'Error' and target.get('stage_type') not in {'User Task', 'End'}:
        raise ValueError('مسیر خطای اقدام خودکار باید به اقدام انسانی یا پایان متصل شود.')


def allowed_decisions(stage):
    config = stage.get('config', stage.get('config_json')) or {}
    config = json.loads(config) if isinstance(config, str) else config
    if config.get('action_contract_version') == 1:
        return ['Complete']
    actions = ALLOWED_ACTIONS.get(stage.get('stage_type'), [])
    return [action for action in actions
            if (action != 'Reject' or config.get('allow_reject', False))
            and (action != 'Return' or config.get('allow_return', False))]
