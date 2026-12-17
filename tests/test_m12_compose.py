"""M12 journeys using real PostgreSQL, RabbitMQ, Valkey and Mailpit."""

import json
import os
import re
import subprocess
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from secrets import token_urlsafe
from uuid import uuid4

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
LISTING = "00000000-0000-4000-8000-000000000101"
QUEUE = "booking.notifications.v1"


def eventually[T](read: Callable[[], T], ready: Callable[[T], bool], seconds: int = 60) -> T:
    deadline = time.monotonic() + seconds
    while True:
        result = read()
        if ready(result):
            return result
        if time.monotonic() >= deadline:
            pytest.fail("Timed out waiting for durable state")
        time.sleep(0.5)


def wait_for_management(client: httpx.Client) -> None:
    # An Erlang ping may succeed before HTTP management and durable queues recover.
    def queue_status() -> int:
        try:
            return client.get(f"/api/queues/%2F/{QUEUE}.dlq").status_code
        except httpx.TransportError:
            return 0

    eventually(queue_status, lambda status: status == 200, seconds=45)


@pytest.mark.e2e
@pytest.mark.parametrize("profile", ["smoke", "nfr02", "catalog"])
def test_m12_durable_notifications(tmp_path: Path, profile: str) -> None:
    long_outage = profile == "nfr02"
    if os.getenv("RUN_M12_COMPOSE") != "1":
        pytest.skip("Set RUN_M12_COMPOSE=1 for an isolated real Compose project")
    project = f"rental-m12-test-{uuid4().hex[:8]}"
    override = tmp_path / "compose.override.yaml"
    image = os.getenv("LR06_TEST_IMAGE")
    services = 'services:\n  api:\n    ports: !override ["127.0.0.1::8080"]\n'
    if image:
        assert re.fullmatch(r"ghcr\.io/xannyy062/rental-app:sha-[0-9a-f]{40}", image)
        services += (
            f"    image: {image}\n    build: !reset null\n"
            "    pull_policy: never\n    volumes: !reset []\n"
            f"  worker:\n    image: {image}\n    build: !reset null\n    pull_policy: never\n"
        )
    override.write_text(services, encoding="utf-8")
    if long_outage and os.getenv("RUN_M12_NFR02") != "1":
        pytest.skip("Set RUN_M12_NFR02=1 for the real ten-minute SMTP outage")
    env = {**os.environ, "JWT_SIGNING_SECRET": token_urlsafe(48)}
    env.pop("SMTP_MAX_ATTEMPTS", None)
    if not long_outage:
        env["SMTP_MAX_ATTEMPTS"] = "4"

    def compose(*args: str, stdin: str | None = None) -> str:
        result = subprocess.run(
            [
                "docker",
                "compose",
                "-p",
                project,
                "-f",
                "compose.v1.yaml",
                "-f",
                str(override),
                *args,
            ],
            cwd=ROOT,
            env=env,
            input=stdin,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=300,
            check=False,
        )
        assert result.returncode == 0, f"Compose {args[:2]} failed: {result.stderr[-1200:]}"
        return result.stdout.strip()

    def sql(statement: str) -> str:
        return compose(
            "exec",
            "-T",
            "db",
            "psql",
            "-XAt",
            "-U",
            "rental",
            "-d",
            "rental_lr04_v1",
            "-v",
            "ON_ERROR_STOP=1",
            "-c",
            statement,
        )

    def url(service: str, port: str) -> str:
        address = compose("port", service, port)
        assert address.startswith("127.0.0.1:")
        return f"http://{address}"

    try:
        compose("up", "-d", "--wait", "db")
        if not image:
            compose("build", "api", "worker")
        compose("run", "-T", "--rm", "--no-deps", "api", "alembic", "upgrade", "head")
        assert sql("SELECT version_num FROM alembic_version") == "0022"
        for seed in ("seed-lr04-demo.sql", "seed-lr04-v1-catalog.sql"):
            compose(
                "exec",
                "-T",
                "db",
                "psql",
                "-X",
                "-U",
                "rental",
                "-d",
                "rental_lr04_v1",
                "-v",
                "ON_ERROR_STOP=1",
                stdin=(ROOT / "scripts" / seed).read_text(encoding="utf-8"),
            )
        # Broker and SMTP are absent when the API and worker start.
        compose("up", "-d", "--wait", "api", "worker")
        password_match = re.search(
            r"Temporary synthetic demo password: ([A-Za-z0-9_-]+)",
            compose("exec", "-T", "api", "python", "-m", "rental_app.demo_seed"),
        )
        assert password_match is not None
        with httpx.Client(base_url=url("api", "8080"), trust_env=False, timeout=15) as api:

            def login(role: str) -> dict[str, str]:
                result = api.post(
                    "/v1/auth/token",
                    json={"email": f"{role}@example.net", "password": password_match[1]},
                )
                assert result.status_code == 200
                return {"Authorization": f"Bearer {result.json()['access_token']}"}

            tenant, owner, moderator = login("tenant"), login("landlord"), login("moderator")

            def book(offset: int) -> str:
                start = datetime.now(UTC).date() + timedelta(days=offset)
                response = api.post(
                    "/v1/bookings",
                    headers={**tenant, "Idempotency-Key": str(uuid4())},
                    json={
                        "listing_id": LISTING,
                        "rental_type": "daily",
                        "start_date": start.isoformat(),
                        "end_date": (start + timedelta(days=2)).isoformat(),
                    },
                )
                assert response.status_code == 201
                return response.headers["Location"]

            assert api.get("/health").status_code == 200
            if image:
                version = api.get("/version")
                assert (
                    version.status_code == 200
                    and version.json()["version"] == image.rsplit(":", 1)[1]
                )
            if profile == "catalog":
                compose("up", "-d", "--wait", "rabbitmq", "valkey")
                version = "00000000-0000-4000-8000-000000000301"
                key = f"rental:public-tariffs:v1:{LISTING}:{version}"

                def redis(*args: str) -> str:
                    return compose("exec", "-T", "valkey", "valkey-cli", *args)

                page = api.get("/v1/listings")
                assert page.status_code == 200
                assert any(item["id"] == LISTING for item in page.json()["items"])
                # Keep the real key alive long enough to distinguish deletion from TTL.
                assert redis("EXPIRE", key, "120") == "1"
                response = api.post(
                    f"/v1/listings/{LISTING}/visibility",
                    headers=owner,
                    json={"action": "hide", "reason": "Synthetic catalog test"},
                )
                assert response.status_code == 200 and response.json()["visibility"] == "HIDDEN"
                eventually(
                    lambda: sql(
                        "SELECT count(*) FROM catalog_cache_outbox WHERE published_at IS NOT NULL"
                    ),
                    lambda value: value == "1",
                    seconds=20,
                )
                eventually(lambda: redis("EXISTS", key), lambda value: value == "0", seconds=20)
                assert api.get(f"/v1/listings/{LISTING}").status_code == 404
                return
            if long_outage:
                compose("up", "-d", "--wait", "rabbitmq", "mailpit")
                compose("stop", "mailpit")
                outage_started = time.monotonic()
                for i in range(10):
                    booking = book(7 + 3 * i)
                    assert api.post(f"{booking}/confirmation", headers=owner).status_code == 201
                    response = api.post(
                        f"{booking}/cancellation",
                        headers=owner,
                        json={"reason": "Synthetic NFR-02 test"},
                    )
                    assert response.status_code == 201
                eventually(
                    lambda: sql(
                        "SELECT count(*) FROM booking_mail_deliveries WHERE status='PENDING'"
                    ),
                    lambda count: count == "20",
                )
                time.sleep(max(0, 600 - (time.monotonic() - outage_started)))
                outage_seconds = time.monotonic() - outage_started
                assert int(sql("SELECT max(attempts) FROM booking_mail_deliveries")) > 0
                assert (
                    sql("SELECT count(*) FROM outbox_events WHERE published_at IS NOT NULL") == "20"
                )
                assert (
                    sql("SELECT count(*) FROM in_app_notifications WHERE event_id IS NOT NULL")
                    == "20"
                )
                assert (
                    sql("SELECT count(*) FROM booking_mail_deliveries WHERE status='PENDING'")
                    == "20"
                )
                restore_started = time.monotonic()
                compose("up", "-d", "--wait", "mailpit")
                eventually(
                    lambda: sql("SELECT count(*) FROM booking_mail_deliveries WHERE status='DONE'"),
                    lambda count: count == "20",
                    seconds=90,
                )
                with httpx.Client(
                    base_url=url("mailpit", "8025"), trust_env=False, timeout=10
                ) as mailbox:
                    response = mailbox.get("/api/v1/messages")
                    response.raise_for_status()
                    assert response.json()["total"] == 20
                restored_in = time.monotonic() - restore_started
                assert sql("SELECT count(*) FROM booking_mail_deliveries") == "20"
                print(
                    f"NFR-02: {outage_seconds:.1f} s without SMTP; 20 transitions; "
                    f"20 distinct delivery rows and 20 messages after {restored_in:.1f} s"
                )
                return
            first = book(7)
            assert api.post(f"{first}/confirmation", headers=owner).status_code == 201
            eventually(
                lambda: api.get(f"{first}/contract", headers=tenant).json()["initial"]["status"],
                lambda status: status == "READY",
            )
            assert (
                api.post(
                    f"{first}/cancellation",
                    headers=owner,
                    json={"reason": "Synthetic review reason"},
                ).status_code
                == 201
            )
            assert sql("SELECT count(*) FROM outbox_events WHERE published_at IS NULL") == "2"
            # Model recovery of a relay that died holding the lease.
            compose("stop", "worker")
            sql("""
                UPDATE outbox_events SET lease_token=gen_random_uuid(),
                    lease_until=clock_timestamp()-interval '1 second'
                WHERE published_at IS NULL
                """)
            compose("up", "-d", "--wait", "rabbitmq", "worker")
            eventually(
                lambda: sql("SELECT count(*) FROM outbox_events WHERE published_at IS NOT NULL"),
                lambda count: count == "2",
            )
            eventually(
                lambda: sql("SELECT count(*) FROM booking_mail_deliveries WHERE attempts > 0"),
                lambda count: count == "2",
            )
            assert (
                sql("SELECT count(*) FROM in_app_notifications WHERE event_id IS NOT NULL") == "2"
            )
            notices = api.get("/v1/notifications", headers=tenant)
            assert notices.status_code == 200
            assert {item["kind"] for item in notices.json()["items"]} == {
                "BOOKING_CONFIRMED",
                "BOOKING_WITHDRAWN",
            }
            # SMTP is still absent. Recover an expired delivery lease before starting Mailpit.
            compose("stop", "worker")
            sql("""
                UPDATE booking_mail_deliveries SET lease_token=gen_random_uuid(),
                    lease_until=clock_timestamp()-interval '1 second'
                WHERE status='PENDING'
                """)
            compose("up", "-d", "--wait", "mailpit", "worker")
            eventually(
                lambda: sql("SELECT count(*) FROM booking_mail_deliveries WHERE status='DONE'"),
                lambda count: count == "2",
            )
            mail = url("mailpit", "8025")
            with httpx.Client(base_url=mail, trust_env=False, timeout=10) as mailbox:
                messages = eventually(
                    lambda: mailbox.get("/api/v1/messages").json()["messages"],
                    lambda items: len(items) == 2,
                )
                assert any(
                    "Synthetic review reason"
                    in mailbox.get(f"/api/v1/message/{m['ID']}").json()["Text"]
                    for m in messages
                )

                rabbit = url("rabbitmq", "15672")
                with httpx.Client(
                    base_url=rabbit, auth=("rental", "rental_demo"), trust_env=False, timeout=10
                ) as management:
                    wait_for_management(management)
                    event = json.loads(
                        sql("""
                        SELECT jsonb_build_object('schema_version',1,'event_id',id,
                            'event_type',event_type,'occurred_at',occurred_at,
                            'booking_id',aggregate_id,'listing_id',listing_id,
                            'availability_unit_id',availability_unit_id)
                        FROM outbox_events WHERE event_type='BookingConfirmed'
                        """)
                    )

                    def publish(body: str, key: str, identifier: str) -> None:
                        reply = management.post(
                            "/api/exchanges/%2F/booking.events/publish",
                            json={
                                "properties": {"message_id": identifier, "delivery_mode": 2},
                                "routing_key": key,
                                "payload": body,
                                "payload_encoding": "string",
                            },
                        )
                        assert reply.status_code == 200 and reply.json()["routed"]

                    publish(json.dumps(event), "booking.confirmed", event["event_id"])
                    publish("malformed PRIVATE_SENTINEL", "booking.withdrawn", str(uuid4()))

                    def dlq() -> list[dict[str, object]]:
                        reply = management.post(
                            f"/api/queues/%2F/{QUEUE}.dlq/get",
                            json={
                                "count": 20,
                                "ackmode": "ack_requeue_true",
                                "encoding": "auto",
                                "truncate": 10000,
                            },
                        )
                        assert reply.status_code == 200
                        return reply.json()

                    malformed = eventually(dlq, lambda items: len(items) == 1)
                    assert "INVALID_OR_UNKNOWN_EVENT" in str(malformed[0]["payload"])
                    assert "PRIVATE_SENTINEL" not in str(malformed[0]["payload"])
                    assert sql("SELECT count(*) FROM booking_mail_deliveries") == "2"
                    assert (
                        sql("SELECT count(*) FROM in_app_notifications WHERE event_id IS NOT NULL")
                        == "2"
                    )
                    assert len(mailbox.get("/api/v1/messages").json()["messages"]) == 2

                    # A moderator cancels an active deal for both participants.
                    moderated = book(17)
                    complaint = api.post(
                        "/v1/complaints",
                        headers=tenant,
                        json={
                            "target_type": "booking",
                            "target_id": moderated.rsplit("/", 1)[1],
                            "reason": "Synthetic complaint",
                        },
                    )
                    assert complaint.status_code == 201
                    decided = api.post(
                        complaint.headers["Location"] + "/decision",
                        headers=moderator,
                        json={"action": "CANCEL_BOOKING", "reason": "Synthetic moderator reason"},
                    )
                    assert decided.status_code == 201
                    assert api.get(moderated, headers=tenant).json()["status"] == "CANCELLED"
                    eventually(
                        lambda: sql(
                            "SELECT count(*) FROM booking_mail_deliveries WHERE status='DONE'"
                        ),
                        lambda count: count == "4",
                    )
                    moderator_messages = eventually(
                        lambda: mailbox.get("/api/v1/messages").json()["messages"],
                        lambda items: len(items) == 4,
                    )
                    assert (
                        sum(
                            "Synthetic moderator reason"
                            in mailbox.get(f"/api/v1/message/{m['ID']}").json()["Text"]
                            for m in moderator_messages
                        )
                        == 2
                    )

                    # Withdraw a second booking while SMTP remains unavailable.
                    compose("stop", "mailpit")
                    second = book(12)
                    assert api.post(f"{second}/cancellation", headers=tenant).status_code == 201
                    eventually(
                        lambda: sql("""
                            SELECT count(*) FROM booking_mail_deliveries
                            WHERE status='DEAD' AND attempts=4 AND dlq_published_at IS NOT NULL
                            """),
                        lambda count: count == "1",
                        seconds=90,
                    )
                    failures = eventually(dlq, lambda items: len(items) == 2)
                    terminal = [
                        json.loads(str(item["payload"]))
                        for item in failures
                        if "SMTP_DELIVERY_FAILED" in str(item["payload"])
                    ]
                    assert terminal[0]["attempts"] == 4
                    assert terminal[0]["event_type"] == "BookingWithdrawn"
                    assert (
                        sql("SELECT count(*) FROM in_app_notifications WHERE event_id IS NOT NULL")
                        == "5"
                    )
                    # A new RabbitMQ container must use the original node data from its volume.
                    broker_id = compose("ps", "-q", "rabbitmq")
                    compose("up", "-d", "--wait", "--force-recreate", "rabbitmq")
                    assert compose("ps", "-q", "rabbitmq") != broker_id
                    with httpx.Client(
                        base_url=url("rabbitmq", "15672"),
                        auth=("rental", "rental_demo"),
                        trust_env=False,
                        timeout=10,
                    ) as restored:
                        wait_for_management(restored)
                        saved_dlq = restored.post(
                            f"/api/queues/%2F/{QUEUE}.dlq/get",
                            json={
                                "count": 20,
                                "ackmode": "ack_requeue_true",
                                "encoding": "auto",
                                "truncate": 10000,
                            },
                        )
                        assert saved_dlq.status_code == 200
                        assert sorted(item["payload"] for item in saved_dlq.json()) == sorted(
                            item["payload"] for item in failures
                        )
                    print("M12 passed: broker/SMTP recovery, leases, duplicates and durable DLQ")
    finally:
        compose("down", "--volumes")
