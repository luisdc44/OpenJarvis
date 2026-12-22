"""Decide whether a text is too sensitive to be written to long-term memory.

Extends the native secret and PII scanners, which look for assignments and
vendor key formats, with the way people state secrets in a chat ("my password
is ...", "mi contraseña es ...") and with checksummed bank identifiers.

Pattern matching cannot recognise every secret. It is a safety net under the
instruction the model already gets, not a guarantee.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import Optional

from openjarvis.security.scanner import PIIScanner, SecretScanner

CREDENTIAL = "credential"
BANKING = "banking"
IDENTITY = "identity_document"

# PII findings that block a write. Email addresses, phone numbers and IP
# addresses are ordinary things to ask an assistant to remember.
_BLOCKING_PII = {
    "us_ssn": IDENTITY,
    "credit_card_visa": BANKING,
    "credit_card_mastercard": BANKING,
    "credit_card_amex": BANKING,
}

_CREDENTIAL_WORD = (
    r"(?:contrasena|password|passwd|passcode|passphrase|pwd|pin|cvv|cvc|token"
    r"|api[ _-]?key|clave (?:api|secreta|privada)|(?:client|shared) secret"
    r"|(?:secret|private|access)[ _-]key|mi clave"
    r"|clave del? (?:la |el |mi )?(?:wi-?fi|correo|email|banco|acceso|red|cuenta"
    r"|tarjeta|usuario|api))"
)

# Matched against accent-stripped lowercase text.
_CREDENTIAL_PATTERNS = [
    re.compile(pattern)
    for pattern in (
        # "my password is x", "la contraseña del wifi es x", "pin: 1"
        rf"\b{_CREDENTIAL_WORD}\b(?!\s+manager)[^.\n]{{0,40}}?(?:\b(?:es|is)\b|[:=])\s*\S",
        # "pin 1234", "password hunter2"
        rf"\b{_CREDENTIAL_WORD}\s+[\"'(]?(?=\S*\d)\S{{3,}}",
        # "hunter2 is my password"
        rf"\S\s+(?:es|is)\s+(?:mi|my|la|el|the)\s+(?:\w+\s+){{0,2}}?{_CREDENTIAL_WORD}\b",
        r"\bclave\s*[:=]\s*\S",
        r"\b(?:seed|recovery|mnemonic) phrase\b",
        r"\bfrase (?:semilla|de recuperacion)\b",
        r"\bbearer\s+[a-z0-9._~+/=-]{8,}",
        r"://[^/\s:@]{1,100}:[^@\s]{1,200}@",
    )
]

# Matched against the original text, because letter case carries information.
_TOKEN_PATTERNS = [
    re.compile(pattern)
    for pattern in (
        r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}",
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
        r"\b[0-9a-fA-F]{32,}\b",
        r"\b(?=[\w-]{0,200}?[a-z])(?=[\w-]{0,200}?[A-Z])(?=[\w-]{0,200}?\d)[A-Za-z0-9_-]{20,}",
    )
]

_BANKING_PATTERN = re.compile(
    r"\b(?:cuenta|account|clabe|cbu|iban|routing|tarjeta|card)\b[^\n]{0,40}?"
    r"\d(?:[ -]?\d){5,}"
)
_IDENTITY_PATTERN = re.compile(
    r"\b(?:dni|nie|nif|curp|rfc|cedula|pasaporte|passport|ssn|seguro social"
    r"|social security|licencia de conducir|driver'?s? licen[cs]e)\b[^\n]{0,30}?"
    r"\b(?=[a-z0-9]*\d)[a-z0-9]{6,}\b"
)
_LONG_NUMBER = re.compile(r"(?<!\d)\d(?:[ .-]?\d){12,18}(?!\d)")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b")


def fold(text: str) -> str:
    """Lowercase *text*, dropping accents and invisible characters."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(
        ch for ch in decomposed if unicodedata.category(ch) not in ("Mn", "Cf")
    ).casefold()


@lru_cache(maxsize=1)
def _scanners() -> tuple[SecretScanner, PIIScanner]:
    return SecretScanner(), PIIScanner()


def _luhn_valid(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def _iban_valid(candidate: str) -> bool:
    compact = candidate.replace(" ", "")
    rearranged = compact[4:] + compact[:4]
    return int("".join(str(int(char, 36)) for char in rearranged)) % 97 == 1


def find_sensitive(text: str) -> Optional[str]:
    """Return the category of the first sensitive item in *text*, or ``None``.

    Only the category is returned, so callers can report or log it without
    repeating the value.
    """
    if not text:
        return None
    clean = "".join(
        ch
        for ch in unicodedata.normalize("NFKC", text)
        if unicodedata.category(ch) != "Cf"
    )
    folded = fold(clean)
    secrets, pii = _scanners()

    if secrets.scan(clean).findings:
        return CREDENTIAL
    for pattern in _CREDENTIAL_PATTERNS:
        if pattern.search(folded):
            return CREDENTIAL
    for pattern in _TOKEN_PATTERNS:
        if pattern.search(clean):
            return CREDENTIAL

    for finding in pii.scan(clean).findings:
        category = _BLOCKING_PII.get(finding.pattern_name)
        if category:
            return category
    if _BANKING_PATTERN.search(folded):
        return BANKING
    for match in _LONG_NUMBER.finditer(clean):
        if _luhn_valid(re.sub(r"\D", "", match.group(0))):
            return BANKING
    for match in _IBAN.finditer(clean.upper()):
        if _iban_valid(match.group(0)):
            return BANKING
    if _IDENTITY_PATTERN.search(folded):
        return IDENTITY
    return None


__all__ = ["BANKING", "CREDENTIAL", "IDENTITY", "find_sensitive", "fold"]
