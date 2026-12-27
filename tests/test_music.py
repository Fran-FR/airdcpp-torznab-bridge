import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.music import MusicSearchService
from app.utils.music import (
    album_match_position,
    artist_matches,
    codec_from_files,
    display_name,
    split_query,
)

MB = 1024 * 1024


def settings(tmp_path, **overrides):
    values = {
        "testing": True,
        "data_dir": tmp_path,
        "airdcpp_url": "http://airdcpp",
        "search_poll_interval": 0.1,
        "search_timeout": 2,
        "search_stable_cycles": 1,
        "music_enabled": True,
        "download_categories": "radarr,sonarr,lidarr",
    }
    values.update(overrides)
    return Settings(**values)


def directory(item_id, name, path, size_mb=300, cid="CID1", files=10):
    return {
        "id": item_id,
        "name": name,
        "path": path,
        "size": size_mb * MB,
        "hits": 1,
        "time": 1_700_000_000,
        "type": {"id": "directory", "files": files, "directories": 0},
        "users": {"count": 1, "user": {"cid": cid, "hub_url": "adcs://hub:1"}},
    }


# --- utilidades de texto


def test_album_match_requires_word_boundaries_and_known_prefix():
    assert album_match_position("Ten", "Ten (1991) [FLAC]", "Pearl Jam") == 0
    assert album_match_position("Ten", "Pearl Jam - Ten", "Pearl Jam") == 0
    assert album_match_position("Ten", "1991 - Ten", "Pearl Jam") == 1
    assert album_match_position("Ten", "Ten Summoner's Tales", "Sting") is None
    assert album_match_position("Ten", "Greatest Hits Ten", "Pearl Jam") is None
    assert album_match_position("Master of Puppets", "Metallica - Master Of Puppets (Remastered)", "Metallica") == 0
    assert album_match_position("Back in Black", "AC-DC - Back In Black - 1980", "AC/DC") == 0
    # Álbum homónimo: en "Metallica - Load" el álbum es "Load".
    assert album_match_position("Metallica", "Metallica - Load", "Metallica") is None
    assert album_match_position("Metallica", "Metallica - Metallica (Remastered)", "Metallica") == 0
    assert album_match_position("Metallica", "1991 - Metallica", "Metallica") == 1
    assert album_match_position("Motomami", "MOTOMAMI Deluxe", "Rosalía") == 0
    assert album_match_position("Hybrid Theory", "Hybrid Theory Live Around The World", "Linkin Park") is None
    assert album_match_position("Hybrid Theory", "Hybrid Theory (Live at Download 2014)", "Linkin Park") == 0
    # Casos reales del hub: scene con guiones bajos, Artista (Año) - Otro Álbum, y prefijos CD/LP.
    assert (
        album_match_position(
            "Master of Puppets", "metallica-master_of_puppets-24-96-web-flac-remastered-2017-obzen", "Metallica"
        )
        == 0
    )
    assert album_match_position("Metallica", "Metallica (1984) - Ride The Lightning [FLAC]", "Metallica") is None
    assert album_match_position("Metallica", "1986 Metallica - Master of Puppets (Remastered)", "Metallica") is None
    assert (
        album_match_position(
            "Metallica",
            "Metallica. [2004] Say Your Prayers Little One - The String Quartet Tribute To Metallica",
            "Metallica",
        )
        is None
    )
    assert (
        album_match_position("Metallica", "metallica-2009-05-04_stockholm_swe-web-flac-2009-pmp", "Metallica") is None
    )
    assert album_match_position("A Night at the Opera", "CD 04 - A Night At The Opera", "Queen") == 2
    assert album_match_position("The Dark Side of the Moon", "LP 09 - The Dark Side Of The Moon", "Pink Floyd") == 2


NORAH = "2010 - \u2026 Featuring Norah Jones (Album)"


