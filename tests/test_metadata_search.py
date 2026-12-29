import asyncio
import re
from datetime import UTC, datetime
from typing import Any, cast

import httpx

from app.config import Settings
from app.models import SearchResult
from app.services.cache import AsyncTTLCache
from app.services.metadata import MediaMetadata, MetadataClient
from app.services.search import SearchService
from app.utils.text import strip_diacritics


async def test_tmdb_metadata_is_optional_and_deduplicated():
    def handler(request: httpx.Request):
        assert request.url.path == "/3/movie/10"
        return httpx.Response(
            200,
            json={
                "title": "Título",
                "original_title": "Title",
                "original_language": "en",
                "alternative_titles": {"titles": [{"iso_3166_1": "ES", "title": "Título"}]},
            },
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = MetadataClient(http, "key")
    assert await client.titles("Original query", tmdb_id="10", media_type="movie") == [
        "Título",
        "Title",
        "Original query",
    ]
    assert await client.titles("Original query", tmdb_id="10", media_type="movie") == [
        "Título",
        "Title",
        "Original query",
    ]
    await http.aclose()


async def test_tvmaze_aliases_and_metadata_failures():
    def handler(request: httpx.Request):
        if request.url.path == "/lookup/shows":
            return httpx.Response(200, json={"id": 2, "name": "Show"})
        if request.url.path == "/shows/2/akas":
            return httpx.Response(
                200,
                json=[
                    {"name": "Serie", "country": {"code": "ES"}},
                    {"name": "Ignored", "country": {"code": "US"}},
                ],
            )
        return httpx.Response(500)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = MetadataClient(http)
    assert await client.titles("Query", tvdb_id="22", media_type="tv") == ["Show", "Serie", "Query"]
    assert await MetadataClient(http, "key")._tmdb_titles(None, "missing", "movie") == []
    await http.aclose()


async def test_search_service_persists_results_and_uses_cache():
    class Metadata:
        async def details(self, *args):
            return MediaMetadata(["Movie"])

    class AirDC:
        calls = 0

        async def search(self, variants, season, extensions, folder_filter=None, quiet=None):
            self.calls += 1
            return [
                SearchResult(
                    release_id="a" * 40,
                    name="Movie.2024.mkv",
                    size=100 * 1024 * 1024,
                    tth="TTH",
                )
            ]

    class Repository:
        def __init__(self):
            self.releases = []
            self.hashes = []

        async def save_releases(self, results):
            for result in results:
                self.releases.append(result)
                if result.tth:
                    self.hashes.append((result.tth, result.release_id))

    air = AirDC()
    repository = Repository()
    service = SearchService(
        cast(Any, air),
        cast(Any, Metadata()),
        cast(Any, repository),
        AsyncTTLCache(60, 1, 10),
        Settings(testing=True),
    )
    first = await service.search("Movie 2024", "2000", None, None, None, None, None)
    second = await service.search("Movie 2024", "2000,2040", "tt1", "10", None, None, None)
    assert first == second
    assert air.calls == 2
    assert repository.hashes == [("TTH", "a" * 40)]

    # Búsqueda por tvdb_id seguida de fallback por query comparte caché si resuelven a la misma variante.
    by_id = await service.search(None, "5000", None, None, "266775", 6, None)
    by_query = await service.search("Movie", "5000", None, None, None, 6, None)
    assert by_id == by_query
    assert air.calls == 3


async def test_single_episode_search_falls_back_to_1x01_format():
    mib = 1024 * 1024

    class Metadata:
        async def details(self, *args):
            return MediaMetadata(["La Ruta"], "La Ruta", "La Ruta", "es")

    class AirDC:
        def __init__(self):
            self.queries: list[str] = []

        async def search(self, variants, season, extensions, folder_filter=None, quiet=None):
            self.queries.append(variants[0])
            if variants[0].endswith("1x01"):
                return [
                    SearchResult(
                        release_id="e" * 40,
                        name="La Ruta 1x01 1080p.mkv",
                        size=800 * mib,
                        tth="TTHEP1",
                    )
                ]
            return []

    class Repository:
        async def save_releases(self, results):
            pass

    air = AirDC()
    service = SearchService(
        cast(Any, air),
        cast(Any, Metadata()),
        cast(Any, Repository()),
        AsyncTTLCache(60, 1, 10),
        Settings(testing=True),
    )
    results = await service.search("La Ruta", "5000", None, None, None, 1, 1)
    assert air.queries == ["La Ruta S01E01", "La Ruta 1x01"]
    assert [r.release_id for r in results] == ["e" * 40]


def test_relevance_filter_rejects_substrings_wrong_year_and_small_files():
    mib = 1024 * 1024
    results = [
        SearchResult(release_id="1", name="Her.2013.1080p.Dual.mkv", size=900 * mib, tth="A"),
        SearchResult(release_id="2", name="Together.2013.mkv", size=900 * mib, tth="B"),
        SearchResult(release_id="3", name="Her.2025.mkv", size=900 * mib, tth="C"),
        SearchResult(release_id="4", name="Her.2013.sample.mkv", size=20 * mib, tth="D"),
        SearchResult(release_id="5", name="Her 3 The Return 2013.mkv", size=900 * mib, tth="E"),
    ]
    filtered = SearchService._filter_and_rank(results, ["Her"], "2013", None, None)
    assert [result.release_id for result in filtered] == ["1"]


def test_relevance_filter_rejects_longer_unrelated_titles():
    gib = 1024**3
    results = [
        SearchResult(
            release_id="ok1", name="La Ruta (2022) S01 1080p WEB-DL SPANISH", size=10 * gib, item_type="bundle"
        ),
        SearchResult(release_id="ok2", name="La Ruta [2022] [4K] S01", size=23 * gib, item_type="bundle"),
        SearchResult(release_id="ok3", name="la ruta S01", size=7 * gib, item_type="bundle"),
        SearchResult(
            release_id="ok4", name="La Ruta (2022) T1 [A3P 1080p WEBDL]", size=18 * gib, item_type="directory"
        ),
        SearchResult(
            release_id="bad1", name="La ruta del dinero S01 1080p DTS 5 1", size=43 * gib, item_type="bundle"
        ),
        SearchResult(release_id="bad2", name="La Ruta del Sol S01 1080p", size=12 * gib, item_type="bundle"),
    ]
    filtered = SearchService._filter_and_rank(results, ["La Ruta"], None, 1, None, "tv")
    assert {result.release_id for result in filtered} == {"ok1", "ok2", "ok3", "ok4"}


def test_relevance_filter_accepts_bracket_blocks_editions_and_movie_subtitles():
    gib = 1024**3
    tv_results = [
        SearchResult(release_id="mhd", name="La Ruta [MicroHD 1080p] S01", size=5 * gib, item_type="bundle"),
        SearchResult(release_id="plat", name="La Ruta [A3P] S01 1080p", size=8 * gib, item_type="bundle"),
        SearchResult(release_id="mini", name="La Ruta (Miniserie Completa) S01", size=9 * gib, item_type="bundle"),
    ]
    assert {r.release_id for r in SearchService._filter_and_rank(tv_results, ["La Ruta"], None, 1, None, "tv")} == {
        "mhd",
        "plat",
        "mini",
    }

    movie_results = [
        SearchResult(
            release_id="ext",
            name="El Señor de los Anillos (Edición Extendida) (2001) 1080p.mkv",
            size=10 * gib,
        ),
        SearchResult(
            release_id="loc",
            name="Atlantis El imperio perdido (2001) 1080p.mkv",
            size=4 * gib,
        ),
    ]
    assert [
        r.release_id
        for r in SearchService._filter_and_rank([movie_results[0]], ["El Señor de los Anillos"], "2001", None, None)
    ] == ["ext"]
    # Sin TMDB (un solo alias en inglés), una película con el mismo año y raíz coincidente sigue pasando.
    assert [
        r.release_id
        for r in SearchService._filter_and_rank(
            [movie_results[1]], ["Atlantis: The Lost Empire 2001"], "2001", None, None, "movie"
        )
    ] == ["loc"]


def test_deduplicates_matching_file_and_directory_preferring_tth():
    gib = 1024**3
    results = [
        SearchResult(release_id="dir", name="Atlantis El imperio perdido (2001)", size=6 * gib, item_type="directory"),
        SearchResult(
            release_id="file",
            name="Atlantis El imperio perdido (2001).mkv",
            size=6 * gib + 10 * 1024 * 1024,
            item_type="file",
            tth="TTH",
        ),
    ]
    assert [result.release_id for result in SearchService._deduplicate_file_directories(results)] == ["file"]

    tagged = [
        SearchResult(release_id="file", name="Atlantis (2001).mkv", size=2 * gib, tth="TTH"),
        SearchResult(
            release_id="dir",
            name="Atlantis (2001) {tmdb-10865}",
            size=2 * gib,
            item_type="directory",
        ),
    ]
    assert [result.release_id for result in SearchService._deduplicate_file_directories(tagged)] == ["file"]


async def test_adaptive_search_uses_short_title_and_rejects_small_movie_directory():
    mib = 1024 * 1024

    class Metadata:
        async def details(self, *args):
            return MediaMetadata(
                ["Atlantis: El imperio perdido", "Atlantis: The Lost Empire"],
                "Atlantis: El imperio perdido",
                "Atlantis: The Lost Empire",
                "en",
            )

    class AirDC:
        variants = []

        async def search(self, variants, season, extensions, folder_filter=None, quiet=None):
            variant = variants[0]
            self.variants.append(variant)
            assert variant == "Atlantis 2001"
            return [
                SearchResult(
                    release_id="soundtrack",
                    name="2001 ATLANTIS. THE LOST EMPIRE. James Newton Howard",
                    size=171 * mib,
                    item_type="directory",
                ),
                *[
                    SearchResult(
                        release_id=str(index),
                        name=f"Atlantis.2001.1080p.Part{index}.mkv",
                        size=900 * mib,
                        tth=f"TTH{index}",
                    )
                    for index in range(5)
                ],
            ]

    class Repository:
        async def save_releases(self, results):
            pass

    air = AirDC()
    service = SearchService(
        cast(Any, air),
        cast(Any, Metadata()),
        cast(Any, Repository()),
        AsyncTTLCache(60, 1, 10),
        Settings(testing=True),
    )
    results = await service.search("Atlantis: The Lost Empire 2001", "2000", None, "10865", None, None, None)
    assert len(results) == 5
    assert all(result.release_id != "soundtrack" for result in results)
    assert air.variants == ["Atlantis 2001"]


def test_language_inference_requires_distinct_localized_title_and_handles_multi():
    results = [
        SearchResult(release_id="1", name="Atlantis El imperio perdido (2001).mkv", size=1),
        SearchResult(release_id="2", name="Atlantis El imperio perdido (2001) Multi.mkv", size=1),
    ]
    SearchService._infer_languages(
        results,
        MediaMetadata(
            ["Atlantis: El imperio perdido", "Atlantis: The Lost Empire"],
            "Atlantis: El imperio perdido",
            "Atlantis: The Lost Empire",
            "en",
        ),
    )
    assert results[0].languages == ["Spanish"]
    assert results[1].languages == ["Spanish", "English"]

    ambiguous = [SearchResult(release_id="x", name="X.2022.Multi.mkv", size=1)]
    SearchService._infer_languages(ambiguous, MediaMetadata(["X"], "X", "X", "en"))
    assert ambiguous[0].languages == []

    spanish_original = [SearchResult(release_id="es1", name="La Ruta [2022] [4K] S01", size=1)]
    SearchService._infer_languages(spanish_original, MediaMetadata(["La Ruta"], "La Ruta", "La Ruta", "es"))
    assert spanish_original[0].languages == ["Spanish"]


async def test_tmdb_resolves_by_imdb_and_query_and_retries_after_failure():
    calls = {"find": 0, "search": 0, "details": 0}
    fail_once = {"active": True}

    def handler(request: httpx.Request):
        if request.url.path == "/3/find/tt0230011":
            calls["find"] += 1
            if fail_once["active"]:
                fail_once["active"] = False
                return httpx.Response(503)
            return httpx.Response(200, json={"movie_results": [{"id": 10865}]})
        if request.url.path == "/3/search/movie":
            calls["search"] += 1
            if "primary_release_year" in request.url.params:
                calls["search"] -= 1
                return httpx.Response(200, json={"results": []})
            assert request.url.params["query"] == "Atlantis"
            assert request.url.params["year"] == "2001"
            return httpx.Response(200, json={"results": [{"id": 10865}]})
        if request.url.path == "/3/movie/10865":
            calls["details"] += 1
            return httpx.Response(
                200,
                json={
                    "title": "Atlantis: El imperio perdido",
                    "original_title": "Atlantis: The Lost Empire",
                    "original_language": "en",
                    "alternative_titles": {"titles": []},
                },
            )
        return httpx.Response(404)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = MetadataClient(http, "key", cache_ttl=60, failure_cache_ttl=0, cache_size=2)

    # Un fallo transitorio no queda cacheado indefinidamente.
    assert await client.titles("Fallback", imdb_id="0230011", media_type="movie") == ["Fallback"]
    assert await client.titles("Fallback", imdb_id="tt0230011", media_type="movie") == [
        "Atlantis: El imperio perdido",
        "Atlantis: The Lost Empire",
        "Fallback",
    ]
    assert calls["find"] == 2

    # Resolución por query + año cuando no hay IDs externos.
    by_query = await client.titles("Atlantis 2001", media_type="movie")
    assert by_query[:2] == ["Atlantis: El imperio perdido", "Atlantis: The Lost Empire"]
    assert calls["search"] == 1
    await http.aclose()


def test_real_hub_edge_cases_prefixes_sequels_years_ids_and_languages():
    gib = 1024**3

    # 1. Prefijos [Ciclo ...] / [Marvel ...] aceptados y [WALL-E 2008.2] BURN-E / Venom rechazados.
    matrix_results = [
        SearchResult(
            release_id="ciclo",
            name="[Ciclo Keanu Reeves] - Matrix (1999) [Master 4K] [BDremux 1080p] {tmdb-603}.mkv",
            size=32 * gib,
            tth="T1",
        ),
        SearchResult(
            release_id="m1",
            name="[Matrix 1] Matrix (1999) [BDremux][DTS DUAL][HDSpain].mkv",
            size=31 * gib,
            tth="T2",
        ),
        SearchResult(
            release_id="roman",
            name="Matrix I [1999][1080p][Bluray][x264-WiKi][Dual+Subs].mkv",
            size=13 * gib,
            tth="T3",
        ),
    ]
    kept = SearchService._filter_and_rank(matrix_results, ["Matrix", "The Matrix"], "1999", None, None, "movie")
    assert {r.release_id for r in kept} == {"ciclo", "m1", "roman"}

    false_pos = [
        SearchResult(
            release_id="burne",
            name="[WALL-E 2008.2] BURN-E (2008) [1080p][AC3 5.1 DUAL][HDSpain].mkv",
            size=1 * gib,
            tth="T4",
        ),
        SearchResult(
            release_id="venom",
            name="[Marvel Spider-Man 2018] Venom (2018) [Remux HEVC 2160p DV].mkv",
            size=40 * gib,
            tth="T5",
        ),
    ]
    assert SearchService._filter_and_rank([false_pos[0]], ["WALL·E"], "2008", None, None, "movie") == []
    assert (
        SearchService._filter_and_rank(
            [false_pos[1]], ["Spider-Man: Un nuevo universo", "Spider-Man: Into the Spider-Verse"], "2018", None, None
        )
        == []
    )

    # 2. Disney Gallery no puede pasar como The Mandalorian, ni Extras como temporada.
    tv_fp = [
        SearchResult(
            release_id="gallery",
            name="Disney Gallery - Star Wars - The Mandalorian S01E01.1080p.mkv",
            size=2 * gib,
            tth="T6",
        ),
        SearchResult(
            release_id="extras",
            name="Breaking Bad T1 - Extras [BDRip 720p x264 AC3 2.0 VOSE]",
            size=2 * gib,
            item_type="directory",
        ),
    ]
    assert (
        SearchService._filter_and_rank([tv_fp[0]], ["The Mandalorian", "Star Wars: The Mandalorian"], None, 1, 1, "tv")
        == []
    )
    assert SearchService._filter_and_rank([tv_fp[1]], ["Breaking Bad"], None, 1, None, "tv") == []

    # 3. Películas con título numérico ("1917" por TMDB ID sin q) y equivalencias ("Parte dos" <-> "Parte 2").
    year_title = [SearchResult(release_id="y1917", name="1917 (2019) 1080p.mkv", size=6 * gib, tth="T7")]
    ranked_1917 = SearchService._filter_and_rank(year_title, ["1917"], "2019", None, None, "movie")
    assert [r.release_id for r in ranked_1917] == ["y1917"]
    dune_num = [SearchResult(release_id="d2", name="Dune. Parte 2 (2024).mkv", size=8 * gib, tth="T8")]
    assert [
        r.release_id
        for r in SearchService._filter_and_rank(dune_num, ["Dune: Parte dos", "Dune: Part Two"], "2024", None, None)
    ] == ["d2"]

    # 4. IDs externos conflictivos y año de estreno en series (Shogun 1980 vs Shōgun 2024).
    shogun = [
        SearchResult(release_id="s1980", name="Shogun (1980) S01", size=5 * gib, item_type="bundle"),
        SearchResult(
            release_id="s1980id",
            name="Shogun (1980) {tvdb-80284} S01 720p",
            size=7 * gib,
            item_type="bundle",
        ),
        SearchResult(release_id="s2024", name="Shogun (2024) S01 2160p", size=60 * gib, item_type="bundle"),
    ]
    assert [
        r.release_id
        for r in SearchService._filter_and_rank(
            shogun,
            ["Shōgun"],
            None,
            1,
            None,
            "tv",
            tv_first_air_year="2024",
            expected_ids={"tvdb": "392184"},
        )
    ] == ["s2024"]

    # 5. No añadir Spanish a un lanzamiento que declara explícitamente solo inglés.
    en_only = [SearchResult(release_id="en", name="Seven (1995) [2160p AV1 EN ac3 5.0, EN ac3 2.0].mkv", size=9 * gib)]
    SearchService._infer_languages(en_only, MediaMetadata(["Seven", "Se7en"], "Seven", "Se7en", "en"))
    assert en_only[0].languages == ["English"]

    # 6. Deduplicación por misma carpeta padre y prefijo [Atlantis 2001].
    dedup = [
        SearchResult(
            release_id="f",
            name="[Atlantis 2001] Atlantis. El imperio perdido (2001).mkv",
            size=19 * gib,
            item_type="file",
            tth="T9",
            source_cid="C1",
            source_path=(
                "/Movies/Atlantis. El imperio perdido (2001)/"
                "[Atlantis 2001] Atlantis. El imperio perdido (2001).mkv"
            ),
        ),
        SearchResult(
            release_id="d",
            name="Atlantis. El imperio perdido (2001)",
            size=19 * gib,
            item_type="directory",
            source_cid="C1",
            source_path="/Movies/Atlantis. El imperio perdido (2001)/",
        ),
    ]
    assert [r.release_id for r in SearchService._deduplicate_file_directories(dedup)] == ["f"]

    # 7. Carpetas de banda sonora (OST/FLAC) descartadas en búsquedas de temporada TV.
    ost = [
        SearchResult(
            release_id="ost1",
            name="Game of Thrones  Season 1  (2011) OST",
            size=80 * 1024 * 1024,
            item_type="directory",
        ),
        SearchResult(
            release_id="ost2",
            name="Game of Thrones - Season 1 soundtrack [FLAC]",
            size=310 * 1024 * 1024,
            item_type="directory",
        ),
    ]
    assert SearchService._filter_and_rank(ost, ["Game of Thrones"], None, 1, None, "tv") == []


async def test_metadata_resolves_tvdb_via_tmdb_and_falls_back_in_tvmaze():
    def handler(request: httpx.Request):
        if request.url.path == "/3/find/tt0214341":
            return httpx.Response(200, json={"movie_results": [], "tv_results": []})
        if request.url.path == "/3/find/81472":
            assert request.url.params["external_source"] == "tvdb_id"
            return httpx.Response(200, json={"tv_results": [{"id": 12971}]})
        if request.url.path == "/3/tv/12971":
            return httpx.Response(
                200,
                json={
                    "name": "Dragon Ball Z",
                    "original_name": "ドラゴンボールZ",
                    "original_language": "ja",
                    "first_air_date": "1989-04-26",
                    "alternative_titles": {"results": []},
                },
            )
        if request.url.path == "/lookup/shows":
            if request.url.params.get("imdb") == "tt0214341":
                return httpx.Response(404)
            if request.url.params.get("thetvdb") == "81472":
                return httpx.Response(200, json={"id": 210, "name": "Dragon Ball Z", "premiered": "1989-04-26"})
        if request.url.path == "/shows/210/akas":
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = MetadataClient(http, "key")
    md = await client.details(None, imdb_id="tt0214341", tvdb_id="81472", media_type="tv")
    assert "Dragon Ball Z" in md.titles
    assert md.year == "1989"
    assert md.tmdb_id == "12971"
    await http.aclose()


async def test_tv_query_with_year_does_not_require_year_in_release_name():
    gib = 1024**3

    class Metadata:
        async def details(self, *args):
            return MediaMetadata(["Shōgun", "Shogun 2024"], "Shōgun", "Shōgun", "en", "2024", "126308")

    class AirDC:
        async def search(self, variants, season, extensions, folder_filter=None, quiet=None):
            return [
                SearchResult(release_id="new", name="Shogun.S01.2160p.WEB-DL", size=60 * gib, item_type="directory"),
                SearchResult(release_id="old", name="Shogun (1980) S01", size=5 * gib, item_type="bundle"),
            ]

    class Repository:
        async def save_releases(self, results):
            pass

    service = SearchService(
        cast(Any, AirDC()),
        cast(Any, Metadata()),
        cast(Any, Repository()),
        AsyncTTLCache(60, 1, 10),
        Settings(testing=True),
    )
    results = await service.search("Shogun 2024", "5000", None, None, None, 1, None)
    assert [r.release_id for r in results] == ["new"]


async def test_tvmaze_ignores_null_country_non_latin_akas_and_search_variants_skips_non_latin():
    from app.utils.text import search_variants

    def handler(request: httpx.Request):
        if request.url.path == "/lookup/shows":
            return httpx.Response(200, json={"id": 169, "name": "Breaking Bad", "premiered": "2008-01-20"})
        if request.url.path == "/shows/169/akas":
            return httpx.Response(
                200,
                json=[
                    {"name": "שובר שורות", "country": None},
                    {"name": "Breaking Bad", "country": {"code": "ES"}},
                ],
            )
        return httpx.Response(404)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = MetadataClient(http)
    md = await client.details(None, imdb_id="tt0903747", tvdb_id="81189", media_type="tv")
    assert "שובר שורות" not in md.titles
    assert search_variants(["One Piece", "ワンピース", "שובר שורות"]) == ["One Piece"]
    await http.aclose()


def test_round3_filters_apostrophe_acronyms_retitle_tv_year_and_double_episode():
    gib = 1024**3

    # Apóstrofo colapsado: "Ocean's Eleven" -> acepta "Oceans Eleven"
    oceans = [SearchResult(release_id="oc1", name="Oceans Eleven. Hagan juego (2001).mkv", size=3 * gib, tth="O1")]
    assert [
        r.release_id
        for r in SearchService._filter_and_rank(
            oceans, ["Ocean's Eleven. Hagan juego", "Ocean's Eleven"], "2001", None, None, "movie"
        )
    ] == ["oc1"]

    # Siglas con puntos: "E.T." / "A.I." -> acepta "ET" / "AI"
    acronyms = [
        SearchResult(release_id="et1", name="ET El Extraterrestre DTS-HD 7.1 1982.mkv", size=20 * gib, tth="E1"),
    ]
    assert [
        r.release_id
        for r in SearchService._filter_and_rank(acronyms, ["E.T., el extraterrestre"], "1982", None, None, "movie")
    ] == ["et1"]

    # Star Wars (1977) Episodio IV + bypass por [tmdb=11] y unión de alias
    sw_items = [
        SearchResult(
            release_id="sw_id",
            name="La guerra de las galaxias Episodio IV (1977) [tmdb=11] 1080p.mkv",
            size=14 * gib,
            tth="S1",
        ),
        SearchResult(
            release_id="sw_full",
            name="La guerra de las galaxias. Episodio IV - Una nueva esperanza (1977) [4K UHDRip 2160p].mkv",
            size=31 * gib,
            tth="S2",
        ),
    ]
    sw_kept = SearchService._filter_and_rank(
        sw_items,
        ["La guerra de las galaxias", "Star Wars", "Star Wars: Episodio IV – Una nueva esperanza"],
        "1977",
        None,
        None,
        "movie",
        expected_ids={"tmdb": "11"},
    )
    assert {r.release_id for r in sw_kept} == {"sw_id", "sw_full"}

    # Prefijo "La saga Crepúsculo" -> acepta "Crepusculo Amanecer Parte 1 (2011)"
    twilight = [
        SearchResult(
            release_id="tw1",
            name="Crepusculo Amanecer Parte 1 (2011) [BDremux 1080p].mkv",
            size=26 * gib,
            tth="T1",
        )
    ]
    assert [
        r.release_id
        for r in SearchService._filter_and_rank(
            twilight, ["La saga Crepúsculo: Amanecer - Parte 1"], "2011", None, None, "movie"
        )
    ] == ["tw1"]

    # TV year collision: One Piece (1999) rechaza One Piece (2023) S01
    one_piece = [
        SearchResult(release_id="op1999", name="One Piece (1999) S01 1080p", size=3 * gib, item_type="bundle"),
        SearchResult(
            release_id="op2023", name="One Piece (2023) S01 [NF WEB-DL]", size=22 * gib, item_type="directory"
        ),
    ]
    assert [
        r.release_id
        for r in SearchService._filter_and_rank(
            one_piece, ["One Piece"], None, 1, None, "tv", tv_first_air_year="1999"
        )
    ] == ["op1999"]

    # Episodios combinados: Friends 10X17x18 coincide buscando S10E18
    friends_ep = [
        SearchResult(
            release_id="fr18",
            name="Friends 10X17x18 El ultimo [1080p x265].mkv",
            size=1 * gib,
            tth="F1",
        )
    ]
    assert [
        r.release_id for r in SearchService._filter_and_rank(friends_ep, ["Friends"], None, 10, 18, "tv")
    ] == ["fr18"]

    # Una subcarpeta genérica "Season 1" no debe colarse por tener [tvdb=...] solo en source_path
    bare_season = [
        SearchResult(
            release_id="bare_s1",
            name="Season 1",
            size=36 * gib,
            item_type="directory",
            source_path="/Series/Cómo conocí a vuestra madre (2005) [tvdb=75760]/Season 1/",
        )
    ]
    assert (
        SearchService._filter_and_rank(
            bare_season, ["Cómo conocí a vuestra madre"], None, 1, None, "tv", expected_ids={"tvdb": "75760"}
        )
        == []
    )


def test_format_arr_release_title_normalizes_movies_tv_qualities_and_spanish():
    from app.utils.text import format_arr_release_title

    # Película con prefijo [Ciclo], BDremux sin resolución y sin SPANISH explícito
    t1 = format_arr_release_title(
        "[Ciclo Keanu Reeves] - Matrix (1999) [BDremux][DTS DUAL][GrupoHDS].mkv",
        item_type="file",
        media_type="movie",
        year="1999",
        languages=["Spanish"],
        titles=["Matrix"],
    )
    assert t1 == "Matrix (1999) [BDRemux 1080p][DTS DUAL][GrupoHDS] SPANISH.mkv"

    # Película con m2160p, BRM1080 y número de saga al principio (pero 1917 se respeta)
    t2 = format_arr_release_title(
        "03. Dune Parte Dos (2024) BRM1080.mkv",
        item_type="file",
        media_type="movie",
        year="2024",
        languages=["Spanish"],
        titles=["Dune: Parte dos"],
    )
    assert t2 == "Dune Parte Dos (2024) BluRay mHD 1080p SPANISH.mkv"

    t_num = format_arr_release_title(
        "1917 (2019) [m2160p, x265].mkv",
        item_type="file",
        media_type="movie",
        year="2019",
        languages=["Spanish"],
        titles=["1917"],
    )
    assert t_num == "1917 (2019) [mHD 2160p, x265] SPANISH.mkv"

    # Si ya trae un año entre paréntesis (p. ej. 300 (2006) vs TMDB 2007), no duplicar año
    t_dup_y = format_arr_release_title(
        "300 (2006).mkv",
        item_type="file",
        media_type="movie",
        year="2007",
        languages=[],
        titles=["300"],
    )
    assert t_dup_y == "300 (2006).mkv"

    # Serie española con [MEGAPACK], T1, {tmdb-...} y año de alias español
    t3 = format_arr_release_title(
        "[MEGAPACK] Cómo conocí a vuestra madre (2005) {tmdb-1100} - T1 [WEB-DL 1080p x264 Dual][GrupoHDS]",
        item_type="directory",
        media_type="tv",
        season=1,
        languages=["Spanish"],
        titles=["Cómo conocí a vuestra madre"],
        strip_tv_year=True,
    )
    assert t3 == "Cómo conocí a vuestra madre S01 [WEB-DL 1080p x264 Dual][GrupoHDS] SPANISH"

    # Serie 4K con [2024] [4KHDR] delante de S01 y ONE PIECE (2023) {tvdb-...}
    t4 = format_arr_release_title(
        "Fallout [2024] [4KHDR] S01",
        item_type="bundle",
        media_type="tv",
        season=1,
        languages=[],
        titles=["Fallout"],
        strip_tv_year=False,
    )
    assert t4 == "Fallout (2024) S01 2160p HDR"

    t5 = format_arr_release_title(
        "ONE PIECE (2023) {tvdb-392276} S01 2160p WEB-DL EAC3 5.1 x265 SPANISH",
        item_type="bundle",
        media_type="tv",
        season=1,
        languages=["Spanish"],
        titles=["ONE PIECE"],
        strip_tv_year=False,
    )
    assert t5 == "ONE PIECE (2023) S01 2160p WEB-DL EAC3 5.1 x265 SPANISH"

    # Renombrado canónico SkyHook para evitar importBlocked en Sonarr (conserva calidades, CF y SPANISH)
    t6 = format_arr_release_title(
        "Mono Malo (2024) {Tvdb=408436} S01 1080p WEBDL x265 [GrupoHDS]",
        item_type="bundle",
        media_type="tv",
        season=1,
        languages=["Spanish"],
        titles=["Mono Malo", "Bad Monkey"],
        canonical_tv_title="Bad Monkey",
        tv_year="2024",
    )
    assert t6 == "Bad Monkey (2024) S01 1080p WEBDL x265 [GrupoHDS] SPANISH"

    # Episodio suelto con título español -> canónico SkyHook + SPANISH
    t7 = format_arr_release_title(
        "Machos alfa S05E01 [NF WEB-DL 1080p AVC ES DD+ Atmos 5.1][HDO].mkv",
        item_type="file",
        media_type="tv",
        season=5,
        episode=1,
        languages=["Spanish"],
        titles=["Machos alfa", "Alpha Males"],
        canonical_tv_title="Alpha Males",
        tv_year="2022",
    )
    assert t7 == "Alpha Males (2022) S05E01 [NF WEB-DL 1080p AVC ES DD+ Atmos 5.1][HDO] SPANISH.mkv"

    # Ghosts (US) ya incluye desambiguador (US): no duplicar año
    t8 = format_arr_release_title(
        "Fantasmas (2021) T1 [WEB-DL 1080p]",
        item_type="directory",
        media_type="tv",
        season=1,
        languages=["Spanish"],
        titles=["Fantasmas", "Ghosts (US)"],
        canonical_tv_title="Ghosts (US)",
        tv_year="2021",
    )
    assert t8 == "Ghosts (US) S01 [WEB-DL 1080p] SPANISH"

    # Resolución suelta sin 'p' tras marcador de episodio/año (Bright.Minds.7x02.1080.mkv -> 1080p)
    t9 = format_arr_release_title(
        "Bright.Minds.7x02.1080.mkv",
        item_type="file",
        media_type="tv",
        season=7,
        episode=2,
        languages=["Spanish"],
        titles=["Bright Minds"],
    )
    assert t9 == "Bright.Minds.7x02.1080p SPANISH.mkv"


async def test_issue18_and_pr17_skyhook_air_date_homonym_protection():
    from datetime import UTC, datetime

    gib = 1024**3

    # Issue #18 Caso 1: "Si es martes, es asesinato" y "Perdidos en el espacio" no pasan por 'es'/'en'
    tangerines = [
        SearchResult(release_id="bad_si", name="Si es martes, es asesinato S01E01.mkv", size=1 * gib, tth="A"),
        SearchResult(release_id="ok_mand", name="Si la vida te da mandarinas S01E01.mkv", size=1 * gib, tth="B"),
    ]
    assert [
        r.release_id
        for r in SearchService._filter_and_rank(
            tangerines, ["Si la vida te da mandarinas", "When Life Gives You Tangerines"], None, 1, 1, "tv"
        )
    ] == ["ok_mand"]

    perdidos = [
        SearchResult(release_id="bad_en", name="Perdidos en el espacio S01 1080p", size=10 * gib, item_type="bundle"),
        SearchResult(release_id="ok_lost", name="Perdidos (2004) S01 1080p", size=15 * gib, item_type="bundle"),
    ]
    assert [
        r.release_id for r in SearchService._filter_and_rank(perdidos, ["Perdidos", "Lost"], None, 1, None, "tv")
    ] == ["ok_lost"]

    # PR #17: SkyHook metadata (canonical_title + air_dates + shares_title) + filtro por fecha de emisión
    def handler(request: httpx.Request):
        if request.url.path == "/v1/tvdb/shows/en/392276":
            return httpx.Response(
                200,
                json={
                    "title": "ONE PIECE (2023)",
                    "firstAired": "2023-08-31",
                    "episodes": [{"seasonNumber": 1, "episodeNumber": 1, "airDate": "2023-08-31"}],
                },
            )
        return httpx.Response(404)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    md = await MetadataClient(http).details(None, tvdb_id="392276", media_type="tv")
    assert md.canonical_title == "ONE PIECE (2023)"
    assert md.shares_title is True
    assert md.air_dates == {1: {1: "2023-08-31"}}
    await http.aclose()

    old_ts = int(datetime(2021, 5, 1, tzinfo=UTC).timestamp())
    new_ts = int(datetime(2023, 9, 5, tzinfo=UTC).timestamp())
    op_items = [
        SearchResult(
            release_id="anime_old", name="One Piece S01 1080p", size=10 * gib, item_type="bundle", published_at=old_ts
        ),
        SearchResult(
            release_id="live_new", name="One Piece S01 1080p", size=20 * gib, item_type="bundle", published_at=new_ts
        ),
        # Sin fecha (published_at=0): no se descarta en falso
        SearchResult(release_id="no_ts", name="One Piece S01 1080p", size=20 * gib, item_type="bundle", published_at=0),
    ]
    kept = SearchService._filter_and_rank(
        op_items, ["One Piece"], None, 1, None, "tv", tv_first_air_year="2023", metadata=md
    )
    assert {r.release_id for r in kept} == {"live_new", "no_ts"}


async def test_homonymous_tv_series_do_not_collide_in_cache():
    gib = 1024**3

    class Metadata:
        async def details(self, query, imdb_id, tmdb_id, tvdb_id, media_type):
            if tvdb_id == "1980":
                return MediaMetadata(["Shōgun"], "Shōgun", "Shōgun", "en", "1980", None, "Shōgun (1980)")
            return MediaMetadata(["Shōgun"], "Shōgun", "Shōgun", "en", "2024", None, "Shōgun (2024)")

    class AirDC:
        calls = 0

        async def search(self, variants, season, extensions, folder_filter=None, quiet=None):
            self.calls += 1
            return [
                SearchResult(release_id="old", name="Shogun (1980) S01 720p", size=5 * gib, item_type="bundle"),
                SearchResult(release_id="new", name="Shogun (2024) S01 2160p", size=40 * gib, item_type="bundle"),
            ]

    class Repository:
        async def save_releases(self, results):
            pass

    air = AirDC()
    service = SearchService(
        cast(Any, air),
        cast(Any, Metadata()),
        cast(Any, Repository()),
        AsyncTTLCache(60, 1, 10),
        Settings(testing=True, search_min_accepted_results=1),
    )
    r_1980 = await service.search(None, "5000", None, None, "1980", 1, None)
    r_2024 = await service.search(None, "5000", None, None, "2024", 1, None)
    assert [r.release_id for r in r_1980] == ["old"]
    assert [r.release_id for r in r_2024] == ["new"]
    assert air.calls == 2


def _accepted(names, titles, year=None, season=None, media_type="movie", first_air=None, expected=None):
    results = [
        SearchResult(release_id=name, name=name, size=8 * 1024**3, item_type="file", tth=name, published_at=1797000000)
        for name in names
    ]
    ranked = SearchService._filter_and_rank(
        results, titles, year, season, None, media_type, tv_first_air_year=first_air, expected_ids=expected
    )
    return {result.release_id for result in ranked}


def test_tv_year_without_brackets_rejects_homonymous_series():
    names = ["Genesis.2021.S01.1080p", "Genesis.2026.S01.1080p", "Genesis S01 1080p"]
    assert _accepted(names, ["Genesis"], season=1, media_type="tv", first_air="2026") == set(names[1:])
    names = ["1923 S01 1080p", "1923.2022.S01.1080p"]
    assert _accepted(names, ["1923"], season=1, media_type="tv", first_air="2022") == set(names)


def test_tv_title_root_needs_year_or_id():
    names = ["CSI S01", "CSI (2000) S01", "CSI Miami S01", "CSI (2002) S01", "CSI {tvdb-78310} S01"]
    accepted = _accepted(
        names, ["CSI: Miami"], season=1, media_type="tv", first_air="2002", expected={"tvdb": "78310"}
    )
    assert accepted == set(names[2:])
    folder_filter = SearchService._season_folder_filter(["CSI: Miami"], "2002", {"tvdb": "78310"}, 1)
    assert [folder_filter({"name": name}) for name in names] == [False, False, True, True, True]


def test_movie_without_year_needs_id_or_long_title():
    names = [
        "Wonder Woman 1984.mkv",
        "Wonder Woman 1984 {tmdb-464052}.mkv",
        "Wonder Woman 1984 (2021).mkv",
        "Wonder Woman 1984 (2020) (tmdb-999).mkv",
        "Wonder Woman 1984 (2020) {tmdbid-999}.mkv",
    ]
    assert _accepted(names, ["Wonder Woman 1984"], "2020", expected={"tmdb": "464052"}) == set(names[:2])
    names = ["The Matrix.mkv", "The Matrix (1999).mkv", "The Matrix {tmdbid-603}.mkv"]
    assert _accepted(names, ["The Matrix"], "1999", expected={"tmdb": "603"}) == set(names[1:])


STEVE_JOBS = ["Steve Jobs: El hombre en la máquina", "Steve Jobs: The Man in the Machine"]


def _movie_names(names, titles, year, roots, documentary=False, expected=None, path="", others=()):
    results = [
        SearchResult(release_id=n, name=n, size=8 * 1024**3, item_type="directory", source_path=f"{path}/{n}/")
        for n in names
    ]
    metadata = MediaMetadata(
        titles, year=year, foreign_roots=frozenset(roots), foreign_titles=frozenset(others), documentary=documentary
    )
    ranked = SearchService._filter_and_rank(
        results, titles, year, None, None, expected_ids=expected, metadata=metadata
    )
    return {result.release_id for result in ranked}


def test_short_title_of_a_better_known_movie_is_not_the_subtitled_one():
    wrong = [
        "Steve Jobs (2015) [BDRemux 1080p AVC] [DTS(es) DTS-HD(en) Subs(es,en)]",
        "Steve.Jobs.2015.1080p.BluRay.x264",
        "[Biopics] - Steve Jobs [2015]",
        "2015 Steve Jobs [1080p]",
    ]
    right = [
        "Steve Jobs - The Man in the Machine (2015) [1080p]",
        "Steve Jobs. El hombre en la máquina (2015) [WEB-DL 1080p]",
        "Steve Jobs (2015) The Man in the Machine [1080p]",
        "Steve Jobs (2015) {tmdb-324308} [1080p]",
    ]
    ids = {"tmdb": "324308"}
    assert _movie_names(wrong + right, STEVE_JOBS, "2015", {"steve jobs"}, expected=ids) == set(right)
    # Sin otra película más conocida, la raíz con el año sigue valiendo.
    assert _movie_names(wrong + right, STEVE_JOBS, "2015", set(), expected=ids) == set(wrong + right)
    # La propia "Steve Jobs" no se ve afectada.
    assert _movie_names(wrong[:2], ["Steve Jobs"], "2015", set()) == set(wrong[:2])


def test_subtitled_movie_is_kept_when_the_folder_backs_it():
    names = ["Steve Jobs (2015) [1080p]"]
    assert _movie_names(names, STEVE_JOBS, "2015", {"steve jobs"}, path="/Cine/Steve Jobs The Man in the Machine") == {
        *names
    }
    assert _movie_names(names, STEVE_JOBS, "2015", {"steve jobs"}, documentary=True, path="/Documentales") == {*names}
    assert _movie_names(names, STEVE_JOBS, "2015", {"steve jobs"}, documentary=True, path="/Cine") == set()


def test_sequels_of_the_same_year_are_told_apart_by_the_subtitle():
    cases = [
        (["Death Note: El último nombre", "Death Note: The Last Name"], "2006", "death note", "Death Note"),
        (["Sayen: La ruta seca", "Sayen: Desert Road"], "2023", "sayen", "Sayen"),
    ]
    for titles, year, root, first in cases:
        names = [title.replace(":", separator) for title in titles for separator in (" -", ".", "")]
        right = {f"{name} ({year}) [1080p]" for name in names}
        wrong = f"{first} ({year}) [1080p]"
        assert _movie_names([*right, wrong], titles, year, {root}) == right
        # Al pedir la primera, el nombre corto es su título entero y los largos son la otra.
        others = {" ".join(re.findall(r"\w+", strip_diacritics(title).lower())) for title in titles}
        assert _movie_names([*right, wrong], [first], year, set(), others=others) == {wrong}


def test_subtitle_translated_in_another_way_is_kept():
    names = ["Steve Jobs - El hombre de la máquina (2015) [1080p]"]
    assert _movie_names(names, STEVE_JOBS[1:], "2015", {"steve jobs"}) == {*names}


async def test_foreign_roots_come_from_a_better_known_movie_of_the_same_year():
    movies = {
        "324308": ("Steve Jobs: The Man in the Machine", "2015", 265, [{"id": 99}]),
        "10865": ("Atlantis: The Lost Empire", "2001", 5377, []),
        "321697": ("Steve Jobs", "2015", 4564, []),
        "850880": ("Sayen: La ruta seca", "2023", 150, []),
    }
    status = {"search": 200}
    searches = []

    def handler(request: httpx.Request):
        if request.url.path == "/3/search/movie":
            searches.append((request.url.params["query"], request.url.params["primary_release_year"]))
            if status["search"] != 200:
                return httpx.Response(status["search"])
            return httpx.Response(
                200,
                json={
                    "results": [
                        {"id": 321697, "title": "Steve Jobs", "original_title": "Steve Jobs", "vote_count": 4564},
                        {"id": 324308, "title": "Steve Jobs: The Man in the Machine", "vote_count": 265},
                        {"id": 850871, "title": "Sayen", "original_title": "Sayen", "vote_count": 137},
                        {"id": 9, "title": "Steve Jobs: Extended Edition", "vote_count": 900},
                        {"id": 7, "title": "Atlantis", "original_title": "Atlantis", "vote_count": 12},
                        {"id": 8, "title": "Hearts in Atlantis", "original_title": None, "vote_count": 99999},
                    ]
                },
            )
        title, year, votes, genres = movies[request.url.path.rsplit("/", 1)[-1]]
        return httpx.Response(
            200,
            json={"title": title, "original_title": title, "release_date": f"{year}-08-07", "vote_count": votes,
                  "genres": genres},
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = MetadataClient(http, "secreta", failure_cache_ttl=0)
    jobs = await client.details(None, tmdb_id="324308", media_type="movie")
    assert jobs.foreign_roots == {"steve jobs"}
    assert jobs.documentary
    # Una homónima menos conocida no quita "Atlantis (2001)".
    assert (await client.details(None, tmdb_id="10865", media_type="movie")).foreign_roots == frozenset()
    assert searches[:2] == [("Steve Jobs", "2015"), ("Steve Jobs The Man in the Machine", "2015")]
    assert searches[2:] == [("Atlantis", "2001"), ("Atlantis The Lost Empire", "2001")]
    # Basta con que sea conocida; no tiene que superar en votos a la pedida.
    assert (await client.details(None, tmdb_id="850880", media_type="movie")).foreign_roots == {"sayen"}
    # Y al revés: al pedir "Steve Jobs", el documental es la otra.
    film = await client.details(None, tmdb_id="321697", media_type="movie")
    assert (film.foreign_roots, film.foreign_titles) == (frozenset(), {"steve jobs the man in the machine"})
    status["search"] = 503
    failed = await client.details("Steve Jobs", tmdb_id="324308", media_type="movie")
    assert failed.foreign_roots == frozenset()
    assert "Steve Jobs: The Man in the Machine" in failed.titles
    await http.aclose()


def test_first_movie_of_the_saga_with_its_number_is_not_the_subtitled_one():
    titles = ["Death Note: El último nombre", "Death Note: The Last Name"]
    wrong = ["Death Note 1; (2006) [BDRip 1080p]", "Death Note I (2006)", "Death Note (2006) [1080p]"]
    right = ["Death Note 2 El último nombre (2006)", "Death Note El último nombre (2006) [1080p]"]
    kept = _movie_names(wrong + right, titles, "2006", {"death note"})
    assert not kept & set(wrong)
    assert right[1] in kept
    # Al pedir la primera, el 1 sigue valiendo.
    assert _movie_names(wrong, ["Death Note"], "2006", set(), others={"death note the last name"}) == set(wrong)
    # Y si el título pedido ya lleva un 1, no es señal de otra.
    names = ["Saga 1 (2006) [1080p]"]
    assert _movie_names(names, ["Saga: Volumen 1"], "2006", {"saga"}) == set(names)


def test_season_like_words_belong_to_the_movie_title():
    names = ["T2 Trainspotting (2017) [BDRip 1080p]", "T2: Trainspotting (2017).mkv", "T2.Trainspotting.2017.1080p.mkv"]
    others = ["Trainspotting (1996) [1080p].mkv", "T2 (1991).mkv", "Terminator 2 T2 (1991).mkv"]
    assert _accepted(names + others, ["T2 Trainspotting", "T2: Trainspotting"], "2017") == set(names)
    assert _accepted(["Open Season 2 (2008).mkv", "Open Water (2008).mkv"], ["Open Season 2"], "2008") == {
        "Open Season 2 (2008).mkv"
    }
    part = "Harry Potter and the Deathly Hallows"
    endings = ("Part 1 (2010)", "Part I (2010)", "(2010) Part 1", "1 (2010)")
    names = [f"{part} {ending}.mkv" for ending in endings]
    assert _accepted(names, [f"{part}: Part 1"], "2010") == set(names)


def _dated(name, shared, home_release, *, expected=None, folder="Cine 2026"):
    result = SearchResult(
        release_id=name,
        name=name,
        size=5 * 1024**3,
        item_type="file",
        source_path=f"/{folder}/{name}",
        published_at=int(datetime.fromisoformat(shared).replace(tzinfo=UTC).timestamp()),
    )
    metadata = MediaMetadata(["Primetime"], year="2026", home_release=home_release)
    return bool(
        SearchService._filter_and_rank(
            [result], ["Primetime"], "2026", None, None, expected_ids=expected, metadata=metadata
        )
    )


def test_namesake_shared_before_the_home_release_is_rejected():
    name = "Primetime [WEB-DL 1080p x264 EAC3 5.1][Dual][Subs].mkv"
    assert not _dated(name, "2026-10-15", "2026-11-03")
    # Desde unos días antes del estreno, sin fecha conocida o con el fichero mal fechado, no se puede saber.
    assert _dated(name, "2026-10-30", "2026-11-03")
    assert _dated(name, "2026-12-01", "2026-11-03")
    assert _dated(name, "2026-10-15", None)
    assert _dated(name, "2019-10-15", "2026-11-03")
    # El año o el identificador en el nombre, o una copia de cine, bastan para no fiarse solo de la fecha.
    assert _dated("Primetime (2026) [WEB-DL 1080p].mkv", "2026-10-15", "2026-11-03")
    assert _dated("Primetime [WEB-DL] {tmdb-1375441}.mkv", "2026-10-15", "2026-11-03", expected={"tmdb": "1375441"})
    assert _dated("Primetime [TS].mkv", "2026-10-15", "2026-11-03")


def test_folder_identifier_does_not_vouch_for_a_namesake_shared_too_early():
    folder, expected = "Peliculas/Primetime (2026) {tmdb-1375441}", {"tmdb": "1375441"}
    name = "Primetime [WEB-DL 1080p x264 EAC3 5.1][Dual][Subs].mkv"
    assert not _dated(name, "2026-10-15", "2026-11-03", expected=expected, folder=folder)
    assert _dated(name, "2026-12-18", "2026-11-03", expected=expected, folder=folder)
    good = "Primetime.2026.1080p.AMZN.WEB-DL.DDP5.1.Atmos.H.264-CHORTLE.mkv"
    assert _dated(good, "2026-12-18", "2026-11-03", expected=expected)


async def test_home_release_is_the_first_one_outside_cinemas():
    def handler(request: httpx.Request):
        if request.url.path == "/3/search/movie":
            return httpx.Response(200, json={"results": []})
        assert request.url.params["append_to_response"] == "alternative_titles,release_dates"
        days = [(3, "2026-09-23"), (4, "2026-11-10"), (5, "2027-01-26")]
        dates = [{"type": kind, "release_date": f"{day}T00:00:00.000Z"} for kind, day in days]
        spain = [{"type": 4, "release_date": "2026-11-03T00:00:00.000Z"}, {"type": 4, "release_date": ""}]
        countries = [{"iso_3166_1": "US", "release_dates": dates}, {"iso_3166_1": "ES", "release_dates": spain}]
        return httpx.Response(
            200, json={"title": "Primetime", "release_date": "2026-09-23", "release_dates": {"results": countries}}
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    found = await MetadataClient(http, "key").details(None, tmdb_id="1375441", media_type="movie")
    assert found.home_release == "2026-11-03"
    await http.aclose()


async def test_tmdb_key_is_not_logged(caplog):
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(503)))
    await MetadataClient(http, "secreta").details(None, tmdb_id="1", media_type="movie")
    assert "HTTP 503" in caplog.text
    assert "secreta" not in "".join(r.getMessage() for r in caplog.records if r.name.startswith("app"))
    await http.aclose()


def test_discarded_names_are_logged(caplog):
    with caplog.at_level("INFO", logger="app.services.search"):
        _accepted(["Genesis.2021.S01.1080p"], ["Genesis"], season=1, media_type="tv", first_air="2026")
    assert "motivo=year total=1 muestra=['Genesis.2021.S01.1080p (2026-12-11)']" in caplog.text


def test_accepted_movies_are_logged_with_their_folder_and_home_release(caplog):
    with caplog.at_level("INFO", logger="app.services.search"):
        assert _dated("Primetime [WEB-DL].mkv", "2026-12-01", "2026-11-03")
    sample = "Primetime [WEB-DL].mkv (2026-12-01) carpeta='Cine 2026'"
    assert f"estreno_en_casa=2026-11-03 total=1 muestra=[{sample!r}]" in caplog.text


def _variant_service(airdcpp, cache=None, **settings):
    class Metadata:
        async def details(self, query, *args):
            return MediaMetadata(["Uno del todo", "Dos del todo", "Tres del todo"], year="2020")

    class Repository:
        async def save_releases(self, results):
            pass

    values = {"search_max_variants": 3, "search_min_accepted_results": 2, **settings}
    return SearchService(
        cast(Any, airdcpp),
        cast(Any, Metadata()),
        cast(Any, Repository()),
        cache or AsyncTTLCache(60, 60, 50),
        Settings(testing=True).model_copy(update=values),
    )


def _movie(name: str) -> SearchResult:
    title, _, tag = name.partition("|")
    return SearchResult(release_id=name, name=f"{title}.2020{tag}.1080p.mkv", size=2 * 1024**3, item_type="file")


async def test_answer_at_the_deadline_keeps_searching_and_caches_only_the_complete_result():
    searched: list[str] = []

    class AirDC:
        async def search(self, variants, season, extensions, folder_filter=None, quiet=None):
            await asyncio.sleep(0.05)
            searched.extend(variants)
            return [_movie(variants[0].removesuffix(" 2020").replace(" ", "."))]

    service = _variant_service(AirDC(), search_min_accepted_results=9, search_response_deadline=0.08)
    first = await service.search(None, "2000", None, "1", None, None, None)
    assert len(first) == 1
    await asyncio.sleep(0.15)
    second = await service.search(None, "2000", None, "1", None, None, None)
    assert len(second) == 3
    assert len(searched) == 3


async def test_abandoned_search_finishes_and_is_served_from_cache():
    searched: list[str] = []

    class AirDC:
        async def search(self, variants, season, extensions, folder_filter=None, quiet=None):
            await asyncio.sleep(0.03)
            searched.extend(variants)
            return []

    service = _variant_service(AirDC())
    request = asyncio.create_task(service.search(None, "2000", None, "1", None, None, None))
    await asyncio.sleep(0.01)
    request.cancel()
    await asyncio.gather(request, return_exceptions=True)
    await asyncio.sleep(0.15)
    assert len(searched) == 3
    assert await service.search(None, "2000", None, "1", None, None, None) == []
    assert len(searched) == 3


async def test_quiet_variant_lets_the_next_one_start_without_changing_the_result():
    started: list[str] = []
    cancelled: list[str] = []

    class AirDC:
        async def search(self, variants, season, extensions, folder_filter=None, quiet=None):
            name = variants[0]
            started.append(name)
            try:
                if name.startswith("Uno"):
                    cast(asyncio.Event, quiet).set()
                    await asyncio.sleep(0.05)
                    return [_movie("Uno.del.todo"), _movie("Uno.del.todo|.PROPER")]
                await asyncio.sleep(5)
                return [_movie("Dos.del.todo")]
            except asyncio.CancelledError:
                cancelled.append(name)
                raise

    results = await _variant_service(AirDC()).search(None, "2000", None, "1", None, None, None)
    assert len(results) == 2
    assert len(started) == 2
    assert cancelled == started[1:]


def test_series_episodes_and_seasons_are_not_movies():
    titles = ["Death Note: El último nombre", "Death Note: The Last Name", "Death Note"]
    wrong = [
        "Death Note (2006) - S01E01 - Renacimiento [BluRay 1080p].mkv",
        "Death Note (2006) - s01 e02.mkv",
        "Death Note 01x01 Renacimiento (2006).mkv",
        "Death.Note.1x05.2006.1080p.mkv",
        "Death Note (2006) S01E01-E02.mkv",
        "Death Note (2006) S01 [1080p]",
        "Death Note (2006) Temporada 1 [1080p]",
        "Death Note (2006) 1ª Temporada",
        "Death Note (2006) [Cap.101]",
        "Death Note (2006) Serie completa",
    ]
    right = [
        "Death Note (2006) [BDRip 1080p][DTS 5.1x264].mkv",
        "Death Note El último nombre (2006) 1920x1080 AC3 5.1 x264.mkv",
        "Death Note The Last Name (2006) [HEVC x265 10bits].mkv",
        "Death Note (2006) S00E01 [1080p].mkv",
        "Death Note (2006) Parte 2.mkv",
    ]
    assert _accepted(wrong + right, titles, "2006") == set(right)
    declared = "Death Note (2006) {tmdb-16140} S01E01.mkv"
    assert _accepted([declared], titles, "2006", expected={"tmdb": "16140"}) == {declared}
    assert _accepted(["Melania Rea (2026) - S01E01 - El sueño [WEBDL-1080p].mkv"], ["Melania"], "2026") == set()


def test_movies_whose_title_looks_like_a_season_or_episode_are_kept():
    for name, titles, year in (
        ("Open Season 2 (2008) 1080p.mkv", ["Colegas en el bosque 2", "Open Season 2"], "2008"),
        ("4x4 (2019) 1080p.mkv", ["4x4"], "2019"),
        ("5x2 (2004) 1080p.mkv", ["5x2 (Cinco veces dos)", "5x2"], "2004"),
        ("It Capítulo 1 (2017) 1080p.mkv", ["It", "It: Capítulo 1"], "2017"),
    ):
        assert _accepted([name], titles, year) == {name}
    # Una búsqueda de texto que ya pide el episodio lo sigue encontrando.
    assert _accepted(["Death Note S01E01.mkv"], ["Death Note S01E01"]) == {"Death Note S01E01.mkv"}
    # En series no cambia nada.
    assert _accepted(["Death Note S01 1080p"], ["Death Note"], season=1, media_type="tv") == {"Death Note S01 1080p"}
