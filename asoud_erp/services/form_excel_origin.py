"""Stateless provenance for definition workbooks; not an access check or a commit token."""

import base64
import binascii
import hmac
import json
import re
import secrets
import time

_AUDIENCE = "asoud/form-excel/origin/v0.2"
_PROFILE = "request_draft_only"
_LIFETIME = 3600
_B64 = re.compile(r"[A-Za-z0-9_-]+")
_REF = re.compile(r"[a-z][a-z0-9_-]{0,59}")


class OriginError(ValueError):
    """Deliberately does not reveal the signing key, the ticket, or its trusted context."""


def _reject():
    raise OriginError("منشأ فایل اکسل معتبر نیست یا اعتبار آن پایان یافته است.")


def _secret(key):
    if not isinstance(key, bytes) or len(key) < 32:
        raise OriginError("کلید معتبر صدور منشأ فایل اکسل تنظیم نشده است.")
    return key


def _b64(value):
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _unb64(value):
    if not _B64.fullmatch(value):
        _reject()
    decoded = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    if _b64(decoded) != value:
        _reject()
    return decoded


def _text(value, *, limit=140):
    return isinstance(value, str) and 0 < len(value) <= limit and value == value.strip()


def _sources_valid(purpose, sources):
    if purpose == "template":
        return sources == []
    if purpose != "export" or not isinstance(sources, list) or not 1 <= len(sources) <= 50:
        return False
    refs = set()
    for row in sources:
        if not isinstance(row, dict) or set(row) != {"ref", "form", "basis", "version"}:
            return False
        ref = row["ref"]
        if (
            not isinstance(ref, str)
            or not _REF.fullmatch(ref)
            or ref in refs
            or not _text(row["form"])
            or row["basis"] not in ("draft", "published")
            or not _text(row["version"])
        ):
            return False
        refs.add(ref)
    return True


def _signature(key, body):
    return hmac.digest(key, _AUDIENCE.encode("ascii") + b"\0" + body.encode("ascii"), "sha256")


def issue_origin(key, *, site, company, purpose, sources, now=None):
    """Bind the origin, not spreadsheet content, to an already authorized Site/Company."""
    key = _secret(key)
    if not _text(site) or not _text(company) or not _sources_valid(purpose, sources):
        _reject()
    issued = int(time.time()) if now is None else now
    if type(issued) is not int:
        _reject()
    claims = {
        "aud": _AUDIENCE,
        "profile": _PROFILE,
        "site": site,
        "company": company,
        "purpose": purpose,
        "sources": sources,
        "iat": issued,
        "exp": issued + _LIFETIME,
        "id": secrets.token_hex(16),
    }
    body = _b64(json.dumps(claims, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    ticket = f"{body}.{_b64(_signature(key, body))}"
    if len(ticket) > 32767:
        _reject()
    return ticket


def verify_origin(key, ticket, *, site, company, now=None):
    """Use trusted context supplied by the server, never worksheet Site/Company claims."""
    key = _secret(key)
    if not isinstance(ticket, str) or not ticket or len(ticket) > 32767 or not _text(site) or not _text(company):
        _reject()
    current = int(time.time()) if now is None else now
    if type(current) is not int:
        _reject()
    try:
        body, encoded_tag = ticket.split(".")
        if not _B64.fullmatch(body) or len(encoded_tag) != 43:
            _reject()
        if not hmac.compare_digest(_signature(key, body), _unb64(encoded_tag)):
            _reject()
        claims = json.loads(_unb64(body))
    except (binascii.Error, ValueError, UnicodeError):
        _reject()
    if (
        not isinstance(claims, dict)
        or claims.get("aud") != _AUDIENCE
        or claims.get("profile") != _PROFILE
        or claims.get("site") != site
        or claims.get("company") != company
        or type(claims.get("iat")) is not int
        or type(claims.get("exp")) is not int
        or claims["exp"] - claims["iat"] != _LIFETIME
        or not claims["iat"] <= current < claims["exp"]
        or not isinstance(claims.get("id"), str)
        or not re.fullmatch(r"[a-f0-9]{32}", claims["id"])
        or not _sources_valid(claims.get("purpose"), claims.get("sources"))
    ):
        _reject()
    return claims