def test_album_followed_by_its_artist_is_the_same_album():
    assert album_match_position("Featuring", NORAH, "Norah Jones") == 1
    assert album_match_position("Love", "2006 - Love The Beatles [FLAC]", "The Beatles") == 1
    # El artista tiene que ir entero y cerrar el título.
    assert album_match_position("Featuring", "2010 - Featuring Norah", "Norah Jones") is None
    assert album_match_position("Ten", "1991 - Ten Pearl Jam Covers", "Pearl Jam") is None
    assert album_match_position("Duets", "2010 - Duets feat. Norah Jones", "Norah Jones") is None
    assert album_match_position("Duets", "2010 - Duets & Norah Jones", "Norah Jones") is None
    assert album_match_position("Featuring", "2010 - VA Featuring Norah Jones", "Norah Jones") is None
    assert album_match_position("Featuring", "Tribute - Featuring Norah Jones", "Norah Jones") is None


def test_display_name_drops_the_artist_after_the_album():
    expected = "Norah Jones - \u2026 Featuring (Album) (2010) [FLAC]"
    assert display_name(NORAH, "Norah Jones", "FLAC", "Featuring") == expected
    assert display_name("1991 - Ten - Pearl Jam", "Pearl Jam", "FLAC", "Ten") == "Pearl Jam - Ten (1991) [FLAC]"
    assert display_name("1991 - Metallica", "Metallica", "FLAC", "Metallica") == "Metallica - Metallica (1991) [FLAC]"
    assert display_name("Ten (Pearl Jam)", "Pearl Jam", None, "Ten") == "Pearl Jam - Ten (Pearl Jam)"


def test_free_query_is_split_only_when_the_folder_backs_it():
    query = "Norah Jones Featuring"
    assert split_query(query, NORAH, f"/Musica/{NORAH}/") == ("Norah Jones", "Featuring")
    in_path = split_query(query, "2010 - Featuring", "/Musica/Norah Jones/2010 - Featuring/")
    assert in_path == ("Norah Jones", "Featuring")
    # Discos de otros: la carpeta solo la menciona, o es de un homenaje.
    assert split_query("Norah Jones Duets", "2010 - Duets feat. Norah Jones", "/Musica/Tony Bennett/x/") is None
    assert split_query(query, "2010 - Featuring", "/Musica/Homenaje a Norah Jones/2010 - Featuring/") is None
    # Reparto dudoso: ¿"Pearl Jam" + "Ten Club" o "Pearl Jam Ten" + "Club"?
    assert split_query("Pearl Jam Ten Club", "1991 - Pearl Jam Ten Club", "/Musica/x/") is None


async def test_year_first_folder_is_named_after_the_requested_artist(tmp_path):
    service = MusicSearchService(None, None, None, settings(tmp_path))  # type: ignore[arg-type]
    name = NORAH + " [FLAC]"
    item = directory("1", name, f"/Musica/{name}/")
    expected = ["Norah Jones - \u2026 Featuring (Album) (2010) [FLAC]"]
    assert [score for score, _ in service.filter_and_score([item], None, "Norah Jones", "Featuring")]
    structured = await service._build_results([item], None, "Norah Jones", "Featuring")
    free = await service._build_results([item], "Norah Jones Featuring", None)
    assert [result.name for result in structured] == expected
    assert [result.name for result in free] == expected
    other = directory("2", "2010 - Duets feat. Norah Jones [FLAC]", "/Musica/Tony Bennett/2010 - Duets/")
    unbacked = await service._build_results([other], "Norah Jones Duets", None)
    assert [result.name for result in unbacked] == ["2010 - Duets feat. Norah Jones [FLAC]"]


def test_artist_matches_name_path_articles_and_compact_names():
    assert artist_matches("Metallica", "1991 - Metallica", "/Musica/Metallica/1991 - Metallica/") == (True, True)
    assert artist_matches("The Beatles", "Abbey Road", "/Music/Beatles, The/Abbey Road/") == (False, True)
    assert artist_matches("AC/DC", "Back in Black", "/Music/ACDC/Back in Black/") == (False, True)
    assert artist_matches("Rosalía", "Rosalia - Motomami", "/x/Rosalia - Motomami/") == (True, False)
    assert artist_matches("Sting", "Ten Summoner's Tales", "/Music/Pop/Ten Summoner's Tales/") == (False, False)


