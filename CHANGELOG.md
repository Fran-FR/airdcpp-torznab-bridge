# Changelog

All notable changes are documented here. This project follows semantic versioning.

## [Unreleased]

Changes of this fork on top of 2.2.1. The image that includes each one is listed in [docs/es/FORK.md](docs/es/FORK.md).

### Fixed

- TV results whose premiere year follows the title without brackets (`Genesis.2021.S01`) are rejected when it belongs to another series, instead of being renamed to the requested one.
- The root of a series title alone no longer matches (`CSI S01` for `CSI: Miami`) unless the year or an external ID confirms it.
- Movies without the release year are accepted when they carry the requested ID, or when the full title has three or more words and the name has no other year.
- Music folders named `Year - Album Artist` (`2010 - … Featuring Norah Jones (Album)`) are recognised as the requested album and offered as `Artist - Album (Year)`. Lidarr took the year for the artist and rejected them with "Unknown Artist". In free-text searches the artist is only added when it is next to the title or is one of the parent folders.
- Self-titled albums (`Low` by Low) need something besides the title to be offered as the requested artist: the artist in the name (`Low - Low`), an artist folder above it, or the requested year (`year`, sent by Lidarr) under a generic folder. The title alone also matched `Low` by David Bowie. Doubtful folders are still listed for the interactive search, last and with the name of their parent folder, and they do not stop the search.
- When the album is named after the artist, other releases of the same artist in `Year - Artist - Title` folders (`2016 - Dua Lipa - New Love (Remixes) [Dua Lipa Limited]`) are no longer offered as that album: Lidarr read the label as the title and downloaded them. They are still listed for the interactive search, last and as `Disco sin confirmar - …`. The same applies to the text search Lidarr makes with the year (`Dua Lipa Dua Lipa 2017`).
- A full release date before the name (`[2017.06.02] Dua Lipa - Dua Lipa`) is no longer cut after the year (`06.02] Dua Lipa - …`). Only its year is kept, at the end, unless the requested title has the date.
- A movie with a subtitle is no longer replaced by another one named like the part before it: `Steve Jobs (2015)` for `Steve Jobs: The Man in the Machine` (2015). With `TMDB_API_KEY`, the short title is checked in TMDB and rejected only if it is the whole title of another known movie of the same year (at least 10 votes and a tenth of those of the requested one) and nothing else in the name, the ID or the folder backs the requested one. The other way round, `Steve Jobs: The Man in the Machine (2015)` is no longer accepted for `Steve Jobs`. `Atlantis (2001)` is still accepted for `Atlantis: The Lost Empire`.
- Episodes and seasons of a series (`Death Note (2006) - S01E01`, `Death Note 01x01`, `… Temporada 1`) are no longer offered as a movie of the same name and year. Radarr does not notice: it matches them by the ID they are delivered with. Names with the requested ID, season 0 and markers that belong to the requested title (`Open Season 2`) are still accepted.
- Movie titles keep the words that look like a season (`T2 Trainspotting`, `Open Season 2`, `… Part 1`). `T2 Trainspotting` was never accepted.
- `Death Note 1; (2006)` is no longer accepted as `Death Note: The Last Name` (2006): a `1` after the short title means the first movie, unless the requested title has one too.
- Another movie with the same title and year is rejected when it can only be told apart by the date: a WEB-DL or Blu-ray copy whose name has neither year nor ID, shared more than 7 days before the first digital, physical or TV release known by TMDB (`Primetime`, 2026). An ID that is only in the folder does not count: the sharer's manager may have made the same mistake. It does not apply when the date is missing or earlier than the year of the movie.
- Accepted movies are logged (`Aceptados pelicula=…`) with their original name, folder, share date and home release date.
- TMDB errors no longer write the API key to the log.
- External ID tags are also read in parentheses and as `tmdbid-`/`tvdbid-`/`imdbid-`.

### Changed

