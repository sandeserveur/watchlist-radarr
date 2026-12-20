import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

os.environ.update({
    "LETTERBOXD_USER": "tester",
    "RADARR_URL": "http://radarr.test",
    "RADARR_API_KEY": "test-key",
    "RADARR_QUALITY_PROFILE": "HD",
    "RADARR_ROOT_FOLDER": "",
    "RADARR_TAG": "",
    "LOG_FILE": "",
    "LETTERBOXD_DELAY": "0",
})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import watchlist_radarr as wr  # noqa: E402

WATCHLIST_HTML = '<div data-target-link="/film/one/"></div><div data-target-link="/film/two/"></div>'
FILM_HTML = {
    "/film/one/": '<a href="https://www.themoviedb.org/movie/101/">'
                  '<meta property="og:title" content="Tom &amp; Jerry &#039;s Movie (2021)">',
    "/film/two/": '<a href="https://www.themoviedb.org/movie/202/"><meta property="og:title" content="Two (2020)">',
}


def http_error(code, body=b""):
    return urllib.error.HTTPError("http://radarr.test", code, "err", {}, io.BytesIO(body))


class FakeRadarr:
    def __init__(self, profiles=None, folders=None, movies=None, post_errors=None):
        self.profiles = [{"id": 4, "name": "HD"}] if profiles is None else profiles
        self.folders = [{"path": "/movies"}] if folders is None else folders
        self.movies = movies or []
        self.post_errors = post_errors or {}
        self.posts = []

    def __call__(self, path, payload=None):
        if payload is not None:
            self.posts.append(payload)
            err = self.post_errors.get(payload["tmdbId"])
            if err:
                raise err
            return payload
        return {
            "/api/v3/movie": self.movies,
            "/api/v3/qualityprofile": self.profiles,
            "/api/v3/rootfolder": self.folders,
            "/api/v3/tag": [{"id": 7, "label": "letterboxd"}],
        }[path]


