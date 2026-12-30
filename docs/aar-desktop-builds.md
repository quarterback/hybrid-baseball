# AAR — Superinnings desktop builds (Windows + Mac)

## What landed

Superinnings is now a downloadable game. A new `desktop/` folder packages the
live `o27v2` app for first-time players, and a workflow publishes the zips.

- **`desktop/launcher.py`** — serves the same Flask app on `127.0.0.1` (free
  port, threaded) in a pywebview window, with a browser fallback. It sets
  `O27V2_SAVES_DIR` to the player's app-data folder before any `o27v2`
  import, so the existing multi-save registry works unchanged. Deliberately
  not `O27V2_DB_PATH`, which pins one fixed DB and bypasses save slots. First
  boot mirrors the pre-server half of `cmd_runserver`: create "Save 1",
  `init_db`, seed league + schedule (about 11s). Idempotent after that.
- **`desktop/superinnings.spec`** — PyInstaller one-folder build, 57 MB.
- **`.github/workflows/desktop.yml`** — builds both zips on every push to
  main, smoke tests each (first boot, seed, three pages), and a `publish` job
  keeps the rolling public `desktop-latest` release current.
- **`DESKTOP.md`** and **`desktop/README-player.txt`** (ships in each zip).

## Three things the packaged build got wrong that source did not

Each was invisible to a boot-and-fetch-the-dashboard check and found only by
crawling every parameterless route (97 of them, blueprints included, read
off `app.url_map`) against the frozen binary:

1. **Missing template folders.** The spec first listed asset folders by
   hand and missed `o27/almanac/templates` and the fantasy blueprint's, so 14
   pages returned 500 only when frozen. The spec now ships every non-Python
   file under `o27`, `o27v2` and `o27audio` at its own relative path (minus
   bytecode, databases, save slots, tests and the dead `o27/web`), so a new
   template folder ships without being named.
2. **`collect_submodules` silently returned nothing.** It imports the
   package to walk it, and the repo root was not on the build's path. No
   warning; the bundle carried only what static analysis saw (77 of 83
   `o27v2` modules), which drops anything started by name. The spec now puts
   the root on `sys.path` first.
3. **`sys.executable` is the game, not Python.** `/engine/benchmark` runs
   `[sys.executable, "-m", "o27v2.bench", …]`. The launcher now honors `-m
   module` itself, so that subprocess runs the module instead of opening a
   second copy of the game.

## One game-code fix

`_pitcher_wl_map_compute` read `ps.rowid` where `ps` is a subquery
(`SELECT * FROM game_pitcher_stats …`). `SELECT *` does not carry the implicit
rowid; older SQLite let it through, SQLite 3.55 raises `no such column:
ps.rowid`, and every box score page (`/game/<id>`) returned 500. A packaged
build bundles whatever SQLite the build machine's Python ships, so this would
have reached players. It now reads `ps.id`, the `INTEGER PRIMARY KEY` that is
the rowid — same value, every version. The three sibling queries alias the
real table, where `rowid` is valid, and were left alone. Production was not
affected only because its image carries an older SQLite.

## Validation

On Linux, from source and from the frozen binary, each from an empty save
folder: first boot creates the save slot and seeds the league; 20 games sim
through `/api/sim`; all 97 routes plus box score, play-by-play and scorecard
return under 500; the benchmark subprocess returns a result.

**Not verified here:** the Windows and Mac builds themselves and the native
window (Linux container, no display). The workflow smoke-tests each platform
build; the window needs one human look per OS. The o27v2 test suite was not
re-run for the one-line SQL change.

## Limits

Unsigned builds (each OS warns once; the readme covers it). Mac is Apple
silicon only. Updates are a fresh download; saves live outside the app.
