import json
import os
import re
import sys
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


def log(msg):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    print(line, flush=True)
    if LOG:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as f:
            f.write(line + "\n")


def fetch(url):
    req = urllib.request.Request(url, headers=UA)
    return urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")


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


def tmdb_for(slug):
    html = fetch("https://letterboxd.com" + slug)
    m = re.search(r'href="[^"]*themoviedb\.org/movie/(\d+)', html)
    title = re.search(r'<meta property="og:title" content="([^"]+)"', html)
    return (int(m.group(1)) if m else None), (title.group(1) if title else slug)


def main():
    state = json.loads(STATE.read_text()) if STATE.exists() else {"movies": {}, "requested": []}
    requested = set(state["requested"])
    slugs = watchlist_slugs()
    if not slugs:
        raise RuntimeError("empty watchlist or unreadable Letterboxd page")
    new = [s for s in slugs if s not in state["movies"]]
    for s in new:
        tmdb, title = tmdb_for(s)
        state["movies"][s] = {"tmdb": tmdb, "title": title}
        time.sleep(DELAY)
    in_radarr = {m["tmdbId"] for m in radarr("/api/v3/movie")}
    to_add = []
    for s in slugs:
        movie = state["movies"][s]
        if not movie["tmdb"]:
            continue
        if movie["tmdb"] in in_radarr:
            requested.add(movie["tmdb"])
        elif movie["tmdb"] not in requested:
            to_add.append(movie)
    added = 0
    if to_add and not DRY_RUN:
        profile = next(p["id"] for p in radarr("/api/v3/qualityprofile") if p["name"] == PROFILE)
        root = ROOT_FOLDER or radarr("/api/v3/rootfolder")[0]["path"]
        tags = [t["id"] for t in radarr("/api/v3/tag") if TAG and t["label"] == TAG]
        for movie in to_add:
            try:
                radarr("/api/v3/movie", {"title": movie["title"], "tmdbId": movie["tmdb"], "qualityProfileId": profile,
                                         "rootFolderPath": root, "minimumAvailability": AVAILABILITY,
                                         "monitored": True, "tags": tags, "addOptions": {"searchForMovie": SEARCH}})
                added += 1
                log(f"added: {movie['title']} (TMDB {movie['tmdb']})")
            except urllib.error.HTTPError as e:
                if e.code != 400:
                    log(f"failed {movie['title']}: HTTP {e.code}")
                    continue
            requested.add(movie["tmdb"])
    if not DRY_RUN:
        state["requested"] = sorted(requested)
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False))
    shows = sum(1 for s in slugs if not state["movies"][s]["tmdb"])
    log(f"{len(slugs)} watchlist entries, {len(new)} film pages fetched, {shows} without TMDB movie (shows), "
        f"{len(to_add)} to add{' (dry run, nothing sent)' if DRY_RUN else ''}, {added} added")


if __name__ == "__main__":
    main()
