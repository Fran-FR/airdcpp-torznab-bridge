import asyncio
import time
from collections import OrderedDict
from collections.abc import Callable, Coroutine


class AsyncTTLCache[T]:
    def __init__(self, ttl: int, negative_ttl: int, max_size: int):
        self.ttl = ttl
        self.negative_ttl = negative_ttl
        self.max_size = max_size
        self._values: OrderedDict[str, tuple[float, T]] = OrderedDict()
        self._inflight: dict[str, asyncio.Task[T]] = {}
        self._lock = asyncio.Lock()

    async def start(self, key: str, factory: Callable[[], Coroutine[object, object, T]]) -> asyncio.Task[T]:
        """Devuelve la tarea que produce el valor: en curso, nueva o ya resuelta desde la caché.

        La tarea no depende de quien la pide: aunque el cliente corte la conexión, termina y guarda su resultado.
        """
        async with self._lock:
            entry = self._values.get(key)
            if entry and entry[0] > time.monotonic():
                self._values.move_to_end(key)
                return asyncio.create_task(self._resolved(entry[1]))
            self._values.pop(key, None)
            task = self._inflight.get(key)
            if task is None:
                task = asyncio.create_task(self._produce(key, factory))
                self._inflight[key] = task
                task.add_done_callback(self._retrieve_exception)
            return task

    async def get_or_create(self, key: str, factory: Callable[[], Coroutine[object, object, T]]) -> T:
        return await asyncio.shield(await self.start(key, factory))

    async def get_or_partial(
        self,
        key: str,
        factory: Callable[[], Coroutine[object, object, T]],
        deadline: float,
        partial: Callable[[], Coroutine[object, object, T]],
    ) -> T:
        """Como ``get_or_create``, pero si se cumple ``deadline`` responde con lo reunido hasta ese momento.

        El trabajo sigue hasta el final y solo su resultado completo entra en la caché; el parcial, nunca.
        """
        task = await self.start(key, factory)
        done, _ = await asyncio.wait({task}, timeout=max(0.0, deadline - time.monotonic()))
        return task.result() if done else await partial()

    async def _produce(self, key: str, factory: Callable[[], Coroutine[object, object, T]]) -> T:
        try:
            value = await factory()
            ttl = self.negative_ttl if not value else self.ttl
            if ttl:
                self._values[key] = (time.monotonic() + ttl, value)
                self._values.move_to_end(key)
                while len(self._values) > self.max_size:
                    self._values.popitem(last=False)
            return value
        finally:
            self._inflight.pop(key, None)

    @staticmethod
    async def _resolved(value: T) -> T:
        return value

    @staticmethod
    def _retrieve_exception(task: asyncio.Task[T]) -> None:
        if not task.cancelled():
            task.exception()

    async def clear(self) -> None:
        async with self._lock:
            self._values.clear()

    async def aclose(self) -> None:
        tasks = list(self._inflight.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
