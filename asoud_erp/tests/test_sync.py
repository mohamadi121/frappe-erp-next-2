import json
import sys
import types


def _load_module(monkeypatch):
    frappe = types.ModuleType("frappe")
    frappe.whitelist = lambda **_kwargs: lambda function: function
    frappe.throw = lambda message: (_ for _ in ()).throw(ValueError(message))
    monkeypatch.setitem(sys.modules, "frappe", frappe)
    sys.modules.pop("asoud_erp.api.v1.sync", None)
    from asoud_erp.api.v1 import sync

    return sync


def test_payload_accepts_json_object(monkeypatch):
    sync = _load_module(monkeypatch)
    assert sync._payload(json.dumps({"company": "Test"})) == {"company": "Test"}


def test_correspondence_with_no_receipt_projection_returns_only_safe_error(monkeypatch):
    sync = _load_module(monkeypatch)
    historical = types.SimpleNamespace(
        payload_hash="verified",
        response_json=json.dumps({"ok": True, "data": {"name": "historical-id"}}),
    )
    result = sync._completed_response("asoud_erp.api.v1.hr.create_communication", {}, historical)
    assert result["error"]["code"] == "REPLAY_RESULT_UNAVAILABLE"
    assert "historical-id" not in json.dumps(result)


def test_sensitive_legacy_receipt_with_no_hash_cannot_return_data(monkeypatch):
    sync = _load_module(monkeypatch)
    historical = types.SimpleNamespace(
        payload_hash=None,
        response_json=json.dumps({"ok": True, "data": {"id": "historical-id"}}),
    )
    result = sync._completed_response("asoud_erp.api.v1.directives.issue", {}, historical)
    assert result["error"]["code"] == "REPLAY_RESULT_UNAVAILABLE"
    assert "historical-id" not in json.dumps(result)


def test_payload_rejects_json_list(monkeypatch):
    sync = _load_module(monkeypatch)
    try:
        sync._payload("[]")
    except ValueError as error:
        assert "object" in str(error)
    else:
        raise AssertionError("list payload must be rejected")


def test_execute_mutation_returns_saved_response_without_second_execution(monkeypatch):
    sync = _load_module(monkeypatch)
    records = {}
    calls = []

    class DB:
        @staticmethod
        def get_value(_doctype, key, _fields, as_dict=False):
            value = records.get(key)
            return types.SimpleNamespace(**value) if value and as_dict else value

    class RequestDocument:
        def __init__(self, values):
            self.request_key = values["request_key"]
            self.method = values["method"]
            self.payload_hash = values["payload_hash"]
            self.status = values["status"]
            self.response_json = None

        def insert(self, ignore_permissions=False):
            records[self.request_key] = {
                "status": self.status,
                "response_json": self.response_json,
                "owner": sync.frappe.session.user,
                "method": self.method,
                "payload_hash": self.payload_hash,
            }

        def save(self, ignore_permissions=False):
            records[self.request_key] = {
                "status": self.status,
                "response_json": self.response_json,
                "owner": sync.frappe.session.user,
                "method": self.method,
                "payload_hash": self.payload_hash,
            }

    sync.frappe.session = types.SimpleNamespace(user="a@example.com")
    sync.frappe.db = DB()
    sync.frappe.get_doc = RequestDocument
    sync.frappe.get_attr = lambda _method: lambda **values: (
        calls.append(values) or {"ok": True, "data": {"name": "A"}, "meta": {"api_version": "v1"}}
    )

    first = sync.execute_mutation("request-1", "asoud_erp.api.v1.party.save_party", {"name": "A"})
    second = sync.execute_mutation("request-1", "asoud_erp.api.v1.party.save_party", {"name": "A"})

    assert first == second
    assert calls == [{"name": "A"}]

    sync.frappe.session = types.SimpleNamespace(user="b@example.com")
    other = sync.execute_mutation("request-1", "asoud_erp.api.v1.party.save_party", {"name": "A"})
    assert other["ok"] is False
    assert other["error"]["code"] == "INVALID_REQUEST_KEY"
    assert calls == [{"name": "A"}]