- Searches are always completed: all the title variants are searched even if the client disconnects or the Arr apps would time out, and only the complete result is cached. `SEARCH_RESPONSE_DEADLINE` (85 s) only decides when a request is answered with what has been found so far, so that Sonarr or Radarr do not disable the indexer.
- Hub searches are sent with high priority, like the manual searches of the AirDC++ web interface (one every 5 s per hub). Without it, the AirDC++ API applies low priority (one every 15 s). The minimum interval configured for each hub is still honoured.
- The next title variant is queued as soon as the previous one looks empty, and up to three searches overlap (`AIRDCPP_MAX_ACTIVE_SEARCHES`). Results are still evaluated in order, so the outcome does not change.
- Identical hub queries are shared between requests, such as those of several seasons of a series.
- Default cache lifetimes: 600 s with results and 300 s without them.
- The log lists a sample of the discarded names, with the reason and the shared date.

## [2.2.1] - 2026-12-23

### Fixed

- Single-file and direct search downloads (`_search_and_download`) now send the normalised `target_name` (preserving the file extension) to AirDC++, matching `_download_filelist_directory` and `_download_selected_files`. This ensures Radarr and Sonarr can automatically import downloaded files whose raw hub filename lacked a release year or used a non-canonical localised title (e.g. `Primetime [WEB-DL ...].mkv` → `Primetime [WEB-DL ...] (2026) SPANISH.mkv`).
- Bare numeric resolutions (`2160`, `1080`, `720`) appearing without a `p` suffix after a year or season/episode marker (e.g. `Bright.Minds.7x02.1080.mkv`) are now normalised to `2160p`/`1080p`/`720p` so Sonarr/Radarr do not misclassify them as `720p`.

## [2.2.0] - 2026-12-23

### Added

