#!/usr/bin/env python3
"""
ClickK Voice for macOS: hold Fn (🌐) and talk, let go, and the cleaned-up text is typed
wherever your cursor is. Fn+Shift = Ideas mode, tap Space while holding = hands-free,
Esc = cancel, Control+Option+V = paste the last dictation again.

This file is the Mac layer (menu bar, Fn key listener, overlay, paste, Keychain,
permissions, login item, updates, uninstall). All the dictation logic (Groq transcription,
AI cleanup, Ideas mode, dictionary, history, hotkey state machine) is shared with the
Windows app in windows/app/clickk_voice.py.
"""
from __future__ import annotations

import json
import math
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

MAC_VERSION = "1.0.0"
APP_NAME = "ClickK Voice"
BUNDLE_ID = "com.clickk.voice"
APP_SUPPORT = Path.home() / "Library" / "Application Support" / "ClickKVoice"
SELFTEST = "--selftest" in sys.argv
if SELFTEST:
    os.environ["CLICKK_VOICE_DATA"] = tempfile.mkdtemp(prefix="clickk-selftest-")
os.environ.setdefault("CLICKK_VOICE_DATA", str(APP_SUPPORT))

_here = Path(__file__).resolve().parent
for _cand in (_here, _here.parent / "windows" / "app", _here.parent / "ClickK-Voice" / "app"):
    if (_cand / "clickk_voice.py").exists():
        sys.path.insert(0, str(_cand))
        break

import clickk_voice as core  # noqa: E402  (shared with Windows)

log = core.log

MAC_ZIP_RE = re.compile(r"^ClickK-Voice-Mac-v(\d+(?:\.\d+){0,3})\.zip$", re.IGNORECASE)
KEYCHAIN_SERVICE = "ClickK Voice"
KEYCHAIN_ACCOUNT = "groq_api_key"
LOGIN_AGENT = Path.home() / "Library" / "LaunchAgents" / "com.clickk.voice.login.plist"
MAGIC = 0x434C4B56  # marks our own synthetic Cmd+V so the key listener ignores it

PANE_ACCESSIBILITY = "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
PANE_INPUT_MONITORING = "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent"
PANE_MICROPHONE = "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone"
PANE_KEYBOARD = "x-apple.systempreferences:com.apple.Keyboard-Settings.extension"

# ---------------------------------------------------------------------------
# Keys: Mac key codes -> the token names the shared hotkey engine understands
# (Command = "win", Option = "alt", Globe/Fn = "fn")
# ---------------------------------------------------------------------------

FLAG_SHIFT, FLAG_CTRL, FLAG_ALT, FLAG_CMD, FLAG_FN = 0x20000, 0x40000, 0x80000, 0x100000, 0x800000
DEVICE_MASK = 0x207F
GENERIC_BITS = {59: FLAG_CTRL, 62: FLAG_CTRL, 56: FLAG_SHIFT, 60: FLAG_SHIFT, 55: FLAG_CMD, 54: FLAG_CMD,
                58: FLAG_ALT, 61: FLAG_ALT, 63: FLAG_FN, 179: FLAG_FN}
DEVICE_BITS = {59: 0x1, 56: 0x2, 60: 0x4, 55: 0x8, 54: 0x10, 58: 0x20, 61: 0x40, 62: 0x2000}

_MAC_NAMED = {
    59: {"ctrl", "lctrl"}, 62: {"ctrl", "rctrl"}, 56: {"shift", "lshift"}, 60: {"shift", "rshift"},
    55: {"win", "lwin"}, 54: {"win", "rwin"}, 58: {"alt", "lalt"}, 61: {"alt", "ralt"},
    63: {"fn"}, 179: {"fn"}, 57: {"capslock"},
    49: {"space"}, 53: {"esc"}, 36: {"enter"}, 76: {"enter"}, 48: {"tab"}, 51: {"backspace"},
    117: {"delete"}, 115: {"home"}, 119: {"end"}, 116: {"pageup"}, 121: {"pagedown"},
    123: {"left"}, 124: {"right"}, 125: {"down"}, 126: {"up"},
}
_MAC_LETTERS = {0: "a", 1: "s", 2: "d", 3: "f", 4: "h", 5: "g", 6: "z", 7: "x", 8: "c", 9: "v", 11: "b",
                12: "q", 13: "w", 14: "e", 15: "r", 16: "y", 17: "t", 18: "1", 19: "2", 20: "3", 21: "4",
                22: "6", 23: "5", 25: "9", 26: "7", 28: "8", 29: "0", 31: "o", 32: "u", 34: "i", 35: "p",
                37: "l", 38: "j", 40: "k", 45: "n", 46: "m"}
_MAC_FKEYS = {122: 1, 120: 2, 99: 3, 118: 4, 96: 5, 97: 6, 98: 7, 100: 8, 101: 9, 109: 10, 103: 11, 111: 12,
              105: 13, 107: 14, 113: 15, 106: 16, 64: 17, 79: 18, 80: 19, 90: 20}


def mac_tokens(code: int) -> frozenset:
    if code in _MAC_NAMED:
        return frozenset(_MAC_NAMED[code])
    if code in _MAC_LETTERS:
        return frozenset({_MAC_LETTERS[code]})
    if code in _MAC_FKEYS:
        return frozenset({f"f{_MAC_FKEYS[code]}"})
    return frozenset({f"mac{code}"})


def mac_combo_label(text: str) -> str:
    nice = {"fn": "Fn", "ctrl": "Control", "lctrl": "Left Control", "rctrl": "Right Control",
            "alt": "Option", "lalt": "Left Option", "ralt": "Right Option", "win": "Command",
            "lwin": "Left Command", "rwin": "Right Command", "shift": "Shift", "space": "Space", "esc": "Esc"}
    toks = [core.ALIASES.get(t, t) for t in (text or "").lower().replace(" ", "").split("+") if t]
    return "+".join(nice.get(t, t.upper()) for t in toks)


def modifier_is_down(flags: int, code: int) -> bool:
    """For a flags-changed event: is the modifier with this key code now held?"""
    dev = DEVICE_BITS.get(code)
    if dev and flags & DEVICE_MASK:
        return bool(flags & dev)
    return bool(flags & GENERIC_BITS.get(code, 0))


# ---------------------------------------------------------------------------
# Which app you're typing into (bundle id -> kind of app, for the cleanup step)
# ---------------------------------------------------------------------------

