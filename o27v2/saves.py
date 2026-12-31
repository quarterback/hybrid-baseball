"""
Multiple named save slots (leagues) for O27v2.

Each save is its own SQLite file under a saves directory; a small JSON
registry tracks every save plus which one is "active". o27v2/db.py resolves
the active save's file for every connection, so all existing db.* callers
transparently read/write whichever league is active.

No accounts — saves are shared named slots with a single global active pointer.
"""
from __future__ import annotations
import os
import re
import json
import shutil
import sqlite3
import tempfile
import datetime
import uuid


def saves_dir() -> str:
    """Directory holding registry.json and the per-save .db files.

    Precedence: O27V2_SAVES_DIR, else <dir of O27V2_DB_PATH>/saves, else
    o27v2/saves (alongside this module). Created on demand.
    """
    d = os.environ.get("O27V2_SAVES_DIR")
    if not d:
        env_db = os.environ.get("O27V2_DB_PATH")
        if env_db:
            d = os.path.join(os.path.dirname(os.path.abspath(env_db)), "saves")
        else:
            d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "saves")
    os.makedirs(d, exist_ok=True)
    return d


def _registry_path() -> str:
    return os.path.join(saves_dir(), "registry.json")


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def load_registry() -> dict:
    """Read the registry, returning a safe empty default on any failure so a
    corrupt/missing registry never 500s the whole app."""
    try:
        with open(_registry_path()) as fh:
            reg = json.load(fh)
        if not isinstance(reg, dict) or "saves" not in reg:
            raise ValueError("malformed registry")
        reg.setdefault("active_id", None)
        reg.setdefault("saves", [])
        return reg
    except (FileNotFoundError, ValueError, json.JSONDecodeError, OSError):
        return {"active_id": None, "saves": []}


def save_registry(reg: dict) -> None:
    """Atomic write — a half-written registry is exactly the kind of silent
    data-loss we are trying to eliminate."""
    path = _registry_path()
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(reg, fh, indent=2)
    os.replace(tmp, path)


def list_saves() -> list[dict]:
    saves = load_registry()["saves"]
    return sorted(saves, key=lambda s: s.get("last_played_at") or "", reverse=True)


def get_active_id() -> str | None:
    return load_registry().get("active_id")


def _find(reg: dict, save_id: str) -> dict | None:
    for s in reg["saves"]:
        if s["id"] == save_id:
            return s
    return None


def get_active_save() -> dict | None:
    reg = load_registry()
    return _find(reg, reg.get("active_id")) if reg.get("active_id") else None


def db_path_for(save_id: str) -> str:
    return os.path.join(saves_dir(), f"save_{save_id}.db")


def active_db_path() -> str | None:
    """File path of the active save, or None if no save is active. The file
    itself need not exist yet — a freshly created save's DB is created on
    first connect / init_db()."""
    sid = get_active_id()
    return db_path_for(sid) if sid else None


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


def new_save(name: str, config_id: str, seed: int) -> str:
    """Register a brand-new save and make it active. Does NOT seed — the caller
    runs db.init_db()/seed_league against the now-active file."""
    reg = load_registry()
    sid = _new_id()
    now = _now()
    reg["saves"].append({
        "id": sid,
        "name": name,
        "config_id": config_id,
        "seed": seed,
        "created_at": now,
        "last_played_at": now,
        "filename": f"save_{sid}.db",
    })
    reg["active_id"] = sid
    save_registry(reg)
    return sid


def set_active(save_id: str) -> None:
    reg = load_registry()
    if not _find(reg, save_id):
        raise KeyError(f"unknown save: {save_id}")
    reg["active_id"] = save_id
    save_registry(reg)


def rename_save(save_id: str, new_name: str) -> None:
    reg = load_registry()
    s = _find(reg, save_id)
    if not s:
        raise KeyError(f"unknown save: {save_id}")
    s["name"] = new_name
    save_registry(reg)


def touch_save(save_id: str) -> None:
    reg = load_registry()
    s = _find(reg, save_id)
    if s:
        s["last_played_at"] = _now()
        save_registry(reg)


def _remove_db_files(save_id: str) -> None:
    base = db_path_for(save_id)
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            os.remove(base + suffix)
        except FileNotFoundError:
            pass


def delete_save(save_id: str) -> None:
    """Delete a save and its DB files. If the deleted save was active,
    repoints to the most-recent remaining save. Deleting the last save is
    allowed: it leaves no active save, and the start screen takes over until
    the player starts or loads another game."""
    reg = load_registry()
    s = _find(reg, save_id)
    if not s:
        raise KeyError(f"unknown save: {save_id}")
    reg["saves"] = [x for x in reg["saves"] if x["id"] != save_id]
    if reg.get("active_id") == save_id:
        remaining = sorted(reg["saves"],
                           key=lambda x: x.get("last_played_at") or "", reverse=True)
        reg["active_id"] = remaining[0]["id"] if remaining else None
    save_registry(reg)
    _remove_db_files(save_id)