def test_same_key_with_a_different_payload_is_a_conflict(monkeypatch):
    sync = _load_module(monkeypatch)
    records = {}
    calls = []

    class DB:
        @staticmethod
        def get_value(_doctype, key, _fields, as_dict=False):
            value = records.get(key)
            return types.SimpleNamespace(**value) if value and as_dict else value

    class Receipt:
        def __init__(self, values):
            self.__dict__.update(values)
            self.owner = sync.frappe.session.user
            self.response_json = None

        def _store(self):
            records[self.request_key] = {
                "status": self.status,
                "response_json": self.response_json,
                "owner": self.owner,
                "method": self.method,
                "payload_hash": self.payload_hash,
            }

        def insert(self, **kwargs):
            self._store()

        def save(self, **kwargs):
            self._store()

    sync.frappe.session = types.SimpleNamespace(user="a@example.com")
    sync.frappe.db = DB()
    sync.frappe.get_doc = Receipt
    sync.frappe.get_attr = lambda _method: (lambda **values: calls.append(values) or {
        "ok": True, "data": {"name": values.get("name")}, "meta": {"api_version": "v1"}})
    method = "asoud_erp.api.v1.party.save_party"

    first = sync.execute_mutation("key-1", method, {"name": "A"})
    conflict = sync.execute_mutation("key-1", method, {"name": "B"})
    other_target = sync.execute_mutation("key-1", "asoud_erp.api.v1.party.save_party_detail", {"name": "C"})

    assert first["data"]["name"] == "A"
    assert conflict["ok"] is False
    assert conflict["error"]["code"] == "REQUEST_KEY_CONFLICT"
    assert other_target["ok"] is False
    assert other_target["error"]["code"] == "REQUEST_KEY_CONFLICT"
    assert calls == [{"name": "A"}]


def test_cancel_methods_are_replayable(monkeypatch):
    sync = _load_module(monkeypatch)
    records = {}
    document = types.SimpleNamespace(name="INV-1", docstatus=1)
    calls = []
    targets = []

    class Receipt:
        def __init__(self, values):
            self.__dict__.update(values)
            self.owner = sync.frappe.session.user
            self.response_json = None

        def insert(self, **kwargs):
            records[self.request_key] = self

        save = insert

    def cancel_sales_invoice(**values):
        calls.append(values)
        assert document.docstatus == 1
        document.docstatus = 2
        return {"ok": True, "data": {"name": document.name, "docstatus": document.docstatus}}

    def resolve(method):
        targets.append(method)
        return cancel_sales_invoice

    sync.frappe.session = types.SimpleNamespace(user="a@example.com")
    sync.frappe.db = types.SimpleNamespace(get_value=lambda doctype, key, fields, **kw: records.get(key))
    sync.frappe.get_doc = Receipt
    sync.frappe.get_attr = resolve
    method = "asoud_erp.api.v1.selling.cancel_sales_invoice"
    first = sync.execute_mutation("cancel-1", method, {"name": "INV-1"})
    second = sync.execute_mutation("cancel-1", method, {"name": "INV-1"})
    assert first["ok"] is True
    assert first["data"] == {"name": "INV-1", "docstatus": 2}
    assert document.docstatus == 2
    assert second == first
    assert targets == [method]
    assert calls == [{"name": "INV-1"}]