MAC_APP_HINTS = {
    "com.apple.mail": "email", "com.microsoft.outlook": "email", "com.readdle.smartemail-mac": "email",
    "com.superhuman.electron": "email", "com.google.gmail": "email",
    "com.tinyspeck.slackmacgap": "chat", "com.microsoft.teams2": "chat", "com.microsoft.teams": "chat",
    "net.whatsapp.whatsapp": "chat", "desktop.whatsapp": "chat", "ru.keepcoder.telegram": "chat",
    "com.hnc.discord": "chat", "org.whispersystems.signal-desktop": "chat", "com.apple.mobilesms": "chat",
    "com.microsoft.word": "document", "com.apple.iwork.pages": "document", "notion.id": "document",
    "md.obsidian": "document", "com.apple.notes": "document", "com.apple.textedit": "plain",
    "com.microsoft.vscode": "code", "com.todesktop.230313mzl4w4u92": "code", "com.exafunction.windsurf": "code",
    "com.apple.terminal": "code", "com.googlecode.iterm2": "code", "dev.warp.warp-stable": "code",
    "com.sublimetext.4": "code", "com.github.ghostty": "code", "com.mitchellh.ghostty": "code",
    "com.google.chrome": "browser", "com.apple.safari": "browser", "org.mozilla.firefox": "browser",
    "com.brave.browser": "browser", "company.thebrowser.browser": "browser", "com.microsoft.edgemac": "browser",
    "com.anthropic.claudefordesktop": "ai", "com.openai.chat": "ai",
}


def mac_category(bundle_id: str) -> str:
    return MAC_APP_HINTS.get((bundle_id or "").lower(), "")


def frontmost_bundle_id() -> str:
    try:
        from AppKit import NSWorkspace
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        return str(app.bundleIdentifier() or "") if app else ""
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Keychain (the Groq key never touches the settings file on Mac)
# ---------------------------------------------------------------------------

def _keyring():
    from keyring.backends import macOS
    return macOS.Keyring()


def kc_get() -> str:
    try:
        return _keyring().get_password(KEYCHAIN_SERVICE, KEYCHAIN_ACCOUNT) or ""
    except Exception:
        log.warning("Couldn't read the key from Keychain", exc_info=True)
        return ""


def kc_set(key: str) -> None:
    _keyring().set_password(KEYCHAIN_SERVICE, KEYCHAIN_ACCOUNT, key)


def kc_delete() -> None:
    try:
        _keyring().delete_password(KEYCHAIN_SERVICE, KEYCHAIN_ACCOUNT)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Permissions
# ---------------------------------------------------------------------------

def ax_trusted(prompt: bool = False) -> bool:
    try:
        try:
            from HIServices import AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt
        except ImportError:
            from ApplicationServices import AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt
        return bool(AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: bool(prompt)}))
    except Exception:
        log.warning("Accessibility check failed", exc_info=True)
        return False


def request_input_monitoring() -> None:
    try:
        import Quartz
        if not Quartz.CGPreflightListenEventAccess():
            Quartz.CGRequestListenEventAccess()
    except Exception:
        log.debug("Input monitoring request failed", exc_info=True)


def mic_status() -> str:
    """'granted' | 'denied' | 'undetermined' | 'unknown'"""
    try:
        from AVFoundation import AVCaptureDevice, AVMediaTypeAudio
        st = int(AVCaptureDevice.authorizationStatusForMediaType_(AVMediaTypeAudio))
        return {0: "undetermined", 1: "denied", 2: "denied", 3: "granted"}.get(st, "unknown")
    except Exception:
        return "unknown"


def request_mic() -> None:
    try:
        from AVFoundation import AVCaptureDevice, AVMediaTypeAudio
        AVCaptureDevice.requestAccessForMediaType_completionHandler_(AVMediaTypeAudio, lambda granted: None)
    except Exception:
        log.debug("Mic request failed", exc_info=True)


def fn_key_setting() -> int | None:
    """What the 🌐 key does on its own: 0 = Do Nothing (what we need), else something else. None = unknown."""
    try:
        out = subprocess.run(["/usr/bin/defaults", "read", "com.apple.HIToolbox", "AppleFnUsageType"],
                             capture_output=True, text=True, timeout=3)
        return int(out.stdout.strip()) if out.returncode == 0 else 2  # unset = macOS default (emoji)
    except Exception:
        return None


def open_url(url: str) -> None:
    subprocess.Popen(["/usr/bin/open", url])


def open_text(path: Path) -> None:
    subprocess.Popen(["/usr/bin/open", "-e", str(path)])


def app_bundle_path() -> str:
    try:
        from Foundation import NSBundle
        return str(NSBundle.mainBundle().bundlePath())
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Start at login (LaunchAgent)
# ---------------------------------------------------------------------------

def login_item_enabled() -> bool:
    return LOGIN_AGENT.exists()


def set_login_item(on: bool) -> None:
    if on:
        path = app_bundle_path()
        if not path.endswith(".app"):
            return
        LOGIN_AGENT.parent.mkdir(parents=True, exist_ok=True)
        with LOGIN_AGENT.open("wb") as f:
            plistlib.dump({"Label": "com.clickk.voice.login",
                           "ProgramArguments": ["/usr/bin/open", "-a", path],
                           "RunAtLoad": True}, f)
    else:
        try:
            LOGIN_AGENT.unlink()
        except FileNotFoundError:
            pass


# ---------------------------------------------------------------------------
# Updates (newest ClickK-Voice-Mac-vX.Y.zip in the ClickK Google Drive folder)
# ---------------------------------------------------------------------------

def find_mac_update_folder(override: str = "") -> Path | None:
    if override:
        p = Path(override).expanduser()
        return p if p.is_dir() else None
    roots = sorted((Path.home() / "Library" / "CloudStorage").glob("GoogleDrive-*")) + [Path("/Volumes/GoogleDrive")]
    for root in roots:
        try:
            children = [c for c in root.iterdir() if c.is_dir()]
        except OSError:
            continue
        for child in children:  # "Shared drives" (or its translation)
            cand = child.joinpath(*core.DRIVE_SUBPATH)
            try:
                if cand.is_dir():
                    return cand
            except OSError:
                continue
    return None


def newest_mac_zip(folder: Path):
    best = None
    try:
        for f in folder.iterdir():
            m = MAC_ZIP_RE.match(f.name)
            if m and f.is_file():
                v = core.parse_version(m.group(1))
                if best is None or v > best[0]:
                    best = (v, f)
    except OSError:
        log.info("Couldn't read update folder %s", folder, exc_info=True)
    return best


UPDATE_SCRIPT = """#!/bin/bash
PID={pid}
APP={app}
NEW={new}
for i in $(seq 1 150); do kill -0 "$PID" 2>/dev/null || break; sleep 0.2; done
rm -rf "$APP.previous"
if mv "$APP" "$APP.previous" && /usr/bin/ditto "$NEW" "$APP"; then
  rm -rf "$APP.previous"
else
  rm -rf "$APP"; mv "$APP.previous" "$APP"
fi
/usr/bin/xattr -dr com.apple.quarantine "$APP" 2>/dev/null
/usr/bin/tccutil reset Accessibility {bundle} >/dev/null 2>&1
/usr/bin/tccutil reset ListenEvent {bundle} >/dev/null 2>&1
/usr/bin/open "$APP"
"""


