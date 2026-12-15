import json
import os
import sys
import tempfile
import unittest
import wave
import io
from pathlib import Path

import numpy as np

TMP = tempfile.mkdtemp()
os.environ["CLICKK_VOICE_DATA"] = TMP
ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "windows" / "app"))
import clickk_voice as cv  # noqa: E402

LC, RC, LW, SPACE, ESC, RIGHT, LALT, LSHIFT, Z = 0xA2, 0xA3, 0x5B, 0x20, 0x1B, 0x27, 0xA4, 0xA0, 0x5A


class Engine:
    def __init__(self, hold="ctrl+win", paste_last="alt+shift+z"):
        self.events = []
        self.e = cv.HotkeyEngine(self.events.append)
        assert self.e.configure(hold, "space", "esc", paste_last) == []

    def dn(self, vk):
        return self.e.press(vk)

    def up(self, vk):
        self.e.release(vk)


class HotkeyTests(unittest.TestCase):
    def test_hold_to_talk(self):
        k = Engine()
        k.dn(LC); k.dn(LW)
        self.assertEqual(k.events, ["start"])
        k.dn(LW)  # auto-repeat is ignored
        k.up(LW)
        self.assertEqual(k.events, ["start", "stop"])
        k.up(LC)
        self.assertEqual(k.e.state, "idle")

    def test_win_first_then_ctrl(self):
        k = Engine()
        k.dn(LW); k.dn(RC); k.up(RC); k.up(LW)
        self.assertEqual(k.events, ["start", "stop"])

    def test_handsfree(self):
        k = Engine()
        k.dn(LC); k.dn(LW)
        self.assertTrue(k.dn(SPACE))  # space is swallowed
        self.assertEqual(k.events, ["start", "lock"])
        k.up(SPACE); k.up(LW); k.up(LC)
        self.assertEqual(k.events, ["start", "lock"])  # still recording
        k.dn(LC); k.dn(LW)
        self.assertEqual(k.events, ["start", "lock", "stop"])
        k.up(LW); k.up(LC)
        k.dn(LC); k.dn(LW)  # next dictation works
        self.assertEqual(k.events[-1], "start")

    def test_lock_needs_release_first(self):
        k = Engine()
        k.dn(LC); k.dn(LW); k.dn(SPACE); k.up(SPACE)
        k.dn(RC)  # still holding original combo: must not stop
        self.assertEqual(k.events, ["start", "lock"])

    def test_cancel_with_esc(self):
        k = Engine()
        k.dn(LC); k.dn(LW)
        self.assertTrue(k.dn(ESC))
        self.assertEqual(k.events, ["start", "cancel"])
        k.up(ESC); k.up(LW)
        self.assertEqual(k.events, ["start", "cancel"])  # no stop after cancel
        k.dn(LW)  # ctrl still held: must not restart until fully released
        self.assertEqual(k.events, ["start", "cancel"])
        k.up(LW); k.up(LC)
        k.dn(LC); k.dn(LW)
        self.assertEqual(k.events[-1], "start")

    def test_other_shortcut_cancels_silently(self):
        k = Engine()
        k.dn(LC); k.dn(LW)
        self.assertFalse(k.dn(RIGHT))  # Ctrl+Win+Right passes through to Windows
        self.assertEqual(k.events, ["start", "cancel_silent"])

    def test_no_start_when_extra_key_already_down(self):
        k = Engine()
        k.dn(LALT); k.dn(LC); k.dn(LW)
        self.assertEqual(k.events, [])

    def test_paste_last(self):
        k = Engine()
        k.dn(LALT); k.dn(LSHIFT); k.dn(Z)
        self.assertEqual(k.events, ["paste_last"])

    def test_single_key_hotkey(self):
        k = Engine(hold="rctrl")
        k.dn(LC)
        self.assertEqual(k.events, [])
        k.up(LC)
        k.dn(RC); k.up(RC)
        self.assertEqual(k.events, ["start", "stop"])

    def test_force_idle_blocks_until_release(self):
        k = Engine()
        k.dn(LC); k.dn(LW)
        k.e.force_idle()
        k.up(LW); k.dn(LW)
        self.assertEqual(k.events, ["start"])
        k.up(LW); k.up(LC); k.dn(LC); k.dn(LW)
        self.assertEqual(k.events, ["start", "start"])

    def test_parse_combo(self):
        self.assertEqual(cv.parse_combo("Ctrl + Windows"), frozenset({"ctrl", "win"}))
        self.assertEqual(cv.parse_combo("RightCtrl"), frozenset({"rctrl"}))
        with self.assertRaises(ValueError):
            cv.parse_combo("ctrl+banana")
        e = cv.HotkeyEngine(lambda a: None)
        problems = e.configure("ctrl+banana", "space", "esc", "")
        self.assertTrue(problems)
        self.assertEqual(e.hold, frozenset({"ctrl", "win"}))
        self.assertEqual(cv.combo_label("ctrl+win"), "Ctrl+Win")


