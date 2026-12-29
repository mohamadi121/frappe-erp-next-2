"""Bounded structural validation of uploads. This is not a malware scanner."""

import csv
import struct
import warnings
from io import BytesIO, StringIO
from pathlib import PurePosixPath
from xml.etree import ElementTree
from zipfile import ZipFile

MAX_PIXELS = 25_000_000
MAX_EXPANDED_BYTES = 50 * 1024 * 1024
MAX_MEMBERS = 2048


def safe_filename(value):
    if not isinstance(value, str):
        raise ValueError("نام فایل معتبر نیست.")
    name = value.replace("\\", "/").rsplit("/", 1)[-1]
    if (not name or len(name) > 140 or name in (".", "..")
            or any(ord(char) < 32 or ord(char) == 127 for char in name)
            or name != name.strip()
            or any(0x202A <= ord(char) <= 0x202E or 0x2066 <= ord(char) <= 0x2069 for char in name)
            or any(char in name for char in ':<>|?*')):
        raise ValueError("نام فایل معتبر نیست.")
    return name


def valid_filename(name):
    try:
        return safe_filename(name) == name and "/" not in name and chr(92) not in name
    except (ValueError, TypeError):
        return False


def _xml(content):
    plain = content.replace(b"\x00", b"").upper()
    if b"<!DOCTYPE" in plain or b"<!ENTITY" in plain:
        raise ValueError("XML entities are not permitted")
    return ElementTree.fromstring(content)


def _office(content, extension):
    root = "word/document.xml" if extension == ".docx" else "xl/workbook.xml"
    expected = "document" if extension == ".docx" else "workbook"
    if content.count(b"PK\x01\x02") > MAX_MEMBERS:
        return False
    with ZipFile(BytesIO(content)) as archive:
        members = archive.infolist()
        names = [item.filename for item in members]
        if (len(members) > MAX_MEMBERS or len(names) != len(set(names))
                or sum(item.file_size for item in members) > MAX_EXPANDED_BYTES
                or not {root, "[Content_Types].xml", "_rels/.rels"}.issubset(names)):
            return False
        for item in members:
            path = PurePosixPath(item.filename)
            lower = item.filename.lower()
            if (path.is_absolute() or ".." in path.parts or "\\" in item.filename or ":" in item.filename
                    or item.flag_bits & 1
                    or any(part in lower for part in ("vbaproject", "activex/", "embeddings/"))
                    or path.suffix.lower() in {".exe", ".dll", ".com", ".js", ".vbs", ".ps1", ".bat"}):
                return False
            count = 0
            with archive.open(item) as source:
                while chunk := source.read(64 * 1024):
                    count += len(chunk)
                    if count > item.file_size or count > MAX_EXPANDED_BYTES:
                        return False
            if count != item.file_size:
                return False
            if lower.endswith((".xml", ".rels")):
                tree = _xml(archive.read(item))
                if item.filename == root and tree.tag.rsplit("}", 1)[-1] != expected:
                    return False
                if item.filename == "[Content_Types].xml" and not any(
                        node.get("PartName") == "/" + root for node in tree):
                    return False
        return True


def _legacy_office(content, extension):
    import olefile

    with olefile.OleFileIO(BytesIO(content), raise_defects=olefile.DEFECT_INCORRECT) as document:
        names = document.listdir()
        if any(any(part.lower() in {"vba", "macros", "objectpool", "_vba_project_cur"}
                   for part in path) for path in names):
            return False
        if sum(document.get_size(path) for path in names) > MAX_EXPANDED_BYTES:
            return False
        if extension == ".doc":
            if not document.exists("WordDocument"):
                return False
            header = document.openstream("WordDocument").read(32)
            if len(header) < 32 or header[:2] != b"\xec\xa5":
                return False
            flags = struct.unpack_from("<H", header, 10)[0]
            return not flags & 0x8100 and document.exists("1Table" if flags & 0x0200 else "0Table")
        stream = next((name for name in ("Workbook", "Book") if document.exists(name)), None)
        if not stream:
            return False
        data = document.openstream(stream).read()
        offset, eof = 0, False
        if data[:2] not in (b"\x09\x08", b"\x09\x04", b"\x09\x02"):
            return False
        while offset + 4 <= len(data):
            kind, size = struct.unpack_from("<HH", data, offset)
            offset += 4
            if offset + size > len(data) or kind == 0x002F:
                return False
            if kind == 0x000A:
                eof = True
            offset += size
        return eof


def content_matches_extension(content: bytes, extension: str) -> bool:
    """Validate the container and actual format, with bounded decompression."""
    if not isinstance(content, bytes) or not content or len(content) > 10 * 1024 * 1024:
        return False
    extension = extension.lower()
    try:
        if extension in {".png", ".jpg", ".jpeg"}:
            from PIL import Image

            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(BytesIO(content)) as image:
                    if (image.width * image.height > MAX_PIXELS or max(image.size) > 16384
                            or getattr(image, "is_animated", False)) or image.format != (
                            "PNG" if extension == ".png" else "JPEG"):
                        return False
                    image.verify()
                with Image.open(BytesIO(content)) as image:
                    image.load()
            return True
        if extension == ".pdf":
            from pypdf import PdfReader

            if not content.startswith(b"%PDF-") or b"%%EOF" not in content.rstrip()[-1024:]:
                return False
            reader = PdfReader(BytesIO(content), strict=True)
            if reader.is_encrypted or not reader.pages:
                return False
            for page in reader.pages:
                _ = page.mediabox
            from pypdf.generic import DictionaryObject, IndirectObject

            pending, seen = [reader.trailer], set()
            while pending:
                item = pending.pop()
                if isinstance(item, IndirectObject):
                    marker = (item.idnum, item.generation)
                    if marker in seen:
                        continue
                    seen.add(marker)
                    if len(seen) > 100_000:
                        return False
                    item = item.get_object()
                if isinstance(item, DictionaryObject):
                    if item.get('/S') in ('/JavaScript', '/Launch') or item.get('/Type') == '/EmbeddedFile':
                        return False
                    pending.extend(item.values())
                elif isinstance(item, list):
                    pending.extend(item)
            return True
        if extension in {".docx", ".xlsx"}:
            return _office(content, extension)
        if extension in {".doc", ".xls"}:
            return _legacy_office(content, extension)
        if extension == ".csv":
            if content.startswith((b"MZ", b"%PDF-", b"PK\x03\x04")):
                return False
            encoding = "utf-16" if content.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
            text = content.decode(encoding)
            if "\x00" in text or any(ord(c) < 32 and c not in "\r\n\t" for c in text):
                return False
            return any(row for row in csv.reader(StringIO(text), strict=True))
    except Exception:
        # Parser errors fail closed. No upload is accepted when its parser is missing.
        return False
    return False