def test_display_name_adds_artist_year_and_codec_safely():
    assert display_name("1991 - Metallica", "Metallica", "FLAC") == "Metallica - Metallica (1991) [FLAC]"
    expected = "Metallica - Master of Puppets (1986) [FLAC]"
    assert display_name("1986 - Master of Puppets", "Metallica", "FLAC") == expected
    assert display_name("Back in Black", "AC/DC", "MP3") == "AC DC - Back in Black [MP3]"
    assert display_name("Pearl Jam - Ten [FLAC]", "Pearl Jam", "MP3") == "Pearl Jam - Ten [FLAC]"
    assert display_name("Ten (2009 Remaster)", "Pearl Jam", None) == "Pearl Jam - Ten (2009 Remaster)"
    # Casos vistos en hubs reales (prueba del 2026-12-20)
    assert display_name("0242 - Deep Purple - 1972 - Machine Head", "Deep Purple", None) == (
        "Deep Purple - Machine Head (1972)"
    )
    assert display_name("1986 - Metallica - Master of Puppets (Remastered)", "Metallica", "FLAC") == (
        "Metallica - Master of Puppets (Remastered) (1986) [FLAC]"
    )
    assert display_name("01. Linkin Park - Hybrid Theory (2000)", "Linkin Park", "FLAC") == (
        "Linkin Park - Hybrid Theory (2000) [FLAC]"
    )
    assert display_name("1. Master Of Puppets (Remastered)", "Metallica", None) == (
        "Metallica - Master Of Puppets (Remastered)"
    )
    assert display_name("1984", "Van Halen", "FLAC") == "Van Halen - 1984 [FLAC]"
    assert display_name("1986 Metallica - Master of Puppets (Remastered)", "Metallica", None) == (
        "Metallica - Master of Puppets (Remastered) (1986)"
    )
    assert display_name("(1986) Master Of Puppets (Remastered Deluxe Edition)", "Metallica", None) == (
        "Metallica - Master Of Puppets (Remastered Deluxe Edition) (1986)"
    )
    assert display_name("1986.Master of Puppets", "Metallica", None) == "Metallica - Master of Puppets (1986)"
    assert display_name("1989 (Taylor's Version)", "Taylor Swift", None) == "Taylor Swift - 1989 (Taylor's Version)"
    assert display_name("Metallica - 1986 - Master Of Puppets [Japan Edition]", "Metallica", "FLAC") == (
        "Metallica - Master Of Puppets (1986) [Japan Edition] [FLAC]"
    )
    assert display_name("2008-La ley innata (Album)", "Extremoduro", "FLAC") == (
        "Extremoduro - La ley innata (Album) (2008) [FLAC]"
    )
    assert display_name("1991. Nevermind", "Nirvana", None) == "Nirvana - Nevermind (1991)"
    assert display_name("2008 La Ley Innata", "Extremoduro", None) == "Extremoduro - La Ley Innata (2008)"
    assert display_name("04 -Back In Black", "AC/DC", None) == "AC DC - Back In Black"
    assert display_name("08 The Dark Side Of The Moon", "Pink Floyd", None) == "Pink Floyd - The Dark Side Of The Moon"


def test_codec_from_files_counts_tracks_and_videos():
    names = ["01 - Intro.flac", "02 - Song.flac", "cover.jpg", "03 - Bonus.mp3", "album.cue"]
    assert codec_from_files(names) == ("FLAC", 3, 0)
    assert codec_from_files(["live.mkv", "live.vob"]) == (None, 0, 2)
    assert codec_from_files(["a.opus"]) == ("Opus", 1, 0)


# --- filtro