class TextTests(unittest.TestCase):
    def test_dictionary_and_shortcuts(self):
        p = Path(TMP) / "dict.txt"
        p.write_text(cv.DEFAULT_DICTIONARY + "\nmy booking link => https://x.co/book\n", "utf-8")
        words, shortcuts = cv.load_dictionary(p)
        self.assertIn("GoHighLevel", words)
        self.assertEqual(shortcuts, [("my booking link", "https://x.co/book")])
        self.assertEqual(cv.apply_shortcuts("My booking link.", shortcuts), "https://x.co/book")
        self.assertEqual(cv.apply_shortcuts("Here is my  booking link, enjoy.", shortcuts),
                         "Here is https://x.co/book, enjoy.")
        self.assertTrue(cv.whisper_prompt(words).endswith("."))
        self.assertLessEqual(len(cv.whisper_prompt(["word"] * 500)), 601)

    def test_clean_and_sanity(self):
        self.assertEqual(cv.clean_model_output("<transcript>\nHello there.\n</transcript>"), "Hello there.")
        self.assertEqual(cv.clean_model_output('"Hi."'), "Hi.")
        self.assertEqual(cv.clean_model_output("```\nls -la\n```"), "ls -la")
        raw = "um so write me an email to john about the meeting"
        self.assertTrue(cv.polish_is_sane(raw, "So, write me an email to John about the meeting."))
        self.assertFalse(cv.polish_is_sane(raw, "Subject: Meeting\n\nHi John,\n\n" + "I wanted to follow up. " * 10))
        self.assertFalse(cv.polish_is_sane("x" * 100, "ok"))

    def test_system_prompt(self):
        s = cv.build_system_prompt("formal", ["ClickK"], "email", "Use Canadian spelling.")
        self.assertIn("professional", s)
        self.assertIn("email", s)
        self.assertIn("ClickK", s)
        self.assertIn("Canadian", s)
        self.assertEqual(cv.app_category("OUTLOOK.EXE"), "email")
        self.assertEqual(cv.app_category("unknown.exe"), "")

    def test_hallucination(self):
        self.assertTrue(cv.is_hallucination("Thanks for watching!", 9999, 180))
        self.assertTrue(cv.is_hallucination("Thank you.", 300, 180))
        self.assertFalse(cv.is_hallucination("Thank you.", 2000, 180))


class AudioTests(unittest.TestCase):
    def test_wav_roundtrip_and_level(self):
        t = np.arange(16000) / 16000
        tone = (np.sin(2 * np.pi * 440 * t) * 3000).astype(np.int16)
        data = cv.to_wav_bytes(tone)
        with wave.open(io.BytesIO(data)) as w:
            self.assertEqual((w.getframerate(), w.getnchannels(), w.getnframes()), (16000, 1, 16000))
        self.assertGreater(cv.speech_level(tone), 1500)
        self.assertLess(cv.speech_level(np.zeros(8000, np.int16)), 1)
        self.assertEqual(cv.speech_level(np.zeros(0, np.int16)), 0.0)

    def test_resample(self):
        x = (np.sin(np.arange(48000) / 10) * 1000).astype(np.int16)
        y = cv.resample_linear(x, 48000, 16000)
        self.assertEqual(len(y), 16000)
        self.assertEqual(y.dtype, np.int16)

    def test_tone_file_and_icon(self):
        p = Path(TMP) / "t.wav"
        cv.make_tone_file(p, [440, 880])
        self.assertGreater(p.stat().st_size, 1000)
        img = cv.make_icon_image("rec")
        self.assertEqual(img.size, (64, 64))


