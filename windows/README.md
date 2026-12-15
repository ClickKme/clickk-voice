# ClickK Voice

Hold **Ctrl+Win**, talk, and let go. Your words show up, cleaned up, wherever your cursor is: Gmail, Slack, Claude, VS Code, Word, any text box.

Built for Windows 10 and 11. It runs on your laptop and your PC; install it on each one.

---

## Install (about 3 minutes)

1. **Get a free Groq API key:** go to https://console.groq.com/keys, sign in, click **Create API Key**, and copy it. It starts with `gsk_`.
2. **Unzip** this folder. Right-click the zip, choose **Extract All**, then open the extracted folder.
3. **Double-click `Install.bat`.**
   - If Windows says *"Windows protected your PC"*, click **More info**, then **Run anyway**.
   - If Python isn't installed, the installer sets it up for you.
4. When the key window pops up, **paste your Groq key** and click **Save**.

That's it. A microphone icon appears in your system tray near the clock (click the **^** arrow if you can't see it). The app starts on its own every time you sign in.

## Using it on your laptop and your desktop

Install it on each computer the same way. Copy the zip over (by email, Google Drive or a USB stick), unzip it, and double-click **Install.bat**. Use the **same Groq key** on both.

Each computer keeps its own settings, dictionary and history. If you add words to the dictionary on one computer and want them on the other too, copy `%APPDATA%\ClickKVoice\dictionary.txt` across.

---

## How to use it

| Do this | What happens |
|---|---|
| **Hold Ctrl+Win**, talk, let go | Records, transcribes, polishes, pastes at your cursor |
| Hold Ctrl+Win, **tap Space**, let go | **Hands-free**: keeps recording with your hands free. Press **Ctrl+Win** again to finish |
| **Hold Ctrl+Win+Shift**, ramble, let go | **Ideas mode**: your messy brain-dump comes out as organized notes, grouped with bullets plus a "Next steps" list |
| **Esc** while recording | Cancels. Nothing gets pasted |
| **Alt+Shift+Z** | Pastes your last dictation again (handy if it landed in the wrong spot) |

A small pill at the bottom of your screen shows when it's listening, working, or done. You'll also hear soft beeps; you can turn them off in the tray menu.

**Ideas mode** is great for planning out loud. Use it in Claude to turn a ramble into a clear prompt, in Notes for meeting thoughts, or in an email draft. It keeps everything you said and only organizes it; it never adds ideas of its own. You can tap Space for hands-free Ideas mode too.

**Things you can say while dictating:**
- Correct yourself as you go: *"meet at 3, no wait, 4pm"* becomes *"Meet at 4pm."*
- Fillers like *"um"*, *"uh"* and *"you know"* get removed.
- *"new line"*, *"new paragraph"* and *"bullet point"* become formatting.
- *"john at gmail dot com"* becomes *john@gmail.com*.

---

## Tray menu (right-click the mic icon)

- **Copy last dictation**: puts it on the clipboard
- **AI polish**: on = cleaned up like Wispr Flow; off = raw transcript (a bit faster)
- **Style**: Natural, Formal, or Casual
- **Language**: Auto-detect (handles English, Spanish, German and roughly 100 other languages), or force one
- **Microphone**: pick a specific mic
- **History**: everything you've dictated, with timestamps
- **Dictionary and shortcuts**: see below
- **Settings file / Reload settings**: for advanced options like changing the hotkey
- **Change Groq API key**, **Start with Windows**, **Quit**

## Dictionary and shortcuts

Open **Dictionary and shortcuts** from the tray menu. It opens in Notepad.

- **Words:** put one name per line (client names, brands, jargon) so they're always spelled right. It already includes ClickK, GoHighLevel, Netlify, Astro, Butler Plumbing Inc. and a few others.
- **Shortcuts:** `spoken phrase => text to insert`. For example, add `my booking link => https://yoursite.com/book`. Then saying *"my booking link"* pastes the URL.

Save the file. Changes apply on your next dictation.

## Changing the hotkey

Open the tray menu, choose **Settings file…**, and change `"hotkey"`. Examples: `"rctrl"` (hold Right Ctrl only), `"ctrl+alt"`, or `"f8"`. Save, then click **Reload settings**.

---

## What it costs

You pay Groq directly, and it's very cheap.
- Transcription (Whisper Large v3 Turbo) costs **$0.04 per hour of audio**. Groq bills each request for at least 10 seconds, so 100 short dictations a day comes to about a penny.
- The AI polish uses a small, fast model and costs fractions of a cent per day.
- Groq's free plan has usage limits. If you ever see "rate limit", wait a minute or add billing in the Groq console.

## Privacy

- Your audio is sent to Groq to be transcribed and isn't sent anywhere else. Groq's own privacy policy covers what they do with it.
- The polish step only learns which **kind** of app you're typing into (email, chat, code). It never sees window titles or what's on your screen.
- Your Groq key is **encrypted** by Windows for your account on that computer, so it isn't readable in the settings file, and a copy of the file is useless on another PC.
- Settings, dictionary and history stay on your computer in `%APPDATA%\ClickKVoice`. You can clear or turn off history from the tray menu (History).

---

## Troubleshooting

- **Nothing gets pasted into one specific app:** that app is probably running as Administrator. Windows blocks normal apps from typing into it. Use Alt+Shift+Z after clicking into it, or Copy last dictation from the tray menu.
- **"Microphone unavailable":** open Windows Settings > Privacy & security > Microphone, and turn on *Let desktop apps access your microphone*. Or pick a different mic from the tray menu.
- **Background noise gets transcribed / quiet speech is ignored:** in the Settings file, raise or lower `silence_threshold` (default 180), then click Reload settings.
- **Ctrl+Win clashes with another tool:** change the hotkey (see above).
- **Something else:** tray menu > **Open log** shows what happened.

## Updating or uninstalling

- **Update (from version 1.1 on):** right-click the tray icon > **Check for updates…**. If Google Drive for desktop is installed, it finds the newest `ClickK-Voice-vX.Y.zip` in the ClickK shared drive (Tools & Software > ClickK Voice) and updates itself in about a minute. Without Google Drive for desktop, it opens that folder in your browser: download the newest zip and run its `Install.bat`. Either way your key, settings, dictionary and history are kept. The app also checks quietly when it starts and lets you know if there's a new version.
- **Uninstall:** Windows Settings > Apps > ClickK Voice > Uninstall (or Control Panel, or `Uninstall.bat`). It asks:
  1. Remove ClickK Voice? 
  2. Also delete **all** your data (key, settings, dictionary, history, logs)? Say Yes to leave nothing behind.
  3. If ClickK Voice installed Python for you: remove Python too?
