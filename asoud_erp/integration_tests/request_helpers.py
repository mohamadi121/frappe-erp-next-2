"""Create, approve and read requests as the fixture employee and manager."""

from unittest.mock import patch
from uuid import uuid4

import frappe

from asoud_erp.api.v1 import workflow_request, workflow_runtime
from asoud_erp.integration_tests.fixtures import APPROVER_USER, EMPLOYEE_USER


def create(company, definition=None, template_key=None, user=EMPLOYEE_USER, values=None, **kwargs):
    """Creates a request as `user` and returns the detail; the caller's user is restored."""
    previous = frappe.session.user
    frappe.set_user(user)
    try:
        with patch.object(workflow_runtime, "_notify_user"):
            return workflow_request.create_request(
                company=company, workflow_definition=definition, template_key=template_key,
                subject=kwargs.pop("subject", "درخواست آزمایشی"), request_id=kwargs.pop(
                    "request_id", "request-" + uuid4().hex[:16]), values=values or {}, **kwargs)["data"]
    finally:
        frappe.set_user(previous)


def open_task(instance, assignee=None):
    filters = {"workflow_instance": instance, "status": "Open"}
    if assignee:
        filters["assigned_to"] = assignee
    return frappe.db.get_value("ASOUD Workflow Task", filters, ["name", "assigned_to"], as_dict=True)


def act(instance, action, comment=None, response=None, user=APPROVER_USER):
    """Completes the open task of `instance` as `user` (the manager by default)."""
    previous = frappe.session.user
    task = open_task(instance, user)
    frappe.set_user(user)
    try:
        with patch.object(workflow_runtime, "_notify_user"):
            return workflow_runtime.complete_workflow_task(task.name, action, comment=comment, response=response)
    finally:
        frappe.set_user(previous)


def status_key(name):
    return frappe.db.get_value("ASOUD Workflow Request", name, "status_key")


def valid_pdf_bytes(size: int | None = None) -> bytes:
    """A small parseable PDF, optionally padded to an exact byte size."""
    from io import BytesIO

    from pypdf import PdfWriter

    stream = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=1, height=1)
    writer.write(stream)
    data = stream.getvalue()
    if size is not None and size > len(data):
        data += b" " * (size - len(data))
    return data

def clear_request_records():
    """Remove persisted request-engine rows from the shared test site."""
    frappe.db.sql(
        "delete from `tabComment` "
        "where reference_doctype = 'ASOUD Workflow Request'"
    )
    frappe.db.sql(
        "delete from `tabFile` "
        "where attached_to_doctype = 'ASOUD Workflow Request'"
    )
    frappe.db.sql(
        "delete from `tabNotification Log` "
        "where document_type in ('ASOUD Workflow Request', 'ASOUD Workflow Task')"
    )
    for doctype in (
        "ASOUD Workflow Activity",
        "ASOUD Workflow Task",
        "ASOUD Workflow Instance",
        "ASOUD Workflow Request",
    ):
        frappe.db.sql(f"delete from `tab{doctype}`")


def valid_office_bytes(extension):
    """Small structurally valid legacy/OOXML fixtures, not filename-shaped bytes."""
    import struct
    from io import BytesIO
    from zipfile import ZipFile

    if extension == '.xlsx':
        from openpyxl import Workbook

        output = BytesIO()
        book = Workbook()
        book.active['A1'] = 'attachment fixture'
        book.save(output)
        return output.getvalue()
    if extension == '.docx':
        output = BytesIO()
        with ZipFile(output, 'w') as archive:
            archive.writestr('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
            archive.writestr('_rels/.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
            archive.writestr('word/document.xml', '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p/></w:body></w:document>')
        return output.getvalue()
    free, end = 0xFFFFFFFF, 0xFFFFFFFE
    # CFB v3, ordinary 4096-byte streams (no mini-FAT).
    streams = ([('Workbook', b'\x09\x08\x04\x00\x00\x06\x05\x00\x0a\x00\x00\x00')]
               if extension == '.xls' else [('WordDocument', b'\xec\xa5' + bytes(30)), ('0Table', bytes(32))])
    header = bytearray(512)
    header[:8] = bytes.fromhex('d0cf11e0a1b11ae1')
    struct.pack_into('<HHHHH', header, 24, 0x3E, 3, 0xFFFE, 9, 6)
    struct.pack_into('<IIIIIIIII', header, 40, 0, 1, 1, 0, 4096, end, 0, end, 0)
    struct.pack_into('<109I', header, 76, 0, *([free] * 108))
    fat = [0xFFFFFFFD, end] + [free] * 126
    directory = bytearray(512)

    def entry(index, name, kind, start, size, child=free, right=free):
        block = bytearray(128)
        encoded = (name + '\0').encode('utf-16le')
        block[:len(encoded)] = encoded
        struct.pack_into('<HBBIII', block, 64, len(encoded), kind, 1, free, right, child)
        struct.pack_into('<IQ', block, 116, start, size)
        directory[index * 128:(index + 1) * 128] = block

    entry(0, 'Root Entry', 5, end, 0, child=1)
    data = []
    for index, (name, value) in enumerate(streams):
        start = 2 + index * 8
        for sector in range(start, start + 8):
            fat[sector] = sector + 1 if sector < start + 7 else end
        entry(index + 1, name, 2, start, 4096, right=index + 2 if index + 1 < len(streams) else free)
        data.append(value.ljust(4096, b'\0'))
    return bytes(header) + struct.pack('<128I', *fat) + bytes(directory) + b''.join(data)
