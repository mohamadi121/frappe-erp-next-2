"""Stage-level recovery nominations. Nomination is never an access grant."""
import json

import frappe

from asoud_erp.services.secretariat_workflow_guard import KEY

POLICY = 'recovery_policy'
FROZEN = 'recovery_authority'
MAX_MANAGERS = 30


def parse(value):
    if (not isinstance(value, dict)
            or set(value) != {'schema_version', 'enabled', 'manager_employees'}
            or type(value['schema_version']) is not int or value['schema_version'] != 1
            or type(value['enabled']) is not bool):
        raise ValueError('سیاست تعیین تکلیف معتبر نیست.')
    ids = value['manager_employees']
    if (not isinstance(ids, list) or len(ids) > MAX_MANAGERS
            or any(not isinstance(x, str) or not x or len(x) > 140 or x != x.strip() for x in ids)
            or len(set(ids)) != len(ids) or bool(ids) != value['enabled']):
        raise ValueError('در حالت فعال مسئولان معتبر و بدون تکرار را انتخاب کنید؛ حالت غیرفعال فهرست خالی دارد.')
    return dict(schema_version=1, enabled=value['enabled'], manager_employees=sorted(ids))


def linked_accounts(company, ids, *, lock=False):
    if not ids:
        return {}
    placeholders = ','.join(['%s'] * len(ids))
    rows = frappe.db.sql(
        'select e.name, e.user_id from `tabEmployee` e join `tabUser` u on u.name=e.user_id '
        "where e.company=%s and e.status='Active' and u.enabled=1 and u.user_type='System User' "
        "and u.name not in ('Administrator','Guest') "
        f'and e.name in ({placeholders}) order by e.name' + (' for update' if lock else ''),
        (company, *ids), as_dict=True)
    return {row.name: row.user_id for row in rows}


def validate_design(value, company):
    try:
        policy = parse(value)
    except ValueError as error:
        frappe.throw(str(error))
    ids = policy['manager_employees']
    if not ids:
        return policy
    visible = set(frappe.get_list('Employee', filters={'company': company, 'name': ['in', ids]},
                                  pluck='name', limit_page_length=0))
    links = linked_accounts(company, ids, lock=True)
    if visible != set(ids) or set(links) != set(ids):
        frappe.throw('مسئول باید پرسنل فعال و قابل مشاهده با حساب فعال در همین دفتر باشد.')
    if frappe.session.user in links.values():
        frappe.throw('معرفی خود به عنوان مسئول تعیین تکلیف مجاز نیست.', frappe.PermissionError)
    if len(set(links.values())) != len(links):
        frappe.throw('برای هر حساب فقط یک هویت پرسنلی معتبر انتخاب کنید.')
    return policy


def freeze(definition, rows):
    """Only new captures may pin an actual Employee/User pair; never backfill."""
    declared = None
    for row in rows:
        raw = row.get('config_json')
        if not isinstance(raw, str) or f'"{POLICY}"' not in raw:
            continue
        try:
            config = json.loads(raw)
            policy = parse(config[KEY][POLICY])
        except (KeyError, TypeError, ValueError):
            continue  # No authority can be derived from damaged metadata.
        if not policy['enabled']:
            continue
        if declared is None:
            declared = frappe.db.get_value('ASOUD Workflow Definition', definition, ['company', 'version_no'],
                                           as_dict=True, for_update=True)
        if not declared or not declared.company:
            continue
        ids = policy['manager_employees']
        links = linked_accounts(declared.company, ids, lock=True)
        if set(links) == set(ids) and len(set(links.values())) == len(ids):
            row[FROZEN] = dict(schema_version=1, company=declared.company, definition=definition,
                definition_version=int(declared.version_no or 1),
                managers=[dict(employee=employee, user=links[employee]) for employee in ids])


def nominated_employee(snapshot, stage, company, user):
    """Return the frozen identity only; this alone is not authorization."""
    if not snapshot or snapshot.get('snapshot_source') is not None:
        return None
    try:
        design = parse(json.loads(stage['config_json'])[KEY][POLICY])
        authority = stage[FROZEN]
        if (not design['enabled']
                or set(authority) != {'schema_version', 'company', 'definition', 'definition_version', 'managers'}
                or type(authority['schema_version']) is not int or authority['schema_version'] != 1
                or type(authority['definition_version']) is not int or authority['definition_version'] < 1
                or authority['definition'] != stage['workflow_definition']
                or authority['company'] != company or not isinstance(authority['managers'], list)
                or len(authority['managers']) != len(design['manager_employees'])):
            return None
        links = {}
        for pair in authority['managers']:
            if (not isinstance(pair, dict) or set(pair) != {'employee', 'user'}
                    or not all(isinstance(x, str) and x for x in pair.values())
                    or pair['employee'] in links or pair['user'] in links.values()):
                return None
            links[pair['employee']] = pair['user']
        if set(links) != set(design['manager_employees']):
            return None
    except (KeyError, TypeError, ValueError):
        return None
    return next((employee for employee, account in links.items() if user == account), None)


def nominated(snapshot, stage, company, user, *, lock=False):
    """Requires a frozen match and exactly the same live Employee/User linkage."""
    person = nominated_employee(snapshot, stage, company, user)
    return bool(person and linked_accounts(company, [person], lock=lock).get(person) == user)