# ---------------------------------------------------------------------------
# Key listener (Quartz event tap on its own thread)
# ---------------------------------------------------------------------------

class KeyTap:
    def __init__(self, engine):
        self.engine = engine
        self.tap = None
        self.ok = False
        self._suppressed: set[int] = set()
        self._thread = None
        self._loop = None

    @property
    def running(self) -> bool:
        return self.ok and self._thread is not None and self._thread.is_alive()

    def start(self, timeout: float = 3.0) -> bool:
        if self.running:
            return True
        ready = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(ready,), name="keytap", daemon=True)
        self._thread.start()
        ready.wait(timeout)
        return self.ok

    def stop(self) -> None:
        try:
            import Quartz
            if self.tap is not None:
                Quartz.CGEventTapEnable(self.tap, False)
            if self._loop is not None:
                Quartz.CFRunLoopStop(self._loop)
        except Exception:
            pass
        self.ok = False

    def _run(self, ready: threading.Event) -> None:
        import Quartz
        mask = (Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown) | Quartz.CGEventMaskBit(Quartz.kCGEventKeyUp)
                | Quartz.CGEventMaskBit(Quartz.kCGEventFlagsChanged))
        self.tap = Quartz.CGEventTapCreate(Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap,
                                           Quartz.kCGEventTapOptionDefault, mask, self._callback, None)
        if not self.tap:
            self.ok = False
            ready.set()
            return
        src = Quartz.CFMachPortCreateRunLoopSource(None, self.tap, 0)
        self._loop = Quartz.CFRunLoopGetCurrent()
        Quartz.CFRunLoopAddSource(self._loop, src, Quartz.kCFRunLoopCommonModes)
        Quartz.CGEventTapEnable(self.tap, True)
        self.ok = True
        ready.set()
        Quartz.CFRunLoopRun()
        self.ok = False

    def _callback(self, proxy, etype, event, refcon):
        import Quartz
        try:
            if etype in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
                Quartz.CGEventTapEnable(self.tap, True)
                return event
            if Quartz.CGEventGetIntegerValueField(event, Quartz.kCGEventSourceUserData) == MAGIC:
                return event
            code = int(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode))
            if etype == Quartz.kCGEventFlagsChanged:
                if code not in GENERIC_BITS:
                    return event
                if modifier_is_down(int(Quartz.CGEventGetFlags(event)), code):
                    self.engine.press(code, mac_tokens(code))
                else:
                    self.engine.release(code)
                return event  # never swallow modifier changes
            if etype == Quartz.kCGEventKeyDown:
                if code in self._suppressed:
                    return None
                if self.engine.press(code, mac_tokens(code)):
                    self._suppressed.add(code)
                    return None
                return event
            if etype == Quartz.kCGEventKeyUp:
                self.engine.release(code)
                if code in self._suppressed:
                    self._suppressed.discard(code)
                    return None
        except Exception:
            log.exception("Key listener error")
        return event


def key_physically_down(code: int) -> bool:
    import Quartz
    state = Quartz.kCGEventSourceStateHIDSystemState
    if code in GENERIC_BITS:
        return bool(Quartz.CGEventSourceFlagsState(state) & GENERIC_BITS[code])
    return bool(Quartz.CGEventSourceKeyState(state, code))


def any_modifier_down() -> bool:
    import Quartz
    flags = Quartz.CGEventSourceFlagsState(Quartz.kCGEventSourceStateHIDSystemState)
    return bool(flags & (FLAG_SHIFT | FLAG_CTRL | FLAG_ALT | FLAG_CMD | FLAG_FN))


# ---------------------------------------------------------------------------
# Paste, sounds
# ---------------------------------------------------------------------------

class MacPaster:
    def __init__(self):
        self.lock = threading.Lock()

    @staticmethod
    def _clip_get():
        from AppKit import NSPasteboard, NSPasteboardTypeString
        try:
            s = NSPasteboard.generalPasteboard().stringForType_(NSPasteboardTypeString)
            return str(s) if s is not None else None
        except Exception:
            return None

    @staticmethod
    def _clip_set(text: str) -> None:
        from AppKit import NSPasteboard, NSPasteboardTypeString
        pb = NSPasteboard.generalPasteboard()
        pb.clearContents()
        pb.setString_forType_(text, NSPasteboardTypeString)

    def copy(self, text: str) -> None:
        self._clip_set(text)

    def tap(self, vk: int) -> None:  # Windows-only trick, nothing to do on Mac
        pass

    @staticmethod
    def _cmd_v() -> None:
        import Quartz
        src = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
        for down in (True, False):
            ev = Quartz.CGEventCreateKeyboardEvent(src, 9, down)  # 9 = V
            Quartz.CGEventSetFlags(ev, Quartz.kCGEventFlagMaskCommand)
            Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGEventSourceUserData, MAGIC)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            time.sleep(0.012)

    def paste(self, text: str, restore: bool = True) -> None:
        with self.lock:
            deadline = time.monotonic() + 2.5
            while any_modifier_down() and time.monotonic() < deadline:
                time.sleep(0.02)  # don't send Cmd+V while Fn/Shift are still held
            old = self._clip_get() if restore else None
            self._clip_set(text)
            time.sleep(0.05)
            self._cmd_v()
            if restore and old:
                time.sleep(0.45)
                if self._clip_get() == text:
                    try:
                        self._clip_set(old)
                    except Exception:
                        pass


