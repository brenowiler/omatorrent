import unittest
from omatorrent.engine import pick_files, safe_name
from omatorrent.lang import detect, from_field, normalize, track
from omatorrent.sources import size_from


# (nome, áudio, legendas). Os últimos são nomes reais; os demais, formatos comuns.
CASES = [
    ('Filme.2023.1080p.WEB-DL.DUAL.5.1', '', ''),
    ('Filme 2023 1080p Dual Áudio 5.1', 'pt-BR', ''),
    ('Filme.2023.1080p.WEB-DL.DUB.PT-BR', 'pt-BR', ''),
    ('Serie 1ª Temporada Completa 2022 1080p Dual Audio', 'pt-BR', ''),
    ('Filme.2023.1080p.iTA-ENG.BluRay.x264', 'it en', ''),
    ('Movie 2019 1080p Ita Eng Spa SubS', 'it en', 'es'),
    ('Movie.2020.KOR.ENG.SUB.1080p', 'ko', 'en'),
    ('Movie 2020 1080p English Subbed', '', 'en'),
    ('Movie 2020 1080p Korean Audio English Subtitles', 'ko', 'en'),
    ('Movie (2021) [1080p] [Dual Audio] [Hindi + English] ESubs', 'hi en', 'en'),
    ('[Erai-raws] Anime - 01 [1080p][Multiple Subtitle][ENG][POR-BR][SPA-LA]', '', 'en pt-BR es'),
    ('Filme 2020 1080p Legendado em Inglês', '', 'en'),
    ('Filme.2020.1080p.WEB.LEG.PTBR', '', 'pt-BR'),
    ('Filme 2020 Dublado e Legendado 1080p', 'pt-BR', 'pt-BR'),
    ('Movie 2020 1080p\nÁudio: Português, Inglês\nLegendas: Português, Espanhol', 'pt en', 'pt es'),
    ('Movie 2020 1080p\n🔊 ENG, POR | 📝 POR, SPA', 'en pt', 'pt es'),
    ('Movie 2020 1080p\n🔊 🇬🇧 🇧🇷\n💬 🇧🇷', 'en pt-BR', 'pt-BR'),
    ('Movie.2020.MULTi.VFF.VOSTFR.1080p', 'fr', 'fr'),
    ('Movie.2020.PLSUB.1080p.WEB', '', 'pl'),
    ('Movie 2020 1080p PT/EN', 'pt en', ''),
    ('Danish Girl BluRay x264 DUBLADO', 'pt-BR', ''),
    ('The Danish Girl 2015 1080p BluRay', '', ''),
    ('The Spanish Prisoner DVDRip x264 ENG', 'en', ''),
    ('[ www.Torrent.it ] Movie 2020 1080p', '', ''),
    ('Movie 2020 1080p Czech Hungarian Romanian', 'cs hu ro', ''),
    ('Feito por mim 2020 feito por voce', '', ''),
    ('Rio 2011 1080p Nacional', 'pt-BR', ''),
    ('Movie 2020 1080p WEB DUAL PT-BR EN Leg PT-BR', 'pt-BR en', 'pt-BR'),
    ('Movie.2020.1080p.MultiSub.POR.ENG', '', 'pt en'),
    ('Movie 2020 1080p Eng Dub', 'en', ''),
    ('Movie.2020.GERMAN.DL.1080p', 'de', ''),
    ('Movie.2020.SPANISH.LATINO.1080p', 'es', ''),
    ('The Wolf of Wall Street 2013 1080p it was great', '', ''),
    ('Pt 2 The Return 2020 1080p', '', ''),
    ('Movie.Part.2.2020.NORDiC.1080p.WEB', '', ''),
    ('Gisaengchung (2019) UHD-BDRip 1080p H.265 SDR 2xUkr/Kor', 'ko uk', ''),
    ('Interstellar (2014) 720p Hindi PGS Subtitle Only - RXS', '', 'hi'),
    ('Harry.Potter.And.The.Deathly.Hallows.Part.2.720p.BluRay.x264.german.srt', 'de', ''),
    ('Game.of.Thrones.S01E01.HDTV.XviD.RoSub-xDVD', '', 'ro'),
    ('Amelie[2001]BRrip[French][Eng Subs][Ac3-5.1]-=[CaLvIn]=-.srt', 'fr', 'en'),
    ('City.of.God.2002.PORTUGUESE.1080p.BluRay.x265-VXT', 'pt', ''),
    ('Squid.Game.S01E01.720p.KOR.Multi.Subs.10bit.WEBRip', 'ko', ''),
    ('Interestelar.2014.720p.Legendado-WOLVERDONFILMES.COM', '', 'pt-BR'),
]


class Detect(unittest.TestCase):
    def test_names(self):
        for name, audio, subs in CASES:
            with self.subTest(name):
                got = detect(name)
                self.assertEqual((set(got["audio"]), set(got["subs"])), (set(audio.split()), set(subs.split())))

    def test_guess_is_flagged(self):
        self.assertTrue(detect("Filme 2023 1080p Dual Áudio 5.1")["guess"])
        self.assertFalse(detect("Filme 2023 1080p Dual Áudio PT-BR EN")["guess"])
        self.assertEqual(detect("Movie.2023.1080p.WEB-DL.DUAL.5.1")["audio"], [])

    def test_known_title_is_ignored(self):
        self.assertEqual(detect("French Kiss English 1080p", "French Kiss")["audio"], ["en"])
        self.assertEqual(detect("The.Italian.Job.1080p.POR", "The Italian Job")["audio"], ["pt"])

    def test_codes(self):
        self.assertEqual([normalize(x) for x in ("pob", "POR", "pt_BR", "eng", "ron", "xx", None)],
                         ["pt-BR", "pt", "pt-BR", "en", "ro", None, None])
        self.assertEqual(from_field("English Titles (silent)"), (set(), {"en"}))
        self.assertEqual(from_field(["por", "eng"]), ({"pt", "en"}, set()))
        self.assertEqual(from_field("Portuguese, English subtitles"), ({"pt"}, {"en"}))

    def test_real_tracks(self):
        self.assertEqual(track({"language": "por", "title": "Português (Brasil)"}), "pt-BR")
        self.assertEqual(track({"language": "por"}), "pt")
        self.assertEqual(track({"language": "und", "title": "Dublado"}), "pt-BR")
        self.assertEqual(track({"title": "Stereo"}), "")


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
