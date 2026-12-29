# Este fork: qué cambia y cómo se mantiene

Versión propia de [Antaneyes/airdcpp-torznab-bridge](https://github.com/Antaneyes/airdcpp-torznab-bridge). **Lectura obligatoria antes de cambiar el código, y se actualiza en la misma PR que el cambio.**

Repositorio público: aquí no van nombres de equipos, rutas, direcciones, credenciales ni nada de la instalación donde se usa.

## Ramas

| Rama | Para qué |
|---|---|
| **`homelab-v2.2`** | **La buena.** v2.2.1 original más los cambios de abajo. De ella salen las ramas nuevas, a ella van las PR y con ella se construye la imagen |
| `homelab-v2.1`, `homelab` | Antiguas, sobre la v2.1.0 y la v2.0.1. No se tocan |
| `master` | Rama por defecto de GitHub. No lleva nuestros cambios y va por detrás del original |
| `feature/*`, `fix/*` | Una por cambio, ya fusionadas. `fix/identity-gaps-2.2.1` corta la búsqueda por tiempo (`SEARCH_TIME_BUDGET`): **no proponerla ni publicarla**, esa idea se descartó |

## Qué cambia respecto a la v2.2.1

Imágenes: `ghcr.io/fran-fr/airdcpp-torznab-bridge:homelab-<commit completo>`. Todas responden «2.2.1» en `/health/live`: la imagen se distingue por su etiqueta y su huella.

| Imagen | PR | Cambio |
|---|---|---|
| `0a91d7e` | | Identidad: año sin paréntesis en series, títulos a medias (`CSI` por `CSI: Miami`), películas sin año, etiquetas de identificador entre paréntesis |
| `a19c5ef` | | Búsquedas siempre completas aunque el cliente corte, prioridad alta en el hub, hasta tres solapadas y caché más larga. Añade `SEARCH_RESPONSE_DEADLINE` y `AIRDCPP_MAX_ACTIVE_SEARCHES` |
| `24c1916` | [3](https://github.com/Fran-FR/airdcpp-torznab-bridge/pull/3) | Discos en carpetas «AÑO - Álbum Artista» |
| `95dbd21` | [4](https://github.com/Fran-FR/airdcpp-torznab-bridge/pull/4) | Discos que se llaman como el grupo: hace falta algo más que el título |
| `ab68c9b` | [5](https://github.com/Fran-FR/airdcpp-torznab-bridge/pull/5) | Sencillos del artista ofrecidos como el disco que se llama como él |
| `68637af` | [6](https://github.com/Fran-FR/airdcpp-torznab-bridge/pull/6) | Fecha completa delante del nombre de la carpeta |
| `5bc9ab5` | [7](https://github.com/Fran-FR/airdcpp-torznab-bridge/pull/7) | Otra película del mismo año cuyo título es el principio del pedido, comprobado en TMDB |
| `7358f57` | [8](https://github.com/Fran-FR/airdcpp-torznab-bridge/pull/8) | Episodios y temporadas ofrecidos como película |
| `cbeabec` | [10](https://github.com/Fran-FR/airdcpp-torznab-bridge/pull/10) | `T2 Trainspotting` se acepta, `Death Note 1` no pasa por la segunda y se descarta otra película con el mismo título y año si se compartió antes del estreno digital |
| la siguiente | [11](https://github.com/Fran-FR/airdcpp-torznab-bridge/pull/11) | La regla de la fecha se aplica aunque la carpeta lleve el identificador pedido (la 10 no llegaba a descartar la copia real), y el registro enseña el nombre original, la carpeta y la fecha de las películas aceptadas |

El detalle de cada uno está en «Unreleased» del [CHANGELOG](../../CHANGELOG.md).

Lo que hubo antes sobre la v2.1.0 (PR [1](https://github.com/Fran-FR/airdcpp-torznab-bridge/pull/1) y [2](https://github.com/Fran-FR/airdcpp-torznab-bridge/pull/2)) lo cubre ya el original desde la v2.2.0, junto con el parche `0a91d7e`.

## Reglas que no se rompen

- **No limitar AirDC++**: ningún cambio recorta títulos, tiempo de búsqueda, resultados ni prioridad para responder antes.
- **Un resultado equivocado sale caro.** Se entrega con el identificador pedido, y Radarr no nota el error hasta importar. Ante la duda en una búsqueda automática, se descarta; el motivo queda en el registro.
- **Una descarga terminada se anuncia como `pausedUP`** con el ratio alcanzado (`COMPLETED_SEEDING=false`). Con `uploading`, las aplicaciones copian en vez de mover.
- **Los mensajes del registro los leen guiones de medida**: «Variante», `raw=`, «Respuesta a los» y «squeda en cola». Si cambian de texto o de nivel, avisar.
- **El formato de la base de datos** (`SCHEMA_VERSION`, 7) no ha cambiado desde la v2.0.1, y por eso volver atrás es solo cambiar de imagen. Si cambia, decirlo aquí y en la PR.

## Cómo se hace un cambio

1. Rama `fix/…` desde `homelab-v2.2`, con una prueba que falle antes del arreglo.
2. En local: `ruff check .`, `pyright` y `pytest --cov=app --cov-fail-under=85`.
3. En la misma PR: este documento, el CHANGELOG y, si hay una variable nueva, `.env.example` y la tabla del README (lo comprueba `tests/test_docs.py`).
4. PR contra `homelab-v2.2` **de este fork**, no del original, y fusión con las pruebas en verde.
5. Imagen, a mano: `gh workflow run homelab-image.yml -R Fran-FR/airdcpp-torznab-bridge --ref homelab-v2.2`. Fusionar no la construye. La etiqueta `homelab` es móvil: para desplegar, siempre la del commit con su huella.
6. Probarla aparte antes de usarla de verdad.

Una PR al proyecto original se abre solo cuando el cambio lleva tiempo funcionando y con el visto bueno del dueño del fork.

## Pendiente respecto al original

El original va por la v2.2.4 (2026-12-24). Sin recoger ni evaluar:

- **2.2.2:** carpetas de serie que llegan con tamaño 0 y registro reorganizado (pasa a DEBUG mensajes de los de arriba).
- **2.2.3:** año antes de las etiquetas técnicas, alternancia de `SxxExx` y `SxEE`, orden de las variantes y ñ, títulos no latinos con cifras, subcategorías y cierre limpio.
- **2.2.4:** búsqueda sin tildes por fragmentos.

Recogerlo da conflictos en el CHANGELOG, `main.py`, `airdcpp.py`, `cache.py`, `music.py`, `search.py` y tres ficheros de pruebas.

Propuestas al autor: 15 y 16, aceptadas en la v2.1.0; [17](https://github.com/Antaneyes/airdcpp-torznab-bridge/pull/17), abierta.

## Fallos conocidos

- Otra película con el mismo título y año solo se detecta si el nombre del fichero no lleva año ni identificador (los de la carpeta no cuentan: los pone el gestor de quien comparte, que pudo equivocarse igual), es WEB-DL o de disco y se compartió más de 7 días antes de la primera salida en digital, disco o televisión que da TMDB. No se aplica a las que llevan el año, a propósito: en una muestra real, las fechas de TMDB habrían descartado copias buenas.
- Un episodio sin marca de temporada ni episodio no se detecta.
- Una copia sin año ni identificador y con título corto se descarta, aunque sea buena.
- Otra película del mismo año solo se reconoce por su título en español u original.
- Las listas de AirDC++ no dan la tasa de un MP3: sin ella en el nombre, Lidarr dice *Unknown*.
