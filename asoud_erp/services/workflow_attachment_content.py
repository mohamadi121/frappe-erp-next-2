"""Structural checks for private uploads. This is not a malware scanner."""

import re
import zipfile
from io import BytesIO
from pathlib import PurePosixPath
from xml.etree import ElementTree
from zlib import error as ZlibError


def valid_filename(name):
    return (isinstance(name, str) and 0 < len(name) <= 140 and name == name.strip()
            and not re.search(r"[/\\:\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", name))


def _office(content, extension):
    part, root = ("word/document.xml", "document") if extension == ".docx" else ("xl/workbook.xml", "workbook")
    # Bound central directory allocation before constructing ZipInfo objects.
    if content.count(b"PK\x01\x02") > 2048:
        return False
    with zipfile.ZipFile(BytesIO(content)) as archive:
        entries = archive.infolist()
        if len(entries) > 2048 or sum(item.file_size for item in entries) > 64 * 1024 * 1024:
            return False
        names = set()
        for item in entries:
            name = item.filename.lower()
            if (name in names or name.startswith("/") or "\\" in name or ".." in PurePosixPath(name).parts
                    or name.endswith((".exe", ".dll", ".js", "vbaproject.bin"))
                    or item.flag_bits & 1 or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                return False
            names.add(name)
        for path, tag in (("[Content_Types].xml", "Types"), ("_rels/.rels", "Relationships"), (part, root)):
            if archive.getinfo(path).file_size > 8 * 1024 * 1024:
                return False
            data = archive.read(path)
            if b"<!DOCTYPE" in data.replace(b"\x00", b"") or b"macroEnabled" in data:
                return False
            # Stream through the document without retaining the XML tree.
            parser = ElementTree.XMLParser(target=_RootTag())
            parser.feed(data)
            if parser.close() != tag:
                return False
        return archive.testzip() is None


class _RootTag:
    def __init__(self):
        self.tag = None

    def start(self, tag, attributes):
        if self.tag is None:
            self.tag = tag.rsplit("}", 1)[-1]

    def close(self):
        return self.tag


def content_matches_extension(content: bytes, extension: str) -> bool:
    ext = extension.lower()
    if not content or len(content) > 10 * 1024 * 1024:
        return False
    if ext == ".pdf":
        if not re.match(rb"%PDF-[12]\.\d[\r\n]", content):
            return False
        # Frappe's File controller parses PDFs again on save.
        start = content.rfind(b"startxref")
        if start < 0:
            return False
        match = re.match(rb"startxref\s+(\d{1,10})\s+%%EOF", content[start:start + 128])
        if not match:
            return False
        offset = int(match[1])
        return offset < start and bool(re.match(rb"(xref\s|\d+\s+\d+\s+obj\b)", content[offset:offset + 64]))
    if ext in {".jpg", ".jpeg", ".png"}:
        from PIL import Image

        expected = "PNG" if ext == ".png" else "JPEG"
        try:
            with Image.open(BytesIO(content), formats=[expected]) as image:
                if (image.width * image.height > 25_000_000 or max(image.size) > 16384
                        or getattr(image, "is_animated", False)):
                    return False
                image.verify()
            with Image.open(BytesIO(content), formats=[expected]) as image:
                image.load()
            return True
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, ZlibError):
            return False
    if ext in {".xlsx", ".docx"} and content.startswith(b"PK\x03\x04"):
        try:
            return _office(content, ext)
        except (zipfile.BadZipFile, KeyError, OSError, ValueError, RuntimeError,
                ElementTree.ParseError, ZlibError, EOFError, LookupError):
            return False
    if ext in {".doc", ".xls"}:
        streams = ("WordDocument",) if ext == ".doc" else ("Workbook", "Book")
        return (content.startswith(bytes.fromhex("d0cf11e0a1b11ae1")) and len(content) >= 1536
                and len(content) % 512 == 0 and content[28:30] == b"\xfe\xff"
                and any((name + "\0").encode("utf-16le") in content for name in streams))
    if ext == ".csv":
        try:
            return not content.startswith((b"MZ", b"%PDF-", b"PK\x03\x04")) and "\0" not in content.decode("utf-8-sig")
        except UnicodeDecodeError:
            return False
    return False
