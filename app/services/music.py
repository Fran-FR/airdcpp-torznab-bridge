"""Búsqueda de álbumes para Lidarr (Torznab ``t=music``).

Flujo:

1. Variantes de consulta ("artista álbum", "álbum" si no es demasiado genérico, y
   versiones sin tildes) buscando solo carpetas en AirDC++.
2. Filtro: el álbum debe estar en el nombre de la carpeta con límites de palabra;
   el artista, en el nombre o en una carpeta superior de la ruta. Se descartan
   vídeos, discografías (si se pidió un álbum) y tamaños imposibles.
3. Si el nombre no declara el códec, se inspecciona la lista parcial de la carpeta
   (hasta ``MUSIC_INSPECT_MAX`` candidatas) para contar pistas y obtener el códec.
4. Cada resultado lleva un nombre sintético "Artista - Álbum (Año) [Códec]" y se
   descarga como carpeta exacta por la lista de ficheros del usuario de origen.
"""

import asyncio
import hashlib
import logging
import time

from app.config import Settings
from app.models import SearchResult
from app.services.airdcpp import AirDCClient
from app.services.cache import AsyncTTLCache
from app.services.database import Repository
from app.services.ordered import overlapped
from app.utils.music import (
    GENERIC_MUSIC_DIRS,
    album_match_position,
    artist_matches,
    codec_from_files,
    codec_in_name,
    display_name,
    is_other_album,
    is_self_titled,
    looks_like_discography,
    looks_like_video,
    loose_words,
    path_segments,
    query_matches,
    self_titled_artist_confirmed,
    self_titled_query,
    split_query,
    starts_with_number,
)
from app.utils.text import normalize_text, strip_diacritics

MIN_ALBUM_SIZE = 5 * 1024 * 1024
MAX_ALBUM_SIZE = 20 * 1024 * 1024 * 1024
_EXCLUDED_MUSIC_PATH_SEGMENTS = frozenset(
    {
        "covers",
        "artwork",
        "scans",
        "booklet",
        "eadir",
        "comics",
        "lectura",
        "libros",
        "manga",
        "juegos",
        "games",
        "conciertos",
        "programas",
        "karaokekanta",
    }
)
UNCONFIRMED_ARTIST = "Artista sin confirmar"
UNCONFIRMED_ALBUM = "Disco sin confirmar"
logger = logging.getLogger(__name__)


