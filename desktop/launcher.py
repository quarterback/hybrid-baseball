"""
Superinnings desktop launcher.

Runs the same Flask app the website runs, but on 127.0.0.1, with the save
slots in the player's own app data folder, inside a native window when
pywebview is available. This is the entry point the packaged Windows and Mac
builds start from. It makes no changes to game code: o27v2's save system
already honors O27V2_SAVES_DIR, so the launcher sets it before importing the
app and the whole multi-save registry (o27v2/saves.py) just works, with each
league a separate file in the player's folder.

Run it from a checkout too: python desktop/launcher.py
Flags:
  --no-window   serve only, print the URL (used by tests and headless checks)
  --browser     skip the native window and open the default browser
  --port N      fixed port instead of a free one
  --data-dir D  override the save folder (also SUPERINNINGS_DATA_DIR)
  --config ID   league config for a brand-new install (default 30teams)
"""

from __future__ import annotations

import argparse
import logging
import os
import socket
import sys
import threading
import time
import urllib.request


APP_NAME = "Superinnings"


def user_data_dir() -> str:
    """Per user save folder: AppData on Windows, Application Support on Mac,
    XDG data home elsewhere. Overridable with SUPERINNINGS_DATA_DIR."""
    override = os.environ.get("SUPERINNINGS_DATA_DIR")
    if override:
        return os.path.abspath(os.path.expanduser(override))
    home = os.path.expanduser("~")
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming")
        return os.path.join(base, APP_NAME)
    if sys.platform == "darwin":
        return os.path.join(home, "Library", "Application Support", APP_NAME)
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    return os.path.join(base, APP_NAME.lower())


def _setup_env(data_dir: str) -> None:
    os.makedirs(data_dir, exist_ok=True)
    # o27v2/saves.py reads this when resolving where save slots live, and
    # o27v2/db.py resolves every connection through the active save. Set it
    # before any o27v2 import. Deliberately NOT O27V2_DB_PATH — that pins a
    # single fixed DB and bypasses the multi-save registry entirely.
    os.environ.setdefault("O27V2_SAVES_DIR", os.path.join(data_dir, "saves"))


def _setup_logging(data_dir: str) -> None:
    """Windowed builds have no console, so keep a log file beside the saves."""
    log_path = os.path.join(data_dir, "superinnings.log")
    handlers: list[logging.Handler] = [
        logging.FileHandler(log_path, encoding="utf-8")
    ]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    else:
        log_file = open(log_path, "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = log_file
    logging.basicConfig(
        level=logging.INFO,
        handlers=handlers,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
        force=True,
    )


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _repo_root() -> str:
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _bootstrap(config_id: str, log: logging.Logger) -> None:
    """First-boot setup, mirroring the pre-server part of
    o27v2/manage.py cmd_runserver: make sure a save slot is active, the
    schema exists, and a league is seeded. All idempotent, so it runs on
    every launch and does nothing after the first."""
    from o27v2 import db, saves
    from o27v2.league import seed_league
    from o27v2.schedule import seed_schedule

    if not os.environ.get("O27V2_DB_PATH") and not saves.load_registry()["saves"]:
        sid = saves.new_save("Save 1", config_id, 0)
        log.info("Created initial save slot 'Save 1' (%s)", sid)

    db.init_db()
    existing = db.fetchone("SELECT COUNT(*) as n FROM teams")
    if not existing or existing["n"] == 0:
        log.info("Fresh save — seeding league (%s)…", config_id)
        seed_league(config_id=config_id)
        seed_schedule(config_id=config_id)
        log.info("League seeded.")


def _start_server(port: int):
    """Serve the Flask app on 127.0.0.1 in a background thread. Threaded, so
    a long sim request does not block page loads."""
    from o27v2.web.app import app
    from werkzeug.serving import make_server

    server = make_server("127.0.0.1", port, app, threaded=True)
    thread = threading.Thread(
        target=server.serve_forever, name="superinnings-server", daemon=True
    )
    thread.start()
    return server, thread


def _wait_until_up(url: str, timeout: float = 120.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status < 500:
                    return True
        except Exception:
            time.sleep(0.3)
    return False


def _open_window(url: str) -> bool:
    try:
        import webview  # type: ignore
    except Exception:
        return False
    webview.create_window(
        APP_NAME, url, width=1440, height=920, min_size=(1000, 700)
    )
    webview.start()  # blocks until the window is closed
    return True


def _run_module_if_asked() -> None:
    """Behave like `python -m module args…` when started that way.

    The game spawns helpers as [sys.executable, "-m", "o27v2.bench", …]
    (the engine benchmark page). In a packaged build sys.executable is this
    program, not a Python interpreter, so the launcher has to honor -m itself
    or every such helper would open a second copy of the game instead."""
    if len(sys.argv) >= 3 and sys.argv[1] == "-m":
        import runpy

        root = _repo_root()
        if root not in sys.path:
            sys.path.insert(0, root)
        module = sys.argv[2]
        sys.argv = [module] + sys.argv[3:]
        runpy.run_module(module, run_name="__main__", alter_sys=True)
        sys.exit(0)


def main_entry() -> int:
    _run_module_if_asked()
    parser = argparse.ArgumentParser(description="Superinnings desktop launcher")
    parser.add_argument("--no-window", action="store_true", help="serve only")
    parser.add_argument("--browser", action="store_true", help="use the default browser")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--config", default="30teams")
    args = parser.parse_args()

    data_dir = args.data_dir or user_data_dir()
    _setup_env(data_dir)
    _setup_logging(data_dir)
    log = logging.getLogger("superinnings.desktop")
    log.info("Save folder: %s", data_dir)

    root = _repo_root()
    if root not in sys.path:
        sys.path.insert(0, root)

    _bootstrap(args.config, log)

    port = args.port or _free_port()
    url = f"http://127.0.0.1:{port}/"

    server, thread = _start_server(port)
    if not _wait_until_up(url):
        log.error("The game server did not come up on %s", url)
        return 1
    log.info("Superinnings is running at %s", url)

    if args.no_window:
        print(url, flush=True)
        try:
            while thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
    else:
        opened = False
        if not args.browser:
            opened = _open_window(url)
        if not opened:
            import webbrowser

            webbrowser.open(url)
            print(f"Superinnings is running at {url}", flush=True)
            print("Close this window to quit the game.", flush=True)
            try:
                while thread.is_alive():
                    time.sleep(0.5)
            except KeyboardInterrupt:
                pass

    server.shutdown()
    thread.join(timeout=5)
    log.info("Superinnings closed.")
    logging.shutdown()
    os._exit(0)


if __name__ == "__main__":
    sys.exit(main_entry())
