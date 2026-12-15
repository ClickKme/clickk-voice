# PyInstaller spec: builds "ClickK Voice.app" for Apple Silicon Macs.
# Run from the repo root:  pyinstaller --noconfirm mac/ClickKVoice.spec
import os
import re

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

MAC = SPECPATH
ROOT = os.path.dirname(MAC)
VERSION = re.search(r'MAC_VERSION = "([^"]+)"', open(os.path.join(MAC, "clickk_voice_mac.py")).read()).group(1)

a = Analysis(
    [os.path.join(MAC, "clickk_voice_mac.py")],
    pathex=[os.path.join(ROOT, "windows", "app")],
    binaries=collect_dynamic_libs("_sounddevice_data"),
    datas=collect_data_files("_sounddevice_data"),
    hiddenimports=["clickk_voice", "keyring.backends.macOS", "HIServices", "ApplicationServices", "AVFoundation"],
    excludes=["tkinter", "pystray", "pynput", "pyperclip"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="ClickK Voice", console=False,
          argv_emulation=False, target_arch="arm64", codesign_identity=None)
coll = COLLECT(exe, a.binaries, a.datas, name="ClickK Voice")
app = BUNDLE(
    coll,
    name="ClickK Voice.app",
    icon=os.path.join(MAC, "build", "icon.icns"),
    bundle_identifier="com.clickk.voice",
    version=VERSION,
    info_plist={
        "CFBundleDisplayName": "ClickK Voice",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "LSUIElement": True,  # menu bar app: no Dock icon
        "LSMinimumSystemVersion": "12.0",
        "NSHighResolutionCapable": True,
        "NSMicrophoneUsageDescription": "ClickK Voice listens only while you hold your talk key, to turn your speech into text.",
    },
)