class MacSounds(core.Sounds):
    def play(self, name: str) -> None:
        if not self.enabled():
            return
        try:
            subprocess.Popen(["/usr/bin/afplay", str(self.folder / f"{name}.wav")],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            log.debug("sound failed", exc_info=True)


# ---------------------------------------------------------------------------
# Menu bar icons
# ---------------------------------------------------------------------------

def make_menu_icon(state: str, path: Path) -> Path:
    """Template (black, tinted by macOS) when idle; colored circle when recording/working."""
    from PIL import Image, ImageDraw
    s = 44
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    colored = state in ("rec", "busy")
    if colored:
        d.ellipse((1, 1, s - 2, s - 2), fill=(229, 72, 77, 255) if state == "rec" else (245, 165, 36, 255))
        glyph = (255, 255, 255, 255)
    else:
        glyph = (0, 0, 0, 255 if state == "idle" else 110)
    cx = s / 2
    bw, bh, top = s * 0.20, s * 0.34, s * 0.16
    d.rounded_rectangle((cx - bw / 2, top, cx + bw / 2, top + bh), radius=int(bw / 2), fill=glyph)
    lw = max(2, int(s * 0.07))
    aw = s * 0.38
    d.arc((cx - aw / 2, top + bh * 0.35, cx + aw / 2, top + bh * 0.35 + aw), start=0, end=180, fill=glyph, width=lw)
    stem_top = top + bh * 0.35 + aw
    d.line((cx, stem_top - lw / 2, cx, s * 0.84), fill=glyph, width=lw)
    d.line((cx - s * 0.13, s * 0.84, cx + s * 0.13, s * 0.84), fill=glyph, width=lw)
    img.save(path)
    return path


# ---------------------------------------------------------------------------
# On-screen pill (non-activating floating panel: never steals focus)
# ---------------------------------------------------------------------------

_OVERLAY = None
_VIEW_CLASS = None


def _view_class():
    global _VIEW_CLASS
    if _VIEW_CLASS is None:
        from AppKit import NSView

        class ClickKPillView(NSView):
            def isFlipped(self):
                return True

            def drawRect_(self, rect):
                if _OVERLAY is not None:
                    try:
                        _OVERLAY.draw()
                    except Exception:
                        log.exception("Overlay draw failed")

        _VIEW_CLASS = ClickKPillView
    return _VIEW_CLASS


def _rgb(hexstr: str, alpha: float = 1.0):
    from AppKit import NSColor
    return NSColor.colorWithCalibratedRed_green_blue_alpha_(
        int(hexstr[1:3], 16) / 255, int(hexstr[3:5], 16) / 255, int(hexstr[5:7], 16) / 255, alpha)


class MacOverlay:
    W, H = 360, 46

    def __init__(self, app: "MacApp"):
        from AppKit import NSBackingStoreBuffered, NSColor, NSMakeRect, NSPanel
        global _OVERLAY
        _OVERLAY = self
        self.app = app
        style = 1 << 7  # borderless + non-activating panel
        p = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, self.W, self.H), style, NSBackingStoreBuffered, False)
        p.setLevel_(25)  # status-bar level: above normal windows
        p.setOpaque_(False)
        p.setBackgroundColor_(NSColor.clearColor())
        p.setIgnoresMouseEvents_(True)
        p.setHasShadow_(True)
        p.setHidesOnDeactivate_(False)
        p.setFloatingPanel_(True)
        p.setCollectionBehavior_((1 << 0) | (1 << 4) | (1 << 8))  # all Spaces, stationary, over full-screen apps
        self.view = _view_class().alloc().initWithFrame_(NSMakeRect(0, 0, self.W, self.H))
        p.setContentView_(self.view)
        self.panel = p
        self.kind = "hidden"
        self.text = ""
        self.since = time.monotonic()
        self.hide_at = None

    def set(self, kind: str, text: str = "", hide_after_ms=None) -> None:
        if kind != "hidden" and not self.app.cfg["show_overlay"]:
            kind = "hidden"
        self.kind, self.text = kind, text
        self.since = time.monotonic()
        self.hide_at = self.since + hide_after_ms / 1000 if hide_after_ms else None
        if kind == "hidden":
            self.panel.orderOut_(None)
            return
        from AppKit import NSScreen
        screen = NSScreen.mainScreen() or (NSScreen.screens()[0] if NSScreen.screens() else None)
        if screen is not None:
            vf = screen.visibleFrame()
            self.panel.setFrameOrigin_((vf.origin.x + (vf.size.width - self.W) / 2, vf.origin.y + 64))
        self.panel.orderFrontRegardless()
        self.view.setNeedsDisplay_(True)

    def tick(self) -> None:
        if self.kind == "hidden":
            return
        if self.hide_at and time.monotonic() >= self.hide_at:
            self.set("hidden")
            return
        self.view.setNeedsDisplay_(True)

    def label_for_recording(self) -> str:
        secs = int(self.app.recorder.elapsed())
        clock = f"{secs // 60}:{secs % 60:02d}"
        what = "Ideas" if self.app.ideas_mode else "Listening"
        if self.kind == "locked":
            return f"{what} {clock} · hands-free · {mac_combo_label(self.app.cfg['hotkey'])} stops"
        return f"{what} {clock}"

    def draw(self) -> None:
        from AppKit import (NSBezierPath, NSFont, NSFontAttributeName, NSForegroundColorAttributeName,
                            NSMakeRect, NSString)
        W, H = self.W, self.H
        mid = H / 2
        t = time.monotonic() - self.since
        bg = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(1, 1, W - 2, H - 2),
                                                                     (H - 2) / 2, (H - 2) / 2)
        _rgb("#18181b", 0.96).setFill()
        bg.fill()
        _rgb("#3f3f46").setStroke()
        bg.setLineWidth_(1)
        bg.stroke()
        white = _rgb("#f4f4f5")
        attrs = {NSFontAttributeName: NSFont.systemFontOfSize_(13), NSForegroundColorAttributeName: white}

        def text_at(x, s):
            ns = NSString.stringWithString_(s)
            size = ns.sizeWithAttributes_(attrs)
            ns.drawAtPoint_withAttributes_((x, mid - size.height / 2), attrs)

        if self.kind in ("listen", "locked"):
            r = 5.5 + 1.5 * (0.5 + 0.5 * math.sin(t * 6))
            _rgb("#ef4444").setFill()
            NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(24 - r, mid - r, 2 * r, 2 * r)).fill()
            rms = self.app.recorder.level
            lvl = min(1.0, max(0.0, (math.log10(rms + 1) - 2.0) / 1.6))
            white.setFill()
            for i, wgt in enumerate((0.55, 0.85, 1.0, 0.8, 0.95, 0.7, 0.5)):
                hgt = 3 + 22 * lvl * wgt * (0.7 + 0.3 * math.sin(t * 13 + i * 1.7))
                NSBezierPath.fillRect_(NSMakeRect(42 + i * 6, mid - hgt / 2, 3, hgt))
            text_at(92, self.label_for_recording())
        elif self.kind == "busy":
            _rgb("#f5a524").setFill()
            for i in range(3):
                dy = 4 * math.sin(t * 8 - i * 0.8)
                NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(17 + i * 10, mid - 3 + dy, 6, 6)).fill()
            text_at(56, self.text or "Working…")
        elif self.kind == "ok":
            path = NSBezierPath.bezierPath()
            path.moveToPoint_((16, mid))
            path.lineToPoint_((22, mid + 6))
            path.lineToPoint_((33, mid - 6))
            path.setLineWidth_(3)
            path.setLineCapStyle_(1)
            path.setLineJoinStyle_(1)
            _rgb("#22c55e").setStroke()
            path.stroke()
            text_at(44, self.text or "Inserted")
        elif self.kind == "error":
            _rgb("#f59e0b").setFill()
            NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(14, mid - 9, 18, 18)).fill()
            bold = {NSFontAttributeName: NSFont.boldSystemFontOfSize_(12),
                    NSForegroundColorAttributeName: _rgb("#18181b")}
            ex = NSString.stringWithString_("!")
            sz = ex.sizeWithAttributes_(bold)
            ex.drawAtPoint_withAttributes_((23 - sz.width / 2, mid - sz.height / 2), bold)
            msg = self.text if len(self.text) <= 42 else self.text[:41] + "…"
            text_at(42, msg)

    def render_png(self, path: str) -> bool:
        """Self-test helper: draw the pill into a PNG file."""
        rep = self.view.bitmapImageRepForCachingDisplayInRect_(self.view.bounds())
        self.view.cacheDisplayInRect_toBitmapImageRep_(self.view.bounds(), rep)
        data = rep.representationUsingType_properties_(4, {})  # PNG
        return bool(data and data.writeToFile_atomically_(path, True))


