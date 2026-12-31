"""Revalidate native queued notification mail immediately before native delivery."""
from contextvars import ContextVar

import frappe
from frappe.desk.doctype.notification_log.notification_log import NotificationLog
from frappe.email.doctype.email_queue.email_queue import EmailQueue

_current_log = ContextVar("asoud_notification_email_log", default=None)
PROTECTED = frozenset({"ASOUD Workflow Instance", "ASOUD Workflow Task", "ASOUD Workflow Request",
                       "ASOUD Form Entry", "ASOUD Internal Communication", "Note", "Event"})


def preferences(payload=None):
    """Only the signed-in account's existing native optional-channel switches."""
    from frappe.desk.doctype.notification_settings.notification_settings import create_notification_settings

    user = frappe.session.user
    if user == "Guest" or not frappe.db.get_value("User", user, "enabled"):
        frappe.throw("برای تنظیم اعلان‌ها وارد حساب فعال شوید.", frappe.PermissionError)
    fields = ("enabled", "enable_email_notifications")
    if payload is not None:
        if not isinstance(payload, dict) or set(payload) - set(fields) or any(
                str(value).lower() not in {"0", "1", "true", "false"} for value in payload.values()):
            frappe.throw("تنظیمات اعلان معتبر نیست.")
        create_notification_settings(user)
        doc = frappe.get_doc("Notification Settings", user, for_update=True)
        doc.check_permission("write")
        for field, value in payload.items():
            doc.set(field, int(str(value).lower() in {"1", "true"}))
        doc.save()
    row = frappe.db.get_value("Notification Settings", user, fields, as_dict=True)
    return {field: bool(row.get(field)) if row and row.get(field) is not None else True for field in fields}


class ASOUDNotificationLog(NotificationLog):
    def after_insert(self):
        if getattr(self, "_asoud_explicit_channels", False):
            from frappe.desk.doctype.notification_log.notification_log import set_notifications_as_unseen

            # Send Notification owns its channel receipts: native automatic mail here
            # would send an unrequested email or duplicate its explicit email channel.
            frappe.publish_realtime("notification", after_commit=True, user=self.for_user)
            set_notifications_as_unseen(self.for_user)
            return
        # Native Notification Settings, realtime after_commit and email templates stay authoritative.
        token = _current_log.set(self.name if self.document_type in PROTECTED else None)
        try:
            return super().after_insert()
        finally:
            _current_log.reset(token)


def bind_notification(doc, method=None):
    name = _current_log.get()
    if name and not doc.reference_doctype and not doc.reference_name:
        doc.reference_doctype, doc.reference_name = "Notification Log", name


def permitted(queue):
    """None means unrelated native email; False must not be reported as delivered."""
    from asoud_erp.services.daily_work import notification_target

    if all(row.status == "Sent" for row in queue.recipients):
        return True
    if queue.reference_doctype not in {"Notification Log", "ASOUD Action Execution"}:
        return None
    if not queue.reference_name or not frappe.db.exists(queue.reference_doctype, queue.reference_name):
        return False
    source = frappe.get_doc(queue.reference_doctype, queue.reference_name)
    if source.doctype == "ASOUD Action Execution":
        if source.action_type != "Send Notification":
            return None
        if not frappe.db.exists("ASOUD Workflow Instance", source.workflow_instance):
            return False
        instance = frappe.get_doc("ASOUD Workflow Instance", source.workflow_instance)
    for recipient in queue.recipients:
        if recipient.status == "Sent":
            continue
        users = frappe.get_all("User", filters={"email": recipient.recipient, "enabled": 1},
                               pluck="name", limit_page_length=2)
        if len(users) != 1:
            return False
        user = users[0]
        from frappe.desk.doctype.notification_settings.notification_settings import is_email_notifications_enabled
        if not is_email_notifications_enabled(user):
            return False
        row = source if source.doctype == "Notification Log" else frappe._dict(
            for_user=user, document_type=instance.reference_doctype, document_name=instance.reference_name)
        target = notification_target(row, user, for_creation=True)
        if not target or not target["full"]:
            return False
    return True


class ASOUDNotificationEmailQueue(EmailQueue):
    def send(self, smtp_server_instance=None, force_send=False):
        if not self.can_send_now() and not force_send:
            return
        try:
            allowed = permitted(self)
        except (frappe.DoesNotExistError, frappe.PermissionError):
            allowed = False
        if allowed is False:
            # Retain native queue/receipt for audit. Manual retry rechecks the same boundary.
            self.update_status("Error", commit=True, error="Notification recipient access is no longer valid.")
            return
        return super().send(smtp_server_instance=smtp_server_instance, force_send=force_send)
