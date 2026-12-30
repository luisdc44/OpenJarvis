"""Certificate authentication for the Microsoft confidential web client."""

from __future__ import annotations

import base64
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import jwt
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey


class MicrosoftCertificate:
    """Load one private PEM bundle from a server-side secret mount."""

    def __init__(self, path: str):
        try:
            pem = Path(path).read_bytes()
            cert = x509.load_pem_x509_certificate(pem)
            key = serialization.load_pem_private_key(pem, password=None)
        except (OSError, ValueError, TypeError):
            raise ValueError("Cannot load Microsoft certificate and key") from None

        if (
            not isinstance(key, RSAPrivateKey)
            or key.key_size < 2048
            or key.public_key() != cert.public_key()
        ):
            raise ValueError("Microsoft certificate requires its matching RSA key")
        self._key = key
        self._cert = cert
        self._check_dates()
        digest = cert.fingerprint(hashes.SHA256())
        self._thumbprint = base64.urlsafe_b64encode(digest).decode().rstrip("=")

    def _check_dates(self):
        now = datetime.now(timezone.utc)
        if not self._cert.not_valid_before_utc <= now < self._cert.not_valid_after_utc:
            raise ValueError("Microsoft certificate is outside its validity period")

    def credentials(self, client_id: str, endpoint: str) -> dict[str, str]:
        # Issue a fresh, short-lived assertion on every exchange, including refresh.
        self._check_dates()
        now = int(time.time())
        assertion = jwt.encode(
            {
                "iss": client_id,
                "sub": client_id,
                "aud": endpoint,
                "jti": str(uuid4()),
                "iat": now,
                "nbf": now - 30,
                "exp": min(now + 240, int(self._cert.not_valid_after_utc.timestamp())),
            },
            self._key,
            algorithm="PS256",
            headers={"x5t#S256": self._thumbprint},
        )
        return {
            "client_assertion_type": (
                "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
            ),
            "client_assertion": assertion,
        }


def main():
    """Offline check on the server. Never print credentials or assertions."""
    import os

    path = os.getenv("OPENJARVIS_MICROSOFT_PEM_FILE")
    if not path or os.getenv("OPENJARVIS_MICROSOFT_CLIENT_SECRET"):
        raise SystemExit(
            "Configura solo OPENJARVIS_MICROSOFT_PEM_FILE como credencial."
        )
    try:
        credential = MicrosoftCertificate(path)
    except Exception:
        raise SystemExit("Revisa el archivo, su vigencia y la clave RSA.") from None
    print("Certificado y clave válidos localmente.")
    print("Vencimiento UTC", credential._cert.not_valid_after_utc.isoformat())


if __name__ == "__main__":
    main()
