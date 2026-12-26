import unittest
from omatorrent import episodes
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

    def test_long_flag_lists_are_not_audio(self):
        flags = "🇬🇧 / 🇮🇹 / 🇵🇹 / 🇪🇸 / 🇫🇷 / 🇩🇪"
        got = detect("Movie.2026.2160p.AMZN.WEB-DL.mkv\n👤 11 💾 11.6 GB\n" + flags)
        self.assertEqual((got["audio"], got["multi"], "pt" in got["subs"]), ([], True, True))
        got = detect("Movie.2026.2160p.ITA-ENG.mkv\n" + flags)
        self.assertEqual((got["audio"], got["multi"]), (["en", "it"], False))
        self.assertEqual(len(detect("Movie.2026.mkv\n🔊 " + flags)["audio"]), 6)
        self.assertEqual(detect("Movie.2026.mkv\n🇬🇧 / 🇧🇷")["audio"], ["pt-BR", "en"])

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

    def test_only_the_episode(self):
        ia = [("v/s01e01-a.mp4", 9), ("v/s01e01-a.ia.mp4", 9), ("v/s01e01-a.srt", 1), ("v/t/s01e01-a_0001.jpg", 1), ("v/s01e02-b.mp4", 9)]
        self.assertEqual(pick_files(ia, {"season": 1, "episode": 1, "webseed": True}), {0, 2})
        self.assertIsNone(pick_files(ia, {"season": 2, "episode": 1, "webseed": True}))  # não baixa a série toda
        self.assertEqual(pick_files([("filme.mkv", 9), ("leia.txt", 1)], {"season": 1, "episode": 1}), {0})

    def test_episode_names(self):
        for name, want in [("V.S01E01.1080p", "episode"), ("V 1x01", "episode"), ("V S01E01-720p", "episode"), ("V.T01E01", "episode"),
                           ("V Temporada 1 Episódio 1", "episode"), ("V S01E01-E03", "pack"), ("V S01-S02 1080p", "pack"),
                           ("V 1ª Temporada Dublado", "pack"), ("V 1ª a 3ª Temporada", "pack"), ("V Série Completa", "pack"),
                           ("V S01 1080p 10bit", "pack"), ("V S02 1080p", ""), ("V S01E10", ""), ("V 1920x1080", ""), ("v_visitantes", "")]:
            with self.subTest(name):
                self.assertEqual(episodes.match(name, 1, 1), want)
        for path, want in [("a/Temporada 1/Episódio 01.mkv", True), ("a/Temporada 2/Episódio 01.mkv", False), ("V S01E01E02.mkv", True),
                           ("S01-S02/V S02/V - S02E01.mkv", False), ("S01-S02/V S02/Episode 1.mkv", False), ("ep01.mkv", True)]:
            with self.subTest(path):
                self.assertEqual(episodes.is_file(path, 1, 1), want)

    def test_same_series(self):
        for name, want in [("v_visitantes", True), ("V.2009.S01E01", True), ("[X] V S01E01", True), ("V for Vendetta", False),
                           ("V Wars S01E01", False), ("V 1 S A V 1s 1x1", False), ("V (1984) S01E01", False)]:
            with self.subTest(name):
                self.assertEqual(episodes.about(name, ["V", "V - Visitantes"], "2009"), want)

    def test_misc(self):
        self.assertEqual(safe_name("../a/b: c?"), "a b  c")
        self.assertEqual(size_from("💾 1.5 GB"), int(1.5 * 1024 ** 3))


if __name__ == "__main__":
    unittest.main()