def test_directive_writes_never_enter_the_shared_outbox(monkeypatch):
    sync = _load_module(monkeypatch)
    for action in ("issue", "start", "report", "review", "transfer", "close", "save_draft",
                   "upload_attachment", "discard_staged_attachment"):
        assert not sync._is_mutation(f"asoud_erp.api.v1.directives.{action}")
    # Older queued requests may only look up a completed receipt. No new target
    # invocation or generic API Request insert is permitted.
    sync.frappe.db = types.SimpleNamespace(get_value=lambda *a, **k: None)
    sync.frappe.local = types.SimpleNamespace()
    result = sync.execute_mutation('legacy-directive-key', 'asoud_erp.api.v1.directives.issue', {})
    assert result['error']['code'] == 'METHOD_NOT_ALLOWED'
    assert not sync._is_mutation("asoud_erp.api.v1.directives.options")
    assert not sync._is_mutation("asoud_erp.api.v1.other.issue")


def test_set_default_office_is_accepted_as_a_queued_mutation(monkeypatch):
    # Regression: the app queues setup.set_default_office; `set_` was not an allowed verb, so the server
    # answered METHOD_NOT_ALLOWED and the office list showed a validation error on «ورود به دفتر کار».
    sync = _load_module(monkeypatch)
    assert sync._is_mutation("asoud_erp.api.v1.setup.set_default_office")
    assert not sync._is_mutation("asoud_erp.api.v1.setup.set_something_else")
    assert not sync._is_mutation("asoud_erp.api.v1.other.set_default_office")


def test_void_native_document_is_accepted_as_a_queued_mutation(monkeypatch):
    # Regression (F-1): the app queues workflow_request.void_native_document; `void_` was not an allowed
    # verb, so the server answered METHOD_NOT_ALLOWED and voiding a native document failed on every call.
    sync = _load_module(monkeypatch)
    assert sync._is_mutation("asoud_erp.api.v1.workflow_request.void_native_document")
    assert not sync._is_mutation("asoud_erp.api.v1.other.void_native_document")
    assert not sync._is_mutation("asoud_erp.api.v1.workflow_request.void_something_else")


def test_reissue_native_document_is_accepted_as_a_queued_mutation(monkeypatch):
    # Regression (F-1): the app queues workflow_request.reissue_native_document; `reissue_` was not an
    # allowed verb, so the server answered METHOD_NOT_ALLOWED and reissue failed on every call.
    sync = _load_module(monkeypatch)
    assert sync._is_mutation("asoud_erp.api.v1.workflow_request.reissue_native_document")
    assert not sync._is_mutation("asoud_erp.api.v1.other.reissue_native_document")
    assert not sync._is_mutation("asoud_erp.api.v1.workflow_request.reissue_something_else")


def test_unknown_method_names_are_still_rejected(monkeypatch):
    # The allow-list is closed: a name that matches no write prefix and no exact entry stays rejected,
    # so accepting void/reissue did not open the queue to arbitrary methods.
    sync = _load_module(monkeypatch)
    for name in (
        "asoud_erp.api.v1.workflow_request.void",
        "asoud_erp.api.v1.workflow_request.reissue",
        "asoud_erp.api.v1.workflow_request.void_native_document_extra",
        "asoud_erp.api.v1.workflow_request.reissue_native_document_extra",
        "asoud_erp.api.v1.setup.set_default_office_extra",
        "asoud_erp.api.v1.directives.issue_extra",
        "asoud_erp.api.v1.sync.execute_mutation",
    ):
        assert not sync._is_mutation(name), name
def test_specialized_permissions_are_never_replayed_offline(monkeypatch):
    sync = _load_module(monkeypatch)
    methods = ["asoud_erp.api.v1.access_profiles.save_profile",
               "asoud_erp.api.v1.access_profiles.save_account_access"]
    for method in methods:
        for name, value in [('action_permissions', []), ('action_request_key', 'abcd'),
                            ('action_profile_revision', 'stamp')]:
            result = sync.execute_mutation('offline-test', method, {name: value})
            assert result['error']['code'] == 'METHOD_NOT_ALLOWED'
        result = sync.execute_mutation('ACTION-PERMISSIONS-existing-receipt', method, {})
        assert result['error']['code'] == 'METHOD_NOT_ALLOWED'
