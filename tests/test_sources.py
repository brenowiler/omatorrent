import re
import unittest
from pathlib import Path

from omatorrent import collections
from omatorrent.config import DEFAULTS
from omatorrent.sources import Sources, fold, public_https

URL = "https://tube.example.org/api/v1/videos/u1"


def video(**kw):
    return {"uuid": "u1", "name": "Aula de história", "url": "https://tube.example.org/videos/watch/u1",
            "language": {"id": "pt"}, "captionLanguages": ["pt-BR"], "likes": 9, "dislikes": 1, "views": 50, **kw}


def file(height, **kw):
    return {"torrentUrl": f"https://tube.example.org/{height}.torrent", "size": height, "resolution": {"id": height}, **kw}


class PeerTube(unittest.TestCase):
    def setUp(self):
        self.sources = Sources(DEFAULTS, None)

    def link(self, item):
        return self.sources.items[item["id"]]["link"]

    def test_best_file_and_declared_data(self):
        r = self.sources.peertube_release(video(), {"files": [file(480), file(1080), file(2160)]}, URL)
        self.assertEqual(self.link(r), {"url": "https://tube.example.org/1080.torrent", "captions": URL + "/captions"})
        self.assertEqual((r["audio"], r["subs"], r["quality"], r["rating"], r["votes"]), (["pt"], ["pt-BR"], "1080p", 4.5, 10))

    def test_silent_torrents_are_avoided(self):
        hls = {"files": [], "streamingPlaylists": [{"playlistUrl": "https://tube.example.org/m.m3u8", "files": [
            file(1080, hasAudio=False), file(0, hasVideo=False)]}]}
        r = self.sources.peertube_release(video(captionLanguages=[]), hls, URL)
        self.assertTrue(r["direct"])
        self.assertEqual(self.link(r), {"stream": "https://tube.example.org/m.m3u8"})
        self.assertIsNone(self.sources.peertube_release(video(), {"files": []}, URL))

    def test_index_cannot_point_to_the_local_network(self):
        self.assertTrue(public_https("https://tube.example.org/x"))
        for bad in ("http://tube.example.org", "https://192.168.0.1/x", "https://[::1]/", "https://roteador/", "https://nas.lan/", None):
            self.assertFalse(public_https(bad), bad)

    def test_fold(self):
        self.assertEqual(fold("Documentário AÇÃO"), "documentario acao")


class EduPlay(unittest.TestCase):
    def test_converted_file_and_captions(self):
        sources = Sources(DEFAULTS, None)
        cdn = "https://cdn.example.org/"
        r = sources.eduplay_release(
            {"id": 5, "name": "Batalá", "institution": {"name": "UnB"}, "mediaInfo": {"subtitles": {
                "portugues": {"filePath": cdn + "a.vtt"}, "ingles": {"filePath": "http://10.0.0.1/b.vtt"}}}},
            [{"id": 1, "url": cdn + "o.mov", "fileFormat": "MOV", "frameHeight": 1080, "isOriginal": True},
             {"id": 2, "url": cdn + "c.mp4", "fileFormat": "MP4", "frameHeight": 720, "isOriginal": False, "fileSize": 9}])
        link = sources.items[r["id"]]["link"]
        self.assertEqual((link["http"], link["ext"], link["ref"]), (cdn + "c.mp4", ".mp4", "5/2"))
        self.assertEqual((r["subs"], r["quality"], r["audio"], r["guess"]), (["pt-BR"], "720p", ["pt-BR"], True))
        self.assertIsNone(sources.eduplay_release({"id": 5, "name": "x"}, []))


