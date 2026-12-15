"""Transactional PostgreSQL persistence for versioned listing submissions."""

from uuid import UUID, uuid4

from asyncpg import Connection, Record, UniqueViolationError

from rental_app.catalog.submissions import (
    Address,
    DuplicateAddressError,
    InvalidReferencesError,
    ListingAddressNotFoundError,
    ListingOwnerRequiredError,
    Submission,
)


class PostgresSubmissions:
    def __init__(self, connection: Connection) -> None:
        self.connection = connection

    async def submit(
        self, owner: UUID, payload: Submission, address: Address | None, listing_id: UUID | None
    ) -> Record:
        async with self.connection.transaction():
            active = await self.connection.fetchval(
                "SELECT status FROM accounts WHERE id = $1 FOR SHARE", owner
            )
            if active != "ACTIVE":
                raise ListingOwnerRequiredError
            if address is not None:
                listing_id = uuid4()
                unit_id = uuid4()
                try:
                    await self.connection.execute(
                        """
                        INSERT INTO rental_units
                            (id, landlord_id, city, street, building, apartment, canonical_address)
                        VALUES ($1,$2,'Омск',$3,$4,$5,$6)
                        """,
                        unit_id,
                        owner,
                        address.street,
                        address.building,
                        address.apartment,
                        address.normalized,
                    )
                except UniqueViolationError as exc:
                    if exc.constraint_name in {
                        "rental_units_address_unique",
                        "rental_units_canonical_address_unique",
                    }:
                        raise DuplicateAddressError from exc
                    raise
                await self.connection.execute(
                    """
                    INSERT INTO listings (id, availability_unit_id, landlord_id, visibility)
                    VALUES ($1,$2,$3,'HIDDEN')
                    """,
                    listing_id,
                    unit_id,
                    owner,
                )
                version_number = 1
            else:
                target = await self.connection.fetchrow(
                    """
                    SELECT u.street, u.building, u.apartment
                    FROM listings AS l JOIN rental_units AS u ON u.id = l.availability_unit_id
                    WHERE l.id = $1 AND l.landlord_id = $2 FOR UPDATE OF l
                    """,
                    listing_id,
                    owner,
                )
                if target is None:
                    raise ListingAddressNotFoundError
                address = Address(target["street"], target["building"], target["apartment"])
                version_number = await self.connection.fetchval(
                    "SELECT coalesce(max(version_number), 0) + 1 FROM listing_versions "
                    "WHERE listing_id = $1",
                    listing_id,
                )
                await self.connection.execute(
                    "UPDATE listings SET visibility = 'HIDDEN', hidden_at = now() WHERE id = $1",
                    listing_id,
                )
            photo_ids = await self.connection.fetch(
                """
                SELECT id FROM photo_uploads
                WHERE id = ANY($1::uuid[]) AND owner_id = $2 AND
                    (bound_listing_id = $3 OR (bound_listing_id IS NULL AND expires_at > now()))
                ORDER BY id FOR UPDATE
                """,
                payload.photos,
                owner,
                listing_id,
            )
            amenity_count = await self.connection.fetchval(
                "SELECT count(*) FROM amenities WHERE id = ANY($1::uuid[])", payload.amenities
            )
            if len(photo_ids) != len(payload.photos) or amenity_count != len(payload.amenities):
                raise InvalidReferencesError
            version_id = uuid4()
            public_address = f"Омск, {address.street}, {address.building}"
            row = await self.connection.fetchrow(
                """
                INSERT INTO listing_versions
                    (id,listing_id,version_number,moderation_status,public_address,private_address,
                     district,latitude,longitude,rooms,description,rules)
                VALUES ($1,$2,$3,'PENDING_REVIEW',$4,$5,$6,$7,$8,$9,$10,$11)
                RETURNING id, listing_id, version_number, moderation_status, created_at
                """,
                version_id,
                listing_id,
                version_number,
                public_address,
                f"{public_address}, кв. {address.apartment}",
                payload.district,
                payload.latitude,
                payload.longitude,
                payload.rooms,
                payload.description,
                payload.rules,
            )
            assert row is not None
            await self.connection.executemany(
                """
                INSERT INTO rental_tariffs (id,listing_version_id,rental_type,rate,currency)
                VALUES ($1,$2,$3,$4,'RUB')
                """,
                [(uuid4(), version_id, rental_type, rate) for rental_type, rate in payload.tariffs],
            )
            await self.connection.executemany(
                """
                INSERT INTO available_periods (id,listing_version_id,start_date,end_date)
                VALUES ($1,$2,$3,$4)
                """,
                [(uuid4(), version_id, start, end) for start, end in payload.dates],
            )
            await self.connection.execute(
                "UPDATE photo_uploads SET bound_listing_id = $1 WHERE id = ANY($2::uuid[])",
                listing_id,
                payload.photos,
            )
            await self.connection.executemany(
                "INSERT INTO listing_photos VALUES ($1,$2,$3)",
                [(version_id, photo, i) for i, photo in enumerate(payload.photos)],
            )
            await self.connection.executemany(
                "INSERT INTO listing_amenities VALUES ($1,$2)",
                [(version_id, amenity) for amenity in payload.amenities],
            )
            return row

    async def review_photo(
        self, actor: UUID, listing_id: UUID, version_id: UUID, photo_id: UUID
    ) -> bytes | None:
        data = await self.connection.fetchval(
            """
            SELECT p.normalized_jpeg FROM listing_versions AS v
            JOIN listings AS l ON l.id = v.listing_id
            JOIN accounts AS actor ON actor.id = $1 AND actor.status = 'ACTIVE'
            JOIN listing_photos AS lp ON lp.listing_version_id = v.id
            JOIN photo_uploads AS p ON p.id = lp.photo_id
            WHERE l.id = $2 AND v.id = $3 AND p.id = $4
                AND (l.landlord_id = actor.id OR actor.is_moderator)
            """,
            actor,
            listing_id,
            version_id,
            photo_id,
        )
        return None if data is None else bytes(data)

    async def version(self, owner: UUID, listing_id: UUID, version_id: UUID) -> Record | None:
        return await self.connection.fetchrow(
            """
            SELECT v.id, v.listing_id, v.version_number, v.moderation_status, v.created_at,
                json_build_object(
                    'district', v.district, 'rooms', v.rooms, 'description', v.description,
                    'rules', v.rules, 'latitude', v.latitude, 'longitude', v.longitude,
                    'tariffs', (SELECT json_agg(json_build_object(
                        'type', rental_type, 'rate', rate::text) ORDER BY rental_type)
                        FROM rental_tariffs WHERE listing_version_id = v.id),
                    'availability', (SELECT json_agg(json_build_object(
                        'start', start_date, 'end', end_date) ORDER BY start_date)
                        FROM available_periods WHERE listing_version_id = v.id),
                    'photo_ids', ARRAY(SELECT photo_id FROM listing_photos
                        WHERE listing_version_id = v.id ORDER BY position),
                    'amenity_ids', ARRAY(SELECT amenity_id FROM listing_amenities
                        WHERE listing_version_id = v.id ORDER BY amenity_id)
                ) AS fields
            FROM listing_versions AS v JOIN listings AS l ON l.id = v.listing_id
            JOIN accounts AS owner ON owner.id = l.landlord_id
            WHERE v.id = $1 AND l.id = $2 AND owner.id = $3 AND owner.status = 'ACTIVE'
            """,
            version_id,
            listing_id,
            owner,
        )
