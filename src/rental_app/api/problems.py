"""RFC 9457 transport failures for versioned endpoints."""

from collections.abc import Mapping, Sequence

from fastapi import Request
from fastapi.responses import JSONResponse

SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
}

PROBLEMS: dict[str, tuple[int, str]] = {
    "bad-json": (400, "Malformed JSON"),
    "credentials": (401, "Invalid credentials"),
    "origin": (403, "Origin is not allowed"),
    "forbidden": (403, "Operation is not allowed"),
    "not-found": (404, "Resource not found"),
    "duplicate-email": (409, "Account already exists"),
    "duplicate-address": (409, "Owner already registered this address"),
    "dates-unavailable": (409, "Dates already booked"),
    "already-decided": (409, "Listing version already reviewed or superseded"),
    "pdf-state": (409, "Contract PDF is not available in the requested state"),
    "booking-state": (409, "Booking transition is unavailable"),
    "review-booking-state": (409, "Booking must be completed before review"),
    "review-exists": (409, "Review already exists for this side of the booking"),
    "listing-state": (409, "Listing cannot be published in its current state"),
    "moderation-state": (409, "Moderation transition is unavailable"),
    "communication-conflict": (409, "Conversation or message conflicts with existing data"),
    "photo-size": (413, "Photo exceeds upload limit"),
    "photo-format": (415, "Unsupported photo format"),
    "upload-timeout": (408, "Photo upload timed out"),
    "validation": (422, "Request validation failed"),
    "idempotency-payload-mismatch": (422, "Idempotency key already used"),
    "invalid-signing-code": (422, "Signing code is invalid"),
    "rate-limited": (429, "Too many requests"),
    "internal": (500, "Internal server error"),
    "unavailable": (503, "Service temporarily unavailable"),
}


class ApiProblemError(Exception):
    def __init__(
        self,
        code: str,
        *,
        headers: Mapping[str, str] | None = None,
        errors: Sequence[Mapping[str, str]] = (),
    ) -> None:
        self.code = code
        self.headers = headers or {}
        self.errors = errors


async def render_problem(request: Request, error: ApiProblemError) -> JSONResponse:
    status, title = PROBLEMS[error.code]
    request_id = str(request.state.request_id)
    content = {
        "type": f"/problems/{error.code}",
        "title": title,
        "status": status,
        "request_id": request_id,
    }
    if error.errors:
        content["errors"] = list(error.errors)
    return JSONResponse(
        content,
        status_code=status,
        media_type="application/problem+json",
        headers={**SECURITY_HEADERS, **error.headers, "X-Request-Id": request_id},
    )
