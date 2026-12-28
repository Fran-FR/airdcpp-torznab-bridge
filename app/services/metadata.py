import asyncio
import logging
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, field

import httpx

from app.utils.text import clean_search_pattern, has_latin_script, normalize_text, title_roots

logger = logging.getLogger(__name__)
SONARR_METADATA_URL = "https://skyhook.sonarr.tv/v1/tvdb/shows/en"
_YEAR_IN_QUERY_RE = re.compile(r"(?:\s|\()(\d{4})(?:\)|$)")
_TRAILING_YEAR_RE = re.compile(r"\s*\(?\d{4}\)?\s*$")
_DOCUMENTARY_GENRE = 99
# Otra película con el mismo título corto cuenta si es conocida: 10 votos y la décima parte que la pedida.
# Tipos de estreno de TMDB: digital, disco y televisión.
_HOME_RELEASE_TYPES = frozenset({4, 5, 6})
_MIN_HOMONYM_VOTES = 10
_HOMONYM_VOTES_RATIO = 10
# Fichas que son otra edición de la misma película ("Título: Extended Edition"), no otra película.
_EDITION_WORDS = frozenset(
    {
        "extended", "extendida", "director", "directors", "special", "especial", "edition", "edicion", "remastered",
        "remasterizada", "imax", "unrated", "cut", "version", "theatrical", "final", "redux", "3d",
    }
)
_DISAMBIGUATED_TITLE_RE = re.compile(r"\((?:(?:19|20)\d{2}|US|UK|AU|CA|ES)\)\s*$", re.I)


def _failure(exc: Exception) -> str:
    """Motivo del fallo sin la dirección, que en TMDB lleva la clave."""
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    return type(exc).__name__


def _home_release(data: dict) -> str | None:
    countries = (data.get("release_dates") or {}).get("results") or []
    dates = [
        str(entry.get("release_date") or "")[:10]
        for country in countries
        for entry in country.get("release_dates") or []
        if entry.get("type") in _HOME_RELEASE_TYPES
    ]
    return min((date for date in dates if date), default=None)


@dataclass
class MediaMetadata:
    titles: list[str] = field(default_factory=list)
    localized_title: str | None = None
    original_title: str | None = None
    original_language: str | None = None
    year: str | None = None
    tmdb_id: str | None = None
    canonical_title: str | None = None
    air_dates: dict[int, dict[int, str]] = field(default_factory=dict)
    votes: int = 0
    documentary: bool = False
    # Otras películas del mismo año. Raíces: al pedir "Steve Jobs: The Man in the Machine" (2015), "Steve Jobs" es
    # otra. Títulos: al pedir "Steve Jobs", la otra es "Steve Jobs: The Man in the Machine".
    foreign_roots: frozenset[str] = frozenset()
    foreign_titles: frozenset[str] = frozenset()
    # Primera salida en digital, disco o televisión de una película en cualquier país (AAAA-MM-DD).
    home_release: str | None = None

    @property
    def shares_title(self) -> bool:
        """TVDB añade año o país («ONE PIECE (2023)», «Ghosts (US)») cuando existe otra serie homónima."""
        return bool(_DISAMBIGUATED_TITLE_RE.search(self.canonical_title or ""))