class MusicSearchService:
    def __init__(
        self,
        airdcpp: AirDCClient,
        repository: Repository,
        cache: AsyncTTLCache[list[SearchResult]],
        settings: Settings,
    ):
        self.airdcpp = airdcpp
        self.repository = repository
        self.cache = cache
        self.settings = settings
        self._progress: dict[str, dict[tuple[str, str], tuple[int, dict]]] = {}

    @staticmethod
    def _clean_search_term(value: str) -> list[str]:
        """Limpia barras y separadores que rompen la búsqueda ADC (p. ej. AC/DC -> ACDC, AC DC)."""
        cleaned = " ".join(value.replace("/", " ").replace("\\", " ").split())
        if "/" in value:
            compact = " ".join(value.replace("/", "").replace("\\", "").split())
            return [compact, cleaned] if compact != cleaned else [cleaned]
        return [cleaned]

    @staticmethod
    def variants(query: str | None, artist: str | None, album: str | None) -> list[str]:
        candidates: list[str] = []
        if artist and album:
            for clean_artist in MusicSearchService._clean_search_term(artist):
                for clean_album in MusicSearchService._clean_search_term(album):
                    candidates.append(f"{clean_artist} {clean_album}")
            # Solo el álbum encuentra carpetas "Álbum (Año)" bajo "Artista/" en
            # clientes que comparan los términos con el nombre y no con la ruta.
            # Un título corto ("Ten", "21") devolvería demasiado ruido.
            album_words = loose_words(album)
            if len(album_words) >= 2 or len("".join(album_words)) >= 6:
                candidates.extend(MusicSearchService._clean_search_term(album))
        elif album:
            candidates.extend(MusicSearchService._clean_search_term(album))
        elif artist:
            candidates.extend(MusicSearchService._clean_search_term(artist))
        if query and not candidates:
            candidates.extend(MusicSearchService._clean_search_term(query))
        variants: list[str] = []
        seen: set[str] = set()
        for candidate in candidates:
            for variant in (candidate, strip_diacritics(candidate)):
                key = " ".join(variant.casefold().split())
                if key and key not in seen:
                    seen.add(key)
                    variants.append(variant)
        return variants

    async def search(
        self, query: str | None, artist: str | None, album: str | None, year: str | None = None
    ) -> list[SearchResult]:
        started = time.monotonic()
        artist = (artist or "").strip() or None
        album = (album or "").strip() or None
        query = (query or "").strip() or None
        selected = self.variants(query, artist, album)[: self.settings.search_max_variants]
        if not selected:
            return []
        # Lidarr solo manda el año si el álbum se llama como el artista; en los demás casos no influye.
        year = (year or "").strip() or None if is_self_titled(artist, album) else None
        key = "music|" + "|".join(normalize_text(value or "") for value in (artist, album, query, year))

        async def finish(accepted: dict[tuple[str, str], tuple[int, dict]]) -> list[SearchResult]:
            ranked = sorted(accepted.values(), key=lambda entry: (-entry[0], -int(float(entry[1].get("size", 0)))))
            results = await self._build_results([item for _, item in ranked], query, artist, album, year)
            await self.repository.save_releases(results)
            return results

        async def search_variant(variant: str, quiet: asyncio.Event) -> list[dict]:
            return await self.airdcpp.search_directories(variant, quiet=quiet)

        async def perform() -> list[SearchResult]:
            accepted: dict[tuple[str, str], tuple[int, dict]] = {}
            self._progress[key] = accepted
            try:
                async with overlapped(selected, search_variant) as found:
                    async for position, variant, raw in found:
                        scored = self.filter_and_score(raw, query, artist, album, year)
                        for score, item in scored:
                            location = self._location(item)
                            if location not in accepted or score > accepted[location][0]:
                                accepted[location] = (score, item)
                        # Los homónimos de autor dudoso no cuentan: se sigue buscando el del artista pedido.
                        sure = sum(self._is_sure(item, artist, album, year) for _, item in accepted.values())
                        enough = sure >= self.settings.search_min_accepted_results
                        logger.info(
                            "Musica variante %d/%d query=%r raw=%d validos=%d acumulados=%d decision=%s",
                            position,
                            len(selected),
                            variant,
                            len(raw),
                            len(scored),
                            len(accepted),
                            "detener" if enough else "continuar",
                        )
                        if enough:
                            break
                return await finish(accepted)
            finally:
                self._progress.pop(key, None)

        async def partial() -> list[SearchResult]:
            accepted = dict(self._progress.get(key, {}))
            logger.warning(
                "Respuesta a los %.0fs con %d resultados; la búsqueda sigue y guardará el resultado completo: %r",
                self.settings.search_response_deadline,
                len(accepted),
                selected[0],
            )
            return await finish(accepted)

        if not self.settings.search_response_deadline:
            return await self.cache.get_or_create(key, perform)
        return await self.cache.get_or_partial(
            key, perform, started + self.settings.search_response_deadline, partial
        )

    @staticmethod
    def _location(item: dict) -> tuple[str, str]:
        users = item.get("users")
        user = users.get("user", {}) if isinstance(users, dict) else {}
        return str(user.get("cid") or item.get("id") or ""), str(item.get("path") or item.get("name") or "").casefold()

    @staticmethod
    def _is_other_album(item: dict, artist: str | None, album: str | None, year: str | None) -> bool:
        """El álbum pedido se llama como el artista y la carpeta es de otro disco suyo."""
        return bool(artist) and is_self_titled(artist, album) and is_other_album(
            str(item.get("name") or ""), artist or "", year
        )

    @staticmethod
    def _is_sure(item: dict, artist: str | None, album: str | None, year: str | None) -> bool:
        """Falso si el álbum se llama como el artista y nada más indica que sea ese disco y suyo."""
        if not artist or not is_self_titled(artist, album):
            return True
        if MusicSearchService._is_other_album(item, artist, album, year):
            return False
        return self_titled_artist_confirmed(str(item.get("name") or ""), str(item.get("path") or ""), artist, year)

    @staticmethod
    def filter_and_score(
        raw: list[dict], query: str | None, artist: str | None, album: str | None, year: str | None = None
    ) -> list[tuple[int, dict]]:
        accepted: list[tuple[int, dict]] = []
        rejected = {"type": 0, "size": 0, "video": 0, "album": 0, "artist": 0, "query": 0, "discography": 0}
        for item in raw:
            raw_type = item.get("type", {})
            item_type = str(raw_type.get("id", "") if isinstance(raw_type, dict) else raw_type)
            if item_type not in {"directory", "bundle"}:
                rejected["type"] += 1
                continue
            name = str(item.get("name") or "")
            path = str(item.get("path") or "")
            size = int(float(item.get("size", 0) or 0))
            if not name or not MIN_ALBUM_SIZE <= size <= MAX_ALBUM_SIZE:
                rejected["size"] += 1
                continue
            if looks_like_video(name):
                rejected["video"] += 1
                continue
            parent_segments = [normalize_text(seg) for seg in path_segments(path)[:-1]]
            if any(seg in _EXCLUDED_MUSIC_PATH_SEGMENTS for seg in parent_segments):
                rejected["discography"] += 1
                continue
            score = 100
            if album:
                if looks_like_discography(name):
                    rejected["discography"] += 1
                    continue
                # En álbumes homónimos ("Metallica" / "Metallica"), evitar aceptar la carpeta
                # raíz de discografía del artista (/Musica/Metallica/ o /Discografias/Metallica/).
                if artist and loose_words(name) == loose_words(artist):
                    subdirs = int(raw_type.get("directories", 0) or 0) if isinstance(raw_type, dict) else 0
                    _, artist_in_parent = artist_matches(artist, "", path)
                    if subdirs >= 3 or not artist_in_parent:
                        rejected["discography"] += 1
                        continue
                position = album_match_position(album, name, artist)
                if position is None:
                    rejected["album"] += 1
                    continue
                score -= position * 3
            if artist:
                in_name, in_path = artist_matches(artist, name, path)
                if not (in_name or in_path):
                    rejected["artist"] += 1
                    continue
                if MusicSearchService._is_sure(item, artist, album, year):
                    score += 20 if in_name else 10
            if not artist and not album and query and not query_matches(query, name, path):
                rejected["query"] += 1
                continue
            hits = int(item.get("hits", 0) or 0)
            score += min(hits, 10)
            accepted.append((score, item))
        logger.info("Filtro de musica: raw=%d aceptados=%d descartados=%s", len(raw), len(accepted), rejected)
        return accepted

    async def _build_results(
        self,
        items: list[dict],
        query: str | None,
        artist: str | None,
        album: str | None = None,
        year: str | None = None,
    ) -> list[SearchResult]:
        navigable: list[tuple[dict, str, str, str]] = []
        for item in items:
            users = item.get("users")
            user = users.get("user", {}) if isinstance(users, dict) else {}
            cid = str(user.get("cid") or "")
            hub_url = str(user.get("hub_url") or "")
            path = str(item.get("path") or "")
            if cid and hub_url and path:
                navigable.append((item, cid, hub_url, path))

        to_inspect: list[dict] = []
        seen_cids: set[str] = set()
        for item, cid, _, _ in navigable:
            if codec_in_name(str(item.get("name") or "")) or cid in seen_cids:
                continue
            seen_cids.add(cid)
            to_inspect.append(item)
            if len(to_inspect) >= self.settings.music_inspect_max:
                break

        inspected: dict[int, tuple[str | None, int, int] | None] = {}
        if to_inspect:
            open_cids = await self.airdcpp.open_filelist_ids()
            semaphore = asyncio.Semaphore(self.settings.season_inspect_concurrency)

            async def inspect(item: dict) -> tuple[str | None, int, int] | None:
                async with semaphore:
                    listing = await self.airdcpp.folder_items(item, open_cids)
                if listing is None:
                    return None
                return codec_from_files(
                    [
                        str(value.get("name") or "")
                        for value in listing
                        if str((value.get("type") or {}).get("id", "")) == "file"
                    ]
                )

            infos = await asyncio.gather(*(inspect(item) for item in to_inspect))
            for item, info in zip(to_inspect, infos, strict=True):
                inspected[id(item)] = info

        results: list[SearchResult] = []
        for item, cid, hub_url, path in navigable:
            info = inspected.get(id(item))
            codec = None
            if info is not None:
                codec, tracks, videos = info
                if videos > tracks:
                    logger.info("Musica: descartada %r (contiene video)", item.get("name"))
                    continue
            name = str(item.get("name") or "")
            shown_artist, shown_album = artist, album
            lidarr_query = None if artist or album else self_titled_query(query)
            if self._is_other_album(item, artist, album, year) or (
                lidarr_query and is_other_album(name, *lidarr_query)
            ):
                # "2016 - Dua Lipa - New Love (Remixes) [Dua Lipa Limited]" al buscar "Dua Lipa": con el artista
                # delante, Lidarr leería el sello como título y lo descargaría. Queda para la búsqueda manual.
                shown_artist, shown_album = UNCONFIRMED_ALBUM, None
            elif artist and not self._is_sure(item, artist, album, year):
                # Otro artista puede tener un álbum con ese título ("David Bowie/1977 - Low" al buscar
                # "Low" de Low). Se entrega con el nombre de su carpeta superior, sin atribuirlo al
                # artista pedido: Lidarr no lo descarga solo y sigue a la vista en la búsqueda manual.
                parents = path_segments(path)[:-1]
                named = bool(parents) and normalize_text(parents[-1]) not in GENERIC_MUSIC_DIRS
                # Si la carpeta superior empieza por el artista ("Low Quality") o no hay ninguna que sirva, un
                # texto neutro: con "Low (Low Remixes)" a secas, Lidarr volvería a leer "Low" y "Low".
                if named and loose_words(parents[-1])[: len(loose_words(artist))] != loose_words(artist):
                    shown_artist = parents[-1]
                else:
                    shown_artist = UNCONFIRMED_ARTIST
                shown_album = None
            elif not shown_artist and query and starts_with_number(name):
                # "2010 - Álbum Artista": Lidarr tomaría el año como artista.
                shown_artist, shown_album = split_query(query, name, path) or (None, None)
            if not artist and not shown_artist:
                # Sin artista pedido (búsqueda libre), la carpeta superior suele serlo
                # cuando el nombre del álbum no lo incluye ("Artista/Álbum"), salvo
                # carpetas contenedoras genéricas ("Musica", "FLAC", "Downloads"...).
                parents = path_segments(path)[:-1]
                if parents and " - " not in name and normalize_text(parents[-1]) not in GENERIC_MUSIC_DIRS:
                    shown_artist = parents[-1]
            size = int(float(item.get("size", 0) or 0))
            identity = f"music:{cid}:{normalize_text(path or name)}:{size}"
            hits = int(item.get("hits", 0) or 0)
            results.append(
                SearchResult(
                    release_id=hashlib.sha1(identity.encode()).hexdigest(),
                    name=display_name(name, shown_artist, codec, shown_album),
                    size=size,
                    tth=item.get("tth") or None,
                    item_type="directory",
                    source_id=item.get("id"),
                    query=query or "",
                    published_at=max(0, int(float(item.get("time", 0) or 0))),
                    availability=max(1, hits),
                    source_name=name,
                    source_path=path,
                    source_cid=cid,
                    source_hub_url=hub_url,
                    # La carpeta exacta del usuario de origen: no se vuelve a buscar
                    # por nombre al descargar (un álbum tiene muchas coincidencias).
                    download_via_filelist=True,
                )
            )
        return results