class Dubbed(unittest.IsolatedAsyncioTestCase):
    TITLES = ["Night of the Living Dead", "A Noite dos Mortos-Vivos"]

    def test_queries_use_the_brazilian_title(self):
        q = Sources.queries
        self.assertEqual(q("Night of the Living Dead 1968", "pt-BR", "", self.TITLES, "1968"), [
            "Night of the Living Dead 1968", "A Noite dos Mortos-Vivos dublado", "A Noite dos Mortos-Vivos 1968",
            "Night of the Living Dead dublado"])
        self.assertEqual(q("samba", "pt-BR", "", [], ""), ["samba", "samba dublado"])
        self.assertEqual(q("samba", "", "pt-BR", [], ""), ["samba", "samba legendado"])
        self.assertEqual(q("x 1968", "en", "", self.TITLES, "1968"), ["x 1968"])

    def test_brazilian_name_suggests_dubbing(self):
        sources = Sources(DEFAULTS, None)
        read = lambda name: (lambda r: (r["audio"], r["subs"], r["guess"]))(  # noqa: E731
            sources.release(name, "x", {"url": name}, title=self.TITLES))
        self.assertEqual(read("A.Noite.dos.Mortos-Vivos.1968.720p"), (["pt-BR"], [], True))
        self.assertEqual(read("A Noite dos Mortos Vivos 1968 Legendado"), ([], ["pt-BR"], False))
        self.assertEqual(read("A Noite dos Mortos-Vivos 1968 Dublado"), (["pt-BR"], [], False))
        self.assertEqual(read("Night.of.the.Living.Dead.1968.720p"), ([], [], False))

    async def test_episode_shows_only_the_episode(self):
        sources = Sources({**DEFAULTS, "addons": [], "torznab": [{"name": "Idx", "url": "http://x", "key": "k"}]}, None)
        names = ["V.2009.S01E01.1080p", "V.S01E02.1080p", "V S01-S02 1080p", "V S02 1080p", "V Wars S01E01"]
        rss = "<rss><channel>" + "".join(f"<item><title>{n}</title><link>http://x/{i}</link></item>" for i, n in enumerate(names)) + "</channel></rss>"

        async def get(url, **kw):
            return rss.encode()

        async def reply(url, **kw):
            if "/metadata/" in url:
                return {"result": [{"name": f"s01e0{n}-x{v}.mp4", "size": "400"} for n in (1, 2) for v in ("", ".ia")]}
            return {"response": {"docs": [{"identifier": "v_visitantes", "title": "v_visitantes", "language": "por", "item_size": 16000}]}}
        sources.get, sources.get_json = get, reply
        items, errors = await sources.streams("series", "x:1:1", "V - Visitantes", "2009", "1", "1")
        self.assertEqual([(r["name"], r["size"], r["audio"]) for r in items], [("s01e01-x.mp4  (v_visitantes)", 400, ["pt"])])
        self.assertTrue((await sources.listen_url(sources.items[items[0]["id"]]["link"])).endswith("/s01e01-x.mp4"))
        items, errors = await sources.streams("series", "x:1:1", "V", "2009", "1", "1")
        self.assertEqual([(r["name"], bool(r.get("pack"))) for r in items if r["source"] == "Idx"],
                         [("V.2009.S01E01.1080p", False), ("V S01-S02 1080p", True)])
        self.assertEqual(errors, [])

    async def test_titles(self):
        sources, asked = Sources(DEFAULTS, None), []

        async def reply(url, **kw):
            asked.append(kw["params"]["query"])
            return {"results": {"bindings": [{"l": {"xml:lang": "pt", "value": "Título (filme)"}},
                                             {"l": {"xml:lang": "pt-br", "value": "Nome do Brasil"}}]}}
        sources.get_json = reply
        self.assertEqual(await sources.local_titles("tt0052520:1:2"), ["Nome do Brasil", "Título"])
        await sources.local_titles("tt0052520:3:4")
        self.assertEqual(len(asked), 1)
        self.assertIn('"tt0052520"', asked[0])
        self.assertEqual(await sources.local_titles('tt1" }'), [])


class Catalogue(unittest.TestCase):
    def test_films_are_old_enough_for_the_public_domain(self):
        self.assertEqual(len(collections.FILMS), len(set(collections.FILMS)))
        for ident in collections.FILMS:
            year = re.search(r"19[0-5]\d", ident)
            self.assertTrue(year and int(year[0]) <= 1950, ident)

    def test_service_worker_does_not_cache_data(self):
        sw = (Path(__file__).parent.parent / "omatorrent/web/sw.js").read_text()
        shell = re.search(r"SHELL = \[(.*?)\]", sw)[1]
        self.assertNotIn("api", shell)
        self.assertNotIn("media", shell)


if __name__ == "__main__":
    unittest.main()
