-- Run only against an isolated demo database at revision 0001 with demo data.
-- All 20,000 synthetic bookings and the temporary index are rolled back.
\set ON_ERROR_STOP on
BEGIN;
INSERT INTO accounts (id, email, phone, display_name, password_hash, status)
SELECT md5('bench-account-' || number)::uuid,
       'bench-' || number || '@example.test', 'demo', 'Benchmark account', 'demo', 'ACTIVE'
FROM generate_series(1, 200) AS input(number);

INSERT INTO bookings (
    id, listing_id, listing_version_id, availability_unit_id, tenant_id, landlord_id,
    start_date, end_date, status, total_price, currency, rental_terms, rental_tariff_id,
    deadline_at, checkin_at, checkout_at, created_at
)
SELECT md5('bench-booking-' || number)::uuid,
       listing.id, listing.version_id, listing.unit_id,
       md5('bench-account-' || (1 + number % 200))::uuid, listing.landlord_id,
       DATE '2030-01-01', DATE '2030-01-02', 'CANCELLED', 100, 'RUB', '{}'::jsonb,
       listing.tariff_id, TIMESTAMPTZ '2029-12-30 12:00Z', TIMESTAMPTZ '2030-01-01 08:00Z',
       TIMESTAMPTZ '2030-01-02 06:00Z', TIMESTAMPTZ '2029-12-30 09:00Z'
           - number * INTERVAL '1 second'
FROM generate_series(1, 20000) AS input(number)
CROSS JOIN LATERAL (
    SELECT l.id, v.id AS version_id, l.availability_unit_id AS unit_id, l.landlord_id,
           t.id AS tariff_id
    FROM listings AS l
    JOIN listing_versions AS v ON v.listing_id = l.id
    JOIN rental_tariffs AS t ON t.listing_version_id = v.id
    WHERE l.id = '00000000-0000-4000-8000-000000000101' AND t.rental_type = 'daily'
) AS listing;
\echo 'Before index (20,000 rows):'
ANALYZE bookings;
EXPLAIN (ANALYZE, BUFFERS)
SELECT id, created_at FROM bookings
WHERE tenant_id = md5('bench-account-17')::uuid
ORDER BY created_at DESC, id DESC LIMIT 20;

-- Equivalent to migration 0002 for the comparison; this transaction is never committed.
CREATE INDEX bookings_tenant_created_id_idx ON bookings (tenant_id, created_at DESC, id DESC);
\echo 'After index (same rows and query):'
EXPLAIN (ANALYZE, BUFFERS)
SELECT id, created_at FROM bookings
WHERE tenant_id = md5('bench-account-17')::uuid
ORDER BY created_at DESC, id DESC LIMIT 20;
ROLLBACK;