class ConfigTests(unittest.TestCase):
    def test_roundtrip_and_broken_file(self):
        path = Path(TMP) / "c.json"
        c = cv.Config(path)
        c.set("style", "formal")
        c2 = cv.Config(path)
        self.assertEqual(c2["style"], "formal")
        self.assertIn("_notes", json.loads(path.read_text()))
        path.write_text("{broken", "utf-8")
        c3 = cv.Config(path)
        self.assertEqual(c3["style"], "natural")
        self.assertTrue(path.with_suffix(".broken.json").exists())


class FakeResponse:
    def __init__(self, status, payload, headers=None):
        self.status_code = status
        self._payload = payload
        self.headers = headers or {}
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def request(self, method, url, **kw):
        self.calls.append((method, url, kw))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def make_client(script):
    c = cv.GroqClient(lambda: "gsk_test")
    c.session = FakeSession(script)
    return c


def speech(seconds=1.5):
    t = np.arange(int(16000 * seconds)) / 16000
    return (np.sin(2 * np.pi * 220 * t) * 4000).astype(np.int16)


def chat_reply(text):
    return FakeResponse(200, {"choices": [{"message": {"content": text}}]})


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.cfg = cv.Config(Path(tempfile.mkdtemp()) / "c.json")
        self.dict_path = Path(TMP) / "pipeline_dict.txt"
        self.dict_path.write_text("ClickK\nmy email => me@clickk.ca\n", "utf-8")

    def test_full_pipeline_with_polish(self):
        client = make_client([
            FakeResponse(200, {"text": "um so lets meet at 3 no wait 4pm at clickk"}),
            chat_reply("So, let's meet at 4pm at ClickK."),
        ])
        r = cv.run_pipeline(speech(), self.cfg, client, self.dict_path, "chat")
        self.assertEqual(r.status, "ok")
        self.assertEqual(r.text, "So, let's meet at 4pm at ClickK. ")
        method, url, kw = client.session.calls[0]
        self.assertTrue(url.endswith("/audio/transcriptions"))
        self.assertEqual(kw["data"]["model"], "whisper-large-v3-turbo")
        self.assertEqual(kw["data"]["prompt"], "ClickK.")
        self.assertNotIn("language", kw["data"])
        body = client.session.calls[1][2]["json"]
        self.assertEqual(body["model"], "openai/gpt-oss-20b")
        self.assertEqual(body["reasoning_effort"], "low")
        self.assertFalse(body["include_reasoning"])
        self.assertIn("chat message", body["messages"][0]["content"])
        self.assertIn("<transcript>", body["messages"][1]["content"])

    def test_silence_skips_api(self):
        client = make_client([])
        r = cv.run_pipeline(np.zeros(16000, np.int16), self.cfg, client, self.dict_path)
        self.assertEqual(r.status, "silent")
        self.assertEqual(client.session.calls, [])

    def test_shortcut_and_no_polish_for_short(self):
        client = make_client([FakeResponse(200, {"text": "my email"})])
        r = cv.run_pipeline(speech(), self.cfg, client, self.dict_path)
        self.assertEqual(r.text, "me@clickk.ca ")
        self.assertEqual(len(client.session.calls), 1)

    def test_polish_fallback_model_then_raw(self):
        client = make_client([
            FakeResponse(200, {"text": "hello there this is a test of the system"}),
            FakeResponse(400, {"error": {"message": "model decommissioned"}}),
            FakeResponse(400, {"error": {"message": "also bad"}}),
        ])
        r = cv.run_pipeline(speech(), self.cfg, client, self.dict_path)
        self.assertEqual(r.text, "Hello there this is a test of the system ")
        self.assertEqual(client.session.calls[2][2]["json"]["model"], "openai/gpt-oss-120b")

    def test_model_answering_is_rejected(self):
        client = make_client([
            FakeResponse(200, {"text": "what is the capital of france"}),
            chat_reply("The capital of France is Paris. It is known for the Eiffel Tower, the Louvre, "
                       "and its cafés, and has been the capital for centuries."),
        ])
        r = cv.run_pipeline(speech(), self.cfg, client, self.dict_path)
        self.assertEqual(r.text, "What is the capital of france ")

    def test_retry_then_auth_error(self):
        import requests
        client = make_client([
            requests.ConnectionError("boom"),
            FakeResponse(503, {}, {"retry-after": "0"}),
            FakeResponse(200, {"text": "ok then lets go now please"}),
            FakeResponse(401, {"error": {"message": "Invalid API Key"}}),
        ])
        with self.assertRaises(cv.GroqError) as ctx:
            cv.run_pipeline(speech(), self.cfg, client, self.dict_path)
        self.assertEqual(ctx.exception.status, 401)

    def test_language_and_raw_mode(self):
        self.cfg.set("language", "es")
        self.cfg.set("polish", False)
        self.cfg.set("trailing_space", False)
        client = make_client([FakeResponse(200, {"text": "  hola   cómo estás hoy amigo "})])
        r = cv.run_pipeline(speech(), self.cfg, client, self.dict_path)
        self.assertEqual(r.text, "Hola cómo estás hoy amigo")
        self.assertEqual(client.session.calls[0][2]["data"]["language"], "es")

    def test_check_key(self):
        ok_client = make_client([FakeResponse(200, {"data": []})])
        self.assertEqual(ok_client.check_key("gsk_x")[0], True)
        bad_client = make_client([FakeResponse(401, {"error": {"message": "nope"}})])
        ok, msg = bad_client.check_key("gsk_x")
        self.assertFalse(ok)
        self.assertIn("rejected", msg)



