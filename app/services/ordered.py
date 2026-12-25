import asyncio
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager


@asynccontextmanager
async def overlapped[I, T](
    items: list[I], run: Callable[[I, asyncio.Event], Coroutine[object, object, T]]
) -> AsyncIterator[AsyncIterator[tuple[int, I, T]]]:
    """Ejecuta ``run`` sobre los elementos y entrega los resultados siempre en el orden original.

    Cada elemento recibe un evento que activa cuando parece que no va a dar resultados: entonces se adelanta el
    siguiente, sin esperar a que el anterior agote su plazo. Quien consume decide igual que si fueran de uno en uno;
    al salir del contexto se cancela lo que se hubiera adelantado y ya no haga falta.
    """
    tasks: list[asyncio.Task[T]] = []
    # start[i] se activa si la variante anterior va para vacía o si quien consume ya ha pasado a la i.
    start = [asyncio.Event() for _ in range(len(items) + 1)]
    launched = [asyncio.Event() for _ in items]

    async def launch() -> None:
        for position, item in enumerate(items):
            await start[position].wait()
            task = asyncio.create_task(run(item, start[position + 1]))
            tasks.append(task)
            launched[position].set()

    async def results() -> AsyncIterator[tuple[int, I, T]]:
        for position, item in enumerate(items):
            start[position].set()
            await launched[position].wait()
            yield position + 1, item, await tasks[position]

    launcher = asyncio.create_task(launch())
    try:
        yield results()
    finally:
        launcher.cancel()
        for task in tasks:
            task.cancel()
        await asyncio.gather(launcher, *tasks, return_exceptions=True)
