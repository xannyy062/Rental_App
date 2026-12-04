import json
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from threading import Barrier
from unittest.mock import Mock
from uuid import UUID, uuid4
from zoneinfo import ZoneInfoNotFoundError

import pytest
from fastapi.testclient import TestClient

from rental_app.app import create_app
from rental_app.bookings.adapters.demo_catalog import (
    DEMO_LANDLORD_ID,
    DEMO_LISTING_ID,
    DEMO_LISTINGS,
    DEMO_TENANT_ID,
    DemoListing,
    DemoListings,
    DemoUsers,
)
from rental_app.bookings.adapters.in_memory import InMemoryBookingStore
from rental_app.bookings.adapters.notifications import LoggingBookingNotifier
from rental_app.bookings.domain import rules
from rental_app.bookings.services.booking_service import BookingService
from rental_app.config import Settings

DATABASE_URL = "postgresql://test:test@localhost:5432/test"


@pytest.fixture
def payload() -> dict[str, str]:
    return {
        "tenant_id": str(DEMO_TENANT_ID),
        "listing_id": str(DEMO_LISTING_ID),
        "start_date": "2032-03-10",
        "end_date": "2032-03-12",
        "rental_type": "daily",
    }


@pytest.fixture
def catalog() -> dict[UUID, DemoListing]:
    return dict(DEMO_LISTINGS)


@pytest.fixture
def store() -> InMemoryBookingStore:
    return InMemoryBookingStore()


@pytest.fixture
def clock() -> Mock:
    return Mock(return_value=datetime(2032, 1, 1, 3, tzinfo=UTC))


@pytest.fixture
def client(
    catalog: dict[UUID, DemoListing], store: InMemoryBookingStore, clock: Mock
) -> Iterator[TestClient]:
    service = BookingService(
        users=DemoUsers(),
        listings=DemoListings(catalog),
        store=store,
        clock=clock,
        new_id=uuid4,
        notifier=LoggingBookingNotifier(),
    )
    settings = Settings(database_url=DATABASE_URL, environment="test")
    with TestClient(create_app(settings, booking_service=service)) as api:
        yield api


def test_creates_pending_booking_and_simulates_notification(
    client: TestClient,
    payload: dict[str, str],
    logging_settings: Settings,
    capsys: pytest.CaptureFixture[str],
) -> None:
    first = client.post("/bookings", json=payload)
    second = client.post("/bookings", json=payload)

    assert first.status_code == 201
    booking = first.json()
    assert UUID(booking.pop("id")).version == 4
    assert booking == {
        "status": "PENDING",
        "start_date": "2032-03-10",
        "end_date": "2032-03-12",
        "total_price": "5001.00",
        "currency": "RUB",
        "deadline_at": "2032-01-02T09:00:00+06:00",
    }
    assert second.status_code == 409
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    notifications = [
        record for record in records if record["event"] == "booking_notification_simulated"
    ]
    assert len(notifications) == 1
    assert notifications[0]["booking_id"] == first.json()["id"]
    assert notifications[0]["request_id"] == first.headers["X-Request-Id"]
    assert not {"tenant_id", "landlord_id", "address"} & notifications[0].keys()


@pytest.mark.parametrize(
    ("start", "end", "tariff", "expected"),
    [
        pytest.param("2032-03-09", "2032-03-13", "daily", 409, id="contains-existing"),
        pytest.param("2032-03-10", "2032-03-11", "daily", 409, id="inside-existing"),
        pytest.param("2032-03-09", "2032-03-11", "daily", 409, id="overlaps-start"),
        pytest.param("2032-03-11", "2032-03-13", "monthly", 409, id="other-tariff"),
        pytest.param("2032-03-12", "2032-03-14", "daily", 201, id="starts-at-checkout"),
        pytest.param("2032-03-08", "2032-03-10", "daily", 201, id="ends-at-checkin"),
    ],
)
def test_half_open_availability(
    client: TestClient, payload: dict[str, str], start: str, end: str, tariff: str, expected: int
) -> None:
    assert client.post("/bookings", json=payload).status_code == 201
    response = client.post(
        "/bookings",
        json=payload
        | {
            "start_date": start,
            "end_date": end,
            "rental_type": tariff,
        },
    )
    assert response.status_code == expected


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("end_date", "2032-03-10", 422),
        ("end_date", "2032-03-09", 422),
        ("end_date", "2100-01-02", 422),
        ("end_date", "2032-02-31", 422),
        ("listing_id", "00000000-0000-4000-8000-000000000999", 404),
        ("tenant_id", str(DEMO_LANDLORD_ID), 403),
        ("tenant_id", "00000000-0000-4000-8000-000000000999", 401),
        ("tenant_id", "example-private-value", 401),
        ("tenant_id", None, 401),
        ("rental_type", "weekly", 422),
        ("total_price", "1.00", 422),
    ],
)
def test_rejected_request_does_not_save_or_block_dates(
    client: TestClient,
    payload: dict[str, str],
    store: InMemoryBookingStore,
    field: str,
    value: str | None,
    expected: int,
) -> None:
    invalid = payload.copy()
    if value is None:
        del invalid[field]
    else:
        invalid[field] = value
    response = client.post("/bookings", json=invalid)
    assert response.status_code == expected
    assert "example-private-value" not in response.text
    assert not store.snapshot()
    assert client.post("/bookings", json=payload).status_code == 201


