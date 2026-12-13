"""One-time codes and signature receipts bound to the proven contract version."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from hmac import compare_digest, digest
from uuid import UUID, uuid4

from asyncpg import Connection, Record

from rental_app.bookings.ports import BookingStoreError
from rental_app.bookings.v1_history import BookingNotFoundError, WrongBookingStateError
from rental_app.bookings.v1_payments import BookingPayments
from rental_app.contracts.postgres import PostgresContracts

LATEST_VERSION = """
    SELECT v.id, v.content_digest FROM rental_agreements AS a
    JOIN contract_versions AS v ON v.contract_id = a.id
    WHERE a.booking_id = $1 ORDER BY v.version_number DESC LIMIT 1
"""
EXISTING_SIGNATURES = """
    SELECT id, account_id, signed_at FROM contract_signatures
    WHERE contract_version_id = $1 ORDER BY signed_at, id
"""
VALID_CODE = """
    SELECT id, code_digest, attempts, expires_at, invalidated_at FROM signature_codes
    WHERE contract_version_id = $1 AND account_id = $2
    ORDER BY issued_at DESC LIMIT 1 FOR UPDATE
"""


class CodeRateError(ValueError):
    def __init__(self, delay: int) -> None:
        self.delay = delay


@dataclass(frozen=True)
class SignatureResult:
    row: Record | None
    outcome: str


@dataclass(frozen=True)
class CodeSecrets:
    derive_key: bytes
    verify_key: bytes

    @classmethod
    def from_server_secret(cls, secret: str) -> "CodeSecrets":
        key = secret.encode()
        return cls(
            digest(key, b"rental-app:signing-code:derive:v1", "sha256"),
            digest(key, b"rental-app:signing-code:verify:v1", "sha256"),
        )

    @staticmethod
    def binding(code_id: UUID, version: UUID, actor: UUID) -> bytes:
        return code_id.bytes + version.bytes + actor.bytes

    def code(self, code_id: UUID, version: UUID, actor: UUID) -> str:
        # A v4 UUID contributes 122 random bits; rejection avoids decimal modulo bias.
        binding = self.binding(code_id, version, actor)
        for counter in range(256):
            rnd = digest(self.derive_key, binding + bytes([counter]), "sha256")
            value = int.from_bytes(rnd[:4], "big")
            if value < 4_294_000_000:
                return f"{value % 1_000_000:06d}"
        raise RuntimeError("Unable to derive a signing code")

    def verifier(self, code: str, code_id: UUID, version: UUID, actor: UUID) -> bytes:
        return digest(
            self.verify_key, self.binding(code_id, version, actor) + code.encode(), "sha256"
        )


class ContractSignatures:
    def __init__(self, connection: Connection, secrets: CodeSecrets) -> None:
        self.connection = connection
        self.secrets = secrets
        self.payments = BookingPayments(connection)

    async def current_version(self, booking: UUID) -> Record:
        version = await self.connection.fetchrow(LATEST_VERSION, booking)
        if version is None:
            raise BookingNotFoundError
        return version

    async def insert_code(self, version_id: UUID, actor: UUID, instant: datetime) -> None:
        ident = uuid4()
        code = self.secrets.code(ident, version_id, actor)
        await self.connection.execute(
            """
            INSERT INTO signature_codes
                (id,contract_version_id,account_id,code_digest,issued_at,expires_at)
            VALUES ($1,$2,$3,$4,$5,$6)
            """,
            ident,
            version_id,
            actor,
            self.secrets.verifier(code, ident, version_id, actor),
            instant,
            instant + timedelta(minutes=10),
        )

    async def queue_initial_pair(self, booking: Record, instant: datetime) -> None:
        # The payment transaction already holds the booking row lock, and must own commit.
        version = await self.current_version(booking["id"])
        for role in ("tenant_id", "landlord_id"):
            await self.insert_code(version["id"], booking[role], instant)

    async def reissue(self, booking_id: UUID, actor: UUID) -> bool:
        async with self.connection.transaction():
            booking = await self.payments.lock(booking_id, actor)
            instant = await self.connection.fetchval("SELECT clock_timestamp()")
            if await self.payments.expire(booking, instant) is not None:
                return False
            if booking["status"] != "PAID":
                raise WrongBookingStateError
            version = await self.current_version(booking_id)
            if await self.connection.fetchval(
                "SELECT EXISTS(SELECT FROM contract_signatures "
                "WHERE contract_version_id=$1 AND account_id=$2)",
                version["id"],
                actor,
            ):
                raise WrongBookingStateError
            issued = await self.connection.fetch(
                """
                SELECT issued_at FROM signature_codes
                WHERE contract_version_id = $1 AND account_id = $2
                    AND issued_at > ($3::timestamptz - interval '1 hour')
                ORDER BY issued_at DESC LIMIT 5
                """,
                version["id"],
                actor,
                instant,
            )
            if len(issued) == 5:
                remaining = issued[-1]["issued_at"] + timedelta(hours=1) - instant
                raise CodeRateError(max(1, int(remaining.total_seconds()) + 1))
            if issued:
                remaining = issued[0]["issued_at"] + timedelta(seconds=60) - instant
                if remaining > timedelta(0):
                    raise CodeRateError(int(remaining.total_seconds()) + 1)
            await self.connection.execute(
                """
                UPDATE signature_codes SET invalidated_at = $3
                WHERE contract_version_id = $1 AND account_id = $2 AND invalidated_at IS NULL
                """,
                version["id"],
                actor,
                instant,
            )
            await self.insert_code(version["id"], actor, instant)
            return True

    async def sign(
        self, booking_id: UUID, actor: UUID, version_id: UUID, code: str
    ) -> SignatureResult:
        async with self.connection.transaction():
            booking = await self.payments.lock(booking_id, actor)
            instant = await self.connection.fetchval("SELECT clock_timestamp()")
            if await self.payments.expire(booking, instant) is not None:
                return SignatureResult(None, "state")
            if booking["status"] != "PAID":
                raise WrongBookingStateError
            version = await self.current_version(booking_id)
            if version["id"] != version_id:
                raise WrongBookingStateError
            previous = await self.connection.fetch(EXISTING_SIGNATURES, version_id)
            if any(row["account_id"] == actor for row in previous):
                raise WrongBookingStateError
            active_code = await self.connection.fetchrow(VALID_CODE, version_id, actor)
            if active_code is None or instant >= active_code["expires_at"]:
                return SignatureResult(None, "state")
            if active_code["attempts"] >= 5:
                return SignatureResult(None, "attempt-limit")
            if active_code["invalidated_at"] is not None:
                return SignatureResult(None, "state")
            if not compare_digest(
                active_code["code_digest"],
                self.secrets.verifier(code, active_code["id"], version_id, actor),
            ):
                await self.connection.execute(
                    """
                    UPDATE signature_codes SET attempts = attempts + 1,
                        invalidated_at = CASE WHEN attempts + 1 >= 5
                            THEN $2::timestamptz ELSE NULL END
                    WHERE id = $1
                    """,
                    active_code["id"],
                    instant,
                )
                return SignatureResult(None, "bad-code")
            await self.connection.execute(
                "UPDATE signature_codes SET invalidated_at=$2 WHERE id=$1",
                active_code["id"],
                instant,
            )
            receipt = await self.connection.fetchrow(
                """
                INSERT INTO contract_signatures
                    (id,contract_version_id,account_id,signed_at,content_digest)
                VALUES ($1,$2,$3,$4,$5)
                RETURNING id, account_id, signed_at
                """,
                uuid4(),
                version_id,
                actor,
                instant,
                version["content_digest"],
            )
            if receipt is None:
                raise BookingStoreError("Signature receipt missing")
            if len(previous) == 1:
                timestamps = {previous[0]["account_id"]: previous[0]["signed_at"], actor: instant}
                await self.connection.execute(
                    "UPDATE bookings SET status='SIGNED' WHERE id=$1", booking_id
                )
                await self.payments.transition(booking, "SIGNED", instant, actor, None)
                await PostgresContracts(self.connection).start_final(
                    booking_id,
                    timestamps[booking["tenant_id"]],
                    timestamps[booking["landlord_id"]],
                    instant,
                )
            return SignatureResult(receipt, "signed")

    async def read(self, booking_id: UUID, actor: UUID) -> tuple[Record, list[Record]]:
        booking = await self.connection.fetchrow(
            """
            SELECT tenant_id, landlord_id FROM bookings
            WHERE id=$1 AND confirmed_at IS NOT NULL AND $2 IN (tenant_id, landlord_id)
            """,
            booking_id,
            actor,
        )
        if booking is None:
            raise BookingNotFoundError
        version = await self.current_version(booking_id)
        rows = await self.connection.fetch(EXISTING_SIGNATURES, version["id"])
        return version, rows
