# Superinnings on your own computer

Superinnings can be played as a downloadable game on Windows and Mac. It is
the same game as the website (the `o27v2` app), running entirely on the
player's computer, offline, with saves in their own user folder.

## Giving it to players

Every update to main rebuilds the game and refreshes the public release, so
there is one permanent link to share and it always has the newest version:

    https://github.com/quarterback/hybrid-baseball/releases/tag/desktop-latest

It holds two zips, downloadable by anyone, no account needed:

- `Superinnings-windows.zip` for Windows
- `Superinnings-mac-apple-silicon.zip` for Macs with Apple chips (2021 and later)

Each zip is self-contained and made for a first-time player: it carries a
`READ ME FIRST.txt` (including the one-time unsigned-app warning on each
system), needs no install, no account and no internet. It opens on the start
screen (`/start`): continue the last game, start a new one from the list of
league setups, or load, rename, export and delete saves. Nothing is created
until the player starts a game. Pushing a tag like `desktop-v2` also publishes
a frozen, numbered release.

## Where a player's saves live

- Windows: `%APPDATA%\Superinnings`
- Mac: `~/Library/Application Support/Superinnings`

`saves/` holds one SQLite file per league plus `registry.json` — the game's
normal multi-save system (`o27v2/saves.py`), pointed at the user folder with
`O27V2_SAVES_DIR`. `superinnings.log` sits beside it. A new version of the
game picks up existing saves.

## For developers

    pip install flask
    python desktop/launcher.py            # native window, or the browser
    python desktop/launcher.py --no-window --port 8777   # serve only

Build a bundle locally:

    pip install -r desktop/requirements-desktop.txt
    pyinstaller desktop/superinnings.spec --noconfirm

The result lands in `dist/Superinnings` (and `dist/Superinnings.app` on Mac).

## The icon

The app carries the Superinnings mark, the same one the site shows in a
browser tab. The icon files live in `desktop/`; to change the mark, replace
`desktop/icon-source.png` with a new 1024 pixel square and run
`python3 desktop/make_icons.py`.

