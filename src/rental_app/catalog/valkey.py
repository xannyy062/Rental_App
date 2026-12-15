"""Valkey adapter: only the public tariff projection of a listing version."""

from asyncio import timeout
from collections.abc import Mapping, Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

from rental_app.catalog.ports import CardVersion


class _Tariff(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["daily", "monthly"]
    rate: str
    currency: Literal["RUB"]


TARIFFS = TypeAdapter(list[_Tariff])
CACHE_TIMEOUT_SECONDS = 0.05


def _key(card: CardVersion) -> str:
    listing, version = card
    return f"rental:public-tariffs:v1:{listing}:{version}"


class ValkeyTariffCache:
    def __init__(self, url: str, ttl_seconds: int) -> None:
        self.ttl_seconds = ttl_seconds
        self.client: Redis = Redis.from_url(
            url,
            decode_responses=False,
            socket_timeout=CACHE_TIMEOUT_SECONDS,
            socket_connect_timeout=CACHE_TIMEOUT_SECONDS,
            retry=Retry(NoBackoff(), retries=0),
        )

    async def close(self) -> None:
        await self.client.aclose()

    async def get_many(self, cards: Sequence[CardVersion]) -> dict[CardVersion, str] | None:
        if not cards:
            return {}
        try:
            async with timeout(CACHE_TIMEOUT_SECONDS):
                values = await self.client.mget([_key(card) for card in cards])
        except (RedisError, OSError):
            return None
        found = {}
        for card, value in zip(cards, values, strict=True):
            if not isinstance(value, bytes):
                continue
            try:
                payload = value.decode("utf-8")
                TARIFFS.validate_json(payload, strict=True)
            except (UnicodeDecodeError, ValidationError):
                continue
            found[card] = payload
        return found

    async def put_many(self, entries: Mapping[CardVersion, str]) -> None:
        if not entries:
            return
        try:
            async with (
                timeout(CACHE_TIMEOUT_SECONDS),
                self.client.pipeline(transaction=False) as pipeline,
            ):
                for card, value in entries.items():
                    pipeline.set(_key(card), value, ex=self.ttl_seconds)
                await pipeline.execute()
        except (RedisError, OSError):
            pass

    async def invalidate(self, cards: Sequence[CardVersion]) -> bool:
        if not cards:
            return True
        try:
            async with timeout(CACHE_TIMEOUT_SECONDS):
                await self.client.delete(*(_key(card) for card in cards))
        except (RedisError, OSError):
            return False
        return True
