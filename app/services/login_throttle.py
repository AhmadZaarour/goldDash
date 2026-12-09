"""Shared limits for password attempts across API workers."""

from hashlib import sha256

from fastapi import HTTPException
from redis.exceptions import RedisError

from app.core.redis import redis

SOURCE_LIMIT = 120
SOURCE_WINDOW_SECONDS = 60
ACCOUNT_LIMIT = 10
ACCOUNT_WINDOW_SECONDS = 300


async def reserve_attempt(key: str, limit: int, window: int) -> None:
    try:
        async with redis.pipeline() as pipeline:
            pipeline.incr(key)
            pipeline.expire(key, window, nx=True)
            pipeline.ttl(key)
            attempts, _, remaining = await pipeline.execute()
    except RedisError as error:
        raise HTTPException(503, "Sign-in is temporarily unavailable") from error
    if attempts > limit:
        raise HTTPException(
            429,
            "Too many sign-in attempts. Try again later.",
            headers={"Retry-After": str(max(1, remaining))},
        )


async def limit_source(address: str) -> None:
    fingerprint = sha256(address.encode()).hexdigest()
    await reserve_attempt(f"auth:login:source:{fingerprint}", SOURCE_LIMIT, SOURCE_WINDOW_SECONDS)


async def limit_account(user_id: int) -> None:
    await reserve_attempt(f"auth:login:account:{user_id}", ACCOUNT_LIMIT, ACCOUNT_WINDOW_SECONDS)


async def clear_account_attempts(user_id: int) -> None:
    try:
        await redis.delete(f"auth:login:account:{user_id}")
    except RedisError as error:
        raise HTTPException(503, "Sign-in is temporarily unavailable") from error
