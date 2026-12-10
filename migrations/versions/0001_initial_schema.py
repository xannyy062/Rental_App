"""Create the initial booking schema.

Revision ID: 0001
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TABLES = (
    """
    CREATE TABLE accounts (
        id uuid PRIMARY KEY,
        email text NOT NULL UNIQUE,
        phone text NOT NULL,
        display_name text NOT NULL,
        password_hash text NOT NULL,
        is_moderator boolean NOT NULL DEFAULT false,
        status text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        blocked_at timestamptz,
        CONSTRAINT accounts_required_text CHECK (
            btrim(email) <> '' AND btrim(phone) <> '' AND btrim(display_name) <> ''
            AND btrim(password_hash) <> '' AND btrim(status) <> ''
        )
    )
    """,
    """
    CREATE TABLE rental_units (
        id uuid PRIMARY KEY,
        landlord_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
        city text NOT NULL,
        street text NOT NULL,
        building text NOT NULL,
        apartment text NOT NULL,
        normalized_address text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT rental_units_address_unique UNIQUE (landlord_id, normalized_address),
        CONSTRAINT rental_units_owner_key UNIQUE (id, landlord_id),
        CONSTRAINT rental_units_required_text CHECK (
            btrim(city) <> '' AND btrim(street) <> '' AND btrim(building) <> ''
            AND btrim(apartment) <> '' AND btrim(normalized_address) <> ''
        )
    )
    """,
    """
    CREATE TABLE listings (
        id uuid PRIMARY KEY,
        availability_unit_id uuid NOT NULL UNIQUE,
        landlord_id uuid NOT NULL,
        visibility text NOT NULL CHECK (btrim(visibility) <> ''),
        moderator_hidden boolean NOT NULL DEFAULT false,
        account_hidden boolean NOT NULL DEFAULT false,
        hide_reason text,
        created_at timestamptz NOT NULL DEFAULT now(),
        hidden_at timestamptz,
        CONSTRAINT listings_unit_owner_fk FOREIGN KEY (availability_unit_id, landlord_id)
            REFERENCES rental_units(id, landlord_id) ON DELETE RESTRICT,
        CONSTRAINT listings_unit_owner_key UNIQUE (id, availability_unit_id, landlord_id)
    )
    """,
    """
    CREATE TABLE listing_versions (
        id uuid PRIMARY KEY,
        listing_id uuid NOT NULL REFERENCES listings(id) ON DELETE RESTRICT,
        version_number integer NOT NULL CHECK (version_number > 0),
        moderation_status text NOT NULL CHECK (btrim(moderation_status) <> ''),
        public_address text NOT NULL CHECK (btrim(public_address) <> ''),
        private_address text NOT NULL CHECK (btrim(private_address) <> ''),
        district text NOT NULL CHECK (btrim(district) <> ''),
        latitude numeric,
        longitude numeric,
        rooms integer NOT NULL CHECK (rooms > 0),
        description text NOT NULL CHECK (btrim(description) <> ''),
        rules text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT listing_versions_number_unique UNIQUE (listing_id, version_number),
        CONSTRAINT listing_versions_listing_key UNIQUE (id, listing_id)
    )
    """,
    """
    CREATE TABLE rental_tariffs (
        id uuid PRIMARY KEY,
        listing_version_id uuid NOT NULL REFERENCES listing_versions(id) ON DELETE RESTRICT,
        rental_type text NOT NULL CHECK (rental_type IN ('daily', 'monthly')),
        rate numeric(14, 2) NOT NULL CHECK (rate > 0),
        currency text NOT NULL CHECK (currency = 'RUB'),
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT rental_tariffs_type_unique UNIQUE (listing_version_id, rental_type),
        CONSTRAINT rental_tariffs_version_key UNIQUE (id, listing_version_id)
    )
    """,
    """
    CREATE TABLE available_periods (
        id uuid PRIMARY KEY,
        listing_version_id uuid NOT NULL REFERENCES listing_versions(id) ON DELETE RESTRICT,
        start_date date NOT NULL,
        end_date date NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT available_periods_ordered CHECK (start_date < end_date)
    )
    """,
    """
    CREATE TABLE bookings (
        id uuid PRIMARY KEY,
        listing_id uuid NOT NULL,
        listing_version_id uuid NOT NULL,
        availability_unit_id uuid NOT NULL,
        tenant_id uuid NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
        landlord_id uuid NOT NULL,
        start_date date NOT NULL,
        end_date date NOT NULL,
        status text NOT NULL,
        total_price numeric(14, 2) NOT NULL CHECK (total_price > 0),
        currency text NOT NULL CHECK (currency = 'RUB'),
        rental_terms jsonb NOT NULL CHECK (jsonb_typeof(rental_terms) = 'object'),
        rental_tariff_id uuid NOT NULL,
        confirmed_at timestamptz,
        effective_end_date date,
        deadline_at timestamptz NOT NULL,
        checkin_at timestamptz NOT NULL,
        checkout_at timestamptz NOT NULL,
        checked_in_at timestamptz,
        created_at timestamptz NOT NULL,
        CONSTRAINT bookings_listing_fk FOREIGN KEY (listing_id, availability_unit_id, landlord_id)
            REFERENCES listings(id, availability_unit_id, landlord_id) ON DELETE RESTRICT,
        CONSTRAINT bookings_version_fk FOREIGN KEY (listing_version_id, listing_id)
            REFERENCES listing_versions(id, listing_id) ON DELETE RESTRICT,
        CONSTRAINT bookings_tariff_fk FOREIGN KEY (rental_tariff_id, listing_version_id)
            REFERENCES rental_tariffs(id, listing_version_id) ON DELETE RESTRICT,
        CONSTRAINT bookings_unit_key UNIQUE (id, availability_unit_id),
        CONSTRAINT bookings_distinct_parties CHECK (tenant_id <> landlord_id),
        CONSTRAINT bookings_dates_ordered CHECK (start_date < end_date),
        CONSTRAINT bookings_status_allowed CHECK (status IN (
            'PENDING', 'CONFIRMED', 'PAID', 'SIGNED', 'COMPLETED', 'REJECTED',
            'EXPIRED', 'CANCELLED'
        ))
    )
    """,
    """
    CREATE TABLE blocked_periods (
        id uuid PRIMARY KEY,
        booking_id uuid NOT NULL UNIQUE,
        availability_unit_id uuid NOT NULL,
        period daterange NOT NULL,
        active boolean NOT NULL DEFAULT true,
        created_at timestamptz NOT NULL DEFAULT now(),
        released_at timestamptz,
        CONSTRAINT blocked_periods_booking_unit_fk FOREIGN KEY (booking_id, availability_unit_id)
            REFERENCES bookings(id, availability_unit_id) ON DELETE RESTRICT,
        CONSTRAINT blocked_periods_half_open CHECK (
            NOT isempty(period) AND NOT lower_inf(period) AND NOT upper_inf(period)
            AND lower_inc(period) AND NOT upper_inc(period)
        ),
        CONSTRAINT blocked_periods_no_overlap EXCLUDE USING gist (
            availability_unit_id WITH =, period WITH &&
        ) WHERE (active)
    )
    """,
)
REVERSE_TABLE_ORDER = (
    "blocked_periods",
    "bookings",
    "available_periods",
    "rental_tariffs",
    "listing_versions",
    "listings",
    "rental_units",
    "accounts",
)


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    for statement in TABLES:
        op.execute(statement)


def downgrade() -> None:
    for table in REVERSE_TABLE_ORDER:
        op.execute(f"DROP TABLE {table}")
    # btree_gist is a shared database extension and may have predated this migration.
