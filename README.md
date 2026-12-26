# Tunecard

**[⬇ Download for Windows](https://github.com/ekarakus7/tunecard/releases/latest/download/Tunecard-Windows.zip)**

A small "now playing" card that lives on your Windows desktop.

- Shows the cover, title and artist of whatever is playing (YouTube Music in the browser, Spotify, ...)
- Previous / play-pause / next buttons
- **Click the card** to open YouTube Music in your default browser
- Drag to move, drag the bottom-right corner to resize
- Tray icon, opacity, position lock, start with Windows

## Install (Windows 10/11)

You do not need Python.

1. Download `Tunecard-Windows.zip` from the [latest release](../../releases/latest).
2. Right-click the zip and choose **Extract All**.
3. Double-click `install.bat` in the extracted folder.

The program is not code-signed, so Windows may say "Windows protected your PC".
Choose **More info → Run anyway**.

## Run from source

    pip install -r requirements.txt
    pythonw tunecard.pyw

## Privacy

Track information comes from Windows' own media controls and stays on your computer.
Settings are stored in `%APPDATA%\Tunecard\settings.json`.
