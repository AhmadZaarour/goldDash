from app.core.config import settings
from app.core.redis import redis
from app.core.security import create_refresh_token


def _session_key(token: str) -> str:
    return f"auth:refresh:{token}"


def _refresh_lifetime_seconds() -> int:
    return settings.refresh_token_expire_days * 24 * 60 * 60


async def create_refresh_session(
    user_id: int,
) -> str:
    token = create_refresh_token()

    await redis.set(
        _session_key(token),
        str(user_id),
        ex=_refresh_lifetime_seconds(),
    )

    return token


async def revoke_refresh_session(
    token: str,
) -> None:
    await redis.delete(
        _session_key(token),
    )


async def get_refresh_user_id(token: str) -> int | None:
    user_id = await redis.get(_session_key(token))
    return int(user_id) if user_id is not None else None


async def rotate_refresh_session(token: str, user_id: int) -> str | None:
    """Replace an active refresh token once, after its account has been validated."""
    replacement = create_refresh_token()
    rotated = await redis.eval(
        """
        if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
        if not redis.call('SET', KEYS[2], ARGV[1], 'EX', ARGV[2], 'NX') then return 0 end
        redis.call('DEL', KEYS[1])
        return 1
        """,
        2,
        _session_key(token),
        _session_key(replacement),
        str(user_id),
        _refresh_lifetime_seconds(),
    )
    return replacement if rotated else None
