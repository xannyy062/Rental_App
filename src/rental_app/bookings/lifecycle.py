"""Bounded worker for contractual deadlines and virtual settlement."""

import asyncio
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from uuid import uuid4

from asyncpg import InterfaceError, PostgresError

from rental_app.bookings.ports import BookingStoreError
from rental_app.bookings.v1_booking import Connections
from rental_app.bookings.v1_payments import BookingPayments

PAYABLE = """
    b.checked_in_at IS NOT NULL
    AND EXISTS (SELECT FROM payment_operations p WHERE p.booking_id=b.id AND p.operation='HOLD')
    AND NOT EXISTS (
        SELECT FROM payment_operations p
        WHERE p.booking_id=b.id AND p.operation IN ('PAYOUT','REFUND')
    )
    AND NOT EXISTS (
        SELECT FROM complaints AS c
        LEFT JOIN moderation_case_decisions AS d ON d.complaint_id=c.id
        WHERE c.booking_id=b.id AND d.id IS NULL
    )
"""
NEXT_DEAL = f"""
    SELECT b.*
    FROM bookings AS b
    WHERE (b.status IN ('PENDING','CONFIRMED','PAID') AND b.deadline_at <= $1)
       OR (b.status='SIGNED' AND (
          (b.checked_in_at IS NULL AND b.checkin_at <= $1)
          OR b.checkout_at <= $1
          OR ({PAYABLE})
       ))
       OR (b.status='COMPLETED' AND ({PAYABLE}))
    ORDER BY b.deadline_at,b.id LIMIT 1 FOR UPDATE OF b SKIP LOCKED
"""


async def advance_one(connections: Connections, *, at: datetime | None = None) -> bool:
    async with connections() as connection, connection.transaction():
        # Use the same instant to select work and apply transitions.
        instant = at if at is not None else await connection.fetchval("SELECT clock_timestamp()")
        deal = await connection.fetchrow(NEXT_DEAL, instant)
        if deal is None:
            return False
        payments = BookingPayments(connection)
        if await payments.expire(deal, instant) is not None:
            return True
        if deal["status"] == "SIGNED":
            if deal["checked_in_at"] is None and instant >= deal["checkin_at"]:
                await connection.execute(
                    "UPDATE bookings SET checked_in_at=checkin_at WHERE id=$1", deal["id"]
                )
            if instant >= deal["checkout_at"]:
                await connection.execute(
                    "UPDATE bookings SET status='COMPLETED' WHERE id=$1", deal["id"]
                )
                await payments.transition(deal, "COMPLETED", instant, None, None)
        payable = await connection.fetchval(
            f"SELECT ({PAYABLE}) FROM bookings AS b WHERE id=$1", deal["id"]
        )
        if payable:
            amount = await connection.fetchval(
                "SELECT amount FROM payment_operations WHERE booking_id=$1 AND operation='HOLD'",
                deal["id"],
            )
            commission = (amount * Decimal("0.10")).quantize(Decimal("0.01"), ROUND_HALF_UP)
            await connection.executemany(
                """
                INSERT INTO payment_operations(id,booking_id,operation,amount,created_at)
                VALUES ($1,$2,$3,$4,$5) ON CONFLICT (booking_id,operation) DO NOTHING
                """,
                [
                    (uuid4(), deal["id"], "PAYOUT", amount - commission, instant),
                    (uuid4(), deal["id"], "COMMISSION", commission, instant),
                ],
            )
        return True


async def run_lifecycle(connections: Connections) -> None:
    while True:
        try:
            if await advance_one(connections):
                continue
        except (PostgresError, InterfaceError, OSError, TimeoutError, BookingStoreError):
            pass
        await asyncio.sleep(1)