class MetadataClient:
    def __init__(
        self,
        client: httpx.AsyncClient,
        tmdb_api_key: str = "",
        cache_ttl: int = 3600,
        failure_cache_ttl: int = 30,
        cache_size: int = 512,
    ):
        self.client = client
        self.tmdb_api_key = tmdb_api_key
        self.cache_ttl = cache_ttl
        self.failure_cache_ttl = failure_cache_ttl
        self.cache_size = cache_size
        self._cache: OrderedDict[str, tuple[float, MediaMetadata]] = OrderedDict()

    async def titles(
        self,
        query: str | None,
        imdb_id: str | None = None,
        tmdb_id: str | None = None,
        tvdb_id: str | None = None,
        media_type: str | None = None,
    ) -> list[str]:
        return (await self.details(query, imdb_id, tmdb_id, tvdb_id, media_type)).titles

    @staticmethod
    def _normalize_imdb_id(imdb_id: str | None) -> str | None:
        if not imdb_id:
            return None
        cleaned = imdb_id.strip()
        if not cleaned:
            return None
        return f"tt{cleaned}" if cleaned.isdigit() else cleaned

    async def details(
        self,
        query: str | None,
        imdb_id: str | None = None,
        tmdb_id: str | None = None,
        tvdb_id: str | None = None,
        media_type: str | None = None,
    ) -> MediaMetadata:
        imdb_id = self._normalize_imdb_id(imdb_id)
        key = "|".join(str(v or "") for v in (query, imdb_id, tmdb_id, tvdb_id, media_type))
        cached = self._cache.get(key)
        now = time.monotonic()
        if cached and cached[0] > now:
            self._cache.move_to_end(key)
            return cached[1]
        self._cache.pop(key, None)

        found: list[str] = []
        tmdb = MediaMetadata()
        sonarr = MediaMetadata()
        tvmaze_titles: list[str] = []
        tvmaze_year: str | None = None
        had_error = False
        want_sonarr = media_type == "tv" and bool(tvdb_id)

        if self.tmdb_api_key and (imdb_id or tvdb_id) and want_sonarr:
            (tmdb, tmdb_failed), (tvmaze_titles, tvmaze_year, tvmaze_failed), (sonarr, _) = await asyncio.gather(
                self._tmdb_details(query, imdb_id, tmdb_id, media_type, tvdb_id),
                self._tvmaze_titles(imdb_id, tvdb_id),
                self._sonarr_details(tvdb_id or ""),
            )
            had_error = tmdb_failed or tvmaze_failed
            found.extend(tmdb.titles)
            found.extend(tvmaze_titles)
        elif self.tmdb_api_key and (imdb_id or tvdb_id):
            (tmdb, tmdb_failed), (tvmaze_titles, tvmaze_year, tvmaze_failed) = await asyncio.gather(
                self._tmdb_details(query, imdb_id, tmdb_id, media_type, tvdb_id),
                self._tvmaze_titles(imdb_id, tvdb_id),
            )
            had_error = tmdb_failed or tvmaze_failed
            found.extend(tmdb.titles)
            found.extend(tvmaze_titles)
        elif self.tmdb_api_key:
            tmdb, tmdb_failed = await self._tmdb_details(query, imdb_id, tmdb_id, media_type, tvdb_id)
            had_error = tmdb_failed
            found.extend(tmdb.titles)
        elif (imdb_id or tvdb_id) and want_sonarr:
            (tvmaze_titles, tvmaze_year, tvmaze_failed), (sonarr, _) = await asyncio.gather(
                self._tvmaze_titles(imdb_id, tvdb_id),
                self._sonarr_details(tvdb_id or ""),
            )
            had_error = tvmaze_failed
            found.extend(tvmaze_titles)
        elif imdb_id or tvdb_id:
            tvmaze_titles, tvmaze_year, tvmaze_failed = await self._tvmaze_titles(imdb_id, tvdb_id)
            had_error = tvmaze_failed
            found.extend(tvmaze_titles)

        if tmdb.tmdb_id and media_type != "tv":
            query_year = _YEAR_IN_QUERY_RE.search(query or "")
            tmdb.foreign_roots, tmdb.foreign_titles, homonyms_failed = await self._tmdb_homonyms(
                tmdb, query_year.group(1) if query_year else tmdb.year
            )
            had_error = had_error or homonyms_failed

        # El título canónico de SkyHook se añade al final para mantener el título español
        # de TMDB primero al buscar en hubs hispanohablantes, sin volcar alias ruidosos.
        if sonarr.canonical_title:
            found.append(sonarr.canonical_title)
        if query:
            found.append(query)
        unique = list(dict.fromkeys(t.strip() for t in found if t and t.strip()))
        resolved_year = sonarr.year or tmdb.year or tvmaze_year
        canonical = sonarr.canonical_title or (
            tmdb.original_title if media_type == "tv" and tmdb.original_language == "en" else None
        )
        metadata = MediaMetadata(
            unique,
            tmdb.localized_title,
            tmdb.original_title,
            tmdb.original_language,
            resolved_year,
            tmdb.tmdb_id or tmdb_id,
            canonical,
            sonarr.air_dates,
            tmdb.votes,
            tmdb.documentary,
            tmdb.foreign_roots,
            tmdb.foreign_titles,
            tmdb.home_release,
        )
        ttl = self.failure_cache_ttl if had_error else self.cache_ttl
        if ttl > 0:
            self._cache[key] = (time.monotonic() + ttl, metadata)
            while len(self._cache) > self.cache_size:
                self._cache.popitem(last=False)
        return metadata

    async def _tmdb_titles(self, imdb_id: str | None, tmdb_id: str | None, media_type: str | None) -> list[str]:
        metadata, _ = await self._tmdb_details(None, imdb_id, tmdb_id, media_type)
        return metadata.titles

    async def _tmdb_details(
        self,
        query: str | None,
        imdb_id: str | None,
        tmdb_id: str | None,
        media_type: str | None,
        tvdb_id: str | None = None,
    ) -> tuple[MediaMetadata, bool]:
        try:
            kind = "tv" if media_type == "tv" else "movie"
            item_id = tmdb_id
            if not item_id and imdb_id:
                response = await self.client.get(
                    f"https://api.themoviedb.org/3/find/{imdb_id}",
                    params={"api_key": self.tmdb_api_key, "external_source": "imdb_id", "language": "es-ES"},
                )
                response.raise_for_status()
                payload = response.json()
                matches = payload.get("tv_results") if media_type == "tv" else payload.get("movie_results")
                matches = matches or payload.get("movie_results") or payload.get("tv_results") or []
                if matches:
                    item_id = str(matches[0]["id"])
                    kind = "tv" if payload.get("tv_results") and matches is payload.get("tv_results") else "movie"
            if not item_id and tvdb_id:
                response = await self.client.get(
                    f"https://api.themoviedb.org/3/find/{tvdb_id}",
                    params={"api_key": self.tmdb_api_key, "external_source": "tvdb_id", "language": "es-ES"},
                )
                response.raise_for_status()
                payload = response.json()
                matches = payload.get("tv_results") or []
                if matches:
                    item_id = str(matches[0]["id"])
                    kind = "tv"
            if not item_id and query:
                year_match = _YEAR_IN_QUERY_RE.search(query)
                search_query = _TRAILING_YEAR_RE.sub("", query).strip()
                params = {"api_key": self.tmdb_api_key, "query": search_query, "language": "es-ES"}
                if year_match:
                    params["year" if kind == "movie" else "first_air_date_year"] = year_match.group(1)
                search = await self.client.get(
                    f"https://api.themoviedb.org/3/search/{kind}",
                    params=params,
                )
                search.raise_for_status()
                matches = search.json().get("results", [])
                if matches:
                    item_id = str(matches[0]["id"])
            if not item_id:
                return MediaMetadata(), False
            response = await self.client.get(
                f"https://api.themoviedb.org/3/{kind}/{item_id}",
                params={
                    "api_key": self.tmdb_api_key,
                    "language": "es-ES",
                    "append_to_response": "alternative_titles" + (",release_dates" if kind == "movie" else ""),
                },
            )
            response.raise_for_status()
            data = response.json()
            localized = data.get("title") or data.get("name")
            original = data.get("original_title") or data.get("original_name")
            titles = [localized, original]
            alternatives = data.get("alternative_titles", {}).get("titles", []) or data.get(
                "alternative_titles", {}
            ).get("results", [])
            titles.extend(
                (v.get("title") or v.get("name"))
                for v in alternatives
                if v.get("iso_3166_1") == "ES"
            )
            date_str = str(data.get("release_date") or data.get("first_air_date") or "")
            resolved_year = date_str[:4] if len(date_str) >= 4 and date_str[:4].isdigit() else None
            return (
                MediaMetadata(
                    [t for t in titles if t],
                    localized,
                    original,
                    data.get("original_language"),
                    resolved_year,
                    str(item_id),
                    votes=int(data.get("vote_count") or 0),
                    documentary=any(genre.get("id") == _DOCUMENTARY_GENRE for genre in data.get("genres") or ()),
                    home_release=_home_release(data),
                ),
                False,
            )
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            logger.warning("No se pudieron obtener metadatos de TMDB: %s", _failure(exc))
            return MediaMetadata(), True

    async def _tmdb_homonyms(
        self, movie: MediaMetadata, year: str | None
    ) -> tuple[frozenset[str], frozenset[str], bool]:
        """Otras películas del mismo año con las que se confunde el título: (raíces ajenas, títulos ajenos, fallo)."""
        titles = [title for title in movie.titles if has_latin_script(title)]
        if not year or not titles:
            return frozenset(), frozenset(), False
        cleaned = [clean_search_pattern(title, keep_season=True) for title in titles]
        full = {normalize_text(title): title for title in cleaned}
        roots = {normalize_text(root): root for root in title_roots(titles, year)}
        roots = {key: root for key, root in roots.items() if key not in full}
        foreign_roots: set[str] = set()
        foreign_titles: set[str] = set()

        async def same_year(query: str) -> list[dict]:
            response = await self.client.get(
                "https://api.themoviedb.org/3/search/movie",
                params={
                    "api_key": self.tmdb_api_key,
                    "query": query,
                    "language": "es-ES",
                    "primary_release_year": year,
                },
            )
            response.raise_for_status()
            return response.json().get("results") or []

        try:
            found = await asyncio.gather(*(same_year(query) for query in [*roots.values(), *full.values()] if query))
            for other in (entry for entries in found for entry in entries):
                if str(other.get("id")) == movie.tmdb_id:
                    continue
                votes = int(other.get("vote_count") or 0)
                known = votes >= _MIN_HOMONYM_VOTES and votes * _HOMONYM_VOTES_RATIO >= movie.votes
                for key in ("title", "original_title"):
                    name = normalize_text(clean_search_pattern(str(other.get(key) or ""), keep_season=True))
                    if name in roots and known:
                        foreign_roots.add(name)
                    elif name not in full and any(
                        name.startswith(f"{title} ") and name[len(title) :].split()[0] not in _EDITION_WORDS
                        for title in full
                        if title
                    ):
                        foreign_titles.add(name)
        except (httpx.HTTPError, ValueError, TypeError, AttributeError) as exc:
            # Sin este dato se acepta todo, como siempre.
            logger.warning("No se pudieron comprobar en TMDB los títulos parecidos: %s", _failure(exc))
            return frozenset(), frozenset(), True
        if foreign_roots or foreign_titles:
            logger.info(
                "Otras películas de %s: título corto=%s título más largo=%s",
                year,
                sorted(foreign_roots),
                sorted(foreign_titles),
            )
        return frozenset(foreign_roots), frozenset(foreign_titles), False

    async def _tvmaze_titles(self, imdb_id: str | None, tvdb_id: str | None) -> tuple[list[str], str | None, bool]:
        try:
            lookups: list[dict[str, str]] = []
            if imdb_id:
                lookups.append({"imdb": imdb_id})
            if tvdb_id:
                lookups.append({"thetvdb": tvdb_id})
            show = None
            for params in lookups:
                response = await self.client.get(
                    "https://api.tvmaze.com/lookup/shows", params=params, follow_redirects=True
                )
                if response.status_code == 404:
                    continue
                response.raise_for_status()
                show = response.json()
                break
            if not show:
                return [], None, False
            titles = [show.get("name")]
            premiered = str(show.get("premiered") or "")
            year = premiered[:4] if len(premiered) >= 4 and premiered[:4].isdigit() else None
            if show.get("id"):
                aliases = await self.client.get(f"https://api.tvmaze.com/shows/{show['id']}/akas")
                aliases.raise_for_status()
                titles.extend(
                    a.get("name")
                    for a in aliases.json()
                    if (a.get("country") or {}).get("code") == "ES"
                )
            return [t for t in titles if t], year, False
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            logger.warning("No se pudieron obtener metadatos de TVMaze: %s", exc)
            return [], None, True

    async def _sonarr_details(self, tvdb_id: str) -> tuple[MediaMetadata, bool]:
        if not tvdb_id or not tvdb_id.strip().isdigit():
            return MediaMetadata(), False
        try:
            response = await self.client.get(f"{SONARR_METADATA_URL}/{tvdb_id.strip()}", timeout=5.0)
            if response.status_code == 404:
                return MediaMetadata(), False
            response.raise_for_status()
            show = response.json()
            if not isinstance(show, dict):
                return MediaMetadata(), False
            title = str(show.get("title") or "").strip() or None
            first_aired = str(show.get("firstAired") or "")
            year = first_aired[:4] if len(first_aired) >= 4 and first_aired[:4].isdigit() else None
            air_dates: dict[int, dict[int, str]] = {}
            for ep in show.get("episodes") or ():
                if not isinstance(ep, dict):
                    continue
                s_num = ep.get("seasonNumber")
                e_num = ep.get("episodeNumber")
                aired = str(ep.get("airDate") or "")[:10]
                if isinstance(s_num, int) and isinstance(e_num, int) and len(aired) == 10:
                    air_dates.setdefault(s_num, {})[e_num] = aired
            return (
                MediaMetadata(
                    titles=[title] if title else [],
                    year=year,
                    canonical_title=title,
                    air_dates=air_dates,
                ),
                False,
            )
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
            logger.warning("No se pudieron obtener metadatos de Sonarr (SkyHook): %s", exc)
            return MediaMetadata(), True
