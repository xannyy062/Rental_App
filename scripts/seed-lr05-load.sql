-- Requires the isolated rental_lr05_load database at Alembic head.
-- Run with psql -X -v ON_ERROR_STOP=1 -v units=50 (or units=5000 on another empty run).
BEGIN;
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
SELECT md5('version-' || id)::uuid, id, 1, 'APPROVED', 'Тестовая 1', 'Тестовая 1',
       'Benchmark', 1, 'Synthetic benchmark', ''
FROM listings;

INSERT INTO rental_tariffs (id, listing_version_id, rental_type, rate, currency)
SELECT md5('tariff-' || id)::uuid, id, 'daily', 2400.00, 'RUB' FROM listing_versions;

INSERT INTO available_periods (id, listing_version_id, start_date, end_date)
SELECT gen_random_uuid(), id, DATE '2090-01-01', DATE '2090-03-01' FROM listing_versions;

INSERT INTO bookings (id, listing_id, listing_version_id, availability_unit_id, tenant_id,
        landlord_id, start_date, end_date, status, total_price, currency, rental_terms,
        rental_tariff_id, deadline_at, checkin_at, checkout_at, created_at)
SELECT gen_random_uuid(), l.id, v.id, l.availability_unit_id, md5('benchmark-renter')::uuid,
       l.landlord_id, DATE '2090-01-01' + 2*n, DATE '2090-01-02' + 2*n, 'PENDING',
       2400.00, 'RUB', '{}'::jsonb, t.id, TIMESTAMPTZ '2090-01-01 10:00+00',
       TIMESTAMPTZ '2090-01-01 10:00+00' + make_interval(days => 2*n),
       TIMESTAMPTZ '2090-01-02 08:00+00' + make_interval(days => 2*n),
       TIMESTAMPTZ '2089-12-31 10:00+00'
FROM listings l JOIN listing_versions v ON v.listing_id=l.id
JOIN rental_tariffs t ON t.listing_version_id=v.id CROSS JOIN generate_series(0, 3) n;

INSERT INTO blocked_periods (id, booking_id, availability_unit_id, period, active)
SELECT gen_random_uuid(), id, availability_unit_id, daterange(start_date, end_date, '[)'), true
FROM bookings;

ANALYZE;
SELECT (SELECT count(*) FROM listings) AS listings, (SELECT count(*) FROM bookings) AS bookings;
COMMIT;
