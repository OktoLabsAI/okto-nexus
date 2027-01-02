"""The certificate that Nexus makes for the port of the other computers.

No authority signs it. A computer keeps its fingerprint after the person
compared the code, so the file must stay: a new one breaks every connection.
"""

from __future__ import annotations

import os
import ssl
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

from nexus_connector_core.console.pairing import fingerprint

_YEARS = 50
#: Two ports use it. In a new home folder, both could make one.
_ONE = threading.Lock()


def _create(path: Path) -> None:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Okto Nexus")])
    now = datetime.now(UTC)
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                   .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
                   .not_valid_after(now + timedelta(days=365 * _YEARS)).sign(key, hashes.SHA256()))
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    part.unlink(missing_ok=True)
    with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
        stream.write(certificate.public_bytes(serialization.Encoding.PEM))
    os.replace(part, path)


def server_certificate(home: Path) -> tuple[ssl.SSLContext, str]:
    """``(TLS settings, fingerprint)``. The first use creates the certificate."""
    path = Path(home) / "machines" / "certificate.pem"
    with _ONE:
        if not path.exists():
            _create(path)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.load_cert_chain(path)
    text = path.read_text("ascii")
    pem = text[text.index("-----BEGIN CERTIFICATE-----"):]
    return context, fingerprint(ssl.PEM_cert_to_DER_cert(pem))
