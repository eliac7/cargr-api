import asyncio

from cargr.cache import AsyncTTLCache
from cargr.config import Settings
from cargr.service import CarGrService

from .conftest import FixtureClient, load_fixture


def test_service_caches_search_and_normalizes_alias_keys():
    client = FixtureClient()
    service = CarGrService(settings=Settings(warm_on_startup=False), client=client)

    async def run():
        first = await service.search("cars", [("price_from", "5000")], page=1)
        second = await service.search("cars", [("price-from", "5000")], page=1)
        return first, second

    first, second = asyncio.run(run())
    assert first == second
    search_calls = [c for c in client.calls if c[0] == "search"]
    assert len(search_calls) == 1


def test_service_clamps_no_filters_and_refresh_invalidates_filters():
    client = FixtureClient()
    service = CarGrService(settings=Settings(warm_on_startup=False), client=client)

    async def run():
        await service.get_filters("cars")
        await service.get_filters("cars")
        await service.get_filters("cars", refresh=True)
        return client.calls

    calls = asyncio.run(run())
    facet_calls = [c for c in calls if c[0] == "facets"]
    assert len(facet_calls) == 2


def test_service_maps_detail_and_not_found():
    from cargr.exceptions import CarGrNotFoundError

    client = FixtureClient()
    service = CarGrService(settings=Settings(warm_on_startup=False), client=client)

    async def run():
        detail = await service.get_listing(52698153)
        try:
            await service.get_listing(999999999999)
        except CarGrNotFoundError:
            return detail, True
        return detail, False

    detail, not_found = asyncio.run(run())
    assert detail.id == 52698153
    assert not_found is True


def test_ttl_cache_stale_on_error():
    now = [0.0]
    cache = AsyncTTLCache(maxsize=2, clock=lambda: now[0])
    attempts = []

    async def run():
        async def good():
            attempts.append("good")
            return {"value": 1}

        value1 = await cache.get_or_fetch("k", 10, good)
        assert value1 == {"value": 1}
        now[0] = 11

        async def bad():
            attempts.append("bad")
            raise RuntimeError("upstream down")

        stale = await cache.get_or_fetch("k", 10, bad, stale_on_error=True)
        assert stale == {"value": 1}
        return True

    assert asyncio.run(run()) is True
    assert attempts == ["good", "bad"]


def test_ttl_cache_eviction_and_invalidation():
    now = [0.0]
    cache = AsyncTTLCache(maxsize=2, clock=lambda: now[0])

    async def run():
        await cache.get_or_fetch("a", 10, lambda: _value(1))
        await cache.get_or_fetch("b", 10, lambda: _value(2))
        await cache.get_or_fetch("c", 10, lambda: _value(3))
        await cache.invalidate_prefix("b")
        # 'a' was evicted by maxsize, 'b' invalidated, only 'c' remains cached.
        calls = []

        async def fetch():
            calls.append(1)
            return 99

        result = await cache.get_or_fetch("a", 10, fetch)
        assert result == 99 and len(calls) == 1
        return True

    assert asyncio.run(run()) is True


async def _value(v):
    return v