def test_music_filter_rejects_wrong_album_artist_video_discography_and_size():
    raw = [
        directory(1, "Ten [FLAC]", "/Music/Pearl Jam/Ten [FLAC]/"),
        directory(2, "Ten Summoner's Tales", "/Music/Sting/Ten Summoner's Tales/"),
        directory(3, "Ten", "/Music/Other Band/Ten/"),
        directory(4, "Pearl Jam - Ten Live 1080p", "/Video/Pearl Jam - Ten Live 1080p/", size_mb=4000),
        directory(5, "Pearl Jam - Discography", "/Music/Pearl Jam - Discography/", size_mb=9000),
        directory(6, "Pearl Jam - Ten", "/Music/Pearl Jam - Ten/", size_mb=1),
        {**directory(7, "Ten.flac", "/Music/Pearl Jam/Ten.flac"), "type": {"id": "file"}},
        directory(8, "Pearl Jam - Ten (Deluxe)", "/Music/Pearl Jam - Ten (Deluxe)/"),
    ]
    accepted = MusicSearchService.filter_and_score(raw, None, "Pearl Jam", "Ten")
    assert [item["id"] for _, item in sorted(accepted, key=lambda entry: -entry[0])] == [8, 1]


def test_music_variants_skip_short_generic_album_alone():
    assert MusicSearchService.variants(None, "Pearl Jam", "Ten") == ["Pearl Jam Ten"]
    assert MusicSearchService.variants(None, "Rosalía", "Motomami") == [
        "Rosalía Motomami",
        "Rosalia Motomami",
        "Motomami",
    ]
    assert MusicSearchService.variants("metallica 1991", None, None) == ["metallica 1991"]
    assert MusicSearchService.variants(None, "AC/DC", "Back in Black") == [
        "ACDC Back in Black",
        "AC DC Back in Black",
        "Back in Black",
    ]


def test_music_filter_rejects_self_titled_artist_root_and_covers_dirs():
    raw = [
        {
            **directory(1, "Metallica", "/Musica/Discografias/Metallica/", size_mb=11000),
            "type": {"id": "directory", "files": 120, "directories": 12},
        },
        directory(2, "Metallica (1991)", "/Share/Musica/Metallica/Metallica (1991)/", size_mb=444),
        directory(
            3,
            "The Dark Side of the Moon [SMAS-11163]",
            "/Musica/PINK FLOYD/[Covers]/The Dark Side of the Moon [SMAS-11163]/",
            size_mb=193,
        ),
    ]
    accepted = MusicSearchService.filter_and_score(raw, None, "Metallica", "Metallica")
    assert [item["id"] for _, item in accepted] == [2]
    assert MusicSearchService.filter_and_score([raw[2]], None, "Pink Floyd", "The Dark Side of the Moon") == []


CONFIRMED_SELF_TITLED = [
    ("1994 - Low", "/Musica/Low/1994 - Low/"),
    ("Low (Deluxe Edition)", "/Musica/Low [FLAC]/Low (Deluxe Edition)/"),
    ("Low", "/Musica/012. Low/Low/"),
    ("Low (1994)", "/Musica/Low - Discografia/Low (1994)/"),
    ("Low (1994)", "/Musica/L/Low Discografia FLAC/Albums/Low (1994)/"),
    ("Low (1994)", "/Musica/Low (1994-2021) [FLAC]/Low (1994)/"),
    ("Low (Deluxe)", "/Musica/Low (US)/Low (Deluxe)/"),
    ("Low - Low (Remastered)", "/Varios/Low - Low (Remastered)/"),
    ("Low Low (1994)", "/Varios/Low Low (1994)/"),
    ("1994 - Low - Low", "/Varios/1994 - Low - Low/"),
    ("low-low-web-flac-1994-grp", "/Varios/low-low-web-flac-1994-grp/"),
    # Sin artista a la vista, pero con el año pedido bajo una carpeta que no dice nada.
    ("Low (1994) [FLAC]", "/Musica/FLAC/Low (1994) [FLAC]/"),
    ("1994 - Low", "/Musica/L/1994 - Low/"),
]
UNCONFIRMED_SELF_TITLED = [
    ("1977 - Low (1991 EMI)", "/M/David Bowie/1977 - Low (1991 EMI)/", "David Bowie - Low (1991 EMI) (1977) [FLAC]"),
    ("Low (1994)", "/Musica/Otro Grupo/Low (1994)/", "Otro Grupo - Low (1994) [FLAC]"),
    ("Low (Deluxe Remixes)", "/Musica/Low (Deluxe Remixes)/", "Artista sin confirmar - Low (Deluxe Remixes) [FLAC]"),
    ("Low (Low Remixes)", "/Musica/Varios/Low (Low Remixes)/", "Varios - Low (Low Remixes) [FLAC]"),
    ("Low (1977)", "/Musica/Low Quality/Low (1977)/", "Artista sin confirmar - Low (1977) [FLAC]"),
    ("Low (1991 EMI)", "/Musica/David Bowie/1977 - Low/Low (1991 EMI)/", "1977 - Low - Low (1991 EMI) [FLAC]"),
]


