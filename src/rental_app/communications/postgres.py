"""Private, transactional PostgreSQL storage for chat and in-app notices."""

from datetime import datetime
from uuid import UUID, uuid4

from asyncpg import Connection, Record


class CommunicationMissingError(ValueError):
    """The resource does not exist in this actor's scope."""


class CommunicationBlockedError(ValueError):
    """The actor cannot create conversations or send messages."""


class CommunicationConflictError(ValueError):
    """This request would duplicate or violate the conversation."""


class CommunicationReplayError(ValueError):
    """The same message key names a different request."""


CURSOR = "AND ($2::timestamptz IS NULL OR (created_at, id) < ($2, $3::uuid))"


class Communications:
    def __init__(self, connection: Connection) -> None:
        self.db = connection

    async def active_writer(self, actor_id: UUID) -> None:
        state = await self.db.fetchval(
            "SELECT status FROM accounts WHERE id = $1 FOR SHARE", actor_id
        )
        if state != "ACTIVE":
            raise CommunicationBlockedError

    async def conversation(self, actor: UUID, identifier: UUID) -> Record:
        row = await self.db.fetchrow(
            """
            SELECT id, listing_id, tenant_id, landlord_id, created_at, last_message_at
            FROM conversations WHERE id = $1 AND ($2 = tenant_id OR $2 = landlord_id)
            """,
            identifier,
            actor,
        )
        if row is None:
            raise CommunicationMissingError
        return row

    async def open(self, actor: UUID, listing: UUID) -> tuple[Record, bool]:
        async with self.db.transaction():
            await self.active_writer(actor)
            known = await self.db.fetchrow(
                """
                SELECT id, listing_id, tenant_id, landlord_id, created_at, last_message_at
                FROM conversations WHERE listing_id = $1 AND tenant_id = $2
                """,
                listing,
                actor,
            )
            if known is not None:
                return known, False

            public = await self.db.fetchrow(
                """
                SELECT l.landlord_id
                FROM listings AS l JOIN accounts AS owner ON owner.id = l.landlord_id
                WHERE l.id = $1 AND l.visibility = 'PUBLISHED'
                  AND owner.status = 'ACTIVE' AND NOT l.moderator_hidden AND NOT l.account_hidden
                  AND 'APPROVED' = (
                    SELECT v.moderation_status FROM listing_versions AS v
                    WHERE v.listing_id = l.id ORDER BY v.version_number DESC LIMIT 1
                  )
                FOR SHARE OF l, owner
                """,
                listing,
            )
            if public is None:
                raise CommunicationMissingError
            owner = public["landlord_id"]
            if owner == actor:
                raise CommunicationConflictError
            row = await self.db.fetchrow(
                """
                INSERT INTO conversations (id, listing_id, tenant_id, landlord_id)
                VALUES ($1,$2,$3,$4)
                ON CONFLICT (listing_id, tenant_id) DO NOTHING
                RETURNING id, listing_id, tenant_id, landlord_id, created_at, last_message_at
                """,
                uuid4(),
                listing,
                actor,
                owner,
            )
            if row is not None:
                return row, True
            repeated = await self.db.fetchrow(
                """
                SELECT id, listing_id, tenant_id, landlord_id, created_at, last_message_at
                FROM conversations WHERE listing_id = $1 AND tenant_id = $2
                """,
                listing,
                actor,
            )
            assert repeated is not None
            return repeated, False

    async def conversations(
        self, actor: UUID, stamp: datetime | None, key: UUID | None, limit: int
    ) -> list[Record]:
        return await self.db.fetch(
            f"""
            SELECT id, listing_id, tenant_id, landlord_id, created_at, last_message_at
            FROM conversations WHERE (tenant_id = $1 OR landlord_id = $1)
                {CURSOR}
            ORDER BY created_at DESC, id DESC LIMIT $4
            """,
            actor,
            stamp,
            key,
            limit,
        )

    async def send(
        self, actor: UUID, conversation: UUID, client_key: UUID, body: str
    ) -> tuple[Record, bool]:
        async with self.db.transaction():
            await self.active_writer(actor)
            thread = await self.db.fetchrow(
                """
                SELECT tenant_id, landlord_id FROM conversations
                WHERE id = $1 AND ($2 = tenant_id OR $2 = landlord_id) FOR UPDATE
                """,
                conversation,
                actor,
            )
            if thread is None:
                raise CommunicationMissingError
            replay = await self.db.fetchrow(
                """
                SELECT id, sender_id, body, created_at FROM conversation_messages
                WHERE conversation_id = $1 AND sender_id = $2 AND client_key = $3
                """,
                conversation,
                actor,
                client_key,
            )
            if replay is not None:
                if replay["body"] != body:
                    raise CommunicationReplayError
                return replay, False
            message = await self.db.fetchrow(
                """
                INSERT INTO conversation_messages (id, conversation_id, sender_id, client_key, body)
                VALUES ($1,$2,$3,$4,$5)
                RETURNING id, sender_id, body, created_at
                """,
                uuid4(),
                conversation,
                actor,
                client_key,
                body,
            )
            assert message is not None
            recipient = (
                thread["landlord_id"] if actor == thread["tenant_id"] else thread["tenant_id"]
            )
            await self.db.execute(
                """
                INSERT INTO in_app_notifications (id, recipient_id, message_id, created_at)
                VALUES ($1,$2,$3,$4)
                """,
                uuid4(),
                recipient,
                message["id"],
                message["created_at"],
            )
            await self.db.execute(
                "UPDATE conversations SET last_message_at = $1 WHERE id = $2",
                message["created_at"],
                conversation,
            )
            return message, True

    async def messages(
        self, actor: UUID, conversation: UUID, stamp: datetime | None, key: UUID | None, limit: int
    ) -> list[Record]:
        await self.conversation(actor, conversation)
        return await self.db.fetch(
            f"""
            SELECT id, sender_id, body, created_at
            FROM conversation_messages WHERE conversation_id = $1 {CURSOR}
            ORDER BY created_at DESC, id DESC LIMIT $4
            """,
            conversation,
            stamp,
            key,
            limit,
        )

    async def message(self, actor: UUID, conversation: UUID, identifier: UUID) -> Record:
        await self.conversation(actor, conversation)
        row = await self.db.fetchrow(
            """
            SELECT id, sender_id, body, created_at FROM conversation_messages
            WHERE conversation_id = $1 AND id = $2
            """,
            conversation,
            identifier,
        )
        if row is None:
            raise CommunicationMissingError
        return row

    async def notifications(
        self, actor: UUID, stamp: datetime | None, key: UUID | None, limit: int
    ) -> list[Record]:
        return await self.db.fetch(
            f"""
            SELECT n.id,n.created_at,m.conversation_id,n.message_id,e.aggregate_id AS booking_id,
                CASE e.event_type WHEN 'BookingConfirmed' THEN 'BOOKING_CONFIRMED'
                    WHEN 'BookingWithdrawn' THEN 'BOOKING_WITHDRAWN'
                    ELSE 'CHAT_MESSAGE' END AS kind
            FROM (
                SELECT id,created_at,message_id,event_id FROM in_app_notifications
                WHERE recipient_id = $1 {CURSOR}
                ORDER BY created_at DESC, id DESC LIMIT $4
            ) AS n
            LEFT JOIN conversation_messages AS m ON m.id=n.message_id
            LEFT JOIN outbox_events AS e ON e.id=n.event_id
            ORDER BY n.created_at DESC, n.id DESC
            """,
            actor,
            stamp,
            key,
            limit,
        )

    async def notification(self, actor: UUID, identifier: UUID) -> Record:
        row = await self.db.fetchrow(
            """
            SELECT n.id,n.created_at,m.conversation_id,n.message_id,e.aggregate_id AS booking_id,
                CASE e.event_type WHEN 'BookingConfirmed' THEN 'BOOKING_CONFIRMED'
                    WHEN 'BookingWithdrawn' THEN 'BOOKING_WITHDRAWN'
                    ELSE 'CHAT_MESSAGE' END AS kind
            FROM in_app_notifications AS n
            LEFT JOIN conversation_messages AS m ON m.id=n.message_id
            LEFT JOIN outbox_events AS e ON e.id=n.event_id
            WHERE n.recipient_id = $1 AND n.id = $2
            """,
            actor,
            identifier,
        )
        if row is None:
            raise CommunicationMissingError
        return row
