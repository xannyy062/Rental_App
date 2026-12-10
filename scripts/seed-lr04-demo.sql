BEGIN;

INSERT INTO accounts (id, email, phone, display_name, password_hash, status)
VALUES
    ('00000000-0000-4000-8000-000000000001', 'tenant@example.test', 'demo', 'Demo tenant', '$argon2id$v=19$m=32768,t=3,p=2$AAAAAAAAAAAAAAAAAAAAAA$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA', 'ACTIVE'),
    ('00000000-0000-4000-8000-000000000002', 'landlord@example.test', 'demo', 'Demo landlord', '$argon2id$v=19$m=32768,t=3,p=2$AAAAAAAAAAAAAAAAAAAAAA$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA', 'ACTIVE')
ON CONFLICT (id) DO NOTHING;

INSERT INTO rental_units (id, landlord_id, city, street, building, apartment, normalized_address)
VALUES ('00000000-0000-4000-8000-000000000201', '00000000-0000-4000-8000-000000000002',
    'Omsk', 'Demo', '1', '1', 'omsk|demo|1|1')
ON CONFLICT (id) DO NOTHING;

INSERT INTO listings (id, availability_unit_id, landlord_id, visibility)
VALUES ('00000000-0000-4000-8000-000000000101', '00000000-0000-4000-8000-000000000201',
    '00000000-0000-4000-8000-000000000002', 'PUBLISHED')
ON CONFLICT (id) DO NOTHING;

INSERT INTO listing_versions (
    id, listing_id, version_number, moderation_status, public_address,
    private_address, district, rooms, description, rules
)
VALUES ('00000000-0000-4000-8000-000000000301', '00000000-0000-4000-8000-000000000101',
    1, 'APPROVED', 'Demo Street 1', 'Demo Street 1, apt 1', 'Demo', 1,
    'Synthetic listing', 'Synthetic quiet-hours policy')
ON CONFLICT (id) DO NOTHING;

INSERT INTO rental_tariffs (id, listing_version_id, rental_type, rate, currency)
VALUES
    ('00000000-0000-4000-8000-000000000401', '00000000-0000-4000-8000-000000000301', 'daily', 2500.50, 'RUB'),
    ('00000000-0000-4000-8000-000000000402', '00000000-0000-4000-8000-000000000301', 'monthly', 30000.00, 'RUB')
ON CONFLICT (id) DO NOTHING;

INSERT INTO available_periods (id, listing_version_id, start_date, end_date)
VALUES ('00000000-0000-4000-8000-000000000501', '00000000-0000-4000-8000-000000000301',
    DATE '2024-01-01', DATE '2100-01-01')
ON CONFLICT (id) DO NOTHING;

COMMIT;