# ---------------------------------------------------------------------------
# The app: shared dictation logic + Mac pieces
# ---------------------------------------------------------------------------

class MacApp(core.App):
    MIC_HELP = ("Couldn't open the microphone. In System Settings > Privacy & Security > Microphone, "
                "turn on ClickK Voice, or pick another mic from the menu bar icon.")
    MENU_HINT = "Click the menu bar icon"

    def __init__(self):
        first_run = not (core.data_dir() / "config.json").exists()
        super().__init__()
        if first_run:
            self.cfg.data["hotkey"] = "fn"
            self.cfg.data["paste_last_hotkey"] = "ctrl+alt+v"
            self.cfg.save()
            self._apply_hotkeys()
        self.first_run = first_run
        self.sounds = MacSounds(self.dir / "sounds", lambda: bool(self.cfg["sounds"]))
        self.paster = MacPaster()
        self.tap = KeyTap(self.engine)
        self.icons = {}
        self.menubar = None
        self.items = {}
        self._setup_poll = None
        self._icon_state = None

    # ---- platform hooks ----------------------------------------------------
    def _load_key(self) -> None:
        plain = (self.cfg["groq_api_key"] or "").strip()
        if plain:  # pasted into the settings file by hand: move it into Keychain
            self.store_key(plain)
            self._migrated_key = True
        else:
            self._api_key = kc_get()

    def store_key(self, key: str) -> None:
        self._api_key = key.strip()
        self.cfg.data["groq_api_key"] = ""
        self.cfg.data["groq_api_key_protected"] = ""
        try:
            kc_set(self._api_key)
        except Exception:
            log.exception("Couldn't save the key to Keychain; it will only be kept until the app closes")
        self.cfg.save()

    def _capture_target(self):
        return frontmost_bundle_id(), None

    def _category(self, app_id: str) -> str:
        return mac_category(app_id)

    def notify(self, message: str) -> None:
        log.info("Notice: %s", message)
        try:
            import rumps
            rumps.notification(APP_NAME, "", message, sound=False)
        except Exception:
            log.debug("notification failed", exc_info=True)

    def _refresh_tray(self) -> None:
        self.ui.put(("tray",))

    def set_option(self, key: str, value) -> None:
        self.cfg.set(key, value)
        self.ui.put(("menu",))
        self._refresh_tray()

    def reload_settings(self) -> None:
        self.cfg.load()
        self._load_key()
        problems = self._apply_hotkeys()
        self.ui.put(("menu",))
        self._refresh_tray()
        if problems:
            self.alert("Some settings were invalid and fell back to defaults:\n\n" + "\n".join(problems))
        else:
            self.notify(f"Settings reloaded. Hold {mac_combo_label(self.cfg['hotkey'])} to talk.")

    def open_history(self) -> None:
        if not self.history.txt.exists():
            self.history.txt.write_text("Your dictations will appear here.\n\n", "utf-8")
        open_text(self.history.txt)

    # ---- dialogs (main thread) -----------------------------------------------
    @staticmethod
    def _activate() -> None:
        try:
            from AppKit import NSApplication
            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        except Exception:
            pass

    def alert(self, message: str, title: str = APP_NAME, ok: str = "OK", cancel=None) -> bool:
        import rumps
        self._activate()
        return rumps.alert(title=title, message=message, ok=ok, cancel=cancel) == 1

    def ask_api_key(self) -> None:
        import rumps
        msg = ("ClickK Voice uses Groq to turn your voice into text. Create a free key at "
               "console.groq.com/keys (it starts with gsk_) and paste it below.")
        if self.has_key:
            msg += f"\n\nCurrent key: {core.mask_key(self._api_key)} (saved in your Keychain)"
        while True:
            w = rumps.Window(message=msg, title="Paste your Groq API key", default_text="",
                             ok="Save", cancel="Cancel", dimensions=(320, 24), secure=True)
            w.add_button("Get a free key")
            self._activate()
            res = w.run()
            if res.clicked == 2:
                open_url(core.GROQ_KEYS_URL)
                continue
            if res.clicked != 1:
                return
            key = (res.text or "").strip()
            if not key:
                continue
            ok, message = self.client.check_key(key)
            if ok:
                self.store_key(key)
                self._refresh_tray()
                self.ui.put(("menu",))
                self.overlay_msg("ok", "Groq key saved", 1500)
                return
            msg = message + "\n\nTry pasting it again."

    def clear_history(self) -> None:
        if self.alert("Delete your whole dictation history on this Mac?\n\nThis can't be undone.",
                      ok="Delete", cancel="Cancel"):
            self.history.clear()
            self.last_text = ""
            self.overlay_msg("ok", "History cleared", 1200)

    # ---- setup / permissions -----------------------------------------------------
    def run_setup(self, force: bool = False) -> None:
        """Walk through the one-time setup. Safe to call again from the menu."""
        if not self.has_key:
            self.ask_api_key()
        if mic_status() == "undetermined":
            request_mic()
        if not ax_trusted(False):
            if self.alert(
                    "One-time setup: let ClickK Voice see your hotkey and type for you.\n\n"
                    "1. Click Open Settings.\n"
                    "2. In Privacy & Security > Accessibility, turn ON \"ClickK Voice\" "
                    "(click + and pick it from Applications if it's not listed).\n"
                    "3. If macOS also asks about Input Monitoring, turn ClickK Voice on there too.\n\n"
                    "ClickK Voice starts working the moment it's allowed. No restart needed.",
                    title="Allow ClickK Voice", ok="Open Settings", cancel="Later"):
                ax_trusted(True)
                open_url(PANE_ACCESSIBILITY)
        self._start_tap_or_poll()
        if "fn" in self.engine.hold:
            setting = fn_key_setting()
            if setting not in (0, None) and (force or not self.cfg.data.get("mac_fn_warned")):
                self.cfg.set("mac_fn_warned", True)
                if self.alert(
                        "To use Fn (🌐) as your talk key, set it to do nothing on its own:\n\n"
                        "System Settings > Keyboard > \"Press 🌐 key to\" > Do Nothing.\n\n"
                        "Otherwise macOS also opens the emoji picker or dictation when you let go.",
                        title="One Mac setting", ok="Open Keyboard Settings", cancel="Later"):
                    open_url(PANE_KEYBOARD)
        if force and mic_status() == "denied":
            if self.alert("The microphone is turned off for ClickK Voice.\n\nTurn it on in "
                          "Privacy & Security > Microphone.", ok="Open Settings", cancel="Later"):
                open_url(PANE_MICROPHONE)

    def _start_tap_or_poll(self) -> None:
        if self.tap.running:
            return
        if self.tap.start():
            self._on_ready()
            return
        request_input_monitoring()
        if self._setup_poll is None:
            import rumps
            self._setup_poll = rumps.Timer(self._poll_permissions, 2)
            self._setup_poll.start()
        self._refresh_tray()

    def _poll_permissions(self, _timer) -> None:
        if ax_trusted(False) and self.tap.start():
            self._setup_poll.stop()
            self._setup_poll = None
            self._on_ready()

    def _on_ready(self) -> None:
        log.info("Key listener running (hotkey %s)", self.cfg["hotkey"])
        self._refresh_tray()
        self.ui.put(("menu",))
        self.overlay_msg("ok", f"Ready: hold {mac_combo_label(self.cfg['hotkey'])} and talk", 3000)

    def status_text(self) -> str:
        if not self.has_key:
            return "needs a Groq API key"
        if not self.tap.running:
            return "needs permission (see Setup)"
        return super().status_text()

    # ---- updates -------------------------------------------------------------------
    def _check_updates(self, manual: bool) -> None:
        try:
            folder = find_mac_update_folder((self.cfg["update_folder"] or "").strip())
            found = newest_mac_zip(folder) if folder else None
        except Exception:
            log.exception("Update check failed")
            folder, found = None, None
        if folder is not None and manual:
            self.cfg.data["mac_drive_ok"] = True
            self.cfg.save()
        if found and found[0] > core.parse_version(MAC_VERSION):
            self.ui.put(("update_available", ".".join(map(str, found[0])), str(found[1]), manual))
        elif not manual:
            return
        elif folder is None:
            self.ui.put(("update_manual",))
        else:
            self.ui.put(("info", f"You have the latest version ({MAC_VERSION})."))

    def _ask_update(self, version: str, zip_path: str, manual: bool) -> None:
        if not manual:
            self.notify(f"Version {version} is available. Click the menu bar icon > Check for updates.")
            return
        if self.alert(f"Version {version} is available (you have {MAC_VERSION}).\n\nUpdate now? It takes about "
                      "a minute. Your key, settings, dictionary and history are kept.\n\nAfter the update, macOS "
                      "asks you to allow ClickK Voice in Accessibility again. That's normal.",
                      ok="Update now", cancel="Later"):
            self._start_update(Path(zip_path), version)

    def _ask_manual_update(self) -> None:
        if self.alert("I couldn't find the ClickK Voice folder on this Mac (it needs Google Drive for desktop).\n\n"
                      "Open the folder in your browser instead? If there's a ClickK-Voice-Mac zip newer than "
                      f"your version ({MAC_VERSION}), download it, unzip it and drag the app into Applications.",
                      ok="Open in browser", cancel="Cancel"):
            open_url(core.DRIVE_FOLDER_URL)

    def _start_update(self, zip_path: Path, version: str) -> None:
        try:
            current = app_bundle_path()
            if not current.endswith(".app"):
                raise RuntimeError("ClickK Voice isn't running from its app bundle")
            work = Path(tempfile.mkdtemp(prefix="ClickKVoice-update-"))
            local = work / zip_path.name
            shutil.copy2(zip_path, local)
            subprocess.run(["/usr/bin/ditto", "-x", "-k", str(local), str(work / "new")], check=True)
            apps = sorted((work / "new").glob("*.app"))
            if not apps:
                raise RuntimeError("The update zip has no app inside")
            script = work / "update.sh"
            script.write_text(UPDATE_SCRIPT.format(pid=os.getpid(), app=shlex.quote(current),
                                                   new=shlex.quote(str(apps[0])), bundle=BUNDLE_ID))
            script.chmod(0o755)
            with (self.dir / "update.log").open("a") as out:
                subprocess.Popen(["/bin/bash", str(script)], start_new_session=True,
                                 stdout=out, stderr=out, close_fds=True)
            log.info("Updating to %s", version)
            self.overlay_msg("busy", f"Updating to {version}…")
            import rumps
            rumps.Timer(lambda _t: self.quit(), 1.2).start()
        except Exception as e:
            log.exception("Update failed to start")
            self.alert(f"The update couldn't start: {e}\n\nYou can update by hand: download the newest "
                       "ClickK-Voice-Mac zip from the ClickK Google Drive folder and drag the app into Applications.")

    # ---- uninstall ---------------------------------------------------------------------
    def uninstall(self) -> None:
        if not self.alert("Remove ClickK Voice from this Mac?", title="Uninstall ClickK Voice",
                          ok="Uninstall", cancel="Cancel"):
            return
        wipe = self.alert("Also delete ALL your ClickK Voice data on this Mac?\n\n"
                          "• Your Groq API key (in Keychain)\n• Settings\n• Dictionary and shortcuts\n"
                          "• Dictation history\n• Logs\n\nDelete = leave nothing behind.\n"
                          "Keep = a reinstall picks up where you left off.",
                          title="Uninstall ClickK Voice", ok="Delete everything", cancel="Keep my data")
        self.tap.stop()
        set_login_item(False)
        for service in ("Accessibility", "ListenEvent", "Microphone"):
            subprocess.run(["/usr/bin/tccutil", "reset", service, BUNDLE_ID],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for tmp in Path(tempfile.gettempdir()).glob("ClickKVoice-update-*"):
            shutil.rmtree(tmp, ignore_errors=True)
        if wipe:
            kc_delete()
            shutil.rmtree(self.dir, ignore_errors=True)
            for extra in (Path.home() / "Library" / "Preferences" / f"{BUNDLE_ID}.plist",
                          Path.home() / "Library" / "Caches" / BUNDLE_ID,
                          Path.home() / "Library" / "Saved Application State" / f"{BUNDLE_ID}.savedState"):
                shutil.rmtree(extra, ignore_errors=True) if extra.is_dir() else extra.unlink(missing_ok=True)
        bundle = app_bundle_path()
        trashed = False
        if bundle.endswith(".app"):
            try:
                from Foundation import NSFileManager, NSURL
                trashed = bool(NSFileManager.defaultManager().trashItemAtURL_resultingItemURL_error_(
                    NSURL.fileURLWithPath_(bundle), None, None)[0])
            except Exception:
                log.exception("Couldn't move the app to the Trash")
        done = "ClickK Voice has been removed."
        if wipe:
            done += " All your data was deleted too. To fully retire the Groq key, also delete it at console.groq.com/keys."
        if not trashed:
            done += "\n\nDrag \"ClickK Voice\" from Applications to the Trash to finish."
        self.alert(done, title="Uninstall ClickK Voice")
        self.quit()

    # ---- menu bar ----------------------------------------------------------------------
    def _icon(self, state: str) -> str:
        if state not in self.icons:
            folder = self.dir / "icons"
            folder.mkdir(parents=True, exist_ok=True)
            self.icons[state] = str(make_menu_icon(state, folder / f"menubar-{state}.png"))
        return self.icons[state]

    def _apply_tray_state(self) -> None:
        if not self.menubar:
            return
        if self.recording:
            state = "rec"
        elif self.busy:
            state = "busy"
        elif not self.has_key or not self.tap.running:
            state = "off"
        else:
            state = "idle"
        if state != self._icon_state:
            self._icon_state = state
            self.menubar.template = state in ("idle", "off")
            self.menubar.icon = self._icon(state)
        self._update_menu()

    def _update_menu(self) -> None:
        it = self.items
        if not it:
            return
        it["status"].title = f"{APP_NAME}: {self.status_text()}"
        hk = mac_combo_label(self.cfg["hotkey"])
        it["hint"].title = f"Hold {hk} to talk · +Space hands-free · +{self.cfg['ideas_key'].capitalize()} Ideas mode"
        it["polish"].state = int(bool(self.cfg["polish"]))
        it["sounds"].state = int(bool(self.cfg["sounds"]))
        it["keep_history"].state = int(bool(self.cfg["keep_history"]))
        it["login"].state = int(login_item_enabled())
        for value, item in it["styles"].items():
            item.state = int(self.cfg["style"] == value)
        for value, item in it["languages"].items():
            item.state = int((self.cfg["language"] or "") == value)
        for value, item in it["mics"].items():
            item.state = int((self.cfg["mic_device"] or "") == value)

    def _build_menu(self, rumps):
        def cb(fn):
            def handler(_sender):
                try:
                    fn()
                except Exception:
                    log.exception("Menu action failed")
            return handler

        def toggle(key):
            return cb(lambda: self.set_option(key, not self.cfg[key]))

        def setter(key, value):
            return cb(lambda: self.set_option(key, value))

        it = self.items
        it["status"] = rumps.MenuItem(f"{APP_NAME}")
        it["hint"] = rumps.MenuItem("Hold Fn to talk")
        it["copy"] = rumps.MenuItem("Copy last dictation", callback=cb(self.copy_last))
        it["polish"] = rumps.MenuItem("AI polish", callback=toggle("polish"))
        it["styles"] = {v: rumps.MenuItem(label, callback=setter("style", v))
                        for v, label in core.Tray.STYLES}
        it["languages"] = {v: rumps.MenuItem(label, callback=setter("language", v))
                           for v, label in core.Tray.LANGUAGES}
        mics = {"": rumps.MenuItem("System default", callback=setter("mic_device", ""))}
        for name in core.list_input_devices():
            mics[name] = rumps.MenuItem(name, callback=setter("mic_device", name))
        it["mics"] = mics
        it["sounds"] = rumps.MenuItem("Sounds", callback=toggle("sounds"))
        it["keep_history"] = rumps.MenuItem("Keep history", callback=toggle("keep_history"))
        it["login"] = rumps.MenuItem("Start at login", callback=cb(
            lambda: (set_login_item(not login_item_enabled()), self.ui.put(("menu",)))))

        def copy_last():
            if self.last_text:
                self.paster.copy(self.last_text)
                self.overlay_msg("ok", "Copied to clipboard", 1200)

        it["copy"].set_callback(cb(copy_last))
        return [
            it["status"], it["hint"], None,
            it["copy"], it["polish"],
            ("Style", list(it["styles"].values())),
            ("Language", list(it["languages"].values())),
            ("Microphone", list(mics.values())),
            it["sounds"], None,
            ("History", [rumps.MenuItem("Open history", callback=cb(self.open_history)), it["keep_history"],
                         rumps.MenuItem("Clear history…", callback=cb(self.clear_history))]),
            rumps.MenuItem("Dictionary and shortcuts…", callback=cb(lambda: open_text(self.dictionary_path))),
            rumps.MenuItem("Settings file…", callback=cb(lambda: open_text(self.cfg.path))),
            rumps.MenuItem("Reload settings", callback=cb(self.reload_settings)),
            rumps.MenuItem("Change Groq API key…", callback=cb(self.ask_api_key)),
            rumps.MenuItem("Setup & permissions…", callback=cb(lambda: self.run_setup(force=True))),
            it["login"],
            rumps.MenuItem("Open log", callback=cb(lambda: open_text(self.log_path))),
            rumps.MenuItem(f"Check for updates… (you have {MAC_VERSION})",
                           callback=cb(lambda: self.check_updates(manual=True))),
            rumps.MenuItem("Uninstall ClickK Voice…", callback=cb(self.uninstall)), None,
            rumps.MenuItem("Quit ClickK Voice", callback=cb(self.quit)),
        ]

    # ---- main-thread pump ----------------------------------------------------------------
    def _pump_tick(self, _timer=None) -> None:
        try:
            while True:
                msg = self.ui.get_nowait()
                kind = msg[0]
                if kind == "overlay" and self.overlay:
                    self.overlay.set(msg[1], msg[2], msg[3])
                elif kind == "tray":
                    self._apply_tray_state()
                elif kind == "menu":
                    self._update_menu()
                elif kind == "api_key":
                    self.ask_api_key()
                elif kind == "clear_history":
                    self.clear_history()
                elif kind == "update_available":
                    self._ask_update(msg[1], msg[2], msg[3])
                elif kind == "update_manual":
                    self._ask_manual_update()
                elif kind == "info":
                    self.alert(msg[1])
                elif kind == "quit":
                    import rumps
                    rumps.quit_application()
                    return
        except Exception as e:
            if type(e).__name__ != "Empty":
                log.exception("UI error")
        if self.overlay:
            self.overlay.tick()
        now = time.monotonic()
        if now - self._last_watchdog > 0.25:
            # Re-check real key state in case a key-up was missed (e.g. screen locked mid-dictation).
            self._last_watchdog = now
            held = self.engine.held_keys()
            looks_up = {k for k in held if not key_physically_down(k)}
            for k in looks_up & self._maybe_up:
                self.engine.release(k)
            self._maybe_up = looks_up

    def quit(self) -> None:
        log.info("Quitting")
        self.tap.stop()
        try:
            if self.recording:
                self.recorder.stop()
        except Exception:
            pass
        self.cmds.put("quit")
        self.jobs.put(None)
        self.ui.put(("quit",))

    def run(self) -> None:
        import rumps

        app = self

        class MenuBar(rumps.App):
            pass

        self.menubar = MenuBar(APP_NAME, icon=self._icon("off"), template=True, quit_button=None)
        self.menubar.menu = self._build_menu(rumps)
        self.overlay = MacOverlay(self)
        threading.Thread(target=self._controller_loop, name="controller", daemon=True).start()
        threading.Thread(target=self._worker_loop, name="worker", daemon=True).start()
        pump = rumps.Timer(self._pump_tick, 0.04)
        pump.start()

        def first_steps(timer):
            timer.stop()
            previous = app.cfg["last_version"] or ""
            if previous != MAC_VERSION:
                app.cfg.set("last_version", MAC_VERSION)
            if app.first_run and not login_item_enabled():
                set_login_item(True)
            app.run_setup()
            app._apply_tray_state()
            if app.cfg["check_updates"] and app.cfg.data.get("mac_drive_ok"):
                app.check_updates(manual=False)

        rumps.Timer(first_steps, 0.8).start()
        log.info("%s for Mac %s started (hotkey %s)", APP_NAME, MAC_VERSION, self.cfg["hotkey"])
        self.menubar.run()


# ---------------------------------------------------------------------------
# Self-test (run by the build on GitHub's Mac runner)
# ---------------------------------------------------------------------------

def selftest(outdir: str) -> int:
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    results: dict = {}

    def check(name, fn):
        try:
            value = fn()
            results[name] = {"ok": True, "value": value}
        except Exception as e:
            import traceback
            results[name] = {"ok": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()}

    check("imports", lambda: [m.__name__ for m in (__import__("AppKit"), __import__("Quartz"),
                                                   __import__("rumps"), __import__("sounddevice"),
                                                   __import__("keyring"), __import__("PIL"),
                                                   __import__("AVFoundation"))])
    check("hidservices", lambda: ax_trusted(False) in (True, False))
    check("keymap", lambda: (mac_tokens(63) == frozenset({"fn"}) and mac_tokens(49) == frozenset({"space"})
                             and core.parse_combo("fn") == frozenset({"fn"})
                             and mac_combo_label("fn+shift") == "Fn+Shift") or 1 / 0)
    check("modifier_bits", lambda: (modifier_is_down(FLAG_FN, 63) and not modifier_is_down(0, 63)
                                    and modifier_is_down(FLAG_CTRL | 0x2000, 62)
                                    and not modifier_is_down(FLAG_CTRL | 0x1, 62)) or 1 / 0)
    check("portaudio", lambda: len(core.list_input_devices()))
    check("fn_setting", fn_key_setting)

    def keychain():
        svc, acc = "ClickK Voice selftest", "probe"
        kr = _keyring()
        kr.set_password(svc, acc, "gsk_selftest_value")
        got = kr.get_password(svc, acc)
        kr.delete_password(svc, acc)
        if got != "gsk_selftest_value":
            raise RuntimeError(f"read back {got!r}")
        return "roundtrip ok"
    check("keychain", keychain)

    app_holder = {}

    def make_app():
        a = MacApp()
        app_holder["app"] = a
        return {"hotkey": a.cfg["hotkey"], "paste_last": a.cfg["paste_last_hotkey"], "data": str(a.dir)}
    check("app_init", make_app)

    def pipeline():
        a = app_holder["app"]

        class Resp:
            def __init__(self, payload):
                self.status_code, self._p, self.headers, self.text = 200, payload, {}, ""

            def json(self):
                return self._p

        class Sess:
            def __init__(self):
                self.script = [Resp({"text": "um hey team the site is live"}),
                               Resp({"choices": [{"message": {"content": "Hey team, the site is live."}}]})]

            def request(self, *a, **k):
                return self.script.pop(0)

        a.client.session = Sess()
        a.store_key("gsk_selftest_only")
        import numpy as np
        t = np.arange(16000 * 2) / 16000
        audio = (np.sin(2 * np.pi * 220 * t) * 4000).astype(np.int16)
        r = core.run_pipeline(audio, a.cfg, a.client, a.dictionary_path, "chat")
        kc_delete()
        if r.text != "Hey team, the site is live. ":
            raise RuntimeError(repr(r.text))
        return r.text
    check("pipeline", pipeline)

    def ui():
        import rumps
        from AppKit import NSApplication
        NSApplication.sharedApplication()
        a = app_holder["app"]
        a.menubar = rumps.App(APP_NAME, icon=a._icon("idle"), template=True, quit_button=None)
        a.menubar.menu = a._build_menu(rumps)
        a._update_menu()
        for st in ("rec", "busy", "off"):
            a._icon(st)
        ov = MacOverlay(a)
        a.overlay = ov
        shots = []
        a.recorder.level = 2500.0
        for kind, text, ideas in [("listen", "", False), ("locked", "", True), ("busy", "Polishing…", False),
                                  ("ok", "Inserted", False), ("error", "No speech detected", False)]:
            a.ideas_mode = ideas
            ov.kind, ov.text, ov.since = kind, text, time.monotonic() - 0.3
            path = str(out / f"overlay-{kind}.png")
            if not ov.render_png(path):
                raise RuntimeError(f"render failed for {kind}")
            shots.append(path)
        for st in ("idle", "rec", "busy", "off"):
            shutil.copy(a._icon(st), out / f"menubar-{st}.png")
        return shots
    check("ui", ui)

    check("event_tap_without_permission", lambda: KeyTap(core.HotkeyEngine(lambda a: None)).start(1.0))
    check("bundle", lambda: {"path": app_bundle_path(), "frozen": bool(getattr(sys, "frozen", False))})

    critical = ["imports", "keymap", "modifier_bits", "app_init", "pipeline", "ui", "portaudio"]
    ok = all(results.get(k, {}).get("ok") for k in critical)
    results["summary"] = {"ok": ok, "critical": critical, "version": MAC_VERSION}
    (out / "selftest.json").write_text(json.dumps(results, indent=2, default=str))
    print(json.dumps({k: (v.get("ok"), v.get("value", v.get("error"))) for k, v in results.items()
                      if k != "summary"}, indent=1, default=str))
    print("SELFTEST", "PASSED" if ok else "FAILED")
    return 0 if ok else 1


def main() -> int:
    if SELFTEST:
        idx = sys.argv.index("--selftest")
        outdir = sys.argv[idx + 1] if len(sys.argv) > idx + 1 else "selftest-out"
        return selftest(outdir)
    core.setup_logging(core.data_dir() / "clickk_voice.log")
    try:
        MacApp().run()
    except Exception:
        log.exception("Fatal error")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