async def shown_names(tmp_path, monkeypatch, raw, query, artist, album, year=None, **overrides):
    app = create_app(settings(tmp_path, music_inspect_max=0, **overrides))
    searched = []
    with TestClient(app):
        service = app.state.music_service

        async def search_directories(variant, quiet=None):
            searched.append(variant)
            return raw

        async def save_releases(results):
            return None

        monkeypatch.setattr(service.airdcpp, "search_directories", search_directories)
        monkeypatch.setattr(service.repository, "save_releases", save_releases)
        results = await service.search(query, artist, album, year)
    return [result.name for result in results], searched


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "path"), CONFIRMED_SELF_TITLED)
async def test_self_titled_album_backed_by_the_artist_is_still_offered(tmp_path, monkeypatch, name, path):
    names, _ = await shown_names(tmp_path, monkeypatch, [directory(1, name, path)], None, "Low", "Low", "1994")
    assert len(names) == 1
    assert names[0].lower().startswith("low - low")


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "path", "expected"), UNCONFIRMED_SELF_TITLED)
async def test_same_title_from_another_artist_is_not_attributed(tmp_path, monkeypatch, name, path, expected):
    raw = [directory(1, name + " [FLAC]", path)]
    names, _ = await shown_names(tmp_path, monkeypatch, raw, None, "Low", "Low", "1994")
    # Sigue a la vista para la búsqueda manual, pero no como "Low - Low".
    assert names == [expected]


@pytest.mark.asyncio
async def test_doubtful_self_titled_goes_last_and_does_not_stop_the_search(tmp_path, monkeypatch):
    raw = [
        directory(1, "Metallica (1999)", "/Musica/Otro Grupo/Metallica (1999)/", size_mb=900, cid="A"),
        directory(2, "Metallica (1991)", "/Musica/Metallica/Metallica (1991)/", size_mb=300, cid="B"),
    ]
    options = {"search_min_accepted_results": 2}
    names, searched = await shown_names(
        tmp_path, monkeypatch, raw, None, "Metallica", "Metallica", "1991", **options
    )
    assert names == ["Metallica - Metallica (1991)", "Otro Grupo - Metallica (1999)"]
    assert searched == ["Metallica Metallica", "Metallica"]


LABEL = " [WEB FLAC][Dua Lipa Limited][825646480395]"
DUA_LIPA = [
    "[2017.06.02] Dua Lipa - Dua Lipa (FLAC)",
    "2017 - Dua Lipa",
    "Dua Lipa (2017)",
    "Dua Lipa - Dua Lipa (Complete Edition 2018)",
    "2017 - Dua Lipa - Dua Lipa",
    "2017 - Dua Lipa - Deluxe Edition",
    "2017 - Dua Lipa - [FLAC]",
    "01 - 2017 - Dua Lipa (Deluxe)",
    "Dua Lipa (2017) Complete Edition",
    "Dua Lipa (2021) Remastered",
    "Dua Lipa (2021) Dua Lipa",
    "dua_lipa-dua_lipa-web-flac-2017-grp",
]
OTHER_DUA_LIPA = [
    ("2016 - Dua Lipa - New Love (Remixes)", "Dua Lipa - New Love (Remixes) (2016)"),
    ("2016 - Dua Lipa - Last Dance (Remixes)", "Dua Lipa - Last Dance (Remixes) (2016)"),
    ("2017 - Dua Lipa - Thinking 'Bout You (Decco Remix)", "Dua Lipa - Thinking 'Bout You (Decco Remix) (2017)"),
    ("[2016.09.30] Dua Lipa - New Love (Remixes)", "[2016.09.30] Dua Lipa - New Love (Remixes)"),
    ("01 - Dua Lipa - 2016 - New Love (Remixes)", "Dua Lipa - 2016 - New Love (Remixes)"),
    ("Dua Lipa (2016) New Love (Remixes)", "Dua Lipa (2016) New Love (Remixes)"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("name", DUA_LIPA)
async def test_right_self_titled_album_is_offered_as_before(tmp_path, monkeypatch, name):
    raw = [directory(1, name + LABEL, f"/Musica/Dua Lipa/{name}/")]
    names, _ = await shown_names(tmp_path, monkeypatch, raw, None, "Dua Lipa", "Dua Lipa", "2017")
    assert len(names) == 1
    assert names[0].lower().startswith("dua lipa - dua")


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "shown"), OTHER_DUA_LIPA)
async def test_single_by_the_same_artist_is_not_the_self_titled_album(tmp_path, monkeypatch, name, shown):
    raw = [directory(1, name + LABEL, f"/Musica/Dua Lipa/{name}/")]
    names, _ = await shown_names(tmp_path, monkeypatch, raw, None, "Dua Lipa", "Dua Lipa", "2017")
    assert names == [f"Disco sin confirmar - {shown}{LABEL}"]