def save_summary(save_id: str) -> dict:
    """What the start screen shows for one save: club count, the league's
    current date, and how much of the schedule is played. Read straight from
    the save's own file, read-only, so listing saves never touches or switches
    the active one. Any field is None when the file is missing or unreadable."""
    import sqlite3
    out = {"teams": None, "date": None, "played": None, "games": None,
           "leader": None, "size_mb": None}
    path = db_path_for(save_id)
    if not os.path.exists(path):
        return out
    try:
        out["size_mb"] = round(os.path.getsize(path) / 1_048_576, 1)
    except OSError:
        pass
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
    except sqlite3.Error:
        return out
    try:
        def one(sql):
            try:
                row = conn.execute(sql).fetchone()
                return row[0] if row else None
            except sqlite3.Error:
                return None
        out["teams"] = one("SELECT COUNT(*) FROM teams")
        out["games"] = one("SELECT COUNT(*) FROM games")
        out["played"] = one("SELECT COUNT(*) FROM games WHERE played = 1")
        out["date"] = (one("SELECT value FROM sim_meta WHERE key = 'sim_date'")
                       or one("SELECT MIN(game_date) FROM games WHERE played = 0")
                       or one("SELECT MAX(game_date) FROM games"))
        try:
            row = conn.execute(
                "SELECT abbrev, name, wins, losses FROM teams "
                "WHERE wins + losses > 0 "
                "ORDER BY CAST(wins AS REAL) / (wins + losses) DESC, wins DESC "
                "LIMIT 1").fetchone()
            if row:
                out["leader"] = f"{row[1]} ({row[2]}-{row[3]})"
        except sqlite3.Error:
            pass
    finally:
        conn.close()
    return out


_SAVE_FILE_RE = re.compile(r"^save_([0-9a-f]+)\.db$")


def prune_orphans() -> list[str]:
    """Delete ``save_*.db`` files (and their -wal/-shm/-journal sidecars) in the
    saves dir whose id is NOT in the registry.

    Orphans are leftovers from interrupted runs or older sessions. They're
    invisible to the app (the registry never points at them) but a stray reader
    — a glob that grabs the wrong file, or a test resolving "a save" loosely —
    can pick one up and serve stale data, producing phantom failures. Returns
    the filenames removed.

    No-ops when the registry has no saves, so a single-DB / test deployment
    (``O27V2_DB_PATH`` set, registry empty) never has its files swept here.
    """
    reg = load_registry()
    known = {s["id"] for s in reg.get("saves", [])}
    if not known:
        return []
    removed: list[str] = []
    for fn in os.listdir(saves_dir()):
        m = _SAVE_FILE_RE.match(fn)
        if m and m.group(1) not in known:
            _remove_db_files(m.group(1))
            removed.append(fn)
    return removed


def is_valid_save_db(path: str) -> bool:
    """True if path is a real O27 save (opens as SQLite and has a teams table)."""
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            conn.execute("SELECT COUNT(*) FROM teams").fetchone()
        finally:
            conn.close()
        return True
    except sqlite3.Error:
        return False


def register_existing_file(src_path: str, name: str,
                           config_id: str | None = None,
                           seed: int | None = None) -> str:
    """Copy an existing .db file in as a new save (import / startup migration).
    Does not activate it."""
    reg = load_registry()
    sid = _new_id()
    dest = db_path_for(sid)
    shutil.copyfile(src_path, dest)
    now = _now()
    reg["saves"].append({
        "id": sid,
        "name": name,
        "config_id": config_id or "imported",
        "seed": seed,
        "created_at": now,
        "last_played_at": now,
        "filename": f"save_{sid}.db",
    })
    save_registry(reg)
    return sid


def snapshot_to(save_id: str, dest_path: str) -> None:
    """Write a clean single-file copy of a save via VACUUM INTO — merges any
    WAL contents and produces no -wal/-shm sidecars, so the export is safe to
    download while the DB is live."""
    src = db_path_for(save_id)
    if os.path.exists(dest_path):
        os.remove(dest_path)
    conn = sqlite3.connect(src)
    try:
        conn.execute("VACUUM INTO ?", (dest_path,))
    finally:
        conn.close()


_SLUG_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def slug(name: str) -> str:
    s = _SLUG_RE.sub("-", (name or "").strip()).strip("-")
    return s or "league"
