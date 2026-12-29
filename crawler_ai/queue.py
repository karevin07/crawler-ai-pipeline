"""arq Redis pool used by the API to enqueue background jobs."""

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings

from crawler_ai.config import get_settings

_pool: ArqRedis | None = None


def redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(get_settings().redis_url)


async def get_arq_pool() -> ArqRedis:
    global _pool
    if _pool is None:
        _pool = await create_pool(redis_settings())
    return _pool


async def close_arq_pool() -> None:
    global _pool
    if _pool is not None:
        close = getattr(_pool, "aclose", None) or _pool.close
        await close()
        _pool = None
