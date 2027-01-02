"""The key of a phone. Only this file of the phones needs ``cryptography``, and nobody loads it while the app is off."""

from __future__ import annotations

import base64
import binascii

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec


def _bytes(text: str) -> bytes:
    return base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)


def _text(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _read(key: str) -> ec.EllipticCurvePublicKey | None:
    try:
        found = serialization.load_der_public_key(_bytes(key))
    except (ValueError, binascii.Error, UnsupportedAlgorithm):
        return None
    return found if isinstance(found, ec.EllipticCurvePublicKey) and isinstance(found.curve, ec.SECP256R1) else None


def clean_key(key: str) -> str | None:
    """Our own text of a P-256 key: several texts can mean the same one."""
    found = _read(key)
    return None if found is None else _text(found.public_bytes(serialization.Encoding.DER,
                                                              serialization.PublicFormat.SubjectPublicKeyInfo))


def proof_is_right(key: str, proof: str, signed: bytes) -> bool:
    try:
        _read(key).verify(_bytes(proof), signed, ec.ECDSA(hashes.SHA256()))
    except (AttributeError, ValueError, binascii.Error, InvalidSignature):
        return False
    return True
