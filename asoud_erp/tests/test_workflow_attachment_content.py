"""Pure regression: attachment content is checked against its extension (PA-044).

Runs the real ``upload_workflow_attachment`` against the in-memory fake site. The
client-supplied extension is not trusted: the bytes must carry the magic number of
the extension, so a malicious payload cannot hide behind a harmless name.
"""

import base64

import pytest

from asoud_erp.tests import _fake_site as fake
from asoud_erp.tests._workflow_access_world import make_world, office_members


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _open_task(site, task="T1", user="sara@example.com"):
    site.add("ASOUD Workflow Instance", "WFI-1", status="Running", started_by="other@example.com",
             reference_doctype=None, current_stage="STAGE-1",
             workflow_definition=office_members(site, user))
    site.add("ASOUD Workflow Stage", "STAGE-1", stage_type="User Task", config_json="{}")
    site.add("ASOUD Workflow Task", task, workflow_instance="WFI-1", workflow_stage="STAGE-1",
             status="Open", assigned_to=user)


@pytest.fixture
def world(monkeypatch):
    w, restore = make_world(monkeypatch)
    yield w
    restore()


def test_upload_rejects_content_that_spoofs_the_extension(world):
    site = world.site
    _open_task(site)
    # A PNG payload named .pdf must be refused: the content is not a PDF.
    png = b"\x89PNG\r\n\x1a\n" + b"fake-png-bytes"
    with pytest.raises(fake.ValidationError):
        world.runtime.upload_workflow_attachment("T1", "invoice.pdf", _b64(png))


def test_upload_rejects_non_zip_content_named_xlsx(world):
    site = world.site
    _open_task(site)
    with pytest.raises(fake.ValidationError):
        world.runtime.upload_workflow_attachment("T1", "sheet.xlsx", _b64(b"not a zip file at all"))


@pytest.mark.parametrize("name,data", [
    ("invoice.pdf", b"%PDF-1.7 body"),
    ("invoice.docx", b"PK\x03\x04broken"),
])
def test_truncated_upload_is_rejected(world, name, data):
    _open_task(world.site)
    with pytest.raises(fake.ValidationError):
        world.runtime.upload_workflow_attachment("T1", name, _b64(data))


def test_upload_accepts_content_matching_the_extension(world):
    site = world.site
    _open_task(site)
    pytest.importorskip("pypdf")
    from io import BytesIO

    from pypdf import PdfWriter

    output = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=1, height=1)
    writer.write(output)
    result = world.runtime.upload_workflow_attachment("T1", "invoice.pdf", _b64(output.getvalue()))
    assert result["ok"] is True
    assert result["data"]["file_name"] == "invoice.pdf"


def test_upload_still_rejects_unknown_extension(world):
    site = world.site
    _open_task(site)
    with pytest.raises(fake.ValidationError):
        world.runtime.upload_workflow_attachment("T1", "malware.exe", _b64(b"MZ..."))


@pytest.mark.parametrize("content,extension", [
    (b"%PDF-1.7 body", ".pdf"),
    (b"PK\x03\x04payload", ".docx"),
    (b"\x89PNG\r\n\x1a\ninvalid", ".png"),
    (b"MZexecutable", ".xls"),
])
def test_signature_alone_does_not_validate_a_file(content, extension):
    from asoud_erp.services.workflow_attachment_content import content_matches_extension

    assert not content_matches_extension(content, extension)


def test_office_container_rejects_traversal_and_wrong_document_kind():
    from io import BytesIO
    from zipfile import ZipFile

    from asoud_erp.services.workflow_attachment_content import content_matches_extension

    output = BytesIO()
    with ZipFile(output, "w") as archive:
        archive.writestr("[Content_Types].xml", '<Types><Override PartName="/word/document.xml"/></Types>')
        archive.writestr("_rels/.rels", "<Relationships/>")
        archive.writestr("word/document.xml", "<document/>")
        archive.writestr("../escape.exe", b"MZ")
    assert not content_matches_extension(output.getvalue(), ".docx")
    assert not content_matches_extension(output.getvalue(), ".xlsx")
