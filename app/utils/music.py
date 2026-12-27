"""Utilidades de texto para búsquedas de música (Lidarr y compatibles).

En las comparticiones DC++ un álbum suele ser una carpeta y el artista aparece en
el nombre de la carpeta o en una carpeta superior::

    /Musica/Metallica/1991 - Metallica [FLAC]/
    /Music/Metallica - Master of Puppets (1986)/

Lidarr reconoce los lanzamientos por su título ("Artista - Álbum (Año) [Códec]") y
obtiene la calidad del códec y la tasa de bits del título, así que el bridge
construye un nombre sintético con esa forma cuando la carpeta no la tiene.
"""

import re

from app.utils.text import normalize_text

# Palabras que no distinguen artistas ni álbumes ("The Beatles" / "Beatles, The",
# "Simon & Garfunkel" / "Simon and Garfunkel").
_LOOSE_STOPWORDS = frozenset({"the", "and"})
_YEAR_RE = re.compile(r"^(?:19|20)\d{2}$")
_NUMBER_PART_RE = re.compile(r"^[\[(]?(\d{1,4})[\])]?\.?$")
_LEADING_INDEX_RE = re.compile(r"^(?:\d{1,3}[.)]\s+|\d{1,3}\s*-\s*(?=\S)|0\d\s+(?=[A-Za-zÁÉÍÓÚáéíóúÑñ]))")
# Año pegado delante dentro de un bloque " - " ("1986 Metallica", "(1986) Álbum").
_HEAD_YEAR_RE = re.compile(r"^[\[(]?((?:19|20)\d{2})[\])]?[ ._]+(\S.*)$")
# En el título final quitamos años inequívocos delante: "(1986) Álbum", "1986.Álbum",
# "1986. Álbum", "1986-Álbum", o "1986 Álbum" (pero nunca "1989 (Taylor's Version)" ni "1984").
_REST_YEAR_RE = re.compile(
    r"^(?:[\[(]((?:19|20)\d{2})[\])][ ._-]*|((?:19|20)\d{2})(?:\.[ ]*|-(?!\d)|[ ]+(?=[A-Za-zÁÉÍÓÚáéíóúÑñ])))(\S.*)$"
)
# Fecha completa delante: "[2017.06.02] Artista - Álbum", "2017-06-02 - Álbum".
_HEAD_DATE_RE = re.compile(
    r"^[\[(]?((?:19|20)\d{2})([._-])(?:0[1-9]|1[0-2])\2(?:0[1-9]|[12]\d|3[01])(?!\d)[\])]?[\s._-]*"
)
_INVALID_NAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_PREFIX_DISC_RE = re.compile(r"^(?:cd\d*|disc\d*|disco\d*|lp\d*)$")

