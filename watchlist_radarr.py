import html as htmllib
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def load_env(path):
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env(BASE_DIR / ".env")


def env(name, default=None):
    value = os.environ.get(name, default)
    if value is None or value == "":
        sys.exit(f"missing variable {name} (see .env.example)")
    return value


USER = env("LETTERBOXD_USER")
WATCHLIST = f"https://letterboxd.com/{USER}/watchlist/"
RADARR = env("RADARR_URL").rstrip("/")
API_KEY = env("RADARR_API_KEY")
PROFILE = env("RADARR_QUALITY_PROFILE")
TAG = os.environ.get("RADARR_TAG", "")
ROOT_FOLDER = os.environ.get("RADARR_ROOT_FOLDER", "")
AVAILABILITY = os.environ.get("RADARR_MINIMUM_AVAILABILITY", "released")
SEARCH = os.environ.get("RADARR_SEARCH_ON_ADD", "true").lower() == "true"
STATE = Path(os.environ.get("STATE_FILE") or BASE_DIR / "data" / "state.json")
LOG = Path(os.environ["LOG_FILE"]) if os.environ.get("LOG_FILE") else None
DELAY = float(os.environ.get("LETTERBOXD_DELAY", "1"))
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"}
DRY_RUN = "--dry-run" in sys.argv
RETRY_DELAYS = (5, 30)
TRANSIENT_HTTP = {429, 500, 502, 503, 504}


def log(msg, to_file=True):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    print(line, flush=True)
    if LOG and to_file and not DRY_RUN:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as f:
            f.write(line + "\n")


def transient(e):
    if isinstance(e, urllib.error.HTTPError):
        return e.code in TRANSIENT_HTTP
    return isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError))


def fetch(url):
    req = urllib.request.Request(url, headers=UA)
    for delay in (*RETRY_DELAYS, None):
        try:
            return urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")
        except Exception as e:
            if delay is None or not transient(e):
                raise
            time.sleep(delay)


def radarr(path, payload=None):
    req = urllib.request.Request(RADARR + path, headers={"X-Api-Key": API_KEY, "Content-Type": "application/json"},
                                 data=json.dumps(payload).encode() if payload is not None else None,
                                 method="POST" if payload is not None else "GET")
    return json.loads(urllib.request.urlopen(req, timeout=60).read() or "null")


def watchlist_slugs():
    slugs, url = [], WATCHLIST
    while url:
        html = fetch(url)
        slugs += re.findall(r'data-target-link="(/film/[^"]+/)"', html)
        nxt = re.search(r'class="next"[^>]*href="([^"]+)"|href="([^"]+)"[^>]*class="next"', html)
        url = "https://letterboxd.com" + (nxt.group(1) or nxt.group(2)) if nxt else None
        if url:
            time.sleep(DELAY)
    return list(dict.fromkeys(slugs))


class ConfigError(Exception):
    pass


class UnknownPage(Exception):
    pass


def tmdb_for(slug):
    html = fetch("https://letterboxd.com" + slug)
    m = re.search(r'href="[^"]*themoviedb\.org/movie/(\d+)', html)
    if not m and not re.search(r'href="[^"]*themoviedb\.org/tv/\d+', html):
        raise UnknownPage(slug)
    title = re.search(r'<meta property="og:title" content="([^"]+)"', html)
    return (int(m.group(1)) if m else None), (htmllib.unescape(title.group(1)) if title else slug)


def load_state():
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    state.setdefault("movies", {})
    state.setdefault("requested", [])
    for movie in state["movies"].values():
        if isinstance(movie.get("title"), str):
            movie["title"] = htmllib.unescape(movie["title"])
    return state


