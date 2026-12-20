# watchlist-radarr

Sync a Letterboxd watchlist to Radarr without ever re-requesting anything.

A lightweight alternative to Lettarrboxd: a single Python file with zero dependencies.

## Why

Most sync tools re-fetch every film page and push the whole watchlist to Radarr on every run, so Radarr logs thousands of "movie already added" errors a day.

This script remembers two things:
- the Letterboxd film → TMDB id mapping, so each film page is fetched only once;
- which movies were already requested. It diffs against Radarr's library before sending anything and only adds new movies.

A movie you delete from Radarr is never requested again, even if it stays in your watchlist.

With a ~450-film watchlist, a regular run makes about twenty requests and takes ~20 s. The first run fetches every film page, one per second.

## Setup

Requires Python 3.9+, with no packages to install.

```bash
git clone https://github.com/sandeserveur/watchlist-radarr.git
cd watchlist-radarr
cp .env.example .env
```

Then fill in `.env`:

| Variable | Purpose |
|---|---|
| `LETTERBOXD_USER` | Letterboxd username (the watchlist must be public) |
| `RADARR_URL`, `RADARR_API_KEY` | Radarr address and API key (Settings → General) |
| `RADARR_QUALITY_PROFILE` | Exact quality profile name |
| `RADARR_TAG` | Tag applied to added movies (optional, must already exist) |
| `RADARR_ROOT_FOLDER` | Root folder (defaults to Radarr's first one) |
| `RADARR_MINIMUM_AVAILABILITY` | `announced`, `inCinemas` or `released` |
| `RADARR_SEARCH_ON_ADD` | Search when adding (`true`/`false`) |
| `STATE_FILE` | State file (defaults to `data/state.json`) |
| `LOG_FILE` | Log file (optional): additions, failures, errors, and the run summary when something happened or once a day |
| `LETTERBOXD_DELAY` | Pause between Letterboxd requests, in seconds |

## Usage

```bash
python3 watchlist_radarr.py --dry-run
python3 watchlist_radarr.py
```

`--dry-run` shows what would be added without sending anything to Radarr and without writing the state or log file. A movie rejected by Radarr (any HTTP error) is logged and retried on the next run, and the script exits with code 1.

Hourly cron example:

```cron
20 * * * * flock -n /tmp/watchlist_radarr.lock python3 /path/to/watchlist_radarr.py > /dev/null
```

TV shows in the watchlist (no TMDB movie entry) are skipped. A film page without any TMDB link is not cached and is fetched again on the next run.

Timeouts, connection errors and HTTP 429/5xx from Letterboxd are retried twice (after 5 s and 30 s). If a request still fails, the run logs a single error line, keeps the film pages already fetched and exits with code 1.

## Tests

The test suite uses mocks only (no network, no Plex/Radarr needed) and runs with the standard library or pytest:

```sh
python3 -m unittest discover -s tests
```

## License

MIT