# Palabras que pueden seguir al título del álbum sin que sea otro álbum distinto.
_ALBUM_BOUNDARY_WORDS = frozenset(
    {
        "deluxe", "edition", "edicion", "remaster", "remastered", "remasterizado", "expanded", "anniversary",
        "special", "limited", "bonus", "reissue", "ep", "single", "lp", "vinyl", "vinilo", "cd", "cd1",
        "cd2", "cd3", "cd4", "2cd", "3cd", "4cd", "10cd", "box", "boxset", "album", "disc", "disco", "web",
        "flac", "mp3", "aac", "m4a", "alac", "ogg", "opus", "wav", "ape", "wv", "lossless", "320", "320kbps",
        "256", "256kbps", "192", "v0", "v2", "vbr", "cbr", "kbps", "16bit", "24bit", "16", "24", "44", "48",
        "96", "192khz", "5", "hi", "hires", "mqa", "sacd", "dsd", "shm", "mono", "stereo", "japan", "jp",
        "us", "uk", "eu", "cat", "scene",
    }
)
_VIDEO_WORDS = frozenset(
    {
        "1080p", "720p", "2160p", "480p", "x264", "x265", "h264", "h265", "hevc", "xvid", "divx", "bdrip",
        "brrip", "dvdrip", "webrip", "webdl", "hdtv", "remux", "mkv", "avi", "mp4",
    }
)
_DISCOGRAPHY_WORDS = frozenset({"discography", "discografia", "discographie", "anthology", "collection"})
# Palabras que pueden acompañar al artista en su carpeta ("Low Discografia FLAC").
_ARTIST_FOLDER_WORDS = _DISCOGRAPHY_WORDS | frozenset(
    {
        "albums", "discos", "completa", "complete", "flac", "mp3", "aac", "m4a", "alac", "lossless", "hires",
        "band", "banda", "grupo", "us", "usa", "uk",
    }
)
_CODEC_IN_NAME_RE = re.compile(
    r"\b(?:web)?flac(?:24)?\b|\balac\b|\bmp3\b|\baac\b|\bm4a\b|\bogg\b|\bvorbis\b|\bopus\b|\bwav\b|\bape\b"
    r"|\bwavpack\b|\bwma\b",
    re.I,
)
# Carpetas contenedoras que no dicen de quién es un álbum.
GENERIC_MUSIC_DIRS = frozenset(
    {
        "music",
        "musica",
        "muzik",
        "audio",
        "flac",
        "mp3",
        "lossless",
        "albums",
        "album",
        "discos",
        "studio",
        "artistas",
        "artists",
        "discografia",
        "discografias",
        "discography",
        "bandas sonoras",
        "soundtracks",
        "soundtrack",
        "ost",
        "bso",
        "conciertos",
        "rock",
        "metal",
        "pop",
        "jazz",
        "redacted",
        "downloads",
        "descargas",
        "share",
        "shared",
        "media",
        "torrent",
        "torrents",
        "airdcpp",
        "dc",
    }
)
# Extensión -> etiqueta que el parser de calidad de Lidarr reconoce. Las etiquetas
# que Lidarr solo detecta entre corchetes (APE, Opus) se añaden siempre así.
AUDIO_EXTENSIONS = {
    ".flac": "FLAC",
    ".mp3": "MP3",
    ".m4a": "M4A",
    ".aac": "AAC",
    ".ogg": "OGG",
    ".opus": "Opus",
    ".wav": "WAV",
    ".ape": "APE",
    ".wv": "WavPack",
    ".wma": "WMA",
}
VIDEO_EXTENSIONS = (".mkv", ".avi", ".mp4", ".m4v", ".mov", ".wmv", ".mpg", ".mpeg", ".vob", ".iso")


def loose_words(value: str) -> list[str]:
    return [word for word in normalize_text(value).split() if word not in _LOOSE_STOPWORDS]


def _find_phrase(words: list[str], phrase: list[str]) -> int | None:
    if not phrase:
        return None
    size = len(phrase)
    for index in range(len(words) - size + 1):
        if words[index : index + size] == phrase:
            return index
    return None


def path_segments(path: str | None) -> list[str]:
    return [segment for segment in (path or "").replace("\\", "/").split("/") if segment]


def artist_matches(artist: str, folder_name: str, path: str | None) -> tuple[bool, bool]:
    """Devuelve (en_nombre, en_ruta) según dónde aparece el artista."""
    phrase = loose_words(artist)
    if not phrase:
        return False, False
    compact = "".join(phrase)

    def contains(value: str) -> bool:
        words = loose_words(value)
        # "AC/DC" frente a "ACDC": se compara también sin separadores, pero solo
        # contra el segmento completo o su parte anterior a " - ".
        heads = {"".join(words), "".join(loose_words(value.split(" - ", 1)[0]))}
        return _find_phrase(words, phrase) is not None or compact in heads

    in_name = contains(folder_name)
    parents = path_segments(path)[:-1]
    in_path = any(contains(segment) for segment in parents)
    return in_name, in_path