@pytest.mark.asyncio
async def test_single_in_the_free_query_is_not_the_self_titled_album(tmp_path, monkeypatch):
    raw = [
        directory(1, "Dua Lipa - Thinking 'Bout You (2017)" + LABEL, "/Musica/x/", cid="A"),
        directory(2, "Dua Lipa - Dua Lipa (2017)" + LABEL, "/Musica/y/", cid="B"),
    ]
    names, _ = await shown_names(tmp_path, monkeypatch, raw, "Dua Lipa Dua Lipa 2017", None, None)
    assert sorted(names) == [
        "Disco sin confirmar - Dua Lipa - Thinking 'Bout You (2017)" + LABEL,
        "Dua Lipa - Dua Lipa (2017)" + LABEL,
    ]


def test_free_query_with_year_needs_the_artist_too():
    assert split_query("Low Low 1994", "1977 - Low 1994", "/Musica/David Bowie/1977 - Low 1994/") is None
    assert split_query("Low Low 1994", "01 - Low 1994", "/Musica/Low/01 - Low 1994/") == ("Low", "Low 1994")


def test_year_reaches_the_music_service(tmp_path, monkeypatch):
    app = create_app(settings(tmp_path))
    received = []

    async def search(*args):
        received.append(args)
        return []

    with TestClient(app) as client:
        monkeypatch.setattr(app.state.music_service, "search", search)
        client.get("/torznab/api", params={"t": "music", "artist": "Low", "album": "Low", "year": "1994"})
    assert received == [(None, "Low", "Low", "1994")]


@pytest.mark.parametrize(
    ("folder", "artist", "album", "expected"),
    [
        ("[2017.06.02] Dua Lipa - Dua Lipa (FLAC)", "Dua Lipa", "Dua Lipa", "Dua Lipa - Dua Lipa (FLAC) (2017)"),
        ("[2017.06.02] Dua Lipa", "Dua Lipa", "Dua Lipa", "Dua Lipa - Dua Lipa (2017)"),
        ("(2020-03-27) Future Nostalgia", "Dua Lipa", "Future Nostalgia", "Dua Lipa - Future Nostalgia (2020)"),
        ("1994.02.18 - Low - I Could Live in Hope", "Low", "I Could Live in Hope", "Low - I Could Live in Hope (1994)"),
        ("Low - 2020.03.27 - Trust", "Low", "Trust", "Low - Trust (2020)"),
        ("[2014.10.27] Taylor Swift - 1989", "Taylor Swift", "1989", "Taylor Swift - 1989 (2014)"),
        # La fecha forma parte del título, o no se sabe qué disco es: se deja entera.
        ("1977.05.08 Barton Hall", "Grateful Dead", "1977.05.08 Barton Hall", "Grateful Dead - 1977.05.08 Barton Hall"),
        ("1977.05.08 - Barton Hall", "Grateful Dead", None, "Grateful Dead - 1977.05.08 - Barton Hall"),
        ("1986.Master of Puppets", "Metallica", "Master of Puppets", "Metallica - Master of Puppets (1986)"),
    ],
)
def test_release_date_before_the_name_is_not_cut(folder, artist, album, expected):
    assert display_name(folder, artist, None, album) == expected