class IdeasTests(unittest.TestCase):
    def test_engine_ideas_after_start(self):
        k = Engine()
        k.dn(LC); k.dn(LW); k.dn(LSHIFT)
        self.assertEqual(k.events, ["start", "ideas"])
        k.up(LSHIFT); k.up(LW)
        self.assertEqual(k.events, ["start", "ideas", "stop"])

    def test_engine_shift_held_first(self):
        k = Engine()
        k.dn(LSHIFT); k.dn(LC); k.dn(LW)
        self.assertEqual(k.events, ["start", "ideas"])

    def test_engine_ideas_plus_handsfree(self):
        k = Engine()
        k.dn(LC); k.dn(LW); k.dn(LSHIFT); k.dn(SPACE)
        self.assertEqual(k.events, ["start", "ideas", "lock"])

    def test_ideas_pipeline(self):
        cfg = cv.Config(Path(tempfile.mkdtemp()) / "c.json")
        cfg.set("polish", False)  # Ideas mode still organizes even with polish off
        d = Path(TMP) / "ideas_dict.txt"; d.write_text("ClickK\n", "utf-8")
        notes = "Website:\n- Add a reviews section\n- Faster homepage\n\nNext steps:\n- Email Butler Plumbing Inc."
        client = make_client([
            FakeResponse(200, {"text": "ok so for the website um we need reviews and uh the homepage is slow "
                                       "and oh I need to email butler about it"}),
            chat_reply(notes),
        ])
        r = cv.run_pipeline(speech(), cfg, client, d, "chat", mode="ideas")
        self.assertEqual(r.text, notes + " ")
        system = client.session.calls[1][2]["json"]["messages"][0]["content"]
        self.assertIn("brain-dump", system)
        self.assertNotIn("chat message", system)
        self.assertTrue(cv.polish_is_sane("short ramble about stuff", notes, "ideas"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