_ARTIST_SEPARATOR_RE = re.compile(r"\s+[-\u2013\u2014]\s+")
_TRAILING_BRACKET_YEAR_RE = re.compile(r"\s*[\[(](?:19|20)\d{2}[\])]\s*$")
_LEADING_PREFIX_NUM_RE = re.compile(r"^(?:[\[(]?(?:19|20)\d{2}[\])]?|\d{1,4}[.)]?)[ ._-]+")
_ALBUM_ARTIST_GAP_RE = re.compile(r"^[\s._\-\u2013\u2014\u2026]*(?:the[\s._]+)?$", re.I)
_BRACKETS_RE = re.compile(r"[\[({][^\])}]*[\])}]")
_YEAR_RANGE_RE = re.compile(r"[\[(]?\b(?:19|20)\d{2}\s*[-\u2013]\s*(?:19|20)\d{2}\b[\])]?")
_TRAILING_YEAR_RE = re.compile(r"\s(?:19|20)\d{2}$")
_YEAR_AFTER_ARTIST_RE = re.compile(r"[\s._-]+(?:[\[(](?=\d{4}[\])]))?((?:19|20)\d{2})[\])]?(?=[\s._-]|$)")
_TRIBUTE_RE = re.compile(r"\btribute\b", re.I)


def split_artist_prefix(folder_name: str, artist: str | None) -> str | None:
    """Devuelve el resto tras un prefijo de artista ("Artista - ", "Año Artista - ", "Artista (Año) - ", scene).

    Necesario para álbumes homónimos: en "Metallica - Load", "Metallica (1984) - Ride The Lightning"
    o "1986 Metallica - Master of Puppets" el álbum NO es "Metallica".
    """
    if not artist:
        return None
    phrase = loose_words(artist)
    if not phrase:
        return None
    compact = "".join(phrase)
    stripped = folder_name.strip()
    parts = _ARTIST_SEPARATOR_RE.split(stripped, maxsplit=1)
    if len(parts) == 2:
        head_clean = _TRAILING_BRACKET_YEAR_RE.sub("", parts[0]).strip()
        head_clean = _LEADING_PREFIX_NUM_RE.sub("", head_clean).strip()
        head = loose_words(head_clean)
        if head == phrase or "".join(head) == compact:
            return parts[1]
    # Formato scene separado por guiones sin espacios ("metallica-master_of_puppets-web-flac-...").
    if " " not in stripped and "-" in stripped:
        scene_parts = stripped.split("-", 1)
        head = loose_words(scene_parts[0])
        if head == phrase or "".join(head) == compact:
            return scene_parts[1]
    return None


def album_match_position(album: str, folder_name: str, artist: str | None) -> int | None:
    """Posición del álbum en el nombre de la carpeta, o None si no es ese álbum.

    Antes del título solo se aceptan palabras del artista, un año, números o
    marcadores de disco (CD/LP/Disc). Después, un final, un bloque (...)/[...],
    un " - " o una etiqueta de edición o técnica. Así "Ten" no acepta "Ten Summoner's Tales".
    """
    phrase = loose_words(album)
    if not phrase:
        return None
    if _TRIBUTE_RE.search(folder_name) and not _TRIBUTE_RE.search(album):
        return None
    remainder = split_artist_prefix(folder_name, artist)
    text = remainder if remainder is not None else folder_name
    words, spans = _word_spans(text)
    artist_words = set(loose_words(artist or ""))
    size = len(phrase)
    for start in range(len(words) - size + 1):
        if words[start : start + size] != phrase:
            continue
        prefix = words[:start]
        if any(
            not (
                word in artist_words
                or _YEAR_RE.match(word)
                or word.isdigit()
                or _PREFIX_DISC_RE.match(word)
            )
            for word in prefix
        ):
            continue
        end = start + size
        if _title_ends_at(text, words, spans, end) or _artist_after(text, words, spans, end, artist) is not None:
            return start
    return None


def _word_spans(text: str) -> tuple[list[str], list[tuple[int, int]]]:
    """Palabras significativas del texto, normalizadas, con su posición en él."""
    words: list[str] = []
    spans: list[tuple[int, int]] = []
    for match in re.finditer(r"[^\W_]+", text):
        for part in normalize_text(match.group(0)).split():
            if part not in _LOOSE_STOPWORDS:
                words.append(part)
                spans.append((match.start(), match.end()))
    return words, spans


def _title_ends_at(text: str, words: list[str], spans: list[tuple[int, int]], end: int) -> bool:
    """Indica si el título puede acabar justo antes de la palabra ``end``."""
    if end >= len(words):
        return True
    between = text[spans[end - 1][1] : spans[end][0]]
    return (
        any(opener in between for opener in "([{")
        or " - " in between
        or words[end] in _ALBUM_BOUNDARY_WORDS
        or bool(_YEAR_RE.match(words[end]))
    )