@pytest.mark.parametrize("published,approved", [(False, True), (True, False)])
def test_listing_requires_publication_and_approved_version(
    client: TestClient,
    payload: dict[str, str],
    catalog: dict[UUID, DemoListing],
    published: bool,
    approved: bool,
) -> None:
    listing = catalog[DEMO_LISTING_ID]
    catalog[DEMO_LISTING_ID] = replace(
        listing,
        published=published,
        approved_version_id=listing.approved_version_id if approved else None,
    )
    assert client.post("/bookings", json=payload).status_code == 404


def test_unsupported_listing_tariff(
    client: TestClient, payload: dict[str, str], catalog: dict[UUID, DemoListing]
) -> None:
    listing = catalog[DEMO_LISTING_ID]
    catalog[DEMO_LISTING_ID] = replace(listing, tariffs={"monthly": Decimal(30000)})
    assert client.post("/bookings", json=payload).status_code == 422


@pytest.mark.parametrize(
    ("before_checkin", "status"),
    [
        (timedelta(hours=5), 201),
        (timedelta(microseconds=1), 201),
        (timedelta(0), 422),
        (timedelta(seconds=-1), 422),
    ],
)
def test_checkin_boundary(
    client: TestClient,
    payload: dict[str, str],
    store: InMemoryBookingStore,
    clock: Mock,
    before_checkin: timedelta,
    status: int,
) -> None:
    clock.return_value = datetime(2032, 3, 10, 8, tzinfo=UTC) - before_checkin
    response = client.post("/bookings", json=payload)
    assert response.status_code == status
    if status == 201:
        assert response.json()["deadline_at"] == "2032-03-10T14:00:00+06:00"
        assert store.snapshot()[0].checkout_at.isoformat() == "2032-03-12T12:00:00+06:00"
    else:
        assert not store.snapshot()


@pytest.mark.parametrize(
    ("start", "end", "total"),
    [
        pytest.param("2032-04-01", "2032-05-01", "30000.00", id="full-month"),
        pytest.param("2032-04-30", "2032-05-02", "1967.74", id="across-months"),
        pytest.param("2032-02-28", "2032-03-02", "3036.71", id="leap-february"),
        pytest.param("2033-02-20", "2033-03-10", "18352.53", id="regular-february"),
    ],
)
def test_monthly_price(
    client: TestClient,
    payload: dict[str, str],
    start: str,
    end: str,
    total: str,
) -> None:
    response = client.post(
        "/bookings",
        json=payload
        | {
            "start_date": start,
            "end_date": end,
            "rental_type": "monthly",
        },
    )
    assert response.status_code == 201
    assert response.json()["total_price"] == total


@pytest.mark.parametrize(
    ("rate", "start", "end"),
    [
        pytest.param("0.15", "2032-04-10", "2032-04-11", id="half-cent-rounds-up"),
        pytest.param("0.12", "2032-04-30", "2032-05-02", id="round-once-after-summing"),
    ],
)
def test_monthly_rounding(
    client: TestClient,
    payload: dict[str, str],
    catalog: dict[UUID, DemoListing],
    rate: str,
    start: str,
    end: str,
) -> None:
    listing = catalog[DEMO_LISTING_ID]
    catalog[DEMO_LISTING_ID] = replace(listing, tariffs={"monthly": Decimal(rate)})
    response = client.post(
        "/bookings",
        json=payload
        | {
            "start_date": start,
            "end_date": end,
            "rental_type": "monthly",
        },
    )
    assert response.status_code == 201
    assert response.json()["total_price"] == "0.01"


