import asyncio

from app.services.cache import AsyncTTLCache


async def test_cache_coalesces_inflight_requests():
    cache = AsyncTTLCache[list[int]](60, 1, 10)
    calls = 0

    async def factory():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        return [1]

    assert await asyncio.gather(*(cache.get_or_create("same", factory) for _ in range(5))) == [[1]] * 5
    assert calls == 1


async def test_value_is_stored_even_if_nobody_waits_for_it():
    cache = AsyncTTLCache[list[int]](60, 60, 10)
    calls = 0

    async def factory():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.02)
        return [calls]

    waiter = asyncio.create_task(cache.get_or_create("same", factory))
    await asyncio.sleep(0.005)
    waiter.cancel()
    await asyncio.gather(waiter, return_exceptions=True)
    await asyncio.sleep(0.03)
    assert await cache.get_or_create("same", factory) == [1]


async def test_failed_value_is_not_stored():
    cache = AsyncTTLCache[list[int]](60, 60, 10)
    calls = 0

    async def factory():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("hub")
        return [calls]

    try:
        await cache.get_or_create("same", factory)
    except RuntimeError:
        pass
    assert await cache.get_or_create("same", factory) == [2]