def _artist_after(
    text: str, words: list[str], spans: list[tuple[int, int]], end: int, artist: str | None
) -> int | None:
    """Palabra en la que acaba el artista si va entero justo detrás del título ("Álbum Artista (Album)")."""
    phrase = loose_words(artist or "")
    stop = end + len(phrase)
    if not phrase or words[end:stop] != phrase:
        return None
    # Ni paréntesis ni "&", "and" o comas: "Duetos & Artista" es una colaboración, no "Álbum Artista".
    if not _ALBUM_ARTIST_GAP_RE.match(text[spans[end - 1][1] : spans[end][0]]):
        return None
    return stop if _title_ends_at(text, words, spans, stop) else None


def _drop_artist_after_album(text: str, album: str, artist: str) -> str:
    """"Álbum Artista (Album)" -> "Álbum (Album)": Lidarr tomaría el artista como parte del título."""
    phrase = loose_words(album)
    words, spans = _word_spans(text)
    if not phrase or words[: len(phrase)] != phrase:
        return text
    stop = _artist_after(text, words, spans, len(phrase), artist)
    return text if stop is None else text[: spans[len(phrase) - 1][1]] + text[spans[stop - 1][1] :]


def is_self_titled(artist: str | None, album: str | None) -> bool:
    """El álbum se llama como el artista ("Metallica" / "Metallica"): el título no prueba de quién es."""
    return bool(artist and album) and _is_artist(album or "", artist or "")


def self_titled_artist_confirmed(folder_name: str, path: str | None, artist: str, year: str | None = None) -> bool:
    """Indica si algo aparte del título respalda que un álbum homónimo es del artista pedido.

    Sirve que el nombre lleve al artista y al álbum ("Low - Low", "Low Low (1994)"), que una carpeta
    superior sea la del artista o, si la carpeta de encima no dice nada ("Musica", "FLAC"), que el año
    sea el pedido. "David Bowie/1977 - Low" no lo cumple para el grupo Low.
    """
    if split_artist_prefix(folder_name, artist) is not None:
        return True
    phrase = loose_words(artist)
    # Sin paréntesis: en "Low (Low Remixes)" la repetición no es el artista.
    words = [word for word in loose_words(_BRACKETS_RE.sub(" ", folder_name)) if word in phrase or not word.isdigit()]
    if _find_phrase(words, phrase * 2) is not None:
        return True
    parents = path_segments(path)[:-1]
    if any(_is_artist_folder(segment, artist) for segment in parents):
        return True
    return (
        bool(year)
        and year in normalize_text(folder_name).split()
        and (not parents or normalize_text(parents[-1]) in GENERIC_MUSIC_DIRS or len(parents[-1]) == 1)
    )


def is_other_album(folder_name: str, artist: str, year: str | None = None) -> bool:
    """La carpeta nombra otro disco del artista cuando se busca el que se llama como él.

    En "2016 - Dua Lipa - New Love (Remixes)" y "Dua Lipa (2016) New Love", "Dua Lipa" es el artista y no el
    título. Sí valen "2017 - Dua Lipa", "2017 - Dua Lipa - Dua Lipa" y "2017 - Dua Lipa - Deluxe Edition".
    """
    if album_match_position(artist, folder_name, artist) is None:
        return True
    parts = _ARTIST_SEPARATOR_RE.split(_HEAD_DATE_RE.sub("", folder_name.strip()))
    while len(parts) > 1 and _NUMBER_PART_RE.match(parts[0].strip()):
        parts.pop(0)
    name = " - ".join(parts)
    rest = split_artist_prefix(name, artist)
    if rest is not None:
        return not _names_title(rest, artist)
    # "Artista (AÑO) Título": con el año pedido puede ser un comentario; con otro, es otro disco.
    found = _YEAR_AFTER_ARTIST_RE.search(name)
    if not year or not found or found.group(1) == year or not _is_artist(name[: found.start()], artist):
        return False
    return not _names_title(name[found.end() :], artist)


