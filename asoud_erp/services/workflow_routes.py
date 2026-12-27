"""Pure routing shared by the simulator and instance runtime."""
import json

from asoud_erp.services.workflow_condition import select_boolean_transition


def config(value):
    return json.loads(value or '{}') if isinstance(value, str) or value is None else value


def action_code(value):
    value = str(value or '').strip()
    canonical = {item.casefold(): item for item in
                 ('Approve', 'Reject', 'Return', 'Complete', 'Success', 'Error', 'Forward', 'True', 'False')}
    return {'تأیید': 'Approve', 'تایید': 'Approve', 'رد': 'Reject', 'بازگشت برای اصلاح': 'Return',
        'بازگشت': 'Return', 'ادامه': 'Complete', 'انجام': 'Complete', 'ارجاع': 'Forward',
        'موفق': 'Success', 'خطا': 'Error', 'درست': 'True', 'نادرست': 'False'}.get(value,
            canonical.get(value.casefold(), value))


def route_action(edge, source_type=None):
    settings = config(edge.get('condition', edge.get('condition_json')))
    if not isinstance(settings, dict):
        return ''
    explicit = settings.get('action')
    action = action_code(explicit or edge.get('transition_label'))
    if source_type == 'System Action' and not explicit and action not in {'Success', 'Error'}:
        return ''
    return action


def allowed_actions(stage_type, settings):
    if stage_type == 'Condition':
        return ['True', 'False']
    if stage_type == 'System Action':
        return ['Success', 'Error']
    if stage_type not in {'Approval', 'User Task'}:
        return []
    actions = ['Approve'] if stage_type == 'Approval' else ['Complete']
    if settings.get('action_contract_version') != 1:
        if settings.get('allow_reject', False):
            actions.append('Reject')
        if settings.get('allow_return', False):
            actions.append('Return')
    return actions


def select_route(edges, action=None, source_type=None):
    action = action_code(action)
    if source_type == 'System Action' and action == 'Complete':
        action = 'Success'
    if source_type == 'Condition':
        return select_boolean_transition([
            {'to_stage': edge['to_stage'], 'condition': config(edge.get('condition', edge.get('condition_json')))}
            for edge in edges], action == 'True')
    for edge in edges:
        route = route_action(edge, source_type)
        if action and route.casefold() == action.casefold():
            return edge['to_stage']
        if source_type == 'System Action' and action == 'Success' and not route:
            return edge['to_stage']
    if len(edges) == 1 and (action or 'Complete') in {'Complete', 'Approve'}:
        edge = edges[0]
        route = config(edge.get('condition', edge.get('condition_json'))).get('action') or edge.get('transition_label')
        if not route or (source_type != 'Approval' and action_code(route) not in {'Reject', 'Return', 'Error'}):
            return edge['to_stage']
    return None


def validate_destination(source, target, action, *, completed_stages=()):
    if target is None:
        raise ValueError('مرحلهٔ مقصد حذف شده است؛ مدیر گردش کار باید مسیر را اصلاح کند.')
    if (target.get('workflow_definition') != source.get('workflow_definition')
            or (source.get('stage_type') == 'Approval' and target.get('name') == source.get('name')) or target.get('stage_type') == 'Start'):
        raise ValueError('مقصد مسیر معتبر نیست؛ تنظیمات گردش کار باید بازبینی شود.')
    action = action_code(action)
    if source.get('stage_type') == 'Approval':
        if action == 'Approve' and target.get('stage_type') == 'End' and config(
                target.get('config', target.get('config_json'))).get('outcome', 'Completed') != 'Completed':
            raise ValueError('مسیر تأیید نمی‌تواند به پایان رد یا توقف فرایند متصل شود.')
        if action == 'Return' and (target.get('stage_type') not in {'User Task', 'Approval'}
                or target.get('name') not in completed_stages):
            raise ValueError('مقصد اصلاح باید مرحلهٔ انسانی قبلی در همین اجرای درخواست باشد.')
    if source.get('stage_type') == 'System Action' and action == 'Error' and target.get('stage_type') not in {'User Task', 'End'}:
        raise ValueError('مسیر خطای اقدام خودکار باید به اقدام انسانی یا پایان متصل شود.')
