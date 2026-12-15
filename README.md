# ClickK Voice

Hold a key, talk, let go: clean, corrected text appears wherever your cursor is. ClickK's own Wispr Flow-style dictation tool.

| Folder | What's in it |
|---|---|
| `windows/` | The PC version: `Install.bat`, the app, the installer and uninstaller. The app file `windows/app/clickk_voice.py` is also the **shared core** (Groq transcription, AI cleanup, Ideas mode, dictionary, history, hotkey logic) that the Mac version reuses. |
| `mac/` | The Mac version: menu bar app, Fn (🌐) key listener, overlay, Keychain, permissions, updates, uninstall. Built into `ClickK Voice.app` by GitHub Actions. |
| `tests/` | Automatic checks for the shared logic. |

## Releases

Installers live in the ClickK shared drive > Tools & Software > ClickK Voice:

- Windows: `ClickK-Voice-vX.Y.zip` (a zip of the `windows` folder, top folder named `ClickK-Voice`)
- Mac: `ClickK-Voice-Mac-vX.Y.zip` (built by the **Build Mac app** workflow, downloadable from its run's artifacts)

Each app's **Check for updates…** menu item picks up the newest zip for its platform from that folder.

## Versions

- Windows: `VERSION` in `windows/app/clickk_voice.py` (and `$Version` in `windows/installer/install.ps1`)
- Mac: `MAC_VERSION` in `mac/clickk_voice_mac.py`
