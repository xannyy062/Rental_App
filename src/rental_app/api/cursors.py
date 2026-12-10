"""Signed server keys for stable, request-scoped pagination."""

import base64
import binascii
import hashlib
import hmac
from datetime import datetime
from uuid import UUID

from rental_app.api.problems import ApiProblemError


class Cursors:
    def __init__(self, secret: str) -> None:
        self.secret = secret.encode()

    def signature(self, scope: str, data: bytes) -> bytes:
        return hmac.digest(
            self.secret, b"rental-cursor:" + scope.encode() + b":" + data, hashlib.sha256
        )

    def issue(self, scope: str, created_at: datetime, identifier: UUID) -> str:
        data = f"{created_at.isoformat()} {identifier}".encode("ascii")
        return base64.urlsafe_b64encode(self.signature(scope, data) + data).decode("ascii")

    def read(self, scope: str, cursor: str) -> tuple[datetime, UUID]:
        try:
            decoded = base64.b64decode(cursor, altchars=b"-_", validate=True)
            signature, data = decoded[:32], decoded[32:]
            if not hmac.compare_digest(signature, self.signature(scope, data)):
                raise ValueError
            stamp, identifier = data.decode("ascii").split(" ", maxsplit=1)
            created_at = datetime.fromisoformat(stamp)
            if created_at.tzinfo is None:
                raise ValueError
            return created_at, UUID(identifier)
        except (ValueError, binascii.Error):
            raise ApiProblemError(
                "validation", errors=[{"field": "query.cursor", "code": "invalid_cursor"}]
            ) from None