# --- API


def test_caps_advertise_music_only_when_enabled(tmp_path):
    with TestClient(create_app(settings(tmp_path))) as client:
        caps = client.get("/torznab/api", params={"t": "caps"}).text
        assert '<music-search available="yes" supportedParams="q,artist,album"' in caps
        assert 'id="3000"' in caps
    with TestClient(create_app(settings(tmp_path, music_enabled=False))) as client:
        caps = client.get("/torznab/api", params={"t": "caps"}).text
        assert '<music-search available="no"' in caps
        assert 'id="3000"' not in caps
        bad = client.get("/torznab/api", params={"t": "music", "artist": "Metallica"})
        assert bad.status_code == 400
        assert 'code="200"' in bad.text


def test_music_validation_result_uses_audio_category(tmp_path):
    with TestClient(create_app(settings(tmp_path))) as client:
        response = client.get("/torznab/api", params={"t": "music", "cat": "3000,3010,3040"})
        assert response.status_code == 200
        assert 'name="category" value="3000"' in response.text
        assert "Resultado de validación" in response.text


def test_music_search_inspects_folder_names_result_and_downloads_folder(tmp_path):
    app = create_app(settings(tmp_path, search_min_accepted_results=1))
    calls = []
    with respx.mock:
        respx.post("http://airdcpp/api/v1/search").mock(return_value=httpx.Response(200, json={"id": 9}))

        def hub_search(request):
            calls.append(("hub_search", request.content.decode()))
            return httpx.Response(204)

        respx.post("http://airdcpp/api/v1/search/9/hub_search").mock(side_effect=hub_search)
        respx.get("http://airdcpp/api/v1/search/9/results/0/1000").mock(
            return_value=httpx.Response(
                200,
                json=[
                    directory(1, "1991 - Metallica", "/Musica/Metallica/1991 - Metallica/", size_mb=450),
                    directory(2, "Metallica - Load", "/Musica/Metallica - Load/", cid="CID2"),
                ],
            )
        )
        respx.delete("http://airdcpp/api/v1/search/9").mock(return_value=httpx.Response(204))
        respx.get("http://airdcpp/api/v1/filelists").mock(return_value=httpx.Response(200, json=[]))
        respx.post("http://airdcpp/api/v1/filelists").mock(return_value=httpx.Response(200, json={"id": "CID1"}))
        respx.get("http://airdcpp/api/v1/filelists/CID1").mock(
            return_value=httpx.Response(
                200,
                json={"state": {"id": "loaded"}, "location": {"path": "/Musica/Metallica/1991 - Metallica/"}},
            )
        )
        respx.get("http://airdcpp/api/v1/filelists/CID1/items/0/1000").mock(
            return_value=httpx.Response(
                200,
                json={
                    "list_path": "/Musica/Metallica/1991 - Metallica/",
                    "items": [
                        {"name": f"{n:02d} - Track.flac", "size": 30 * MB, "type": {"id": "file"}}
                        for n in range(1, 13)
                    ]
                    + [{"name": "folder.jpg", "size": 1, "type": {"id": "file"}}],
                },
            )
        )
        respx.delete("http://airdcpp/api/v1/filelists/CID1").mock(return_value=httpx.Response(204))
        download = respx.post("http://airdcpp/api/v1/filelists/directory_downloads").mock(
            return_value=httpx.Response(200, json={"id": 77})
        )
        respx.get("http://airdcpp/api/v1/filelists/directory_downloads/77").mock(
            return_value=httpx.Response(200, json={"queue_info": {"bundle": {"id": 555}}})
        )

        with TestClient(app) as client:
            response = client.get(
                "/torznab/api",
                params={"t": "music", "artist": "Metallica", "album": "Metallica", "cat": "3000,3040"},
            )
            assert response.status_code == 200
            text = response.text
            assert "Metallica - Metallica (1991) [FLAC]" in text
            assert "Metallica - Load" not in text
            assert 'name="category" value="3000"' in text
            assert '"file_type": "directory"' in calls[0][1] or '"file_type":"directory"' in calls[0][1]

            release_id = text.split("urn:btih:", 1)[1][:40]
            added = client.post(
                "/api/v2/torrents/add", data={"urls": f"magnet:?xt=urn:btih:{release_id}", "category": "lidarr"}
            )
            assert added.text == "Ok."
            body = download.calls.last.request.content.decode()
            assert "/Musica/Metallica/1991 - Metallica/" in body
            assert "Metallica - Metallica (1991) [FLAC]" in body
            respx.get("http://airdcpp/api/v1/queue/bundles/0/1000").mock(
                return_value=httpx.Response(
                    200, json=[{"id": 555, "size": 360 * MB, "downloaded_bytes": 0, "status": {"id": "queued"}}]
                )
            )
            info = client.get("/api/v2/torrents/info", params={"category": "lidarr"})
            assert info.status_code == 200
            (torrent,) = info.json()
            assert torrent["category"] == "lidarr"
            assert torrent["content_path"].endswith("/Metallica - Metallica (1991) [FLAC]")


