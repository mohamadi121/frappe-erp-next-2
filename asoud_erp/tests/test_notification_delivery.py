"""Native transport delegation and denied-delivery bookkeeping without SMTP."""
import importlib
import sys
import types

import pytest

from asoud_erp.tests import _fake_site as fake


@pytest.fixture
def delivery(monkeypatch):
    frappe, utils = fake.install(fake.Site())
    calls = []
    frappe.publish_realtime = lambda event, **kwargs: calls.append((event, kwargs))

    class NativeLog:
        def after_insert(self):
            calls.append("native-after-insert")
            raise RuntimeError("rollback")

    class NativeQueue:
        def can_send_now(self):
            return True

        def send(self, **kwargs):
            calls.append(kwargs)

        def update_status(self, *args, **kwargs):
            calls.append((args, kwargs))

    modules = {"frappe": frappe, "frappe.utils": utils}
    for path, key, value in (
        ("frappe.desk.doctype.notification_log.notification_log", "NotificationLog", NativeLog),
        ("frappe.email.doctype.email_queue.email_queue", "EmailQueue", NativeQueue),
    ):
        module = types.ModuleType(path)
        setattr(module, key, value)
        if key == "NotificationLog":
            module.set_notifications_as_unseen = lambda user: calls.append(("unseen", user))
        modules[path] = module
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.delitem(sys.modules, "asoud_erp.services.notification_delivery", raising=False)
    module = importlib.import_module("asoud_erp.services.notification_delivery")
    return module, calls


def test_denial_stops_transport_and_preserves_auditable_error(delivery, monkeypatch):
    module, calls = delivery
    monkeypatch.setattr(module, "permitted", lambda queue: False)
    module.ASOUDNotificationEmailQueue().send(force_send=True)
    assert calls == [(("Error",), {"commit": True, "error": "Notification recipient access is no longer valid."})]


def test_allowed_and_unrelated_mail_delegate_to_native_transport(delivery, monkeypatch):
    module, calls = delivery
    for decision in (True, None):
        monkeypatch.setattr(module, "permitted", lambda queue: decision)
        module.ASOUDNotificationEmailQueue().send(smtp_server_instance="native", force_send=False)
    assert calls == [{"smtp_server_instance": "native", "force_send": False}] * 2


def test_native_failure_always_clears_mail_binding(delivery):
    module, calls = delivery
    doc = module.ASOUDNotificationLog()
    doc.name, doc.document_type = "notice", "Note"
    with pytest.raises(RuntimeError, match="rollback"):
        doc.after_insert()
    assert module._current_log.get() is None
    assert calls == ["native-after-insert"]


def test_explicit_action_channels_emit_only_native_after_commit_indicator(delivery):
    module, calls = delivery
    doc = module.ASOUDNotificationLog()
    doc._asoud_explicit_channels, doc.for_user = True, "recipient"
    doc.after_insert()
    assert calls == [("notification", {"after_commit": True, "user": "recipient"}), ("unseen", "recipient")]