def save_state(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=STATE.parent, prefix=STATE.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(state, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, STATE)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def radarr_targets():
    profiles = radarr("/api/v3/qualityprofile") or []
    profile = next((p["id"] for p in profiles if p.get("name") == PROFILE), None)
    if profile is None:
        names = ", ".join(p.get("name", "?") for p in profiles) or "none"
        raise ConfigError(f"quality profile '{PROFILE}' not found in Radarr (available: {names})")
    root = ROOT_FOLDER
    if not root:
        folders = radarr("/api/v3/rootfolder") or []
        if not folders:
            raise ConfigError("no root folder configured in Radarr; add one or set RADARR_ROOT_FOLDER")
        root = folders[0]["path"]
    tags = []
    if TAG:
        tags = [t["id"] for t in radarr("/api/v3/tag") or [] if t.get("label") == TAG]
        if not tags:
            log(f"warning: tag '{TAG}' not found in Radarr, adding without tag")
    return profile, root, tags


def http_error_detail(e):
    try:
        body = e.read().decode("utf-8", "replace")
        data = json.loads(body)
        if isinstance(data, list):
            body = "; ".join(str(x.get("errorMessage", x)) if isinstance(x, dict) else str(x) for x in data)
        elif isinstance(data, dict):
            body = str(data.get("message") or data)
    except Exception:
        body = ""
    return body[:300]


def fetch_new(state, new):
    unknown = 0
    try:
        for s in new:
            try:
                tmdb, title = tmdb_for(s)
            except UnknownPage:
                unknown += 1
                log(f"warning: no TMDB link on {s}, will retry next run")
            else:
                state["movies"][s] = {"tmdb": tmdb, "title": title}
            time.sleep(DELAY)
    except Exception:
        if not DRY_RUN:
            save_state(state)
        raise
    return unknown


def main():
    try:
        return run()
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        log(f"error: request failed: {e}")
        return 1


def run():
    state = load_state()
    requested = set(state["requested"])
    slugs = watchlist_slugs()
    if not slugs:
        raise RuntimeError("empty watchlist or unreadable Letterboxd page")
    new = [s for s in slugs if s not in state["movies"]]
    unknown = fetch_new(state, new)
    in_radarr = {m["tmdbId"] for m in radarr("/api/v3/movie")}
    to_add = []
    for s in slugs:
        movie = state["movies"].get(s)
        if not movie or not movie["tmdb"]:
            continue
        if movie["tmdb"] in in_radarr:
            requested.add(movie["tmdb"])
        elif movie["tmdb"] not in requested:
            to_add.append(movie)
    added, failed = 0, 0
    if to_add and not DRY_RUN:
        try:
            profile, root, tags = radarr_targets()
        except ConfigError as e:
            log(f"error: {e}")
            state["requested"] = sorted(requested)
            save_state(state)
            return 1
        for movie in to_add:
            try:
                radarr("/api/v3/movie", {"title": movie["title"], "tmdbId": movie["tmdb"], "qualityProfileId": profile,
                                         "rootFolderPath": root, "minimumAvailability": AVAILABILITY,
                                         "monitored": True, "tags": tags, "addOptions": {"searchForMovie": SEARCH}})
                added += 1
                log(f"added: {movie['title']} (TMDB {movie['tmdb']})")
            except urllib.error.HTTPError as e:
                failed += 1
                detail = http_error_detail(e)
                log(f"failed {movie['title']} (TMDB {movie['tmdb']}): HTTP {e.code}{': ' + detail if detail else ''}")
                continue
            requested.add(movie["tmdb"])
    shows = sum(1 for s in slugs if s in state["movies"] and not state["movies"][s]["tmdb"])
    today = f"{datetime.now():%Y-%m-%d}"
    eventful = bool(new or to_add or unknown)
    log(f"{len(slugs)} watchlist entries, {len(new)} film pages fetched, {shows} without TMDB movie (shows), "
        f"{len(to_add)} to add{' (dry run, nothing sent)' if DRY_RUN else ''}, {added} added, {failed} failed",
        to_file=eventful or state.get("last_summary") != today)
    if not DRY_RUN:
        state["requested"] = sorted(requested)
        state["last_summary"] = today
        save_state(state)
    return 1 if failed or unknown else 0


if __name__ == "__main__":
    sys.exit(main())
