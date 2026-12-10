"""Contract and transactional communications checks on migrated PostgreSQL."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import asyncpg
from fastapi.testclient import TestClient
from httpx import Response
from test_v1_accounts import REGISTRATION, ROOT, verify_contract
from test_v1_accounts import accounts_client as accounts_client

LISTING = "00000000-0000-4000-8000-000000000101"
OWNER_ID = "00000000-0000-4000-8000-000000000002"


def test_private_communications(accounts_client: tuple[str, TestClient]) -> None:
    dsn, client = accounts_client

    async def execute(sql: str, *args: object) -> None:
        connection = await asyncpg.connect(dsn)
        try:
            await connection.execute(sql, *args)
        finally:
            await connection.close()

    def register(email: str) -> str:
        result = client.post("/v1/accounts", json={**REGISTRATION, "email": email})
        assert result.status_code == 201
        return str(result.json()["id"])

    def login(email: str) -> dict[str, str]:
        result = client.post(
            "/v1/auth/token", json={"email": email, "password": REGISTRATION["password"]}
        )
        assert result.status_code == 200
        return {"Authorization": f"Bearer {result.json()['access_token']}"}

    tenant_email = "chat-tenant@example.net"
    owner_email = "chat-owner@example.net"
    stranger_email = "chat-stranger@example.net"
    tenant_id = register(tenant_email)
    register(stranger_email)
    asyncio.run(execute((ROOT / "scripts" / "seed-lr04-demo.sql").read_text(encoding="utf-8")))
    asyncio.run(
        execute(
            """
            UPDATE accounts SET email = $3,
                password_hash = (SELECT password_hash FROM accounts WHERE email = $2)
            WHERE id = $1::uuid
            """,
            OWNER_ID,
            tenant_email,
            owner_email,
        )
    )
    tenant = login(tenant_email)
    owner = login(owner_email)
    stranger = login(stranger_email)
    assert client.get("/v1/conversations").status_code == 401
    assert client.get("/v1/notifications").status_code == 401
    assert (
        client.post("/v1/conversations", headers=owner, json={"listing_id": LISTING}).status_code
        == 409
    )

    def request_conversation() -> Response:
        return client.post("/v1/conversations", headers=tenant, json={"listing_id": LISTING})

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: request_conversation(), range(2)))
    first, replay = sorted(outcomes, key=lambda outcome: -outcome.status_code)
    assert (first.status_code, replay.status_code) == (201, 200)
    assert first.json() == replay.json()
    verify_contract("/v1/conversations", "POST", first)
    verify_contract("/v1/conversations", "POST", replay)
    thread = first.json()["id"]
    path = first.headers["Location"]
    messages = f"{path}/messages"
    assert client.get(path, headers=owner).json() == first.json()
    assert client.get(path, headers=stranger).status_code == 404
    assert client.get(messages, headers=stranger).status_code == 404
    assert client.get("/v1/conversations", headers=stranger).json()["items"] == []
    conversations = client.get("/v1/conversations", headers=tenant)
    verify_contract("/v1/conversations", "GET", conversations)
    assert [item["id"] for item in conversations.json()["items"]] == [thread]

    payload = {"client_key": str(uuid4()), "body": "Условия для учебного бронирования?"}
    assert client.post(messages, headers=stranger, json=payload).status_code == 404
    assert client.post(messages, headers=tenant, json=payload | {"body": " "}).status_code == 422

    def send_message() -> Response:
        return client.post(messages, headers=tenant, json=payload)

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: send_message(), range(2)))
    sent, resent = sorted(outcomes, key=lambda outcome: -outcome.status_code)
    assert (sent.status_code, resent.status_code) == (201, 200)
    assert sent.json() == resent.json()
    verify_contract("/v1/conversations/{id}/messages", "POST", sent, identifier=thread)
    verify_contract("/v1/conversations/{id}/messages", "POST", resent, identifier=thread)
    assert client.get(sent.headers["Location"], headers=owner).json() == sent.json()
    assert client.get(sent.headers["Location"], headers=stranger).status_code == 404
    changed = client.post(messages, headers=tenant, json=payload | {"body": "Другой текст"})
    assert changed.status_code == 422
    assert changed.json()["type"].endswith("/idempotency-payload-mismatch")

    notifications = client.get("/v1/notifications", headers=owner)
    verify_contract("/v1/notifications", "GET", notifications)
    (notice,) = notifications.json()["items"]
    assert notice["message_id"] == sent.json()["id"]
    assert notice["conversation_id"] == thread
    assert "body" not in notice
    notice_path = f"/v1/notifications/{notice['id']}"
    notification = client.get(notice_path, headers=owner)
    assert notification.json() == notice
    verify_contract("/v1/notifications/{id}", "GET", notification, identifier=notice["id"])
    assert client.get(notice_path, headers=tenant).status_code == 404
    assert client.get("/v1/notifications", headers=tenant).json()["items"] == []

    for body in ("Ответ рентье", "Ещё одно сообщение"):
        assert (
            client.post(
                messages, headers=owner, json={"client_key": str(uuid4()), "body": body}
            ).status_code
            == 201
        )
    page = client.get(messages, headers=owner, params={"limit": 1})
    verify_contract("/v1/conversations/{id}/messages", "GET", page, identifier=thread)
    cursor = page.json()["next_cursor"]
    following = client.get(messages, headers=owner, params={"cursor": cursor})
    assert [message["body"] for message in following.json()["items"]] == [
        "Ответ рентье",
        payload["body"],
    ]
    assert client.get(messages, headers=tenant, params={"cursor": cursor}).status_code == 422
    assert (
        client.get("/v1/notifications", headers=owner, params={"cursor": cursor}).status_code == 422
    )

    asyncio.run(execute("UPDATE accounts SET status='BLOCKED' WHERE id = $1", tenant_id))
    assert client.get(messages, headers=tenant).status_code == 200
    assert client.post(messages, headers=tenant, json=payload).status_code == 403
