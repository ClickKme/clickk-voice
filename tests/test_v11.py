import json, os, sys, tempfile, unittest, zipfile
from pathlib import Path

os.environ["CLICKK_VOICE_DATA"] = tempfile.mkdtemp()
ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "windows" / "app"))
sys.path.insert(0, str(ROOT / "tests"))
import clickk_voice as cv  # noqa: E402
from test_app_flow import FakeWin32  # noqa: E402


class KeyTests(unittest.TestCase):
    def test_protect_roundtrip_and_mask(self):
        enc = cv.protect_secret("gsk_abcdefghijklmnop1234")
        self.assertNotIn("abcdefghijklmnop", enc)
        self.assertEqual(cv.unprotect_secret(enc), "gsk_abcdefghijklmnop1234")
        self.assertEqual(cv.unprotect_secret("dpapi:garbage"), "")  # wrong machine -> empty, no crash
        self.assertEqual(cv.unprotect_secret(""), "")
        self.assertEqual(cv.mask_key("gsk_abcdefghijklmnop1234"), "gsk_…1234")

    def test_plaintext_key_from_v1_is_migrated(self):
        d = Path(tempfile.mkdtemp()); os.environ["CLICKK_VOICE_DATA"] = str(d)
        (d / "config.json").write_text(json.dumps({"groq_api_key": "gsk_oldplaintextkey9999", "style": "formal"}))
        cv.Win32.get = classmethod(lambda cls: FakeWin32())
        app = cv.App()
        self.assertEqual(app._api_key, "gsk_oldplaintextkey9999")
        self.assertTrue(app._migrated_key)
        raw = (d / "config.json").read_text()
        self.assertNotIn("gsk_oldplaintextkey9999", raw)
        saved = json.loads(raw)
        self.assertEqual(saved["groq_api_key"], "")
        self.assertTrue(saved["groq_api_key_protected"])
        self.assertEqual(saved["style"], "formal")
        app2 = cv.App()  # next start: reads the encrypted key
        self.assertEqual(app2._api_key, "gsk_oldplaintextkey9999")
        self.assertFalse(app2._migrated_key)
        app2.store_key(" gsk_newkey000000000000 ")
        self.assertEqual(cv.App()._api_key, "gsk_newkey000000000000")
        self.assertEqual(app2.status_text(), "ready")


class UpdateTests(unittest.TestCase):
    def test_versions_and_newest_zip(self):
        self.assertEqual(cv.parse_version("1.1.0"), (1, 1, 0))
        self.assertEqual(cv.parse_version("1.10"), (1, 10, 0))
        self.assertGreater(cv.parse_version("1.10"), cv.parse_version("1.9.5"))
        d = Path(tempfile.mkdtemp())
        for n in ["ClickK-Voice-v1.0.zip", "ClickK-Voice-v1.1.zip", "ClickK-Voice-v1.10.zip",
                  "ClickK-Voice-v2.0-draft.zip", "notes.txt", "ClickK Voice – How to Use"]:
            (d / n).write_text("x")
        v, p = cv.newest_zip(d)
        self.assertEqual((v, p.name), ((1, 10, 0), "ClickK-Voice-v1.10.zip"))
        self.assertIsNone(cv.newest_zip(Path(tempfile.mkdtemp())))
        self.assertEqual(cv.find_update_folder(str(d)), d)
        self.assertIsNone(cv.find_update_folder("/no/such/folder"))

    def test_check_updates_messages(self):
        d = Path(tempfile.mkdtemp()); os.environ["CLICKK_VOICE_DATA"] = str(d)
        app = cv.App()
        upd = Path(tempfile.mkdtemp())
        app.cfg.set("update_folder", str(upd))
        notes = []
        app.notify = notes.append
        (upd / "ClickK-Voice-v1.1.zip").write_text("x")
        app._check_updates(manual=True)
        self.assertIn("latest version", notes[-1])
        app._check_updates(manual=False)  # silent when nothing new
        self.assertEqual(len(notes), 1)
        (upd / "ClickK-Voice-v1.2.zip").write_text("x")
        app._check_updates(manual=False)
        msg = app.ui.get_nowait()
        self.assertEqual(msg[:2], ("update_available", "1.2.0"))
        self.assertFalse(msg[3])
        app.cfg.set("update_folder", "/no/such/folder")
        app._check_updates(manual=True)
        self.assertEqual(app.ui.get_nowait(), ("update_manual",))

    @unittest.skipUnless(__import__("os").path.exists("/home/claude/ClickK-Voice-v1.1.zip"), "release zip not present")
    def test_shipped_zip_layout(self):
        z = zipfile.ZipFile("/home/claude/ClickK-Voice-v1.1.zip")
        names = z.namelist()
        self.assertTrue(any(n.endswith("installer/install.ps1") for n in names))
        self.assertTrue(any(n.endswith("app/clickk_voice.py") for n in names))
        self.assertIn('VERSION = "1.1.0"', z.read("ClickK-Voice/app/clickk_voice.py").decode())


class HistoryTests(unittest.TestCase):
    def test_clear(self):
        d = Path(tempfile.mkdtemp())
        h = cv.History(d)
        h.add("slack.exe", 2.0, "raw", "final")
        self.assertTrue(h.txt.exists() and h.jsonl.exists())
        h.clear(); h.clear()
        self.assertFalse(h.txt.exists() or h.jsonl.exists())


if __name__ == "__main__":
    unittest.main(verbosity=1)
