"""Drive the App's controller/worker logic with fake Windows, mic and Groq pieces."""
import os
import sys
import tempfile
import time
import unittest

import numpy as np

os.environ["CLICKK_VOICE_DATA"] = tempfile.mkdtemp()
ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "windows" / "app"))
sys.path.insert(0, str(ROOT / "tests"))
import clickk_voice as cv  # noqa: E402
from test_clickk_voice import FakeResponse, FakeSession, chat_reply, speech  # noqa: E402


class FakeWin32:
    def foreground_exe(self): return "slack.exe"
    def foreground_work_area(self): return (0, 0, 1920, 1040)
    def any_modifier_down(self): return False
    def key_down(self, vk): return False


class FakeRecorder:
    def __init__(self): self.level = 0.0; self.t0 = 0; self.on = False; self.audio = speech(2.0)
    @property
    def active(self): return self.on
    def elapsed(self): return time.monotonic() - self.t0 if self.on else 0.0
    def start(self, name=""): self.on = True; self.t0 = time.monotonic()
    def stop(self):
        self.on = False
        return self.audio


class FakePaster:
    def __init__(self): self.pasted = []; self.taps = []
    def paste(self, text, restore=True): self.pasted.append(text)
    def tap(self, vk): self.taps.append(vk)
    def copy(self, text): pass


def make_app(script, key="gsk_test"):
    cv.Win32.get = classmethod(lambda cls: FakeWin32())
    app = cv.App()
    app.store_key(key)
    app.cfg.set("min_seconds", 0.0)
    app.recorder = FakeRecorder()
    app.paster = FakePaster()
    app.client.session = FakeSession(script)
    return app


def drain_ui(app):
    out = []
    while not app.ui.empty():
        out.append(app.ui.get())
    return out


class FlowTests(unittest.TestCase):
    def test_hold_record_paste(self):
        app = make_app([FakeResponse(200, {"text": "um hey team quick update the site is live"}),
                        chat_reply("Hey team, quick update: the site is live.")])
        app._start()
        self.assertTrue(app.recording)
        self.assertEqual(app.paster.taps, [0xE8])  # Start-menu mask for Win hotkey
        app._stop()
        self.assertFalse(app.recording)
        job = app.jobs.get_nowait()
        self.assertEqual(job.app_exe, "slack.exe")
        app._process(job)
        self.assertEqual(app.paster.pasted, ["Hey team, quick update: the site is live. "])
        self.assertEqual(app.last_text, "Hey team, quick update: the site is live. ")
        sys_prompt = app.client.session.calls[1][2]["json"]["messages"][0]["content"]
        self.assertIn("chat message", sys_prompt)
        kinds = [m[1] for m in drain_ui(app) if m[0] == "overlay"]
        self.assertIn("busy", kinds)
        self.assertEqual(kinds[-1], "ok")
        self.assertIn("Hey team", app.history.txt.read_text("utf-8"))

    def test_cancel_and_short_tap(self):
        app = make_app([])
        app._start(); app._cancel(silent=False)
        self.assertTrue(app.jobs.empty())
        app.cfg.set("min_seconds", 5.0)
        app._start(); app._stop()
        self.assertTrue(app.jobs.empty())
        self.assertEqual(app.client.session.calls, [])

    def test_missing_key_opens_dialog(self):
        app = make_app([], key="")
        app._start(); app._stop()
        app._process(app.jobs.get_nowait())
        msgs = drain_ui(app)
        self.assertIn(("api_key",), msgs)
        self.assertEqual(app.paster.pasted, [])

    def test_silence_message(self):
        app = make_app([])
        app.recorder.audio = np.zeros(32000, np.int16)
        app._start(); app._stop()
        app._process(app.jobs.get_nowait())
        overlay = [m for m in drain_ui(app) if m[0] == "overlay"]
        self.assertEqual(overlay[-1][2], "No speech detected")

    def test_paste_last_and_lock(self):
        app = make_app([])
        app.last_text = "again "
        app._paste_last()
        self.assertEqual(app.paster.pasted, ["again "])
        app._start(); app._lock()
        self.assertEqual(app.mode, "locked")

    def test_controller_loop_from_hotkeys(self):
        app = make_app([FakeResponse(200, {"text": "send the invoice to butler plumbing today"}),
                        chat_reply("Send the invoice to Butler Plumbing Inc. today.")])
        import threading
        threading.Thread(target=app._controller_loop, daemon=True).start()
        threading.Thread(target=app._worker_loop, daemon=True).start()
        for vk in (0xA2, 0x5B):
            app.engine.press(vk)
        time.sleep(0.2)
        for vk in (0x5B, 0xA2):
            app.engine.release(vk)
        for _ in range(50):
            if app.paster.pasted:
                break
            time.sleep(0.05)
        self.assertEqual(app.paster.pasted, ["Send the invoice to Butler Plumbing Inc. today. "])
        app.cmds.put("quit"); app.jobs.put(None)


if __name__ == "__main__":
    unittest.main(verbosity=1)