- Automatic hub anti-flood handling: honours `queue_time` returned by AirDC++ `hub_search` (for both searches and download source lookups) instead of wasting `SEARCH_TIMEOUT` while a search is still queued.
- Torznab `tv-search` capabilities now advertise `tmdbid` (`q,season,ep,imdbid,tvdbid,tmdbid`).
- Sonarr SkyHook metadata lookup (`skyhook.sonarr.tv/v1/tvdb/shows/en/{tvdb_id}`, executed in parallel with TMDB/TVMaze) to obtain the canonical Sonarr series title, premiere year and episode air dates, avoiding `importBlocked` on automatic grabs of localised Spanish/Catalan series names (inspired by #17).
- Arr-friendly Torznab title normalisation (preserving `source_name` intact for AirDC++ downloads): strips collection/group prefixes (`[Ciclo ...] - `, `[MEGAPACK]`, leading saga numbers) and TV `{tmdb/tvdb}` tags, converts Spanish season markers (`T1`, `Temporada 1`, `6ª Temporada`) to `S01`–`S99`, normalises Spanish quality shorthands (`BR1080`, `BRM1080`, `BDrip1080p`, `WEBDL1080`, `m1080p`/`m2160p`, `BDRemux`/`UHDRemux` without resolution, `[4KHDR]`/`[1080]`) and appends `SPANISH` when Spanish is confirmed so Radarr/Sonarr language parsers and custom formats recognise it reliably.
- Deep validation and sanitisation of messy DC++ TV season folders: detects multi-season packs (`S01-S09`, `Temp. 1 a 3`, `Las 5 Temp.`, `Serie Completa`), verifies suspicious explicit-season folders (subdirectories, ≥25 files or ≥80 GiB) replacing mixed seasons with selective bundles (`selected_files`) and suppressing mislabelled folders, descends 1 extra level into quality subfolders (`Temporada 11/1080p/`), supports `.ts`/`.webm`, combined episodes (`10X17x18`, `S01E01-E02`, `S00EP01`), numbered-only files inside explicit season folders, and non-contiguous Season `0` (`Specials`/`Especiales`).

### Changed

- Non-season video searches send `file_type="video"` and `min_size=50 MiB` (fixing the ignored `size_min` field), avoiding wasting per-user ADC result limits on `.nfo`/`.jpg`/`.srt` files.
- Season folder inspection pre-filters wrong seasons, non-TV paths (`/Juegos/`, `/Comics/`, `/Musica/`, `/Peliculas/`, etc.), `Extras` and audio/OST folders before opening partial file lists, and uses canonical Sonarr technical tokens (`WEB-DL`, `H.264`, `H.265`, `DDP 5.1`, ≥80 % consensus, explicit resolution overriding `Master 4K`/`UHD`).
- TV searches isolate cache keys by premiere year (`tv_first_air_year`) to prevent collisions between homonymous series (e.g. `Shogun 1980` vs `2024`), and skip non-Latin title variants when Latin-script titles are available.

### Fixed

- Prevented overly generic search roots and false positives on Spanish/English titles (`Si la vida te da mandarinas` truncating to `Si` and matching `Si es martes, es asesinato` via bare `es` in `_TITLE_BOUNDARY_RE`; `Perdidos en el espacio` via `en`; Korean variants searched before Spanish) (#18).
- Rejected releases declaring conflicting `{tmdb/tvdb/imdb}` IDs, movie remakes/sequels on ID-only searches (resolving movie `year` automatically from TMDB), TV homonyms by premiere year (`One Piece 1999` vs `2023`, `Shogun 1980` vs `2024`) and yearless homonymous folders shared before the series/season air date (`air_dates` vs `published_at`) (#17, #18).
- Added TMDB `/3/find/{tvdb_id}` and TVMaze `thetvdb` fallback when `imdb` returns 404 (fixing anime/TV ID-only lookups such as `Dragon Ball Z`), and dropped TVMaze non-ES (`country=None`) non-Latin AKAs.
- Fixed availability counting (`users["count"]`), `_` tokenisation, numeric/apostrophe/acronym movie titles (`1917`, `300`, `Blade Runner 2049`, `Ocean's Eleven`, `E.T.`, `A.I.`, `La saga ...`, `Star Wars` Episodio IV), combined single-episode matching (`10X17x18`), and language inference not overwriting explicit English-only releases.
- Improved Lidarr music search: cleans `/` in search terms (`AC/DC`), handles scene underscore FLACs and `CD`/`LP` prefixes, protects self-titled albums (`Metallica / Metallica`) from discography/tribute/cover false positives, and cleans `display_name` formatting.

## [2.1.0] - 2026-12-20

### Added

- Optional music support for Lidarr (`MUSIC_ENABLED=false` by default): `t=music` / `t=audio` with `artist`, `album` and `q`, `music-search` in caps and Audio categories `3000`/`3010`/`3040`. Album folders are matched by album name (whole words, artist prefix and self-titled albums handled) and artist (folder name or parent folders), inspected through partial file lists to detect the codec (`MUSIC_INSPECT_MAX`, default `5`), renamed as `Artist - Album (Year) [Codec]` and downloaded as the exact source folder (#16).
- New `COMPLETED_SEEDING` setting (default `false`) to choose between reporting finished downloads as `pausedUP` (Arr moves files and removes downloads) or legacy `uploading` (`true`, Arr copies/hardlinks and keeps them in AirDC++) (#15).

### Changed

- **Default behaviour for completed downloads:** completed downloads are now reported as `pausedUP` with the virtual ratio/seed limit reached (`COMPLETED_SEEDING=false`), allowing Radarr/Sonarr/Lidarr with *Remove Completed* enabled to move files instead of copying and clean up finished downloads from the queue. Set `COMPLETED_SEEDING=true` to preserve the previous `uploading` behaviour (#15).

### Fixed

- A download is now complete only when AirDC++ reports the bundle as `completed` (files in place and validated), capping progress below `1.0` while validating and handling `COMPLETED_RATIO=0` cleanly. Previously 99.9 % progress was enough, which could mark a large bundle as finished with tens of MB still pending (#15).
- The Torznab `category` attribute now follows the requested category family (`2000`, `5000` or `3000`) instead of always reporting `2000` for non-TV requests. With music disabled, Audio category searches no longer return video results labelled as movies (#16).

## [2.0.1] - 2026-12-19

### Added

- `DOWNLOAD_SEARCH_TIMEOUT` setting (default `30` s, `2..120`) to separate download source lookup / directory preparation timeouts from Torznab `SEARCH_TIMEOUT` (#14).
- `SEASON_INSPECT_CONCURRENCY` setting (default `3`, `1..16`) and higher upper bounds for `SEASON_INSPECT_MAX` (up to `200`) and `SEASON_INSPECT_TIMEOUT` (up to `120` s) (#13).

### Fixed

- Single-file TTH downloads now send `file_type: "tth"` in AirDC++ hub searches and log missing release IDs in `/api/v2/torrents/add` (#9).
- Single-file downloads now respect `SAVE_PATH` by sending `target_directory` to AirDC++ (#10).
- Season folder validation now ignores episode `0` specials (`2x00` / `S02E00`) when checking sequential episodes `1..N` (#11).
- Extended common technical suffix source detection with `BDRip`, `BRRip`, `Remux`, and `DVDRip` (#12).

## [2.0.0] - 2026-12-01

### Changed

- Promoted v2 to stable release after the `2.0.0-beta.*` cycle.
- Default Docker Compose and `.env.example` image tag updated from `beta` to `latest`.

### Security

- Applied Alpine OS security updates (`apk upgrade --no-cache`) in the runtime image to resolve `CVE-2026-124709` (`libcrypto3` / `libssl3`).

## [2.0.0-beta.5] - 2026-12-01

### Added

- Torznab `limit` and `offset` pagination, UHD subcategories (`2045`, `5045`), and `1x01` fallback queries for single-episode searches.
- Support for `hashes` filtering in `/api/v2/torrents/info` and Spanish ordinal season folder names (`1ª Temporada`, `2a Temp`).
- Automatic periodic pruning of unreferenced old `releases` rows and batch SQLite upserts.

### Changed

- Replaced deterministic qBittorrent `SID` cookies with revocable server-side session tokens and constant-time API key checks across all endpoints.
- Bounded metadata cache with TTL and parallel TMDB/TVMaze lookups.
- Precompiled regexes, single-pass relevance scoring, faster file/directory deduplication, cached AirDC++ auth headers, and skipped redundant fallback hub searches and unchanged SQLite writes.
- Reduced Docker build context by excluding `.venv`, caches, tests, and docs in `.dockerignore`.

### Fixed

- Tightened title boundary matching to reject unrelated longer titles while still allowing bracketed tags, editions, and localized movie subtitles.
- Deduplicated identical `(source_cid, source_path)` season results and enriched season suffixes with `1080i`, `4K` (`2160p`), and subfolder tags.
- Normalized IMDb IDs without `tt` prefix, uppercase infohashes, `t=tvsearch` default category, empty numeric Torznab params, and `target_name` filesystem characters.
- Added TTH fallback across users when the original source disconnects, fail-fast on failed filelists, `AirDCError` wrapping on `remove_bundle`, safe `bundle_id` reassignment, and accurate `completed` byte count in `/api/v2/torrents/info`.
- Inferred `Spanish` language for original Spanish titles (`original_language == "es"`) when no other language is declared.

## [2.0.0-beta.4] - 2026-08-15

### Fixed

- Season downloads now use Sonarr-compatible bundle names and stay inside the configured AirDC++ download directory.
- Season inspection now works when the same user's file list is already open in another directory.
- Concurrent searches and result links coordinate file-list navigation per user and restore the previous directory after inspection.
- The runtime image no longer includes `pip` or its unused vendored build dependencies.

## [2.0.0-beta.3] - 2026-08-05

### Added

- Searches retry title variants without diacritics for hubs that distinguish accented text.
- Season searches prioritize directory results before falling back to mixed result types.
- A documented design for optional synthetic RSS support is preserved for future work.

### Fixed

- Valid season folders are less likely to be hidden by a hub's per-user limit on individual file results.

## [2.0.0-beta.2] - 2026-08-05

### Added

- Season and episode search support for nested and mixed-season folders.
- Selective AirDC++ bundles that download only the requested season.
- Clickable links from Arr results to the source folder in AirDC++.
- Automatic, idempotent import of v1 `bridge_hashes.json` state.
- Configurable public URLs, download categories, save paths and virtual ratio.
- Bilingual install and upgrade documentation.

### Changed

- Rewritten as a modular asynchronous FastAPI application with SQLite persistence.
- Stricter title/year relevance, language hints and real AirDC++ publication dates.
- Authentication is required by default for Torznab and qBittorrent-compatible APIs.
- Docker container runs read-only as an unprivileged user with all capabilities dropped.

### Fixed

- Arr indexer validation no longer masquerades as a real movie result.
- Short titles, translated titles and folders containing multiple seasons are handled safely.
- An already-open AirDC++ file list is reused safely when it is already at the required folder.
- Completed downloads report compatible queue state, content paths and ratio.

### Known limitations

- Language detection depends on explicit release-name hints or reliable title metadata.
- The AirDC++ date is the best date exposed by the hub and may be much older than the upload date.
- Folder inspection can fail when a remote user's file list is unavailable or already open in another session.
- v2 remains a beta until selective season downloads have received broader real-world testing.
