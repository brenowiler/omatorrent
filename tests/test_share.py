import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from omatorrent import config, share
from omatorrent.config import Config

SECRETS = [
    "https://addon.example.org/realdebrid=ABCDEF123456/manifest.json",
    "https://addon.example.org/eyJrZXkiOiJhYmNkZWZnaGlqa2xtbm9wcXJzdHUifQ/manifest.json",
    "https://addon.example.org/0f8fad5b-d9cb-469f-a165-70867728950e/manifest.json",
    "https://addon.example.org/%7B%22k%22%3A1%7D/manifest.json",
    "https://eu:senha@addon.example.org/manifest.json",
    "https://feeds.example.org/rss?auth=abc",
    "http://tracker.example.org/a1b2c3d4e5f6a7b8c9d0/announce",
]


class Share(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def config(self, name):
        base = Path(self.tmp.name) / name
        return Config({"OMAT_CONFIG_DIR": str(base / "cfg"), "OMAT_DOWNLOADS": str(base / "dl")})

    def test_credentials_never_leave(self):
        for url in SECRETS:
            self.assertFalse(share.shareable(url), url)
        cfg = self.config("a")
        cfg.update(addons=["https://ok.example.org/pt/manifest.json", *SECRETS], trackers=["udp://t.example.org:80/announce"], torznab=[
            {"name": "Jk", "url": "http://localhost:9117/api/v2.0/indexers/all/results/torznab/api", "key": "chave-secreta"}])
        data, skipped = share.export(cfg)
        text = share.dump(data)
        self.assertEqual(data["addons"], ["https://ok.example.org/pt/manifest.json"])
        self.assertEqual((len(data["podcasts"]), len(data["torznab"]), len(skipped)), (14, 1, len(SECRETS)))
        for secret in ("chave-secreta", "ABCDEF123456", "senha", "auth=", "a1b2c3"):
            self.assertNotIn(secret, text + str(skipped))

    def test_merge_keeps_saved_keys(self):
        cfg = self.config("b")
        cfg.update(torznab=[{"name": "Jk", "url": "http://j/api", "key": "k"}])
        cfg.update(**share.merge(cfg, {"addons": ["https://n.example.org/manifest.json", "file:///etc/passwd", 3],
                                       "torznab": [{"name": "x", "url": "http://j/api"}, {"name": "Novo", "url": "http://p/api"}]}))
        self.assertEqual([(t["name"], t["key"]) for t in cfg["torznab"]], [("Jk", "k"), ("Novo", "")])
        self.assertEqual(cfg["addons"][-1], "https://n.example.org/manifest.json")

    def test_file_is_loaded_only_on_first_run(self):
        file = Path(self.tmp.name) / "fontes.json"
        file.write_text(json.dumps({"addons": ["https://n.example.org/manifest.json"]}))
        with mock.patch.object(config, "SOURCES", file):
            cfg = self.config("c")
            self.assertIn("https://n.example.org/manifest.json", cfg["addons"])
            cfg.update(addons=[])
            self.assertEqual(self.config("c")["addons"], [])  # o que foi removido não volta


if __name__ == "__main__":
    unittest.main()
