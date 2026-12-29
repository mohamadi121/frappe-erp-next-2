"""Denial-only protection for private calendar bindings and their native Events."""

import frappe

from asoud_erp.services.request_access import company_access, require_company

SCOPE = 'ASOUD Calendar Scope'
HOLIDAY = 'ASOUD Calendar Holiday'
DENIED = 'این رکورد تقویم در محدوده دسترسی شما نیست.'


def require_office(company):
    from asoud_erp.services.secretariat_routing import office_matches

    require_company(company)
    if not office_matches(company, frappe.session.user):
        frappe.throw('دفتر فعال تغییر کرده است؛ تقویم دفتر جاری را باز کنید.', frappe.PermissionError)


def technical_permission(doc, user=None, **kwargs):
    if (user or frappe.session.user) != 'Administrator':
        frappe.throw(DENIED, frappe.PermissionError)
    return None


def technical_query(user=None):
    return '' if (user or frappe.session.user) == 'Administrator' else '1=0'


def event_permission(doc, user=None, ptype=None, permission_type=None, **kwargs):
    user = user or frappe.session.user
    scopes = frappe.get_all(SCOPE, filters={'event': doc.name}, fields=['user', 'company', 'active'])
    if not scopes:
        return None  # The native Event policy owns all non-calendar Events.
    action = ptype or permission_type or 'read'
    if (action not in ('read', 'select') or doc.owner != user or doc.event_type != 'Private'
            or not any(row.active and row.user == user and company_access(row.company, user) for row in scopes)):
        frappe.throw(DENIED, frappe.PermissionError)
    return None  # Never manufacture a native permission grant.


def event_query(user=None):
    user = user or frappe.session.user
    companies = [row for row in frappe.get_all('Company', pluck='name') if company_access(row, user)]
    offices = ','.join(frappe.db.escape(row) for row in companies) or 'NULL'
    actor = frappe.db.escape(user)
    return (f"(NOT EXISTS (SELECT 1 FROM `tab{SCOPE}` s WHERE s.event=`tabEvent`.name) OR "
            f"(`tabEvent`.owner={actor} AND `tabEvent`.event_type='Private' AND EXISTS "
            f"(SELECT 1 FROM `tab{SCOPE}` s WHERE s.event=`tabEvent`.name AND s.user={actor} "
            f"AND s.active=1 AND s.company IN ({offices}))))")


def guard_event(doc, method=None, *args, **kwargs):
    if (not doc.flags.calendar_service and doc.name
            and frappe.db.exists(SCOPE, {'event': doc.name})):
        frappe.throw('این رویداد شخصی را از تقویم آسود تغییر دهید.', frappe.PermissionError)


def guard_share(doc, method=None):
    if (doc.share_doctype in (SCOPE, HOLIDAY)
            or (doc.share_doctype == 'Event' and frappe.db.exists(SCOPE, {'event': doc.share_name}))):
        frappe.throw('اشتراک‌گذاری رکورد خصوصی تقویم مجاز نیست.', frappe.PermissionError)
