"""The one rule that says which stored message is a read receipt.

The server writes a receipt in the name of the reader, with a fixed start of
the subject, and stamps the message and ``read_at`` in its body with the same
instant. ``message_create`` refuses JSON under such a subject, so an agent
cannot write a receipt. A copied body with another subject stays an ordinary
message: it is leased, redelivered, shown and counted.

The Python form and the SQL form must stay equal.
"""

from __future__ import annotations

import json
from typing import Any

from ..domain.messages import READ_RECEIPT_KIND

READ_SUBJECT = "read receipt: "
PROCESSED_SUBJECT = "runtime processing receipt: "


def is_reserved(subject: Any, body: Any) -> bool:
    """Whether only the server may write this message.

    It does not parse the body: Python and SQLite read a repeated key differently.
    """
    return (isinstance(subject, str) and subject.startswith((READ_SUBJECT, PROCESSED_SUBJECT))
            and isinstance(body, str) and body.lstrip().startswith("{"))


def is_read_receipt(message: Any) -> bool:
    """Whether the server wrote ``message`` as a read receipt."""
    if not is_reserved(message.subject, message.body):
        return False
    try:
        data = json.loads(message.body)
    except (ValueError, RecursionError):
        return False
    return data.get("kind") == READ_RECEIPT_KIND and data.get("read_at") == message.created_at


def read_receipt_sql(message: str) -> str:
    """The same rule as an SQL predicate; ``message`` is the alias of ``messages``.

    The outer CASE reads the body only when the subject fits. The inner one keeps
    ``json_extract`` safe for a non-JSON body, and COALESCE keeps ``NOT (...)``
    true for a NULL value.
    """
    data = f"CASE WHEN json_valid({message}.body) THEN {message}.body ELSE '{{}}' END"
    return (f"CASE WHEN {message}.subject GLOB '{READ_SUBJECT}*' OR {message}.subject GLOB '{PROCESSED_SUBJECT}*' "
            f"THEN COALESCE(json_extract({data}, '$.kind') = '{READ_RECEIPT_KIND}' "
            f"AND json_extract({data}, '$.read_at') = {message}.created_at, 0) ELSE 0 END")
