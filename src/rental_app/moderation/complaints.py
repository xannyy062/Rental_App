"""PostgreSQL authorization and moderation effects for complaints."""

from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from asyncpg import Connection, Record

from rental_app.bookings.ports import BookingStoreError
from rental_app.bookings.v1_payments import BookingPayments

Target = Literal["booking", "listing", "account"]
Action = Literal["REJECT", "HIDE_LISTING", "BLOCK_ACCOUNT", "CANCEL_BOOKING", "REFUND_BOOKING"]
MEASURES: dict[Target, frozenset[Action]] = {
    "booking": frozenset({"REJECT", "CANCEL_BOOKING", "REFUND_BOOKING"}),
    "listing": frozenset({"REJECT", "HIDE_LISTING"}),
    "account": frozenset({"REJECT", "BLOCK_ACCOUNT"}),
}
COMPLAINT_PROJECTION = """
    SELECT c.id,c.booking_id,c.listing_id,c.account_id,c.created_at,c.reason,c.author_id,
        d.id AS decision_id,d.action,d.reason AS decision_reason,d.created_at AS decided_at
    FROM complaints AS c LEFT JOIN moderation_case_decisions AS d ON d.complaint_id = c.id
"""


class MissingComplaintError(ValueError):
    """The complaint or its eligible subject is not visible."""


class ComplaintRoleError(ValueError):
    """A different active moderator is required."""


class ComplaintStateError(ValueError):
    """This complaint or its target cannot accept the requested transition."""


class InvalidComplaintActionError(ValueError):
    """The requested action is not valid for this complaint's target."""


