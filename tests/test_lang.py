import unittest
from omatorrent.engine import pick_files, safe_name
from omatorrent.lang import detect, from_field, normalize
from omatorrent.sources import size_from


class Detect(unittest.TestCase):
    def check(self, name, audio=(), subs=(), multi=False):
        self.assertEqual(detect(name), {"audio": list(audio), "subs": list(subs), "multi": multi}, name)

    def test_names(self):
        self.check("Filme 2020 1080p WEB-DL Dublado PT-BR", ["pt-BR"])
        self.check("[Legendado] Filme (2020) 720p", subs=["pt-BR"])
        self.check("Filme.2020.1080p.Dual.Audio.POR.ENG.x264", ["pt", "en"], multi=True)
        self.check("Show.S01E02.1080p.ITA.ENG.SubS.ITA.ENG.x265", ["en", "it"], ["en", "it"])
        self.check("Movie 2021 1080p Subs: English, Spanish", subs=["en", "es"])
        self.check("Movie.2021.1080p.FRENCH.ESub", ["fr"], ["en"])
        self.check("Movie 2021 1080p\n👤 12 💾 1.4 GB\n🇧🇷 🇺🇸", ["pt-BR", "en"])

    def test_title_words_are_not_languages(self):
        self.check("The Italian Job 1969 1080p BluRay")
        self.check("The.French.Dispatch.2021.1080p.WEB")
        self.check("The English Patient")
        self.check("Feito por mim 2020 feito por voce")

    def test_codes(self):
        self.assertEqual([normalize(x) for x in ("pob", "POR", "pt_BR", "eng", "xx", None)],
                         ["pt-BR", "pt", "pt-BR", "en", None, None])
        self.assertEqual(from_field("English Titles (silent)"), {"en"})
        self.assertEqual(from_field(["por", "eng"]), {"pt", "en"})


class Files(unittest.TestCase):
    def test_pick(self):
        pack = [("S/Show.S01E01.mkv", 5), ("S/Show.S01E10.mkv", 5), ("S/Show 1x02.mkv", 5)]
        self.assertEqual(pick_files(pack, {"season": 1, "episode": 1}), {0})
        self.assertEqual(pick_files(pack, {"season": 1, "episode": 2}), {2})
        self.assertEqual(pick_files(pack, {"file": 1, "season": 1, "episode": 1}), {1})
        self.assertEqual(pick_files(pack, {}), set())
        ia = [("x/a.mp4", 9), ("x/a_512kb.mp4", 4), ("x/a.ogv", 5), ("x/b.mp4", 3), ("x/i.jpg", 1)]
        self.assertEqual(pick_files(ia, {"webseed": True, "kind": "movie"}), {0, 3})

    def test_misc(self):
        self.assertEqual(safe_name("../a/b: c?"), "a b  c")
        self.assertEqual(size_from("💾 1.5 GB"), int(1.5 * 1024 ** 3))


if __name__ == "__main__":
    unittest.main()