def _names_title(text: str, artist: str) -> bool:
    """Lo que sigue al artista es otra vez su nombre (el título del disco) o solo datos de la edición."""
    return _is_edition(text) or any(album_match_position(artist, text, who) is not None for who in (None, artist))


def _is_edition(text: str) -> bool:
    """Tras el título no hay otro título: solo años o números, un bloque (...)/[...] o palabras de edición."""
    words, spans = _word_spans(text)
    start = next((index for index, word in enumerate(words) if not word.isdigit()), None)
    if start is None or words[start] in _ALBUM_BOUNDARY_WORDS:
        return True
    return bool(re.search(r"[(\[{]", _BRACKETS_RE.sub(" ", text[: spans[start][0]])))


def self_titled_query(query: str | None) -> tuple[str, str] | None:
    """"Low Low 1994" -> ("Low", "1994"): así busca Lidarr por texto un disco que se llama como el artista."""
    terms = (query or "").split()
    half = len(terms) // 2
    if len(terms) < 3 or len(terms) % 2 == 0 or not _YEAR_RE.match(terms[-1]):
        return None
    artist, album = " ".join(terms[:half]), " ".join(terms[half:-1])
    return (artist, terms[-1]) if is_self_titled(artist, album) else None


def _is_artist_folder(segment: str, artist: str) -> bool:
    """Carpeta del artista: "Low", "012. Low", "Low [FLAC]", "Low - Discografia". No "1977 - Low" ni "Low (1977)"."""
    # Un año suelto es de un álbum; un periodo ("1994-2021"), de una discografía.
    segment = _YEAR_RANGE_RE.sub(" ", segment)
    head = _ARTIST_SEPARATOR_RE.split(_LEADING_INDEX_RE.sub("", segment.strip()), maxsplit=1)[0]
    if _is_artist(head, artist):
        return True
    phrase, words = loose_words(artist), loose_words(head)
    extra = words[len(phrase) :]
    return words[: len(phrase)] == phrase and all(word in _ARTIST_FOLDER_WORDS for word in extra)


def split_query(query: str, folder_name: str, path: str | None) -> tuple[str, str] | None:
    """Separa una búsqueda libre "Artista Álbum" en (artista, álbum), solo si la carpeta lo respalda sin dudas.

    El álbum debe ser el de la carpeta y el artista estar entero junto al título o ser una carpeta superior.
    Si encajan varios repartos no se elige ninguno: mejor que Lidarr rechace el resultado a atribuirlo a otro.
    """
    terms = query.split()
    parents = path_segments(path)[:-1]
    found: list[tuple[str, str]] = []
    for size in range(1, len(terms)):
        artist, album = " ".join(terms[:size]), " ".join(terms[size:])
        if album_match_position(album, folder_name, artist) is None:
            continue
        year = _TRAILING_YEAR_RE.search(album)
        if year and is_self_titled(artist, album[: year.start()]):
            # "Low Low 1994" (Lidarr añade el año si el álbum se llama como el artista).
            if self_titled_artist_confirmed(folder_name, path, artist):
                found.append((artist, album))
            continue
        in_name = _find_phrase(loose_words(folder_name), loose_words(artist)) is not None
        if in_name or any(_is_artist(segment, artist) for segment in parents):
            found.append((artist, album))
    return found[0] if len(found) == 1 else None


def starts_with_number(name: str) -> bool:
    """El primer bloque ("2010 - …") es un año o un número: Lidarr lo tomaría por el artista."""
    parts = _ARTIST_SEPARATOR_RE.split(name.strip(), maxsplit=1)
    return len(parts) == 2 and bool(_NUMBER_PART_RE.match(parts[0]))


def query_matches(query: str, folder_name: str, path: str | None) -> bool:
    """Búsqueda libre (q): todas las palabras deben estar en la ruta o el nombre."""
    wanted = set(loose_words(query))
    available = set(loose_words(" ".join(path_segments(path)) + " " + folder_name))
    return bool(wanted) and wanted <= available


def looks_like_video(name: str) -> bool:
    return any(word in _VIDEO_WORDS for word in normalize_text(name).split())


def looks_like_discography(name: str) -> bool:
    return any(word in _DISCOGRAPHY_WORDS for word in normalize_text(name).split())