class Complaints:
    def __init__(self, connection: Connection) -> None:
        self.connection = connection

    async def moderator(self, actor: UUID) -> None:
        moderator = await self.connection.fetchval(
            "SELECT status='ACTIVE' AND is_moderator FROM accounts WHERE id=$1 FOR SHARE", actor
        )
        if moderator is not True:
            raise ComplaintRoleError

    async def create(self, author: UUID, kind: Target, target: UUID, reason: str) -> Record:
        async with self.connection.transaction():
            if kind == "booking":
                allowed = await self.connection.fetchval(
                    "SELECT id FROM bookings WHERE id=$1 AND $2 IN (tenant_id,landlord_id) "
                    "FOR UPDATE",
                    target,
                    author,
                )
            elif kind == "listing":
                allowed = await self.connection.fetchval(
                    """
                    SELECT l.id FROM listings AS l JOIN accounts AS a ON a.id=l.landlord_id
                    WHERE l.id=$1 AND l.landlord_id <> $2 AND l.visibility='PUBLISHED'
                      AND NOT l.account_hidden AND NOT l.moderator_hidden AND a.status='ACTIVE'
                    """,
                    target,
                    author,
                )
            else:
                allowed = await self.connection.fetchval(
                    """
                    SELECT a.id FROM accounts AS a WHERE a.id=$1 AND a.id <> $2 AND
                    (EXISTS (
                        SELECT FROM bookings AS b WHERE $1 IN (b.tenant_id,b.landlord_id)
                        AND $2 IN (b.tenant_id,b.landlord_id)
                    ) OR EXISTS (
                        SELECT FROM listings AS l WHERE l.landlord_id=a.id
                        AND l.visibility='PUBLISHED' AND NOT l.account_hidden
                        AND NOT l.moderator_hidden AND a.status='ACTIVE'
                    ))
                    """,
                    target,
                    author,
                )
            if allowed is None:
                raise MissingComplaintError
            identified = uuid4()
            await self.connection.execute(
                """
                INSERT INTO complaints (id,author_id,booking_id,listing_id,account_id,reason)
                VALUES ($1,$2,$3,$4,$5,$6)
                """,
                identified,
                author,
                target if kind == "booking" else None,
                target if kind == "listing" else None,
                target if kind == "account" else None,
                reason,
            )
            row = await self.connection.fetchrow(
                COMPLAINT_PROJECTION + " WHERE c.id=$1", identified
            )
            assert row is not None
            return row

    async def queue(
        self, actor: UUID, moderation: bool, cursor: tuple[datetime, UUID] | None, limit: int
    ) -> list[Record]:
        stamp, identifier = (None, None) if cursor is None else cursor
        async with self.connection.transaction():
            if moderation:
                await self.moderator(actor)
            return await self.connection.fetch(
                COMPLAINT_PROJECTION
                + """
                WHERE (CASE WHEN $2 THEN d.id IS NULL ELSE c.author_id=$1 END)
                  AND ($3::timestamptz IS NULL OR (c.created_at,c.id) < ($3,$4))
                ORDER BY c.created_at DESC,c.id DESC LIMIT $5
                """,
                actor,
                moderation,
                stamp,
                identifier,
                limit,
            )

    async def read(self, ident: UUID, actor: UUID) -> Record:
        row = await self.connection.fetchrow(
            COMPLAINT_PROJECTION
            + """
            JOIN accounts AS viewer ON viewer.id=$2
            WHERE c.id=$1 AND (c.author_id=$2 OR (viewer.status='ACTIVE' AND viewer.is_moderator))
            """,
            ident,
            actor,
        )
        if row is None:
            raise MissingComplaintError
        return row

    async def decide(self, ident: UUID, actor: UUID, action: Action, reason: str) -> Record:
        async with self.connection.transaction():
            await self.moderator(actor)
            item = await self.connection.fetchrow(
                "SELECT * FROM complaints WHERE id=$1 FOR UPDATE", ident
            )
            if item is None:
                raise MissingComplaintError
            if item["author_id"] == actor:
                raise ComplaintRoleError
            if (
                await self.connection.fetchval(
                    "SELECT id FROM moderation_case_decisions WHERE complaint_id=$1", ident
                )
                is not None
            ):
                raise ComplaintStateError
            kind: Target = (
                "booking"
                if item["booking_id"] is not None
                else "listing"
                if item["listing_id"] is not None
                else "account"
            )
            if action not in MEASURES[kind]:
                raise InvalidComplaintActionError
            if action in {"CANCEL_BOOKING", "REFUND_BOOKING"}:
                await self.deal_remedy(item["booking_id"], actor, action, reason)
            elif action == "HIDE_LISTING":
                await self.hide_listing(item["listing_id"], actor, ident, reason)
            elif action == "BLOCK_ACCOUNT":
                await self.block_account(item["account_id"], actor, ident, reason)
            decision = await self.connection.fetchrow(
                """
                INSERT INTO moderation_case_decisions(id,complaint_id,moderator_id,action,reason)
                VALUES ($1,$2,$3,$4,$5) RETURNING id,action,reason,created_at
                """,
                uuid4(),
                ident,
                actor,
                action,
                reason,
            )
            assert decision is not None
            return decision

    async def deal_remedy(self, booking_id: UUID, actor: UUID, action: str, reason: str) -> None:
        booking = await self.connection.fetchrow(
            "SELECT * FROM bookings WHERE id=$1 FOR UPDATE", booking_id
        )
        if booking is None:
            raise MissingComplaintError
        if actor in {booking["tenant_id"], booking["landlord_id"]}:
            raise ComplaintRoleError
        payments = BookingPayments(self.connection)
        instant = await self.connection.fetchval("SELECT clock_timestamp()")
        charges = set(
            await self.connection.fetchval(
                "SELECT ARRAY(SELECT operation FROM payment_operations WHERE booking_id=$1)",
                booking_id,
            )
        )
        if "REFUND" in charges or (action == "REFUND_BOOKING" and "HOLD" not in charges):
            raise ComplaintStateError
        if booking["status"] == "COMPLETED" and action == "REFUND_BOOKING":
            await payments.full_return(booking_id, instant, actor)
            return
        if booking["status"] not in {"PENDING", "CONFIRMED", "PAID", "SIGNED"}:
            raise ComplaintStateError
        if booking["checked_in_at"] is None:
            await payments.end_without_checkin(booking, "CANCELLED", instant, actor, reason)
            return
        omsk_day = await self.connection.fetchval(
            "SELECT ($1::timestamptz AT TIME ZONE 'Asia/Omsk')::date + 1", instant
        )
        kept_end = min(booking["end_date"], omsk_day)
        if kept_end <= booking["start_date"]:
            raise BookingStoreError("Checked-in booking has no valid elapsed stay")
        await self.connection.execute(
            "UPDATE bookings SET status='CANCELLED',effective_end_date=$2 WHERE id=$1",
            booking_id,
            kept_end,
        )
        changed = await self.connection.fetchval(
            """
            UPDATE blocked_periods SET period=daterange(lower(period),$2,'[)')
            WHERE booking_id=$1 AND active RETURNING id
            """,
            booking_id,
            kept_end,
        )
        if changed is None:
            raise BookingStoreError("Checked-in booking has no retained block")
        await payments.full_return(booking_id, instant, actor)
        await payments.transition(booking, "CANCELLED", instant, actor, reason)

    async def hide_listing(self, ident: UUID, actor: UUID, complaint: UUID, reason: str) -> None:
        listing = await self.connection.fetchrow(
            "SELECT landlord_id, moderator_hidden FROM listings WHERE id=$1 FOR UPDATE", ident
        )
        if listing is None:
            raise MissingComplaintError
        if listing["landlord_id"] == actor:
            raise ComplaintRoleError
        if listing["moderator_hidden"]:
            raise ComplaintStateError
        await self.connection.execute(
            """
            UPDATE listings SET moderator_hidden=true,visibility='HIDDEN',
                hide_reason=$2,hidden_at=clock_timestamp() WHERE id=$1
            """,
            ident,
            reason,
        )
        await self.connection.execute(
            """
            INSERT INTO listing_visibility_decisions
                (id,listing_id,actor_id,outcome,reason,complaint_id)
            VALUES ($1,$2,$3,'MODERATOR_HIDE',$4,$5)
            """,
            uuid4(),
            ident,
            actor,
            reason,
            complaint,
        )

    async def block_account(self, ident: UUID, actor: UUID, complaint: UUID, reason: str) -> None:
        if actor == ident:
            raise ComplaintRoleError
        status = await self.connection.fetchval(
            "SELECT status FROM accounts WHERE id=$1 FOR UPDATE", ident
        )
        if status is None:
            raise MissingComplaintError
        if status != "ACTIVE":
            raise ComplaintStateError
        await self.connection.execute(
            "UPDATE accounts SET status='BLOCKED', blocked_at=clock_timestamp() WHERE id=$1", ident
        )
        await self.connection.execute(
            """
            UPDATE listings SET account_hidden=true,visibility='HIDDEN',hidden_at=clock_timestamp()
            WHERE landlord_id=$1
            """,
            ident,
        )
        await self.connection.execute(
            """
            INSERT INTO account_status_decisions
                (id,account_id,moderator_id,outcome,reason,complaint_id)
            VALUES ($1,$2,$3,'BLOCK',$4,$5)
            """,
            uuid4(),
            ident,
            actor,
            reason,
            complaint,
        )

    async def permit_listing(self, ident: UUID, actor: UUID, reason: str) -> Record:
        async with self.connection.transaction():
            await self.moderator(actor)
            owner = await self.connection.fetchrow(
                """
                SELECT a.id,a.status FROM listings AS l JOIN accounts AS a ON a.id=l.landlord_id
                WHERE l.id=$1 FOR SHARE OF a
                """,
                ident,
            )
            if owner is None:
                raise MissingComplaintError
            if owner["id"] == actor:
                raise ComplaintRoleError
            listing = await self.connection.fetchrow(
                "SELECT account_hidden,moderator_hidden FROM listings WHERE id=$1 FOR UPDATE",
                ident,
            )
            if listing is None:
                raise MissingComplaintError
            if owner["status"] != "ACTIVE" or not (
                listing["account_hidden"] or listing["moderator_hidden"]
            ):
                raise ComplaintStateError
            # A permit is not publication. Existing owner/moderation gates remain in force.
            await self.connection.execute(
                """
                UPDATE listings SET moderator_hidden=false,account_hidden=false,
                    visibility='HIDDEN',hide_reason=NULL WHERE id=$1
                """,
                ident,
            )
            saved = await self.connection.fetchrow(
                """
                INSERT INTO listing_visibility_decisions (id,listing_id,actor_id,outcome,reason)
                VALUES ($1,$2,$3,'ALLOW_RESTORE',$4) RETURNING id,outcome,reason,created_at
                """,
                uuid4(),
                ident,
                actor,
                reason,
            )
            assert saved is not None
            return saved

    async def unblock(self, ident: UUID, actor: UUID, reason: str) -> Record:
        async with self.connection.transaction():
            await self.moderator(actor)
            if ident == actor:
                raise ComplaintRoleError
            status = await self.connection.fetchval(
                "SELECT status FROM accounts WHERE id=$1 FOR UPDATE", ident
            )
            if status is None:
                raise MissingComplaintError
            if status != "BLOCKED":
                raise ComplaintStateError
            await self.connection.execute(
                "UPDATE accounts SET status='ACTIVE',blocked_at=NULL WHERE id=$1", ident
            )
            decision = await self.connection.fetchrow(
                """
                INSERT INTO account_status_decisions (id,account_id,moderator_id,outcome,reason)
                VALUES ($1,$2,$3,'UNBLOCK',$4) RETURNING id,outcome,reason,created_at
                """,
                uuid4(),
                ident,
                actor,
                reason,
            )
            assert decision is not None
            return decision

    async def permission(
        self, kind: Literal["listing", "account"], ident: UUID, decision: UUID, actor: UUID
    ) -> Record:
        if kind == "listing":
            statement = """
                SELECT d.id,d.outcome,d.reason,d.created_at FROM listing_visibility_decisions AS d
                JOIN listings AS l ON l.id=d.listing_id JOIN accounts AS a ON a.id=$3
                WHERE d.id=$1 AND l.id=$2 AND d.outcome='ALLOW_RESTORE'
                  AND ($3=l.landlord_id OR (a.status='ACTIVE' AND a.is_moderator))
            """
        else:
            statement = """
                SELECT d.id,d.outcome,d.reason,d.created_at FROM account_status_decisions AS d
                JOIN accounts AS a ON a.id=$3
                WHERE d.id=$1 AND d.account_id=$2 AND d.outcome='UNBLOCK'
                  AND ($3=d.account_id OR (a.status='ACTIVE' AND a.is_moderator))
            """
        row = await self.connection.fetchrow(statement, decision, ident, actor)
        if row is None:
            raise MissingComplaintError
        return row
