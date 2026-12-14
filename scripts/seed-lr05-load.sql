-- Requires the isolated rental_lr05_load database at Alembic head.
-- Run with psql -X -v ON_ERROR_STOP=1 -v units=1000 -v bookings=10000.
BEGIN;
CREATE TEMP TABLE benchmark_size (units integer, bookings integer,
    CHECK (units >= 2 AND bookings BETWEEN 1 AND units * 15)) ON COMMIT DROP;
INSERT INTO benchmark_size VALUES (:units, :bookings);
DO $$
BEGIN
    IF current_database() <> 'rental_lr05_load'
        OR EXISTS (SELECT FROM rental_units) OR EXISTS (SELECT FROM bookings) THEN
        RAISE EXCEPTION 'Use a new empty rental_lr05_load database';
    END IF;
END $$;

INSERT INTO accounts (id, email, phone, display_name, password_hash, status)
SELECT md5(role)::uuid, role || '@example.test', 'demo', role, '$argon2id$v=19$m=32768,t=3,p=2$AAAAAAAAAAAAAAAAAAAAAA$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA', 'ACTIVE'
FROM unnest(ARRAY['benchmark-landlord','benchmark-renter']) AS names(role);

INSERT INTO rental_units (id, landlord_id, city, street, building, apartment, canonical_address)
SELECT md5('unit-' || n)::uuid, md5('benchmark-landlord')::uuid, 'Омск', 'Тестовая', '1',
       n::text, 'benchmark|' || n
FROM generate_series(1, :units) n;

INSERT INTO listings (id, availability_unit_id, landlord_id, visibility)
SELECT md5('listing-' || id)::uuid, id, landlord_id, 'PUBLISHED' FROM rental_units;

INSERT INTO listing_versions (id, listing_id, version_number, moderation_status, public_address,
        private_address, district, rooms, description, rules)
SELECT md5('version-' || l.id)::uuid, l.id, 1, 'APPROVED', 'Тестовая 1', 'Тестовая 1',
       'Benchmark', CASE WHEN u.apartment::int <= 2 THEN 2 ELSE 1 END, 'Synthetic benchmark', ''
FROM listings l JOIN rental_units u ON u.id = l.availability_unit_id;

INSERT INTO rental_tariffs (id, listing_version_id, rental_type, rate, currency)
SELECT md5('tariff-' || id)::uuid, id, 'daily', 2400.00, 'RUB' FROM listing_versions;

INSERT INTO available_periods (id, listing_version_id, start_date, end_date)
SELECT gen_random_uuid(), id, DATE '2090-01-01', DATE '2090-03-01' FROM listing_versions;

-- Each extra round adds another night per unit without an overlap.
-- For every fifth listing (starting with #1), the first night blocks the searched period.
WITH jobs AS (
    SELECT (serial - 1) % units + 1 AS unit, (serial - 1) / units AS slot
    FROM benchmark_size CROSS JOIN LATERAL generate_series(1, bookings) AS rows(serial)
), stays AS (
    SELECT md5('unit-' || unit)::uuid AS unit_id,
           CASE WHEN slot = 0 AND unit % 5 = 1 THEN DATE '2090-02-01'
                ELSE DATE '2090-01-01' + 2 * slot END AS start_date
    FROM jobs
)
INSERT INTO bookings (id, listing_id, listing_version_id, availability_unit_id, tenant_id,
        landlord_id, start_date, end_date, status, total_price, currency, rental_terms,
        rental_tariff_id, deadline_at, checkin_at, checkout_at, created_at)
SELECT gen_random_uuid(), l.id, v.id, l.availability_unit_id, md5('benchmark-renter')::uuid,
       l.landlord_id, s.start_date, s.start_date + 1, 'PENDING',
       2400.00, 'RUB', '{}'::jsonb, t.id, TIMESTAMPTZ '2090-01-01 10:00+00',
       (s.start_date + TIME '08:00') AT TIME ZONE 'UTC',
       (s.start_date + 1 + TIME '06:00') AT TIME ZONE 'UTC',
       TIMESTAMPTZ '2089-12-31 10:00+00'
FROM stays s JOIN listings l ON l.availability_unit_id = s.unit_id
JOIN listing_versions v ON v.listing_id = l.id
JOIN rental_tariffs t ON t.listing_version_id = v.id;

INSERT INTO blocked_periods (id, booking_id, availability_unit_id, period, active)
SELECT gen_random_uuid(), id, availability_unit_id, daterange(start_date, end_date, '[)'), true
FROM bookings;

ANALYZE;
SELECT (SELECT count(*) FROM listings) AS listings, (SELECT count(*) FROM bookings) AS bookings;
COMMIT;