def fake_fetch(url):
    if url == wr.WATCHLIST:
        return WATCHLIST_HTML
    return FILM_HTML[url.replace("https://letterboxd.com", "")]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.state = self.dir / "data" / "state.json"
        self.logfile = self.dir / "run.log"
        patches = [
            mock.patch.object(wr, "STATE", self.state),
            mock.patch.object(wr, "LOG", self.logfile),
            mock.patch.object(wr, "DRY_RUN", False),
            mock.patch.object(wr, "DELAY", 0),
            mock.patch.object(wr, "fetch", side_effect=fake_fetch),
            mock.patch("builtins.print"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def run_main(self, fake):
        with mock.patch.object(wr, "radarr", fake):
            return wr.main()

    def saved(self):
        return json.loads(self.state.read_text())


class TitleTest(Base):
    def test_og_title_is_unescaped(self):
        self.assertEqual(wr.tmdb_for("/film/one/"), (101, "Tom & Jerry 's Movie (2021)"))

    def test_existing_state_titles_are_unescaped(self):
        self.state.parent.mkdir(parents=True)
        self.state.write_text(json.dumps({"movies": {"/film/one/": {"tmdb": 101, "title": "A &amp; B &#039;C&#039;"}},
                                          "requested": []}))
        self.assertEqual(wr.load_state()["movies"]["/film/one/"]["title"], "A & B 'C'")


class SaveStateTest(Base):
    def test_atomic_write_leaves_no_temp_file(self):
        wr.save_state({"movies": {}, "requested": [1]})
        self.assertEqual(self.saved()["requested"], [1])
        self.assertEqual([p.name for p in self.state.parent.iterdir()], ["state.json"])

    def test_failed_write_keeps_previous_file(self):
        wr.save_state({"movies": {}, "requested": [1]})
        with mock.patch.object(wr.json, "dump", side_effect=RuntimeError("disk full")):
            with self.assertRaises(RuntimeError):
                wr.save_state({"movies": {}, "requested": [2]})
        self.assertEqual(self.saved()["requested"], [1])
        self.assertEqual([p.name for p in self.state.parent.iterdir()], ["state.json"])


class MainTest(Base):
    def test_adds_new_movies(self):
        fake = FakeRadarr()
        self.assertEqual(self.run_main(fake), 0)
        self.assertEqual([p["tmdbId"] for p in fake.posts], [101, 202])
        self.assertEqual(fake.posts[0]["qualityProfileId"], 4)
        self.assertEqual(fake.posts[0]["rootFolderPath"], "/movies")
        self.assertEqual(self.saved()["requested"], [101, 202])

    def test_movie_already_in_radarr_is_not_posted(self):
        fake = FakeRadarr(movies=[{"tmdbId": 101}])
        self.run_main(fake)
        self.assertEqual([p["tmdbId"] for p in fake.posts], [202])
        self.assertEqual(self.saved()["requested"], [101, 202])

    def test_http_400_is_logged_and_not_requested(self):
        body = json.dumps([{"errorMessage": "Invalid TMDB id"}]).encode()
        fake = FakeRadarr(post_errors={101: http_error(400, body)})
        self.assertEqual(self.run_main(fake), 1)
        self.assertEqual(self.saved()["requested"], [202])
        log = self.logfile.read_text()
        self.assertIn("HTTP 400: Invalid TMDB id", log)
        self.assertIn("1 failed", log)

    def test_http_500_is_not_requested(self):
        fake = FakeRadarr(post_errors={202: http_error(500)})
        self.run_main(fake)
        self.assertEqual(self.saved()["requested"], [101])

    def test_missing_profile_gives_clear_error(self):
        fake = FakeRadarr(profiles=[{"id": 1, "name": "Any"}])
        self.assertEqual(self.run_main(fake), 1)
        self.assertEqual(fake.posts, [])
        self.assertIn("quality profile 'HD' not found in Radarr (available: Any)", self.logfile.read_text())
        self.assertEqual(set(self.saved()["movies"]), {"/film/one/", "/film/two/"})

    def test_missing_root_folder_gives_clear_error(self):
        fake = FakeRadarr(folders=[])
        self.assertEqual(self.run_main(fake), 1)
        self.assertEqual(fake.posts, [])
        self.assertIn("no root folder configured in Radarr", self.logfile.read_text())

    def test_configured_root_folder_skips_lookup(self):
        fake = FakeRadarr(folders=[])
        with mock.patch.object(wr, "ROOT_FOLDER", "/custom"):
            self.assertEqual(self.run_main(fake), 0)
        self.assertEqual(fake.posts[0]["rootFolderPath"], "/custom")

    def test_tag_is_resolved(self):
        fake = FakeRadarr()
        with mock.patch.object(wr, "TAG", "letterboxd"):
            self.run_main(fake)
        self.assertEqual(fake.posts[0]["tags"], [7])

    def test_dry_run_writes_nothing(self):
        fake = FakeRadarr()
        with mock.patch.object(wr, "DRY_RUN", True):
            self.assertEqual(self.run_main(fake), 0)
        self.assertEqual(fake.posts, [])
        self.assertFalse(self.state.exists())
        self.assertFalse(self.logfile.exists())

    def test_empty_watchlist_raises(self):
        with mock.patch.object(wr, "fetch", return_value="<html></html>"):
            with self.assertRaises(RuntimeError):
                self.run_main(FakeRadarr())

    def test_tv_page_is_cached_without_tmdb(self):
        pages = dict(FILM_HTML, **{"/film/two/": '<a href="https://www.themoviedb.org/tv/303/">'})
        with mock.patch.dict(FILM_HTML, pages):
            fake = FakeRadarr()
            self.assertEqual(self.run_main(fake), 0)
        self.assertEqual([p["tmdbId"] for p in fake.posts], [101])
        self.assertIsNone(self.saved()["movies"]["/film/two/"]["tmdb"])

    def test_page_without_tmdb_link_is_retried_next_run(self):
        with mock.patch.dict(FILM_HTML, {"/film/two/": "<html>challenge</html>"}):
            fake = FakeRadarr()
            self.assertEqual(self.run_main(fake), 1)
        self.assertNotIn("/film/two/", self.saved()["movies"])
        self.assertIn("no TMDB link on /film/two/", self.logfile.read_text())
        fake = FakeRadarr()
        self.assertEqual(self.run_main(fake), 0)
        self.assertEqual([p["tmdbId"] for p in fake.posts], [202])

    def test_network_failure_keeps_fetched_pages_and_logs_one_line(self):
        def flaky(url):
            if url.endswith("/film/two/"):
                raise TimeoutError("The read operation timed out")
            return fake_fetch(url)
        fake = FakeRadarr()
        with mock.patch.object(wr, "fetch", side_effect=flaky):
            self.assertEqual(self.run_main(fake), 1)
        self.assertEqual(fake.posts, [])
        self.assertEqual(set(self.saved()["movies"]), {"/film/one/"})
        self.assertIn("error: request failed: The read operation timed out", self.logfile.read_text())

    def test_radarr_unreachable_is_logged(self):
        def down(path, payload=None):
            raise urllib.error.URLError("Connection refused")
        self.assertEqual(self.run_main(down), 1)
        self.assertIn("error: request failed:", self.logfile.read_text())


class SummaryLogTest(Base):
    def summaries(self):
        return [line for line in self.logfile.read_text().splitlines() if "watchlist entries" in line]

    def test_quiet_run_is_not_logged_twice_a_day(self):
        fake = FakeRadarr()
        self.run_main(fake)
        self.run_main(fake)
        self.run_main(fake)
        self.assertEqual(len(self.summaries()), 1)
        self.assertEqual(self.saved()["last_summary"], f"{wr.datetime.now():%Y-%m-%d}")

    def test_quiet_run_is_logged_once_on_a_new_day(self):
        fake = FakeRadarr()
        self.run_main(fake)
        state = self.saved()
        state["last_summary"] = "2000-01-01"
        self.state.write_text(json.dumps(state))
        self.run_main(fake)
        self.run_main(fake)
        self.assertEqual(len(self.summaries()), 2)

    def test_run_with_something_to_add_is_always_logged(self):
        self.run_main(FakeRadarr())
        state = self.saved()
        state["requested"] = []
        self.state.write_text(json.dumps(state))
        self.run_main(FakeRadarr())
        self.assertEqual(len(self.summaries()), 2)


class FetchTest(unittest.TestCase):
    def response(self, body):
        resp = mock.Mock()
        resp.read.return_value = body
        return resp

    def test_transient_errors_are_retried(self):
        calls = [TimeoutError("slow"), http_error(503), self.response(b"ok")]
        with mock.patch.object(wr.urllib.request, "urlopen", side_effect=calls) as urlopen, \
                mock.patch.object(wr.time, "sleep") as sleep:
            self.assertEqual(wr.fetch("https://letterboxd.com/x/"), "ok")
        self.assertEqual(urlopen.call_count, 3)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], list(wr.RETRY_DELAYS))

    def test_gives_up_after_last_retry(self):
        with mock.patch.object(wr.urllib.request, "urlopen", side_effect=TimeoutError("slow")) as urlopen, \
                mock.patch.object(wr.time, "sleep"):
            with self.assertRaises(TimeoutError):
                wr.fetch("https://letterboxd.com/x/")
        self.assertEqual(urlopen.call_count, len(wr.RETRY_DELAYS) + 1)

    def test_not_found_is_not_retried(self):
        with mock.patch.object(wr.urllib.request, "urlopen", side_effect=http_error(404)) as urlopen, \
                mock.patch.object(wr.time, "sleep") as sleep:
            with self.assertRaises(urllib.error.HTTPError):
                wr.fetch("https://letterboxd.com/x/")
        self.assertEqual(urlopen.call_count, 1)
        sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