def codec_in_name(name: str) -> bool:
    return bool(_CODEC_IN_NAME_RE.search(name))


def codec_from_files(names: list[str]) -> tuple[str | None, int, int]:
    """Devuelve (etiqueta de códec dominante, nº de pistas de audio, nº de vídeos)."""
    counts: dict[str, int] = {}
    videos = 0
    for name in names:
        lowered = name.lower()
        if lowered.endswith(VIDEO_EXTENSIONS):
            videos += 1
            continue
        for extension, label in AUDIO_EXTENSIONS.items():
            if lowered.endswith(extension):
                counts[label] = counts.get(label, 0) + 1
                break
    if not counts:
        return None, 0, videos
    label = max(counts.items(), key=lambda item: item[1])[0]
    return label, sum(counts.values()), videos


def _is_artist(value: str, artist: str) -> bool:
    words, phrase = loose_words(value), loose_words(artist)
    return bool(phrase) and (words == phrase or "".join(words) == "".join(phrase))


def display_name(folder_name: str, artist: str | None, codec: str | None, album: str | None = None) -> str:
    """Nombre que verá Lidarr: "Artista - Álbum (Año) [Códec]".

    Con artista conocido se quitan del principio los bloques separados por " - " que
    sean números (orden, catálogo o año) o el propio artista, y se antepone el artista:
    "0242 - Deep Purple - 1972 - Machine Head" -> "Deep Purple - Machine Head (1972)".
    Si el nombre no declara el códec y se conoce por la lista de ficheros, se añade
    entre corchetes. Se quitan los caracteres que AirDC++ no admite en el nombre de
    destino para que la ruta que se informa al cliente coincida con la carpeta descargada.
    """
    name = " ".join(folder_name.split())
    if artist:
        if " " not in name and "-" in name:
            scene_rest = split_artist_prefix(name, artist)
            if scene_rest:
                name = scene_rest
        parts = _ARTIST_SEPARATOR_RE.split(name)
        year = None
        # Si el disco pedido no lleva fecha en el título, la de la carpeta es la de publicación: solo vale el año.
        drop_date = bool(album) and not _HEAD_DATE_RE.match(album or "")
        while len(parts) > 1:
            date = _HEAD_DATE_RE.match(parts[0].strip())
            if date:
                if not drop_date:
                    break
                year = year or date.group(1)
                parts[0] = parts[0].strip()[date.end() :]
                if not parts[0]:
                    parts.pop(0)
                    continue
            head = _LEADING_INDEX_RE.sub("", parts[0].strip())
            head_year = _HEAD_YEAR_RE.match(head)
            if head_year:
                year = year or head_year.group(1)
                head = parts[0] = head_year.group(2)
            number = _NUMBER_PART_RE.match(head)
            if number:
                if _YEAR_RE.match(number.group(1)) and year is None:
                    year = number.group(1)
                parts.pop(0)
            elif _is_artist(head, artist):
                if is_self_titled(artist, album) and _is_edition(" - ".join(parts[1:])):
                    # "2017 - Dua Lipa - Deluxe Edition": aquí "Dua Lipa" es el título.
                    break
                parts.pop(0)
            else:
                break
        rest = _LEADING_INDEX_RE.sub("", " - ".join(parts)) or " - ".join(parts)
        date = _HEAD_DATE_RE.match(rest)
        rest_year = None if date else _REST_YEAR_RE.match(rest)
        if date and drop_date and rest[date.end() :]:
            year = year or date.group(1)
            rest = rest[date.end() :]
        elif rest_year:
            year = year or rest_year.group(1) or rest_year.group(2)
            rest = rest_year.group(3)
        if album:
            rest = _drop_artist_after_album(rest, album, artist)
        if year and year not in normalize_text(rest).split():
            bracket = rest.find(" [")
            rest = f"{rest[:bracket]} ({year}){rest[bracket:]}" if bracket > 0 else f"{rest} ({year})"
        name = f"{artist} - {rest}"
    if codec and not codec_in_name(name):
        name = f"{name} [{codec}]"
    cleaned = " ".join(_INVALID_NAME_CHARS_RE.sub(" ", name).split()).strip(".")
    return cleaned or "download"
