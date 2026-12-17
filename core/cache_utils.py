import logging

from django.core.cache import cache

logger = logging.getLogger(__name__)

SOLAR_SCHEMA_VERSION_KEY = "solar_meta_version"


def safe_cache_get(key: str, default=None):
    """Read from Django cache gracefully without breaking requests if cache backend is unavailable."""
    try:
        val = cache.get(key)
        return default if val is None else val
    except Exception as exc:
        logger.debug("Cache get skipped for %s: %s", key, exc)
        return default


def safe_cache_set(key: str, value, timeout: int = 120) -> bool:
    """Write to Django cache gracefully without raising backend connection errors."""
    if not timeout or timeout <= 0:
        return False
    try:
        cache.set(key, value, timeout=timeout)
        return True
    except Exception as exc:
        logger.debug("Cache set skipped for %s: %s", key, exc)
        return False


def safe_cache_delete(key: str) -> None:
    """Delete a cache key safely."""
    try:
        cache.delete(key)
    except Exception as exc:
        logger.debug("Cache delete skipped for %s: %s", key, exc)


def get_solar_meta_version() -> int:
    """Return a version counter used to cleanly invalidate cached Solar metadata keys."""
    ver = safe_cache_get(SOLAR_SCHEMA_VERSION_KEY, default=None)
    if ver is None:
        ver = 1
        safe_cache_set(SOLAR_SCHEMA_VERSION_KEY, ver, timeout=86400)
    return int(ver)


def invalidate_solar_metadata_cache() -> None:
    """Bump the Solar metadata cache version after data uploads or table modifications."""
    try:
        new_ver = cache.incr(SOLAR_SCHEMA_VERSION_KEY)
    except Exception:
        current = safe_cache_get(SOLAR_SCHEMA_VERSION_KEY, default=1)
        new_ver = int(current) + 1
        safe_cache_set(SOLAR_SCHEMA_VERSION_KEY, new_ver, timeout=86400)