def test_audio_category_without_music_returns_no_video_results(tmp_path):
    with TestClient(create_app(settings(tmp_path, music_enabled=False))) as client:
        response = client.get("/torznab/api", params={"t": "search", "q": "Metallica", "cat": "3000"})
        assert response.status_code == 200
        assert "<item>" not in response.text


def test_music_build_results_skips_unnavigable_dedups_cid_and_generic_parent(tmp_path):
    app = create_app(settings(tmp_path, search_min_accepted_results=1))
    filelist_opens = []
    with respx.mock:
        respx.post("http://airdcpp/api/v1/search").mock(return_value=httpx.Response(200, json={"id": 11}))
        respx.post("http://airdcpp/api/v1/search/11/hub_search").mock(return_value=httpx.Response(204))
        respx.get("http://airdcpp/api/v1/search/11/results/0/1000").mock(
            return_value=httpx.Response(
                200,
                json=[
                    directory(1, "Master of Puppets", "/Musica/FLAC/Master of Puppets/", cid="CID1"),
                    directory(2, "Master of Puppets Deluxe", "/Musica/FLAC/Master of Puppets Deluxe/", cid="CID1"),
                    {
                        "id": 3,
                        "name": "Master of Puppets Missing Source",
                        "path": "",
                        "size": 300 * MB,
                        "type": {"id": "directory"},
                    },
                ],
            )
        )
        respx.delete("http://airdcpp/api/v1/search/11").mock(return_value=httpx.Response(204))
        respx.get("http://airdcpp/api/v1/filelists").mock(return_value=httpx.Response(200, json=[]))

        def open_filelist(request):
            filelist_opens.append(request.content.decode())
            return httpx.Response(200, json={"id": "CID1"})

        respx.post("http://airdcpp/api/v1/filelists").mock(side_effect=open_filelist)
        respx.get("http://airdcpp/api/v1/filelists/CID1").mock(
            return_value=httpx.Response(
                200,
                json={"state": {"id": "loaded"}, "location": {"path": "/Musica/FLAC/Master of Puppets/"}},
            )
        )
        respx.get("http://airdcpp/api/v1/filelists/CID1/items/0/1000").mock(
            return_value=httpx.Response(
                200,
                json={
                    "list_path": "/Musica/FLAC/Master of Puppets/",
                    "items": [{"name": "01 - Battery.flac", "size": 30 * MB, "type": {"id": "file"}}],
                },
            )
        )
        respx.delete("http://airdcpp/api/v1/filelists/CID1").mock(return_value=httpx.Response(204))

        with TestClient(app) as client:
            response = client.get("/torznab/api", params={"t": "music", "q": "Master of Puppets", "cat": "3000"})
            assert response.status_code == 200
            text = response.text
            assert "FLAC - Master of Puppets" not in text
            assert "<title>Master of Puppets [FLAC]</title>" in text
            assert "Missing Source" not in text
            # Solo se inspecciona una carpeta por CID.
            assert len(filelist_opens) == 1