def test_booking_keeps_version_price_and_terms(
    client: TestClient,
    payload: dict[str, str],
    catalog: dict[UUID, DemoListing],
    store: InMemoryBookingStore,
) -> None:
    listing = catalog[DEMO_LISTING_ID]
    response = client.post("/bookings", json=payload)
    assert response.status_code == 201
    catalog[DEMO_LISTING_ID] = replace(
        listing,
        approved_version_id=uuid4(),
        tariffs={"daily": Decimal("9999.00")},
        terms="New terms",
    )
    assert client.post("/bookings", json=payload).status_code == 409
    new_response = client.post(
        "/bookings", json=payload | {"start_date": "2032-03-12", "end_date": "2032-03-13"}
    )
    assert new_response.status_code == 201
    assert new_response.json()["total_price"] == "9999.00"
    # There is no read endpoint for the snapshot in this baseline.
    saved, _ = store.snapshot()
    assert str(saved.id) == response.json()["id"]
    assert saved.listing_version_id == listing.approved_version_id
    assert saved.rental_terms.rate.amount == listing.tariffs["daily"]
    assert saved.rental_terms.terms == listing.terms
    assert saved.total_price.amount == Decimal(response.json()["total_price"])


@pytest.mark.parametrize(("same_unit", "expected"), [(True, 409), (False, 201)])
def test_calendar_is_keyed_by_availability_unit(
    client: TestClient,
    payload: dict[str, str],
    catalog: dict[UUID, DemoListing],
    same_unit: bool,
    expected: int,
) -> None:
    listing = catalog[DEMO_LISTING_ID]
    another_listing_id = UUID("00000000-0000-4000-8000-000000000102")
    other_unit_id = UUID("00000000-0000-4000-8000-000000000202")
    catalog[another_listing_id] = replace(
        listing,
        availability_unit_id=listing.availability_unit_id if same_unit else other_unit_id,
    )
    assert client.post("/bookings", json=payload).status_code == 201
    response = client.post("/bookings", json=payload | {"listing_id": str(another_listing_id)})
    assert response.status_code == expected


def test_concurrent_requests_leave_only_one_pending_booking(
    client: TestClient, payload: dict[str, str], store: InMemoryBookingStore
) -> None:
    workers = 8
    gate = Barrier(workers)

    def book(index: int) -> int:
        tariff = "daily" if index % 2 == 0 else "monthly"
        # Separate TestClient portals run the same app on separate threads.
        gate.wait(timeout=10)
        return (
            TestClient(client.app)
            .post("/bookings", json=payload | {"rental_type": tariff})
            .status_code
        )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        codes = list(pool.map(book, range(workers)))
    assert sorted(codes) == [201] + [409] * (workers - 1)
    assert len(store.snapshot()) == 1


def test_missing_iana_zone_fails_without_reserving_dates(
    client: TestClient,
    payload: dict[str, str],
    store: InMemoryBookingStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing_zone(key: str) -> None:
        raise ZoneInfoNotFoundError(key)

    monkeypatch.setattr(rules, "ZoneInfo", missing_zone)
    response = client.post("/bookings", json=payload)
    assert response.status_code == 503
    assert not store.snapshot()


def test_bookings_are_not_registered_in_production(payload: dict[str, str]) -> None:
    app = create_app(Settings(database_url=DATABASE_URL, environment="production"))
    with TestClient(app) as client:
        assert client.post("/bookings", json=payload).status_code == 404
        assert "/bookings" not in client.get("/openapi.json").json()["paths"]
        assert client.get("/health").status_code == 200


def test_booking_calendars_are_independent_across_apps(payload: dict[str, str]) -> None:
    start = datetime.now(UTC).date() + timedelta(days=3)
    payload |= {
        "start_date": start.isoformat(),
        "end_date": (start + timedelta(days=2)).isoformat(),
    }
    settings = Settings(database_url=DATABASE_URL, environment="test")
    with TestClient(create_app(settings)) as client, TestClient(create_app(settings)) as other:
        assert client.post("/bookings", json=payload).status_code == 201
        assert other.post("/bookings", json=payload).status_code == 201
        assert client.post("/bookings", json=payload).status_code == 409
        assert other.post("/bookings", json=payload).status_code == 409
