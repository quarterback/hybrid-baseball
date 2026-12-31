"""
O27v2 Flask web application.

Routes:
  GET  /                  Scores dashboard — today's games, recent finals, division leaders, top-5 leaders
  GET  /standings         Full standings — one wide table per league, sortable
  GET  /schedule          Full schedule (filter: team, status)
  GET  /game/<id>         Box score for a completed game
  GET  /players           Browseable player index (server-paginated, sortable, filterable)
  GET  /player/<id>       Single player season + game log
  GET  /teams             Team list
  GET  /team/<id>         Team header + batting roster + pitching roster + last 10 games
  GET  /leaders           Season-to-date leaderboards (replaces /stats; /stats redirects here)
  GET  /transactions      League transaction log (filterable by team / type)
  GET  /new-league        League-creation screen
  POST /new-league        Apply the chosen config (reset DB + reseed)
  POST /api/sim           Simulate the next N games (JSON response)
"""
from __future__ import annotations
import functools
import math
import os
import sys

_workspace = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _workspace not in sys.path:
    sys.path.insert(0, _workspace)

from flask import Flask, render_template, request, redirect, url_for, jsonify, abort, Response, flash, session

from o27v2 import db, currency, valuation, hof, engine_config
from o27v2.web import text_export
from o27v2.sim import (
    simulate_game,
    simulate_next_n,
    simulate_date,
    simulate_through,
    get_current_sim_date,
    get_last_scheduled_date,
    get_all_star_date,
    is_season_complete,
    advance_sim_clock,
    resync_sim_clock,
    get_earliest_unplayed_date,
    projected_starter,
)
from o27v2.league import get_league_configs

import datetime as _dt

app = Flask(__name__, template_folder="templates")
app.config["SECRET_KEY"] = "o27v2-dev-key"


@app.route("/export/leaders.json")
def export_leaders_json():
    """Computed advanced-stat leaders (wOBA, OPS+, FIP, K%/BB%, …) — the
    same rollups /leaders renders. For the vroomtv hub, which would
    otherwise have to re-derive these against the raw per-game tables."""
    if request.args.get("token") and \
            request.args.get("token") != os.environ.get("EXPORT_TOKEN", ""):
        abort(404)
    games_played = db.fetchone(
        "SELECT COUNT(*) as n FROM games WHERE played = 1")["n"]
    if games_played == 0:
        return jsonify({"batting": [], "pitching": []})
    num_teams = db.fetchone("SELECT COUNT(*) as n FROM teams")["n"] or 2
    games_per_team = max(1, (games_played * 2) // num_teams)
    min_pa = max(3, games_per_team)
    min_outs = max(3, games_per_team)
    baselines = _league_baselines()

    batting = db.fetchall(
        """SELECT p.name as player_name, t.abbrev as team_abbrev,
                  COUNT(DISTINCT bs.game_id) as g,
                  SUM(bs.pa) as pa, SUM(bs.ab) as ab, SUM(bs.hits) as h,
                  SUM(bs.doubles) as d2, SUM(bs.triples) as d3, SUM(bs.hr) as hr,
                  SUM(bs.runs) as r, SUM(bs.rbi) as rbi,
                  SUM(bs.bb) as bb, SUM(bs.k) as k,
                  COALESCE(SUM(bs.hbp),0) as hbp, COALESCE(SUM(bs.sb),0) as sb,
                  COALESCE(SUM(bs.cs),0)  as cs,  COALESCE(SUM(bs.stays),0) as stays
           FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0)=0) bs
           JOIN players p ON bs.player_id = p.id
           JOIN teams   t ON bs.team_id = t.id
           GROUP BY p.id HAVING SUM(bs.pa) >= ?""", (min_pa,))
    _aggregate_batter_rows(batting, baselines=baselines)
    batting = sorted(batting, key=lambda r: -r.get("woba", 0))[:25]

    pitching = db.fetchall(
        """SELECT pl.name as player_name, t.abbrev as team_abbrev,
                  COUNT(DISTINCT ps.game_id) as g,
                  SUM(ps.outs_recorded) as outs, SUM(ps.hits_allowed) as h,
                  SUM(ps.runs_allowed) as r, SUM(ps.er) as er,
                  SUM(ps.bb) as bb, SUM(ps.k) as k, SUM(ps.hr_allowed) as hr,
                  SUM(ps.batters_faced) as bf
           FROM (SELECT * FROM game_pitcher_stats WHERE COALESCE(is_playoff,0)=0) ps
           JOIN players pl ON ps.player_id = pl.id
           JOIN teams   t  ON ps.team_id   = t.id
           GROUP BY pl.id HAVING SUM(ps.outs_recorded) >= ?""", (min_outs,))
    for r in pitching:
        outs = r.get("outs") or 0
        r["ip"] = outs / 3
        r["era"] = (r["er"] * 27.0 / outs) if outs else 0
        r["k9"] = (r["k"] * 27.0 / outs) if outs else 0
        r["bb9"] = (r["bb"] * 27.0 / outs) if outs else 0
        r["whip"] = ((r["bb"] + r["h"]) * 3 / outs) if outs else 0
    pitching = sorted(pitching, key=lambda r: r.get("era", 99))[:25]
    return jsonify({"batting": batting, "pitching": pitching,
                    "min_pa": min_pa, "min_outs": min_outs})


@app.route("/export/db")
def export_db():
    """Stream a consistent snapshot of the active save's DB.

    Token-protected feed for the cross-sport hub (quarterback/vroomtv),
    which mirrors scores/standings/news from this sim. Responds 404 (not
    403) unless EXPORT_TOKEN is configured and matched, so the route is
    invisible on instances that haven't opted in.
    """
    import sqlite3
    import tempfile
    from flask import after_this_request, send_file
    from o27v2 import saves

    # Open by default — this data is already public on the site itself.
    # Setting EXPORT_TOKEN locks the route to requests carrying it.
    token = os.environ.get("EXPORT_TOKEN")
    supplied = request.headers.get("Authorization", "").removeprefix("Bearer ").strip() \
        or request.args.get("token", "")
    if token and supplied != token:
        abort(404)
    src_path = saves.active_db_path()
    if not src_path or not os.path.exists(src_path):
        abort(404)
    # Cheap change detection so the hub can skip unchanged downloads: the
    # fingerprint covers the DB and its WAL sidecar (writes land there
    # first under WAL mode).
    parts = []
    for p in (src_path, src_path + "-wal"):
        try:
            st = os.stat(p)
            parts.append(f"{st.st_mtime_ns}-{st.st_size}")
        except OSError:
            parts.append("0")
    etag = '"' + ".".join(parts) + '"'
    if request.headers.get("If-None-Match") == etag:
        return Response(status=304)
    fd, snap_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
    dst = sqlite3.connect(snap_path)
    src.backup(dst)  # consistent even mid-write (WAL-safe)
    dst.close()
    src.close()

    @after_this_request
    def _cleanup(resp):
        try:
            os.unlink(snap_path)
        except OSError:
            pass
        return resp

    resp = send_file(snap_path, mimetype="application/x-sqlite3",
                     as_attachment=True, download_name="o27v2.db")
    resp.headers["ETag"] = etag
    return resp

from o27.almanac.blueprint import almanac_bp
app.register_blueprint(almanac_bp)

from o27.gazette.blueprint import gazette_bp
app.register_blueprint(gazette_bp)

from o27v2.web.fantasy import capspace_bp
app.register_blueprint(capspace_bp)

# o27audio — separate audio companion service (Game of the Week narration).
# Self-contained blueprint; lazy-imports the LLM/TTS SDKs only when a render
# actually runs, so this import is safe even if those deps are absent.
from o27audio.blueprint import audio_bp
app.register_blueprint(audio_bp)


# Canonical W/L attribution lives in box_score (pure, no app dependency) so
# the box-score label and the season W-L record beside it can't disagree.
from o27v2.web.box_score import (  # noqa: E402
    credit_win as _credit_win, charge_loss as _charge_loss,
    decide_pitchers as _decide_pitchers, pick_finisher as _pick_finisher,
    SP_OUTS_THRESHOLD as _BOX_SP_OUTS,
)


# Presentation filters live in o27v2.web.formatters (pure value formatters,
# no app dependency). Import and register them on the Jinja environment.
from o27v2.web.formatters import (  # noqa: E402
    _scout, _flag, _archetype_label, _rating_stars,
    _park_dimensions, _park_quirks, _park_shape_meta, _repertoire, _money,
)

app.jinja_env.filters["scout"] = _scout
app.jinja_env.filters["flag"] = _flag
app.jinja_env.filters["archetype_label"] = _archetype_label
app.jinja_env.filters["rating_stars"] = _rating_stars
app.jinja_env.filters["park_dimensions"] = _park_dimensions
app.jinja_env.filters["park_quirks"] = _park_quirks
app.jinja_env.filters["park_shape_meta"] = _park_shape_meta
app.jinja_env.filters["repertoire"] = _repertoire
app.jinja_env.filters["money"] = _money


def _first_pitch(g) -> str:
    """First-pitch clock string for a game row, e.g. '7:05 PM ET'. Empty
    for legacy rows that predate the stamped start time."""
    from o27.engine.gametime import format_start
    try:
        return format_start(g["start_minute"], g["start_utc_offset"])
    except Exception:
        return ""


app.jinja_env.filters["first_pitch"] = _first_pitch


def _no_active_save() -> bool:
    """True when the game runs on save slots and no save is loaded: a first
    launch of the desktop app, or after the last save was deleted. False for
    a single fixed database (O27V2_DB_PATH, the test suite) and for a legacy
    install that still has its one league at the default path."""
    if db._DB_PATH_OVERRIDDEN or db._DB_PATH != db._DEFAULT_DB_PATH:
        return False
    try:
        from o27v2 import saves as _saves
        if _saves.get_active_id() is not None:
            return False
    except Exception:
        return False
    return not os.path.exists(db._DEFAULT_DB_PATH)


# Pages that make sense with no game loaded. Everything else reads a league,
# so it sends the player to the start screen instead of failing on an empty
# database (or quietly creating one inside the app's own folder).
_NO_SAVE_ENDPOINTS = {
    "start_screen", "start_new_game", "saves_import", "saves_index",
    "new_league_get", "new_league_post", "universe_new_get",
    "universe_new_post", "app_icon", "webmanifest", "static",
}


@app.before_request
def _start_screen_when_no_save():
    if not _no_active_save():
        return None
    ep = request.endpoint or ""
    if ep in _NO_SAVE_ENDPOINTS or ep.endswith(".static"):
        return None
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "No game is loaded."}), 409
    return redirect(url_for("start_screen"))


@app.context_processor
def inject_sim_art():
    """Pictures a long sim cycles through (base.html's sim stage). The same
    ballpark pictures as the start screen."""
    return {"sim_art": list(_START_ROTATION) + [_BUSY_ART]}


@app.context_processor
def inject_currency_rates():
    return {"currency_rates": currency.rates_for_js()}


@app.template_filter("longdate")
def _longdate(value):
    """'2026-04-05' -> 'April 5'. Anything unparseable is returned as given."""
    try:
        d = _dt.date.fromisoformat(str(value)[:10])
        return f"{d.strftime('%B')} {d.day}"
    except Exception:
        return value or ""


@app.template_filter("club_color")
def _club_color(abbrev):
    """A stable color for a club, derived from its abbreviation. Teams have
    no stored colors, so every page shows the same square for the same club."""
    import colorsys, zlib
    h = (zlib.crc32(str(abbrev or "").encode()) % 360) / 360.0
    r, g, b = colorsys.hls_to_rgb(h, 0.42, 0.55)
    return "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))


@app.template_filter("pct3")
def _pct3(value):
    """0.6 -> '.600', 1.0 -> '1.000'."""
    try:
        v = float(value)
    except Exception:
        return ""
    return "1.000" if v >= 1 else ("%.3f" % v)[1:]


def _team_extras() -> dict[int, dict]:
    """Per team figures derived from played regular season games: runs for
    and against, home and away records, last ten, streak and Pythagorean
    record. Shared by Home and Standings."""
    extras: dict[int, dict] = {}
    played = db.fetchall(
        """SELECT id, game_date, home_team_id, away_team_id,
                  home_score, away_score, winner_id
           FROM games WHERE played = 1
           ORDER BY game_date, id"""
    )
    by_team: dict[int, list[dict]] = {}
    for g in played:
        by_team.setdefault(g["home_team_id"], []).append(g)
        by_team.setdefault(g["away_team_id"], []).append(g)
    for t in db.fetchall("SELECT id FROM teams"):
        tid = t["id"]
        gs = by_team.get(tid, [])
        rs = ra = hw = hl = aw = al = 0
        for g in gs:
            home = g["home_team_id"] == tid
            won = g["winner_id"] == tid
            rs += (g["home_score"] if home else g["away_score"]) or 0
            ra += (g["away_score"] if home else g["home_score"]) or 0
            if home:
                hw += won; hl += (not won)
            else:
                aw += won; al += (not won)
        w10 = sum(1 for g in gs[-10:] if g["winner_id"] == tid)
        l10 = len(gs[-10:]) - w10
        streak, streak_n, streak_won = "", 0, False
        if gs:
            streak_won = gs[-1]["winner_id"] == tid
            for g in reversed(gs):
                if (g["winner_id"] == tid) == streak_won:
                    streak_n += 1
                else:
                    break
            streak = ("W" if streak_won else "L") + str(streak_n)
        pyth = (rs * rs) / (rs * rs + ra * ra) if rs + ra > 0 else 0.5
        n = len(gs)
        pw = round(pyth * n)
        extras[tid] = {
            "g": n, "rs": rs, "ra": ra, "diff": rs - ra,
            "home": f"{hw}-{hl}", "away": f"{aw}-{al}",
            "l10": f"{w10}-{l10}",
            "streak": streak, "streak_n": streak_n, "streak_won": streak_won,
            "last5": [("w" if g["winner_id"] == tid else "l") for g in gs[-5:]],
            "pyth_pct": pyth, "pyth_wl": f"{pw}-{n - pw}",
            "rpg": (rs / n) if n else 0.0, "rapg": (ra / n) if n else 0.0,
        }
    return extras


@app.context_processor
def inject_sim_state():
    if _no_active_save():
        # No game is loaded (first launch, or the last save was deleted).
        # There is no league to read a date from; the start screen owns
        # everything the player can do from here.
        return {"sim": {"current_date": None, "all_star_date": None,
                        "last_date": None, "season_complete": False,
                        "save_name": None}}
    try:
        from o27v2 import saves as _saves
        active = _saves.get_active_save()
        save_name = active["name"] if active else None
    except Exception:
        save_name = None
    return {"sim": {
        "current_date":   get_current_sim_date(),
        "all_star_date":  get_all_star_date(),
        "last_date":      get_last_scheduled_date(),
        "season_complete": is_season_complete(),
        "save_name":      save_name,
    }}


# ---- App version footer -------------------------------------------------
# Computed once at process start so the footer reflects the actual code
# loaded into THIS process. After a Fly redeploy the new image starts a
# new process and `_APP_VERSION` is recomputed with the new SHA. After a
# bare machine restart of the same image, the SHA is the same but
# `_APP_BOOTED_AT` advances — so the user can tell whether they're
# looking at a fresh deploy or just a restarted image.

def _resolve_app_version() -> dict:
    """Resolve the running build's short SHA without requiring `git` to be
    on the container's PATH. Reads `.git/HEAD` directly — works in
    `python:3.12-slim` where the git binary isn't installed."""
    sha   = os.environ.get("APP_VERSION") or ""
    dirty = False
    if not sha:
        repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        try:
            head_path = os.path.join(repo_root, ".git", "HEAD")
            with open(head_path) as f:
                head = f.read().strip()
            if head.startswith("ref:"):
                ref = head.split(" ", 1)[1].strip()
                # Try the loose ref file first; fall back to packed-refs if
                # the branch was packed by the deploy step.
                ref_path = os.path.join(repo_root, ".git", ref)
                if os.path.exists(ref_path):
                    with open(ref_path) as f:
                        sha = f.read().strip()
                else:
                    packed = os.path.join(repo_root, ".git", "packed-refs")
                    if os.path.exists(packed):
                        with open(packed) as f:
                            for line in f:
                                line = line.strip()
                                if line.endswith(" " + ref):
                                    sha = line.split(" ", 1)[0]
                                    break
            else:
                # Detached HEAD — full SHA written directly.
                sha = head
            sha = sha[:7] if sha else ""
        except Exception:
            sha = ""

        # Best-effort dirty check via `git status --porcelain` (only if git
        # is actually available — we don't want to fail the page render).
        try:
            import subprocess
            status = subprocess.check_output(
                ["git", "status", "--porcelain"],
                cwd=repo_root,
                stderr=subprocess.DEVNULL,
                timeout=2,
            ).decode().strip()
            dirty = bool(status)
        except Exception:
            pass
    return {"sha": sha or "dev", "dirty": dirty}


_APP_VERSION_INFO = _resolve_app_version()
_APP_BOOTED_AT    = _dt.datetime.utcnow().isoformat(timespec="seconds") + "Z"


@app.context_processor
def inject_app_version():
    return {"app_version": {
        "sha":       _APP_VERSION_INFO["sha"],
        "dirty":     _APP_VERSION_INFO["dirty"],
        "booted_at": _APP_BOOTED_AT,
    }}


@app.context_processor
def inject_nav_leagues():
    """Feed the global league chooser in the top nav. Empty list for
    single-league universes, which hides the chooser entirely."""
    try:
        leagues = [] if _no_active_save() else _all_leagues()
    except Exception:
        leagues = []
    return {
        "nav_leagues": leagues,
        "nav_league":  _persisted_league(leagues) if leagues else "all",
    }


@app.after_request
def _persist_league_scope(resp):
    """Remember an explicit ?league= choice in a cookie so the scope sticks
    as the user moves between pages. Only writes when the request actually
    carried a league arg, so normal navigation never clobbers the saved
    preference."""
    arg = request.args.get("league")
    if arg:
        resp.set_cookie(
            _LEAGUE_COOKIE, arg,
            max_age=60 * 60 * 24 * 365, samesite="Lax",
        )
    return resp


def _end_of_month(d: _dt.date) -> _dt.date:
    if d.month == 12:
        return _dt.date(d.year, 12, 31)
    return _dt.date(d.year, d.month + 1, 1) - _dt.timedelta(days=1)


def _sim_response(
    from_date: str | None,
    to_date: str | None,
    results: list,
    done: bool = True,
) -> dict:
    errors = [r for r in results if isinstance(r, dict) and "error" in r]
    return {
        "simulated":       len(results) - len(errors),
        "errored":         len(errors),
        "first_error":     (errors[0].get("error") if errors else None),
        "from_date":       from_date,
        "to_date":         to_date,
        "current_date":    get_current_sim_date(),
        "season_complete": is_season_complete(),
        # Bulk-sim endpoints chunk their work to keep each HTTP round-trip
        # short (mobile Safari + Fly proxy drop long requests with a generic
        # "Load failed"). `done=False` → the JS loops and POSTs again until
        # the target is reached.
        "done":            done,
    }


def _had_errors(results: list) -> bool:
    return any(isinstance(r, dict) and "error" in r for r in results)


def _clamp_to_last(date_str: str) -> str:
    last = get_last_scheduled_date()
    if last is None:
        return date_str
    last_plus_one = (_dt.date.fromisoformat(last) + _dt.timedelta(days=1)).isoformat()
    return min(date_str, last_plus_one)


# ---------------------------------------------------------------------------
# Dual HTML / JSON renderer. Every data view in the app passes through
# `_serve()` instead of calling `render_template()` directly. Add
# `?format=json` to any URL to get a structured payload suitable for
# scripts, notebooks, or LLM-prompt context.
#
# JSON output shape:
#   {
#     "endpoint": "leaders",
#     "args":     {"side": "pit", "view": "advanced", ...},  # query string echo
#     "data":     {...the same dict the Jinja template received},
#   }
#
# The data block is best-effort JSON-serialized: sqlite3.Row → dict,
# datetime/date → ISO string, callables / Jinja macros / Flask g objects
# / undefined types are dropped (with a key list under "_dropped" so the
# caller can see what was excluded).
# ---------------------------------------------------------------------------

def _jsonable(value, _depth: int = 0):
    """Recursively coerce a render-context value into JSON-friendly form."""
    if _depth > 8:
        return f"<truncated:{type(value).__name__}>"
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (_dt.date, _dt.datetime)):
        return value.isoformat()
    # sqlite3.Row exposes .keys()
    if hasattr(value, "keys") and callable(value.keys):
        try:
            return {k: _jsonable(value[k], _depth + 1) for k in value.keys()}
        except Exception:
            pass
    if isinstance(value, dict):
        return {str(k): _jsonable(v, _depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v, _depth + 1) for v in value]
    # Fallback: anything else (callable, custom class, etc.)
    return None


def _serve(template: str, **context):
    """Render `template` for HTML clients, or emit a JSON payload when
    the request has ?format=json. The Jinja-context dict is passed through
    `_jsonable` so the JSON shape mirrors what the template sees.

    Drop-in replacement for `render_template(...)` everywhere a route
    returns table-shaped data. Routes that already return Response /
    jsonify directly (export.md, /api/sim/*) don't go through here.
    """
    fmt = (request.args.get("format") or "").lower()
    if fmt in ("json", "j"):
        # Strip the few keys we know aren't useful to consumers and would
        # only bloat the response (the live `request` object never shows
        # up here, but the sim_state injector adds noise on every page).
        skip = {"sim", "_csrf_token"}
        clean = {k: v for k, v in context.items() if k not in skip}
        dropped: list[str] = []
        out = {}
        for k, v in clean.items():
            j = _jsonable(v)
            if j is None and v is not None:
                dropped.append(k)
            else:
                out[k] = j
        endpoint = (request.endpoint or "").rsplit(".", 1)[-1]
        payload = {
            "endpoint": endpoint,
            "args":     dict(request.args),
            "data":     out,
        }
        if dropped:
            payload["_dropped"] = dropped
        return jsonify(payload)
    return render_template(template, **context)


# ---------------------------------------------------------------------------
# Whole-page HTML cache
#
# The heavy read-only pages (Scores, Leaders, a box score's season context)
# recompute hundreds of queries + per-player math on every load — ~2.4s of CPU
# even on a fast box, which throttles out to tens of seconds on a shared Fly
# vCPU. But the underlying data only changes when the owner SIMS (or trades).
# So we cache the rendered HTML per (active save, path, query, league scope)
# and gate it on a cheap "data fingerprint": unchanged fingerprint => serve the
# cached HTML; the moment a game is played (or a trade/roster move lands) the
# fingerprint changes and the next load recomputes exactly once. No manual
# invalidation, no stale-after-sim risk, no re-sim (so the determinism caveat
# in CLAUDE.md doesn't apply — we cache the render, we don't re-run the engine).
# In-memory + single process: it's fine to lose on restart (rebuilds on demand).
# ---------------------------------------------------------------------------
_HTML_CACHE: dict = {}
_HTML_CACHE_MAX = 96  # entries; bounded so a long-lived process can't balloon


def _active_save_key() -> str:
    """Identity of the active save's DB file — part of the cache key so two
    leagues never serve each other's cached HTML."""
    try:
        from o27v2 import saves
        return saves.active_db_path() or "default"
    except Exception:
        return "default"


def _data_fingerprint() -> tuple:
    """A cheap snapshot that changes whenever anything a stat page renders could
    change: games played (sims), transactions (trades), and the player roster
    (signings/cuts/new players). One indexed round-trip, sub-millisecond."""
    row = db.fetchone(
        "SELECT (SELECT COUNT(*) FROM games WHERE played=1)            AS gc, "
        "       (SELECT COALESCE(MAX(id),0) FROM games WHERE played=1) AS gm, "
        "       (SELECT COUNT(*) FROM transactions)                    AS tx, "
        "       (SELECT COUNT(*) FROM players)                         AS pc, "
        "       (SELECT COALESCE(MAX(id),0) FROM players)              AS pm"
    )
    return (row["gc"], row["gm"], row["tx"], row["pc"], row["pm"]) if row else ()


def _html_cache(view):
    """Decorator: cache a GET view's rendered HTML body, keyed by save + path +
    query + league scope and invalidated by the data fingerprint. Only plain
    200 HTML strings are cached; redirects / JSON / Response objects pass
    straight through. after_request hooks (cookie persistence etc.) still run,
    since we cache the body string, not the final Response."""
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        if request.method != "GET":
            return view(*args, **kwargs)
        league = (request.args.get("league")
                  or request.cookies.get("league_pref") or "")
        key = (_active_save_key(), request.path,
               request.query_string, league)
        try:
            fp = _data_fingerprint()
        except Exception:
            return view(*args, **kwargs)
        hit = _HTML_CACHE.get(key)
        if hit is not None and hit[0] == fp:
            return hit[1]
        resp = view(*args, **kwargs)
        if isinstance(resp, str):  # rendered HTML only (skip redirects/JSON)
            if len(_HTML_CACHE) >= _HTML_CACHE_MAX:
                _HTML_CACHE.clear()
            _HTML_CACHE[key] = (fp, resp)
        return resp
    return wrapper


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _divisions() -> dict[str, list[dict]]:
    teams = db.fetchall("SELECT * FROM teams ORDER BY division, wins DESC, losses ASC")
    divs: dict[str, list[dict]] = {}
    for t in teams:
        divs.setdefault(t["division"], []).append(t)
    return divs


def _leagues_with_divisions() -> dict[str, dict[str, list[dict]]]:
    """Return {league_name: {division_name: [team, ...]}} sorted by win pct."""
    teams = db.fetchall(
        "SELECT * FROM teams ORDER BY league, division, wins DESC, losses ASC"
    )
    out: dict[str, dict[str, list[dict]]] = {}
    for t in teams:
        out.setdefault(t["league"], {}).setdefault(t["division"], []).append(t)
    return out


def _pct_f(t: dict) -> float:
    """Win pct as a float (0.0 when winless/unplayed)."""
    g = (t.get("wins") or 0) + (t.get("losses") or 0)
    return (t.get("wins") or 0) / g if g else 0.0


def _gb_value(leader: dict, team: dict) -> float:
    """Raw games-back number (leader ahead of team). Negative = team ahead."""
    return ((leader.get("wins") or 0) - (team.get("wins") or 0)
            + (team.get("losses") or 0) - (leader.get("losses") or 0)) / 2.0


def _playoff_picture(leagues: dict[str, dict[str, list[dict]]]) -> dict[str, dict]:
    """Per-league wild-card / playoff picture, derived from the SAME seeding
    rule the bracket uses (o27v2.playoffs): division winners qualify first,
    then the best of the rest fill the wild-card spots. Config-driven — the
    number of wild-card spots is (teams_per_league − division_count), so this
    works for an 8-team league, a 30-team league, or anything else without
    hardcoding an MLB-shaped "3 divisions / 6 seeds".

    Returns {league: {champs, contenders, n_wc}} where:
      * champs     — division winners, best record first (seeds 1..D).
      * contenders — every non-winner sorted by win pct, each tagged
                     `in_spot` (holds a wild-card berth) plus a WCGB display
                     string (games up on the first team out / back of the
                     last team in).
    """
    try:
        import o27v2.playoffs as _playoffs
        teams_per_league = int(_playoffs.playoff_settings()["teams_per_league"])
    except Exception:
        return {}

    out: dict[str, dict] = {}
    for lg, divs in leagues.items():
        members = [t for grp in divs.values() for t in grp]
        if len(members) < 2:
            continue
        champs = [max(grp, key=_pct_f) for grp in divs.values() if grp]
        champs.sort(key=_pct_f, reverse=True)
        champ_ids = {t["id"] for t in champs}
        rest = sorted((t for t in members if t["id"] not in champ_ids),
                      key=_pct_f, reverse=True)
        n_wc = max(0, teams_per_league - len(champs))
        if n_wc <= 0 or not rest:
            out[lg] = {"champs": champs, "contenders": [], "n_wc": 0}
            continue

        last_in  = rest[n_wc - 1] if len(rest) >= n_wc else rest[-1]
        first_out = rest[n_wc] if len(rest) > n_wc else None

        contenders = []
        for i, t in enumerate(rest):
            in_spot = i < n_wc
            if in_spot:
                # Cushion: games up on the first team out (— if nobody is out).
                wcgb = "—" if first_out is None else \
                    f"+{_gb_value(t, first_out):.1f}".replace("+-", "-")
            else:
                # Deficit: games back of the last team holding a spot.
                wcgb = f"{_gb_value(last_in, t):.1f}"
            contenders.append({
                "team": t,
                "in_spot": in_spot,
                "wcgb": wcgb,
                "seed": len(champs) + i + 1 if in_spot else None,
            })
        out[lg] = {"champs": champs, "contenders": contenders, "n_wc": n_wc}
    return out


def _config_options() -> list[dict]:
    """All available league/universe configs as [{id, label}] for the
    sim dropdowns. Built dynamically so custom universes appear too."""
    out = []
    for cid, cfg in get_league_configs().items():
        out.append({"id": cid, "label": cfg.get("label") or cid})
    out.sort(key=lambda o: o["label"].lower())
    return out


def _active_config() -> dict | None:
    """Return the currently active league config dict, or None when no
    league config is recorded in sim_meta."""
    from o27v2.season_archive import get_active_league_meta
    _seed, cfg_id = get_active_league_meta()
    if not cfg_id:
        return None
    try:
        from o27v2.league import get_config
        return get_config(cfg_id)
    except Exception:
        return None


def _independent_leagues() -> list[str]:
    """Distinct league names when the active universe is multi-league and
    independent (each league is its own statistical environment, so stats
    must not be pooled). Empty for single-league or non-independent configs,
    which keeps the legacy whole-DB behavior unchanged.
    """
    cfg = _active_config()
    if not cfg or cfg.get("schedule_mode") != "independent":
        return []
    rows = db.fetchall(
        "SELECT DISTINCT league FROM teams "
        "WHERE league IS NOT NULL AND league != '' ORDER BY league"
    )
    leagues = [r["league"] for r in rows]
    return leagues if len(leagues) > 1 else []


def _selected_league(leagues: list[str]) -> str | None:
    """Resolve the ?league= query param against the available leagues,
    defaulting to the first (pooling across independent leagues is
    meaningless, so we never default to 'all'). Falls back to the persisted
    `league_pref` cookie so a league chosen on one page stays selected when
    the user navigates to another."""
    if not leagues:
        return None
    sel = request.args.get("league")
    if sel in leagues:
        return sel
    ck = request.cookies.get("league_pref")
    if ck in leagues:
        return ck
    return leagues[0]


def _league_team_ids(league: str | None) -> list[int] | None:
    """Team ids for a league, or None (no filter) when league is None."""
    if not league:
        return None
    rows = db.fetchall("SELECT id FROM teams WHERE league = ?", (league,))
    return [r["id"] for r in rows]


def _all_leagues() -> list[str]:
    """Every distinct, non-empty league name in the active universe, sorted.

    Unlike `_independent_leagues()` (which is about *stat pooling* and only
    fires for `schedule_mode == "independent"`), this is purely for organizing
    list views — schedule, browsing — so the user can scope to one league no
    matter how the universe is configured. Returns [] for a single-league
    universe, so single-league setups render no league chooser at all.
    """
    rows = db.fetchall(
        "SELECT DISTINCT league FROM teams "
        "WHERE league IS NOT NULL AND league != '' ORDER BY league"
    )
    leagues = [r["league"] for r in rows]
    return leagues if len(leagues) > 1 else []


# Cookie that remembers the user's league scope across pages. It's a pure
# UI preference (not security-sensitive), so an unsigned cookie is fine —
# which matters because the app sets no Flask secret_key.
_LEAGUE_COOKIE = "league_pref"


def _persisted_league(all_leagues: list[str], default: str = "all") -> str:
    """Resolve the active league scope for list views (schedule, standings,
    transactions). Precedence: explicit ?league= arg, then the persisted
    cookie, then `default`. Values are validated against the known leagues
    plus the sentinel "all" so a stale cookie can never wedge a view."""
    valid = set(all_leagues) | {"all"}
    arg = request.args.get("league")
    if arg in valid:
        return arg
    ck = request.cookies.get(_LEAGUE_COOKIE)
    if ck in valid:
        return ck
    return default if default in valid else "all"


def _tiered_standings(cfg: dict) -> tuple[dict[str, list[dict]], dict[str, dict]]:
    """Build tier-ordered standings + per-tier cut-line metadata for a
    tiered config. Returns (tiers, meta) where:
      tiers   — {tier_name: [team_row, ...]} in seed order (1..N)
      meta    — {tier_name: {position: zone}} with zones in
                {"promotion", "relegation_playoff", "relegation_auto"}.

    Zone assignment is symmetric to `o27v2/promotion.apply_promotion_relegation`:
      * Top N seeds in any tier *below the top tier* are flagged
        "promotion" (would move up).
      * Bottom M seeds in any tier *above the bottom tier* are flagged
        "relegation_auto".
      * The seeds listed in `playoff_seeds` (default [11,12,13]) for any
        tier above the bottom tier are flagged "relegation_playoff".
    """
    tier_order = list(cfg.get("tier_order") or cfg.get("leagues") or [])
    pr = dict(cfg.get("promotion_relegation") or {})
    n_promote = int(pr.get("auto_promote_top_n", 2))
    n_auto    = int(pr.get("auto_relegate_bottom_n", 1))
    use_po    = bool(pr.get("playoff_relegation", True))
    po_seeds  = list(pr.get("playoff_seeds") or [11, 12, 13])

    rows = db.fetchall(
        "SELECT * FROM teams ORDER BY wins DESC, losses ASC, id ASC"
    )
    by_tier: dict[str, list[dict]] = {tier: [] for tier in tier_order}
    for r in rows:
        if r["league"] in by_tier:
            by_tier[r["league"]].append(dict(r))

    meta: dict[str, dict] = {}
    for idx, tier in enumerate(tier_order):
        ranks: dict[int, str] = {}
        not_top    = idx > 0
        not_bottom = idx < len(tier_order) - 1
        n_in_tier  = len(by_tier.get(tier, []))
        if not_top:
            for seed in range(1, n_promote + 1):
                ranks[seed] = "promotion"
        if not_bottom:
            for seed in range(n_in_tier, n_in_tier - n_auto, -1):
                if seed >= 1:
                    ranks[seed] = "relegation_auto"
            if use_po:
                for seed in po_seeds:
                    if 1 <= seed <= n_in_tier and seed not in ranks:
                        ranks[seed] = "relegation_playoff"
        meta[tier] = {
            "ranks":      ranks,
            "is_top":     idx == 0,
            "is_bottom":  idx == len(tier_order) - 1,
            "tier_index": idx,
        }
    return by_tier, meta


def _all_games_played() -> bool:
    """True iff there's at least one game and zero unplayed games. Used
    to gate the 'Run Promotion/Relegation' button on /standings."""
    row = db.fetchone(
        "SELECT COUNT(*) AS total, "
        "       SUM(CASE WHEN played = 1 THEN 1 ELSE 0 END) AS played "
        "FROM games"
    )
    if not row or not row["total"]:
        return False
    return (row["played"] or 0) == row["total"]


def _win_pct(t: dict) -> str:
    total = t["wins"] + t["losses"]
    if total == 0:
        return ".000"
    return f".{int(t['wins'] / total * 1000):03d}"


def _gb(leader: dict, team: dict) -> str:
    diff = (leader["wins"] - team["wins"] + team["losses"] - leader["losses"]) / 2
    if diff == 0:
        return "—"
    return f"{diff:.1f}"


# Dedup subquery: collapse duplicate (player_id, game_id) rows in
# game_pitcher_stats (Task #57 audit — pre-#58 the engine could re-insert a
# pitcher's line if they appeared in multiple half-innings, inflating BF/K/G).
# We pick ONE real row per (game_id, player_id) — the row with the most outs,
# breaking ties by lowest rowid (earliest appearance). This avoids the
# "Frankenstein" totals you get from MAX-per-column, which can mix maxima from
# different duplicate rows and overstate stats. Task #58 will add a UNIQUE
# constraint on (player_id, game_id, phase) so this subquery becomes a no-op.
def _pstats_dedup_sql(inner_where: str = "") -> str:
    """Per-game-appearance pitcher rows, deduped to one row per (game, player)
    by best outs. `inner_where` scopes the underlying rows — e.g. regular
    season vs postseason — without touching the dedup logic."""
    return f"""(
    SELECT game_id, player_id, team_id, batters_faced, outs_recorded,
           hits_allowed, runs_allowed, er, bb, k, hr_allowed, pitches,
           hbp_allowed, unearned_runs, sb_allowed, cs_caught, fo_induced,
           er_arc1, er_arc2, er_arc3,
           k_arc1,  k_arc2,  k_arc3,
           fo_arc1, fo_arc2, fo_arc3,
           bf_arc1, bf_arc2, bf_arc3,
           k_tto1,  k_tto2,  k_tto3,
           fo_tto1, fo_tto2, fo_tto3,
           bf_tto1, bf_tto2, bf_tto3,
           is_starter,
           singles_allowed, doubles_allowed, triples_allowed,
           fastball_pct, breaking_pct, offspeed_pct, primary_pitch,
           wb_faced, wb_runs, ir_inherited, ir_scored,
           terminal_outs, quality_finish, lead_entries, lead_held
    FROM (
        SELECT *,
               ROW_NUMBER() OVER (
                   PARTITION BY game_id, player_id
                   ORDER BY outs_recorded DESC, rowid ASC
               ) AS _rn
        FROM game_pitcher_stats {inner_where}
    )
    WHERE _rn = 1
)"""


# All games — used only by per-game views (box scores), which must show a
# game's lines whether it's a playoff game or not.
_PSTATS_DEDUP_SQL = _pstats_dedup_sql()
# Regular season only — for season, career and leaderboard aggregations, which
# must NOT double-count playoff games. Postseason gets its own separate views
# (the player Postseason tab and /postseason/stats, which filter is_playoff=1
# via a games join). is_playoff is denormalized onto the stat rows (see db.py),
# so batter / bare-pitcher aggregations filter it inline with a subquery.
_REG_PSTATS_DEDUP_SQL = _pstats_dedup_sql("WHERE COALESCE(is_playoff, 0) = 0")


# MLB-style 5-IP starter-win minimum, scaled to O27's 27-out half = 12 outs.
# Single definition lives in box_score (the attribution helpers use it).
_SP_OUTS_THRESHOLD = _BOX_SP_OUTS

# Defensive position-value factors (approx. runs / 162 games range).
# A player with elite defense at SS saves ~12 runs vs neutral over a full
# season; at 1B that's ~4. Pure position value, used for DRS / dWAR.
_POSITION_DRS_RANGE: dict[str, float] = {
    "C":  15.0,
    "SS": 12.0,
    "2B":  8.0,
    "CF":  8.0,
    "3B":  7.0,
    "LF":  5.0,
    "RF":  5.0,
    "1B":  4.0,
    "DH":  0.0,
    "UT":  6.0,    # utility — gets average-of-positions bump
    "P":   2.0,    # pitchers field comebackers / cover bases — small effect
}

# Minimum fielding chances before WAR anchors its defensive term to event-based
# Field Run Value. Below this, OAA hasn't stabilised and WAR falls back to the
# scout-grade DRS projection (rating-derived). Matches the qualifying threshold
# the fielding leaderboards use.
_WAR_FIELDING_MIN_CHANCES = 25


_INFIELD_POS_SET  = frozenset(("1B", "2B", "3B", "SS"))
_OUTFIELD_POS_SET = frozenset(("LF", "CF", "RF"))


def _position_defense_for_row(row: dict) -> float:
    """Return the player's effective defense rating at their position
    using a 60% sub-group + 40% general blend. All inputs come from the
    SUM-aggregated row; ints (20-95 grade) and floats (0..1 unit) both
    work via the scout-style 100-divide fallback.
    """
    pos = str(row.get("position") or "")

    def _norm(v):
        if v is None:
            return 0.5
        v = float(v)
        if v <= 1.0:
            return v
        # 20-95 grade scale: extend past 0.85 for elite-plus.
        if v <= 80.0:
            return 0.15 + (v - 20.0) / 60.0 * 0.70
        return 0.85 + (v - 80.0) / 15.0 * 0.15

    general = _norm(row.get("defense"))
    if pos == "C":
        sub = _norm(row.get("defense_catcher"))
    elif pos in _INFIELD_POS_SET:
        sub = _norm(row.get("defense_infield"))
    elif pos in _OUTFIELD_POS_SET:
        sub = _norm(row.get("defense_outfield"))
    else:
        sub = general
    return 0.6 * sub + 0.4 * general


# ---------------------------------------------------------------------------
# Display-overall ratings
#
# These power the "Overall" rows in the Ratings UI (player detail, players
# list ratings view, compare, free-agents). Kept separate from the engine's
# `_player_overall` (used for draft/auction/waiver ranking) — that function
# stays a simple symmetric average to preserve existing ranking behavior;
# changing it would shift sim outcomes. These display functions, on the
# other hand, can be tuned freely without engine impact.
#
# All inputs come from a player row (dict-like). Outputs are on the same
# 20-95 grade scale as the sub-ratings, so the existing tier-label chips
# ("Average", "Good", "Elite", ...) work without changes.
# ---------------------------------------------------------------------------

# Position weights for the whole-player hitter overall: (hit, def, spd).
# Up-the-middle positions weight defense more; corner / DH lean offensive.
_HITTER_POS_OVR_WEIGHTS: dict[str, tuple[float, float, float]] = {
    "C":  (0.40, 0.55, 0.05),
    "SS": (0.45, 0.45, 0.10),
    "2B": (0.50, 0.40, 0.10),
    "CF": (0.50, 0.40, 0.10),
    "3B": (0.55, 0.35, 0.10),
    "RF": (0.60, 0.30, 0.10),
    "LF": (0.65, 0.25, 0.10),
    "1B": (0.75, 0.20, 0.05),
    "DH": (0.90, 0.00, 0.10),
    "UT": (0.50, 0.40, 0.10),
}
_DEFAULT_HITTER_OVR_WEIGHTS = (0.55, 0.35, 0.10)


def _as_grade(v, default: int = 50) -> float:
    """Coerce a sub-rating to a float on the 20-95 grade scale."""
    if v is None:
        return float(default)
    try:
        return float(v)
    except (TypeError, ValueError):
        return float(default)


def _hitting_overall_display(row) -> int:
    """Hitting-only aggregate: simple mean of skill + contact + power + eye.
    Matches the engine's `_player_overall` shape so this number lines up
    with draft/auction/waiver ranking."""
    skill   = _as_grade(row.get("skill"))
    contact = _as_grade(row.get("contact"))
    power   = _as_grade(row.get("power"))
    eye     = _as_grade(row.get("eye"))
    return int(round((skill + contact + power + eye) / 4.0))


def _defense_overall_display(row) -> int:
    """Position-aware defense aggregate: blends general defense, arm, and
    the position-relevant sub-rating. Weights mirror the engine's
    intuition (catchers lean on the position sub; OFs care about arm)."""
    pos     = str(row.get("position") or "")
    general = _as_grade(row.get("defense"))
    arm     = _as_grade(row.get("arm"))
    inf     = _as_grade(row.get("defense_infield"))
    of      = _as_grade(row.get("defense_outfield"))
    cat     = _as_grade(row.get("defense_catcher"))

    if pos == "C":
        return int(round(0.30 * general + 0.25 * arm + 0.45 * cat))
    if pos in _INFIELD_POS_SET:
        return int(round(0.45 * general + 0.20 * arm + 0.35 * inf))
    if pos in _OUTFIELD_POS_SET:
        return int(round(0.40 * general + 0.30 * arm + 0.30 * of))
    if pos == "UT":
        sub_max = max(inf, of, cat)
        return int(round(0.45 * general + 0.25 * arm + 0.30 * sub_max))
    # DH / P / unknown — defense barely matters; report general only.
    return int(round(general))


def _pitching_overall_display(row) -> int:
    """Pitcher aggregate: stuff > command/movement > stamina."""
    pskill   = _as_grade(row.get("pitcher_skill"))
    command  = _as_grade(row.get("command"))
    movement = _as_grade(row.get("movement"))
    stamina  = _as_grade(row.get("stamina"))
    return int(round(0.40 * pskill + 0.25 * command + 0.25 * movement + 0.10 * stamina))


def _player_overall_display(row) -> int:
    """Whole-player overall. For hitters, position-weighted blend of the
    hitting / defense / speed components. For pitchers, the pitching
    aggregate (defense and bat skills are negligible for pitchers in
    this engine)."""
    if row.get("is_pitcher"):
        return _pitching_overall_display(row)
    pos = str(row.get("position") or "")
    hit_w, def_w, spd_w = _HITTER_POS_OVR_WEIGHTS.get(pos, _DEFAULT_HITTER_OVR_WEIGHTS)
    hit = _hitting_overall_display(row)
    dfn = _defense_overall_display(row)
    spd = _as_grade(row.get("speed"))
    return int(round(hit_w * hit + def_w * dfn + spd_w * spd))


app.jinja_env.globals["player_overall"]   = _player_overall_display
app.jinja_env.globals["hitting_overall"]  = _hitting_overall_display
app.jinja_env.globals["defense_overall"]  = _defense_overall_display
app.jinja_env.globals["pitching_overall"] = _pitching_overall_display


# ---------------------------------------------------------------------------
# Diamond + baby-bottle chip for the headline overall.
#
# Visual: 1-6 diamonds for current overall, plus baby bottles for the gap
# between current and projected peak (only computed for age <= 26 — older
# players plateau or decline). Inspired by OOTP's star scale.
# ---------------------------------------------------------------------------

def _overall_to_diamonds(overall: int) -> int:
    """Map overall to the 1-6 diamond bands.

    6 ◆ is reserved for 90+ (truly transcendent — Trout-tier), 5 ◆ is
    for legit stars (80-89). Floor is 1 ◆ which covers everything
    below 50; there's no "0 diamond" — even sub-replacement players
    show one filled diamond so the scale is always visually anchored."""
    if overall >= 90: return 6
    if overall >= 80: return 5
    if overall >= 70: return 4
    if overall >= 60: return 3
    if overall >= 50: return 2
    return 1


def _project_peak_overall(p) -> int:
    """Project a player's peak overall, used to surface upside on the
    chip. Per the user's spec: only computed for age <= 26 — older
    players plateau or decline, so peak == current.

    Basis is the engine's `_mu_age` curve (development.py), but with a
    higher per-year coefficient (3.0/yr) than the engine median (~1.5)
    because this is a scout *ceiling* projection rather than expected
    median. Modulated linearly by work_ethic (50 = neutral)."""
    age = int(p.get("age") or 30)
    current = _player_overall_display(p)
    if age > 26:
        return current
    we = float(p.get("work_ethic") or 50)
    years_left = max(0, 28 - age)
    per_year = 3.0
    work_mod = 1.0 + (we - 50.0) / 100.0
    bump = years_left * per_year * work_mod
    return min(95, int(round(current + bump)))


def _overall_chip(p) -> "Markup":
    """Render the player's overall as 1-6 filled stars (current tier) plus
    outline stars for any projected upside above current. Uses Bootstrap
    Icons (bi-star-fill / bi-star). The number is exposed via the title
    attribute so power users still see the underlying rating on hover."""
    from markupsafe import Markup, escape
    overall = _player_overall_display(p)
    current_d = _overall_to_diamonds(overall)
    age = int(p.get("age") or 30)
    if age <= 26:
        peak = _project_peak_overall(p)
        peak_d = _overall_to_diamonds(peak)
        upside = max(0, peak_d - current_d)
    else:
        peak = overall
        upside = 0
    title = f"Overall: {overall}"
    if upside > 0:
        title += f" · projected peak: {peak}"
    filled = '<i class="bi bi-star-fill ovr-star"></i>' * current_d
    upside_html = '<i class="bi bi-star ovr-star-upside"></i>' * upside
    return Markup(
        f'<span class="ovr-chip" title="{escape(title)}">{filled}{upside_html}</span>'
    )


app.jinja_env.globals["overall_chip"] = _overall_chip
app.jinja_env.globals["overall_to_diamonds"] = _overall_to_diamonds
app.jinja_env.globals["project_peak_overall"] = _project_peak_overall


def _has_glossary(key) -> bool:
    """True when `key` has a glossary entry, so templates can decide whether
    to wrap a stat label in a deep-link to /glossary#g-<key>."""
    from o27v2.web.glossary import GLOSSARY_BY_KEY
    return key in GLOSSARY_BY_KEY


app.jinja_env.globals["has_glossary"] = _has_glossary


def _pitcher_per_game_decay_map() -> dict[int, dict[str, float]]:
    """Per-pitcher per-appearance Decay map and arc-3 reach rate.

    Returns {player_id: {'decay_pg': float, 'arc3_reach_rate': float,
                          'decay_pg_known': bool, 'g_total': int,
                          'g_arc3_reach': int}}

    `decay_pg` is the mean of per-appearance Decay (raw arc-1 K% −
    arc-3 K% in points) across the pitcher's appearances that had
    BOTH arc-1 sample AND arc-3 sample. This is the "less-noisy"
    sibling to the season-aggregated Decay — it equal-weights games
    instead of weighting by BFs.

    `arc3_reach_rate` is the fraction of the pitcher's appearances
    that reached arc-3 (bf_arc3 > 0). The actual survivor-bias
    signal: a pitcher with low Decay but only 30% arc3-reach rate
    has a Decay computed from his GOOD outings only — the bad ones
    got him pulled before arc-3.

    NOTE on dedup: per-game arc fields can be double-counted by the
    same dedup logic that hits the season aggregates. We MAX across
    duplicate rows for the same (player, game) instead of SUMming —
    the per-row arc data should be identical across duplicates, but
    MAX is safe regardless. If a pitcher genuinely had two spells
    in one game (rare in O27), they collapse into one appearance
    record here.
    """
    rows = db.fetchall(
        """SELECT ps.player_id,
                  ps.game_id,
                  MAX(COALESCE(ps.bf_arc1, 0)) AS bfa1,
                  MAX(COALESCE(ps.bf_arc3, 0)) AS bfa3,
                  MAX(COALESCE(ps.k_arc1,  0) + COALESCE(ps.fo_arc1, 0)) AS ka1,
                  MAX(COALESCE(ps.k_arc3,  0) + COALESCE(ps.fo_arc3, 0)) AS ka3
             FROM (SELECT * FROM game_pitcher_stats WHERE COALESCE(is_playoff,0) = 0) ps
             JOIN games g ON g.id = ps.game_id
            WHERE g.played = 1
            GROUP BY ps.player_id, ps.game_id"""
    )
    out: dict[int, dict[str, float]] = {}
    for r in rows:
        pid = r["player_id"]
        slot = out.setdefault(pid, {
            "g_total": 0, "g_arc3_reach": 0,
            "decay_sum": 0.0, "decay_n": 0,
        })
        slot["g_total"] += 1
        bfa1 = r["bfa1"] or 0
        bfa3 = r["bfa3"] or 0
        if bfa3 > 0:
            slot["g_arc3_reach"] += 1
        if bfa1 > 0 and bfa3 > 0:
            kp1 = (r["ka1"] or 0) / bfa1
            kp3 = (r["ka3"] or 0) / bfa3
            slot["decay_sum"] += (kp1 - kp3) * 100.0
            slot["decay_n"]   += 1

    finalized: dict[int, dict[str, float]] = {}
    for pid, slot in out.items():
        g = slot["g_total"]
        finalized[pid] = {
            "g_total":          g,
            "g_arc3_reach":     slot["g_arc3_reach"],
            "arc3_reach_rate":  (slot["g_arc3_reach"] / g) if g else 0.0,
            "decay_pg_known":   slot["decay_n"] > 0,
            "decay_pg":         (slot["decay_sum"] / slot["decay_n"]) if slot["decay_n"] else 0.0,
        }
    return finalized


def _stamp_per_game_decay(rows: list[dict], drift: float = 0.0) -> None:
    """Stamp per-pitcher decay_pg / arc3_reach_rate / g_arc3_reach onto
    aggregated pitcher rows. Same drift correction is applied to
    `decay_pg` so it sits in the same "0 = league norm" frame as the
    season Decay.
    """
    if not rows:
        return
    pmap = _pitcher_per_game_decay_map()
    for r in rows:
        pid = r.get("player_id")
        meta = pmap.get(pid)
        if not meta:
            r["decay_pg"]         = 999.9
            r["decay_pg_raw"]     = 999.9
            r["decay_pg_known"]   = False
            r["arc3_reach_rate"]  = 0.0
            r["g_arc3_reach"]     = 0
            r["g_total"]          = 0
            continue
        r["decay_pg_known"]  = meta["decay_pg_known"]
        r["decay_pg_raw"]    = meta["decay_pg"] if meta["decay_pg_known"] else 999.9
        r["decay_pg"]        = (meta["decay_pg"] - drift) if meta["decay_pg_known"] else 999.9
        r["arc3_reach_rate"] = meta["arc3_reach_rate"]
        r["g_arc3_reach"]    = meta["g_arc3_reach"]
        r["g_total"]         = meta["g_total"]


def _req_cache(key: str, producer):
    """Memoize producer() for the lifetime of one request via flask.g.

    Several card/leaderboard helpers each recompute the same full-table
    aggregations (pitcher W/L, terminal outs, league baselines) while rendering
    a single page. Caching them per-request collapses those repeats to one
    scan. Outside an app context (CLI, background sim threads) it just computes,
    so every caller stays safe."""
    try:
        from flask import g, has_app_context
        if has_app_context():
            cache = getattr(g, "_o27_req_cache", None)
            if cache is None:
                cache = {}
                g._o27_req_cache = cache
            if key not in cache:
                cache[key] = producer()
            return cache[key]
    except Exception:
        pass
    return producer()


def _pitcher_wl_map(through_game: dict | None = None) -> dict[int, dict[str, int]]:
    """Season W/L per pitcher. The full-season variant (through_game=None) is
    recomputed by several card helpers while rendering one page, so it's
    request-cached; the per-box-score `through_game` variant varies per call
    and is computed fresh."""
    if through_game is None:
        return _req_cache("pitcher_wl_full", _pitcher_wl_map_compute)
    return _pitcher_wl_map_compute(through_game)


def _pitcher_wl_map_compute(through_game: dict | None = None) -> dict[int, dict[str, int]]:
    """Award W/L per MLB-style rules adapted to the O27 27-out-per-side
    structure.

    When `through_game` (a games row with `game_date` and `id`) is passed,
    only games up to and including that game count — yielding the season
    W-L *through this game*, the figure a box score reports next to the
    decision. Without it, the full-season record is returned.

    Winning team:
      - Starting pitcher (earliest appearance, lowest game_pitcher_stats
        rowid) gets the W if they recorded at least _SP_OUTS_THRESHOLD
        (12) outs.
      - Otherwise the W goes to the reliever on the winning team who
        was most effective: max(outs - ER), with a tiebreaker on outs.
        This is a reasonable approximation of the MLB scorer's "most
        effective reliever" rule without modeling lead-state per inning.

    Losing team:
      - The pitcher with the most earned runs allowed gets the L. Ties
        broken toward the pitcher who appeared earlier (took the lead
        loss). This sidesteps the full "pitcher of record at lead change"
        rule but produces stable, defensible attribution.

    Saves are intentionally NOT computed — the user flagged this as
    "hard to figure out how" and it requires lead-state tracking we
    don't currently capture in game_pitcher_stats.
    """
    where = "WHERE g.played = 1"
    params: tuple = ()
    if through_game is not None:
        where += " AND (g.game_date < ? OR (g.game_date = ? AND g.id <= ?))"
        params = (through_game["game_date"], through_game["game_date"],
                  through_game["id"])
    # Aggregate per pitcher across phases so a starter who also threw a
    # super-inning is judged on his whole line — and so the decision matches
    # _game_decision_pids exactly (both group the same way).
    # `ps` is a subquery here, and SELECT * does not carry the implicit rowid:
    # newer SQLite rejects `ps.rowid` outright ("no such column"), so read
    # `ps.id`, the INTEGER PRIMARY KEY that IS the rowid.
    rows = db.fetchall(
        f"""SELECT ps.game_id, ps.team_id, ps.player_id,
                  SUM(ps.outs_recorded) AS outs,
                  SUM(ps.er)            AS er,
                  MIN(ps.id)            AS rowid,
                  g.winner_id
             FROM (SELECT * FROM game_pitcher_stats WHERE COALESCE(is_playoff,0) = 0) ps
             JOIN games g ON g.id = ps.game_id
            {where}
            GROUP BY ps.game_id, ps.team_id, ps.player_id
            ORDER BY ps.game_id, ps.team_id, MIN(ps.id)""",
        params,
    )

    # Group by (game_id, team_id) so we can apply the W/L decision logic
    # on each team-game in isolation.
    by_team_game: dict[tuple[int, int], list[dict]] = {}
    winners: dict[int, int | None] = {}
    for r in rows:
        key = (r["game_id"], r["team_id"])
        by_team_game.setdefault(key, []).append(r)
        winners[r["game_id"]] = r["winner_id"]

    out: dict[int, dict[str, int]] = {}
    for (game_id, team_id), pitchers in by_team_game.items():
        # rowid order = appearance order. First entry is the SP.
        winner_id = winners.get(game_id)
        if winner_id is None:
            continue   # tied / unfinished game (shouldn't happen post-SI)

        # Rows arrive in rowid (appearance) order, so the shared attribution
        # helpers can use list order for the starter and tiebreaks.
        if winner_id == team_id:
            credited = _credit_win(pitchers)
            if credited is not None:
                out.setdefault(credited, {"w": 0, "l": 0})["w"] += 1
        else:
            charged = _charge_loss(pitchers)
            if charged is not None:
                out.setdefault(charged, {"w": 0, "l": 0})["l"] += 1
    return out


def _game_decision_pids(game: dict) -> tuple[int | None, int | None]:
    """(w_pid, l_pid) for one final, read from game_pitcher_stats with the
    same canonical attribution as the season W-L map — so a box score's W/L
    label is always the pitcher whose season record it prints, never a
    'lost-but-still-4-0' mismatch. Aggregates phase rows per pitcher so a
    starter who also threw a super-inning is judged on his whole line."""
    winner_id = game.get("winner_id")
    if winner_id is None:
        return None, None
    rows = db.fetchall(
        """SELECT ps.team_id, ps.player_id,
                  SUM(ps.outs_recorded) AS outs, SUM(ps.er) AS er,
                  MIN(ps.rowid) AS rowid
             FROM game_pitcher_stats ps
            WHERE ps.game_id = ?
            GROUP BY ps.team_id, ps.player_id
            ORDER BY ps.team_id, MIN(ps.rowid)""",
        (game["id"],),
    )
    by_team: dict[int, list[dict]] = {}
    for r in rows:
        by_team.setdefault(r["team_id"], []).append(r)
    loser_id = (game["away_team_id"]
                if winner_id == game["home_team_id"] else game["home_team_id"])
    w_pid = _credit_win(by_team.get(winner_id, []))
    l_pid = _charge_loss(by_team.get(loser_id, []))
    return w_pid, l_pid


def _game_finisher(game: dict) -> tuple[int | None, int]:
    """(finisher_pid, season_terminal_outs_through_this_game) for one final.
    O27's save line: the winning team's pitcher who recorded terminal outs
    (entered with a lead, never lost it, finished the game). The number is
    his terminal-outs total through this game — a counting résumé that grows
    like a W-L record, e.g. 'F: Brockman (33)'. A finisher can also be the
    winning pitcher, so this is independent of the W/L decision."""
    winner_id = game.get("winner_id")
    if winner_id is None:
        return None, 0
    win_rows = [dict(r) for r in db.fetchall(
        """SELECT ps.player_id,
                  MAX(ps.is_starter)    AS is_starter,
                  SUM(ps.terminal_outs) AS terminal_outs,
                  SUM(ps.outs_recorded) AS outs_recorded,
                  SUM(ps.er)            AS er,
                  MIN(ps.rowid)         AS rowid
             FROM game_pitcher_stats ps
            WHERE ps.game_id = ? AND ps.team_id = ?
            GROUP BY ps.player_id
            ORDER BY MIN(ps.rowid)""",
        (game["id"], winner_id),
    )]
    # Exclude the decision-taker (the finish is never also the win/CG).
    win_pid = _credit_win(win_rows)
    f_pid = _pick_finisher(win_rows, win_pid=win_pid)
    if f_pid is None:
        return None, 0
    row = db.fetchone(
        """SELECT SUM(ps.terminal_outs) AS to_sum
             FROM game_pitcher_stats ps
             JOIN games g ON g.id = ps.game_id
            WHERE ps.player_id = ? AND g.played = 1
              AND (g.game_date < ? OR (g.game_date = ? AND g.id <= ?))""",
        (f_pid, game["game_date"], game["game_date"], game["id"]),
    )
    return f_pid, int((row and row["to_sum"]) or 0)


# Counting stats that get a season-to-date parenthetical in the box-score
# annotation lines (2B / 3B / HR / SB / CS / E / HBP / GIDP / GITP). The
# annotation field name in the renderer matches the DB column except the
# extra-base hits, which the renderer keys as doubles/triples.
_SEASON_ANNOT_FIELDS = ("doubles", "triples", "hr", "sb", "cs", "e",
                        "hbp", "gidp", "gitp")


def _season_xbh_through(team_id: int, game_date: str,
                        game_id: int) -> dict[int, dict[str, int]]:
    """Per-player season counting-stat totals for one team, accumulated
    through (and including) the given game. Covers every stat that gets a
    box-score annotation line — 2B/3B/HR/SB/CS/E/HBP/GIDP/GITP — so the
    parenthetical reads as the season-to-date count, not the game count
    ('SB: Young-ju (7)' = his 7th steal of the year)."""
    sums = ", ".join(f"SUM(bs.{f}) AS {f}" for f in _SEASON_ANNOT_FIELDS)
    rows = db.fetchall(
        f"""SELECT bs.player_id AS pid, {sums}
           FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0) bs JOIN games g ON bs.game_id = g.id
           WHERE bs.team_id = ?
             AND (g.game_date < ? OR (g.game_date = ? AND g.id <= ?))
           GROUP BY bs.player_id""",
        (team_id, game_date, game_date, game_id),
    )
    return {
        r["pid"]: {f: int(r[f] or 0) for f in _SEASON_ANNOT_FIELDS}
        for r in rows
    }


def _inject_season_xbh(rows: list[dict], xbh_map: dict[int, dict]) -> None:
    """Decorate consolidated batting rows in place with season-to-date
    counts (`season_doubles`, `season_triples`, `season_hr`, `season_sb`,
    `season_cs`, `season_e`, `season_hbp`, `season_gidp`, `season_gitp`).
    Falls back to the game count when a player is absent from the map
    (e.g. legacy rows)."""
    for r in rows:
        m = xbh_map.get(r.get("player_id"), {})
        for f in _SEASON_ANNOT_FIELDS:
            r[f"season_{f}"] = m.get(f, r.get(f) or 0)


def _attach_decisions(games: list[dict]) -> None:
    """For finals only, attach `w_pitcher`, `l_pitcher`, and `f_pitcher` dicts
    to each game. W/L carry {'name', 'w', 'l'} — the pitcher's season W-L —
    and power the b-ref-style card line 'W: Bello (2-4)'. The finisher (O27's
    save-equivalent) carries {'name', 'to'} — his season terminal-outs total,
    'F: Brockman (33)' — and may be the winning pitcher too."""
    if not games:
        return
    finals = [g for g in games if g.get("played")]
    if not finals:
        return
    ids = [g["id"] for g in finals]
    ph = ",".join("?" * len(ids))
    rows = db.fetchall(
        f"""SELECT ps.game_id, ps.team_id, ps.player_id,
                   SUM(ps.outs_recorded) AS outs, SUM(ps.er) AS er,
                   SUM(ps.terminal_outs) AS terminal_outs,
                   MAX(ps.is_starter) AS is_starter,
                   MIN(ps.rowid) AS rowid, p.name AS player_name
              FROM game_pitcher_stats ps
              JOIN players p ON ps.player_id = p.id
             WHERE ps.game_id IN ({ph})
             GROUP BY ps.game_id, ps.team_id, ps.player_id
             ORDER BY ps.game_id, ps.team_id, MIN(ps.rowid)""",
        tuple(ids),
    )
    by_team_game: dict[tuple[int, int], list[dict]] = {}
    name_by_id: dict[int, str] = {}
    for r in rows:
        by_team_game.setdefault((r["game_id"], r["team_id"]), []).append(dict(r))
        name_by_id[r["player_id"]] = r["player_name"]

    season_wl = _pitcher_wl_map()
    to_map = _terminal_outs_map()

    def _last(name: str) -> str:
        return (name or "").rsplit(" ", 1)[-1]

    for g in finals:
        winner_id = g.get("winner_id")
        if winner_id is None:
            continue
        loser_id = g["away_team_id"] if winner_id == g["home_team_id"] else g["home_team_id"]
        # Rows are in rowid (appearance) order; share the one attribution
        # path so each label matches the season record looked up below.
        w_pid = _credit_win(by_team_game.get((g["id"], winner_id), []))
        l_pid = _charge_loss(by_team_game.get((g["id"], loser_id), []))
        if w_pid:
            wl = season_wl.get(w_pid, {"w": 0, "l": 0})
            g["w_pitcher"] = {"name": _last(name_by_id.get(w_pid, "")),
                              "w": wl["w"], "l": wl["l"]}
        if l_pid:
            wl = season_wl.get(l_pid, {"w": 0, "l": 0})
            g["l_pitcher"] = {"name": _last(name_by_id.get(l_pid, "")),
                              "w": wl["w"], "l": wl["l"]}
        # Finisher: the winning team's terminal-outs leader (save-equivalent),
        # shown with his season terminal-outs total. Independent of W.
        f_pid = _pick_finisher(by_team_game.get((g["id"], winner_id), []), win_pid=w_pid)
        if f_pid:
            g["f_pitcher"] = {"name": _last(name_by_id.get(f_pid, "")),
                              "to": to_map.get(f_pid, 0)}


def _terminal_outs_map() -> dict[int, int]:
    """player_id → season terminal-outs total (across all played games). The
    finisher's counting résumé, shown on cards like a record: 'F: Brockman
    (33)'. Request-cached — every final on a page asks for this same map."""
    return _req_cache("terminal_outs", _terminal_outs_map_compute)


def _terminal_outs_map_compute() -> dict[int, int]:
    rows = db.fetchall(
        "SELECT player_id, SUM(terminal_outs) AS to_sum "
        "FROM (SELECT * FROM game_pitcher_stats WHERE COALESCE(is_playoff,0) = 0) GROUP BY player_id")
    return {r["player_id"]: int(r["to_sum"] or 0) for r in rows}


def _attach_hits(games: list[dict]) -> None:
    """Sum hits per (game_id, team_id) from game_batter_stats and attach
    home_hits / away_hits to each game row. Pure roll-up of sim output —
    nothing is invented; if a game wasn't played, both hit totals are None."""
    if not games:
        return
    ids = [g["id"] for g in games]
    ph = ",".join("?" * len(ids))
    rows = db.fetchall(
        f"""SELECT game_id, team_id, SUM(hits) AS h
            FROM game_batter_stats
            WHERE game_id IN ({ph})
            GROUP BY game_id, team_id""",
        tuple(ids),
    )
    by_game: dict[int, dict[int, int]] = {}
    for r in rows:
        by_game.setdefault(r["game_id"], {})[r["team_id"]] = r["h"] or 0
    for g in games:
        team_hits = by_game.get(g["id"], {})
        g["home_hits"] = team_hits.get(g["home_team_id"]) if g.get("played") else None
        g["away_hits"] = team_hits.get(g["away_team_id"]) if g.get("played") else None


def _attach_team_records(games: list[dict], as_of_date: str | None) -> None:
    """Attach `away_record` / `home_record` ('W-L') to each game so a card can
    carry each club's standing, the way a real scoreboard does. A final shows
    the record *through* its date (standings after the game); an unplayed game
    shows the record the teams bring in (through the prior day). `as_of_date`
    is the day the card list is anchored on — every game in the list shares it
    on the scores/schedule pages, so one query covers both cutoffs."""
    if not games or not as_of_date:
        return
    team_ids = sorted({g["home_team_id"] for g in games}
                      | {g["away_team_id"] for g in games})
    if not team_ids:
        return
    ph = ",".join("?" * len(team_ids))
    rows = db.fetchall(
        f"""SELECT t.id AS team_id,
                   SUM(CASE WHEN g.winner_id = t.id THEN 1 ELSE 0 END) AS w_incl,
                   SUM(CASE WHEN g.winner_id IS NOT NULL AND g.winner_id <> t.id
                            THEN 1 ELSE 0 END) AS l_incl,
                   SUM(CASE WHEN g.game_date < ? AND g.winner_id = t.id
                            THEN 1 ELSE 0 END) AS w_pre,
                   SUM(CASE WHEN g.game_date < ? AND g.winner_id IS NOT NULL
                            AND g.winner_id <> t.id THEN 1 ELSE 0 END) AS l_pre
              FROM teams t
              JOIN games g ON (g.home_team_id = t.id OR g.away_team_id = t.id)
             WHERE g.played = 1 AND g.game_date <= ? AND t.id IN ({ph})
             GROUP BY t.id""",
        (as_of_date, as_of_date, as_of_date, *team_ids),
    )
    incl: dict[int, tuple[int, int]] = {}
    pre: dict[int, tuple[int, int]] = {}
    for r in rows:
        incl[r["team_id"]] = (r["w_incl"] or 0, r["l_incl"] or 0)
        pre[r["team_id"]] = (r["w_pre"] or 0, r["l_pre"] or 0)

    def _rec(tid: int, played) -> str:
        w, l = (incl if played else pre).get(tid, (0, 0))
        return f"{w}-{l}"

    for g in games:
        g["away_record"] = _rec(g["away_team_id"], g.get("played"))
        g["home_record"] = _rec(g["home_team_id"], g.get("played"))


def _qualifying_thresholds(games_played: int) -> tuple[int, int]:
    """MLB-style qualifying minimums: 3.1 PA per team-game for batting,
    1 IP (3 outs) per team-game for pitching, with a small absolute floor
    so the leaderboards aren't empty in the first week of a season.

    Used by both the dashboard's Top-5 widget and /leaders so the two
    views agree on who qualifies — otherwise a 5-PA hitter at .800 leads
    one but not the other.
    """
    num_teams_row = db.fetchone("SELECT COUNT(*) as n FROM teams")
    num_teams = (num_teams_row["n"] if num_teams_row else 0) or 2
    games_per_team = max(1, (games_played * 2) // num_teams)
    min_pa   = max(5, int(round(3.1 * games_per_team)))
    min_outs = max(5, 3 * games_per_team)
    return min_pa, min_outs


def _aggregate_batter_rows(
    rows: list[dict],
    baselines: dict | None = None,
    baselines_by_league: dict[str, dict] | None = None,
    team_league_map: dict[int, str] | None = None,
    park_map: dict[int, float] | None = None,
) -> None:
    """Mutates rows in place to add classical, advanced, and O27-native
    sabermetrics.

    Adds (classical):  avg, obp (HBP-aware), slg, ops
    Adds (advanced):   iso, babip, k_pct, bb_pct, hr_pct, bb_k, sb_pct
    Adds (O27-native): woba, stay_pct, stay_rbi_per_stay, fo_pct, mhab_pct
    Adds (relative):   ops_plus, woba_plus    [if baselines provided]
    Stamps:            ops_plus_scope, woba_plus_scope ("global"/tier name)

    Pass `baselines=_league_baselines()` to enable OPS+ / wOBA+ against a
    single league-wide baseline.

    For cross-tier / cross-config comparability of the "+" stats — i.e.
    so OPS+ = 120 means "20% above the offense this player actually
    played in" regardless of whether they're in an 8-team 35-R/G config
    or a 56-team 22-R/G tiered config — also pass `baselines_by_league`
    (from `_league_baselines_by_league()`) and `team_league_map` (from
    `_team_league_map()`). Each row's "+" stats then look up the
    player's `team_id` → tier → tier-scoped baseline. Falls back to
    the global `baselines` arg for any row whose tier lookup misses.
    """
    if baselines is None:
        baselines = {"obp": 0.0, "slg": 0.0, "ops": 0.0, "woba": 0.0, "league": ""}
    # Auto-build the per-tier dispatch if not provided. Costs one extra
    # DB roundtrip per league when needed; skipped entirely if rows don't
    # carry team_id or if the caller already provided the maps. The
    # `_TIER_DISPATCH_AVAILABLE` guard avoids re-fetching when the maps
    # exist but a single-league config makes per-tier identical to global.
    if (baselines_by_league is None and team_league_map is None
            and rows and rows[0].get("team_id") is not None):
        try:
            team_league_map = _team_league_map()
            baselines_by_league = _league_baselines_by_league()
        except Exception:
            team_league_map = None
            baselines_by_league = None
    if park_map is None and rows and rows[0].get("team_id") is not None:
        try:
            park_map = _team_park_map()
        except Exception:
            park_map = None
    # O27 stat semantics:
    #   AVG, SLG, ISO are PA-denominated (NOT AB-denominated). Stays inside
    #   an AB make AB-denominated rates produce strange numbers (you can put
    #   up huge total-base counts inside a small AB sample), so we use PA
    #   throughout. AB is preserved and surfaced as H/AB — a stayer-vs-runner
    #   profile metric — but the canonical batting average is H/PA.
    #   Targets in this run environment: league AVG ~.350-.380, top hitters
    #   .450+; league SLG ~.550-.600, top sluggers approach 1.000.
    for b in rows:
        ab = b.get("ab") or 0
        h = b.get("h") or 0
        bb = b.get("bb") or 0
        pa = b.get("pa") or 0
        d2 = b.get("d2") or 0
        d3 = b.get("d3") or 0
        hr = b.get("hr") or 0
        k = b.get("k") or 0
        hbp = b.get("hbp") or 0
        sb = b.get("sb") or 0
        cs = b.get("cs") or 0
        # PAVG = H/PA — the headline batting average in O27. Bounded
        # 0.000-1.000. League-wide. (The legacy "avg" key is kept as an
        # alias for templates / leader queries that haven't migrated yet.)
        b["pavg"] = (h / pa) if pa else 0.0
        b["avg"]  = b["pavg"]
        # OBP — already PA-denominated as in MLB.
        b["obp"] = ((h + bb + hbp) / pa) if pa else 0.0
        # SLG = total bases / PA (O27 semantic). Per-PA reads cleanly across
        # multi-hit ABs; bounded ~0..1 (a hitter averaging a base per PA is
        # at the ceiling of slugging in this sport).
        singles = h - d2 - d3 - hr
        tb = singles + 2 * d2 + 3 * d3 + 4 * hr
        b["slg"] = (tb / pa) if pa else 0.0
        b["ops"] = b["obp"] + b["slg"]
        # BAVG = H/AB — the secondary "stayer profile" metric. Inherits
        # MLB's batting-average semantics (per-AB rate). In O27 it can
        # exceed 1.000 because multi-hit ABs are real (max 3 hits in 1 AB
        # via stays). Read together with PAVG it diagnoses style:
        #   high PAVG, BAVG ≈ 1.000  → slap-and-go contact hitter
        #   high PAVG, BAVG > 1.0   → productive stayer
        #   low PAVG,  BAVG > 1.0   → tries to stay but gets caught out
        b["bavg"]     = (h / ab) if ab else 0.0
        b["h_per_ab"] = b["bavg"]   # legacy alias
        # Stay differential — how much of the BAVG comes from stays.
        b["stay_diff"] = b["bavg"] - b["pavg"]
        # ISO = SLG - AVG (still works; both PA-denominated).
        b["iso"]    = b["slg"] - b["avg"]
        # BABIP redefined for O27: hits-on-balls-in-play / balls-in-play,
        # where a "ball in play" = any contact event (run-chosen and stay-
        # chosen). Stays count as both numerator (the hit was credited)
        # and denominator (a ball was put in play). The denominator is
        # PA - K - BB - HBP - HR (subtract events that aren't BIPs).
        bip_denom = pa - k - bb - hbp - hr
        b["babip"]  = ((h - hr) / bip_denom) if bip_denom > 0 else 0.0
        b["k_pct"]  = (k  / pa) if pa else 0.0
        b["bb_pct"] = (bb / pa) if pa else 0.0
        b["hr_pct"] = (hr / pa) if pa else 0.0
        b["bb_k"]   = (bb / k)  if k  else (bb * 1.0)
        # Stolen-base success rate on attempts.
        attempts = sb + cs
        b["sb_pct"] = (sb / attempts) if attempts else 0.0

        # RISP slash line — only when the row carries the risp_* counters
        # (the leaders / team-stats queries that SELECT them). PA-denominated
        # to match PAVG/OBP/SLG above: per-AB RISP rates are unreliable in O27
        # because stays can credit multiple hits inside one AB (risp_h can
        # exceed risp_ab). RISP-Conv = RBI per RISP plate appearance — the
        # "cashing runners in" rate that pairs with the engine's RISP-pressure
        # model on the outcome side.
        if "risp_pa" in b:
            rpa  = b.get("risp_pa") or 0
            rh   = b.get("risp_h") or 0
            r2   = b.get("risp_2b") or 0
            r3   = b.get("risp_3b") or 0
            rhr  = b.get("risp_hr") or 0
            rbb  = b.get("risp_bb") or 0
            rhbp = b.get("risp_hbp") or 0
            rrbi = b.get("risp_rbi") or 0
            r_singles = rh - r2 - r3 - rhr
            r_tb = r_singles + 2 * r2 + 3 * r3 + 4 * rhr
            b["risp_pavg"] = (rh / rpa) if rpa else 0.0
            b["risp_obp"]  = ((rh + rbb + rhbp) / rpa) if rpa else 0.0
            b["risp_slg"]  = (r_tb / rpa) if rpa else 0.0
            b["risp_ops"]  = b["risp_obp"] + b["risp_slg"]
            b["risp_conv"] = (rrbi / rpa) if rpa else 0.0

        # --- O27-native sabermetrics ---
        # wOBA with linear weights empirically derived from the league's
        # RE matrix (see `o27v2.analytics.linear_weights`), normalized so
        # league wOBA == league OBP. Walks gain value vs MLB because the
        # bases are fuller more often in O27's high-scoring environment;
        # HR loses relative value because singles + walks already clear
        # them. Weights recompute per-render, so they track whatever the
        # current run environment is. Denominator is PA (NOT AB+BB+HBP)
        # since each PA represents one opportunity; stays inside an AB
        # are separate PAs.
        ww = _linear_weights()["woba_weights"]
        # Since the 2C rework, a credited 2C hit is a REAL hit of its type and
        # already lives in d2/d3/h, so singles are just h − d2 − d3 − hr — no
        # stay split, and 2C hits are weighted by their real type.
        true_singles = h - d2 - d3 - hr
        woba_num = (
            ww["BB"] * bb + ww["HBP"] * hbp + ww["1B"] * true_singles +
            ww["2B"] * d2 + ww["3B"]  * d3  + ww["HR"] * hr
        )
        # A 2C AB that ended in a batter-out: the batter advanced runners (those
        # 2C hits are credited above) but then made an out — valued like a runner
        # being put out (owner directive), which cancels the advancement credit
        # so the net AB is ~neutral instead of a free hit.
        woba_num -= ww["1B"] * (b.get("c2_strand_out") or 0)
        b["woba"] = (woba_num / pa) if pa else 0.0

        # Stay% — share of PAs in which the batter chose to stay (dance
        # the runners). Distinctively O27 — no MLB analog.
        stays_v = b.get("stays") or 0
        b["stay_pct"] = (stays_v / pa) if pa else 0.0
        # Stay-RBI per stay — efficiency of stays. Stays don't always score
        # runners; this surfaces who actually drives in runs while staying.
        stay_rbi = b.get("stay_rbi") or 0
        b["stay_rbi_per_stay"] = (stay_rbi / stays_v) if stays_v else 0.0
        # Stay-RBI%: fraction of total RBI driven by stays. Diagnostic ratio
        # for "is the second-chance AB rule pulling its share of offense?"
        # League-wide ~8-15% under [1,1,1] advancement, higher when stays
        # advance runners aggressively.
        rbi_v = b.get("rbi") or 0
        b["stay_rbi_pct"] = (stay_rbi / rbi_v) if rbi_v else 0.0
        # 2C-Conv%: fraction of valid 2C events that credited a hit
        # (i.e., a runner advanced). Talent-weighted via the eye-vs-command
        # second-swing modifier in contact_quality. Spec target: top hitters
        # 60-70%, marginal 30-40%.
        stay_hits = b.get("stay_hits") or 0
        b["stay_hits"] = stay_hits
        b["stay_conv_pct"] = (stay_hits / stays_v) if stays_v else 0.0
        # Foul-out rate (O27's 3-foul cap). High FO% = batter prone to
        # fouling himself out — a real cost in this rule set.
        fo = b.get("fo") or 0
        b["fo_pct"] = (fo / pa) if pa else 0.0
        # Multi-hit AB% — share of ABs with 2+ credited hits (a stay-led
        # hit-fest in a single AB).
        mhab = b.get("mhab") or 0
        b["mhab_pct"] = (mhab / ab) if ab else 0.0

        # OPS+ / wOBA+ — relativized to live league baselines. When a
        # per-tier baseline map is provided AND the row carries team_id
        # (so we can identify the player's tier), normalize against THAT
        # tier's baseline so 120 means "20% above this player's actual
        # competitive environment" — cross-config and cross-tier
        # comparable. Falls back to the global `baselines` argument if
        # the per-tier lookup misses.
        scoped = baselines
        if baselines_by_league and team_league_map:
            tid = b.get("team_id")
            if tid is not None:
                lg_name = team_league_map.get(int(tid), "")
                tier_baselines = baselines_by_league.get(lg_name)
                if tier_baselines and (tier_baselines.get("ops") or 0):
                    scoped = tier_baselines
        league_ops  = scoped.get("ops")  or 0
        league_woba = scoped.get("woba") or 0
        b["ops_plus"]  = (b["ops"]  / league_ops  * 100.0) if league_ops  else 100.0
        b["woba_plus"] = (b["woba"] / league_woba * 100.0) if league_woba else 100.0
        # Provenance — surface which baseline the "+" stats are scoped to.
        # Empty string = global (single-league config); otherwise the
        # tier/league name (e.g. "Galactic", "Association"). Templates
        # render this near the stat so readers know the comparison group.
        scope = scoped.get("league", "")
        b["ops_plus_scope"]  = scope
        b["woba_plus_scope"] = scope

        # wRC+ — park-adjusted, FanGraphs-style:
        #   wRC+ = ((wOBA − lg_wOBA) / wOBA_scale + lg_R/PA)
        #          / (lg_R/PA × PF) × 100
        # where PF is the player's effective park factor (half home / half
        # road approximation). 100 = league average AT THAT PARK; >100 =
        # better than the league after stripping park bias. The wOBA scale is
        # O27-native: the OBP-scale factor derive_linear_weights() already fits
        # (league_obp / raw-wRAA-per-PA). It is ~0.86 in O27, NOT MLB's 1.20 —
        # O27's run environment (league wOBA ~0.49) is nothing like MLB's ~0.32,
        # so dividing by 1.20 mis-converted wOBA points to runs. Same value
        # feeds VORP below so wRC+ and bVORP share one scale.
        woba_scale = _linear_weights().get("woba_scale") or 1.20
        tid_b = b.get("team_id")
        pf_b  = (park_map.get(int(tid_b)) if tid_b is not None and park_map else None) or 1.0
        lg_rpa = scoped.get("runs_per_pa") or baselines.get("runs_per_pa") or 0.0
        if lg_rpa > 0 and pf_b > 0:
            wrc_per_pa = (b["woba"] - league_woba) / woba_scale + lg_rpa
            b["wrc_plus"] = (wrc_per_pa / (lg_rpa * pf_b)) * 100.0
        else:
            b["wrc_plus"] = 100.0
        b["park_factor"] = pf_b

        # bVORP — value over replacement, in runs.
        # (wOBA - replacement_wOBA) × PA / wOBA_scale ≈ runs above replacement.
        # wOBA_scale is the O27-native factor bound above (≈0.86), not MLB's 1.20.
        # Runs-per-win (rpw, applied downstream) is empirically validated against
        # actual team W-L vs run differential; replacement stays at 0.85×league.
        repl_woba = baselines.get("replacement_woba") or 0
        b["vorp"] = ((b["woba"] - repl_woba) * pa / woba_scale) if (pa and league_woba) else 0.0

        # --- Defensive value ---
        rpw = baselines.get("runs_per_win") or 10.0
        pos = str(b.get("position") or "")
        games = b.get("g") or 0

        # Scout-grade DRS — a RATING-derived defensive projection. Retained as
        # its own column (`drs` / `pos_def`); it can't see range (same blind spot
        # as FldPct), so it feeds WAR only for fielders without a reliable event
        # sample. DRS = (pos_def − 0.5) × 2 × (G/162) × position_drs_range.
        pos_def = _position_defense_for_row(b)
        b["pos_def"] = pos_def
        drs_range = _POSITION_DRS_RANGE.get(pos, 4.0)
        b["drs"] = (pos_def - 0.5) * 2.0 * (games / 162.0) * drs_range if games else 0.0

        # WAR's defensive input: event-based, regressed Field Run Value — the
        # SAME number build_fielding_value() shows on the fielding/Savant surface
        # (reconciled by the stat-invariant suite). Established fielders use it;
        # small-sample fielders fall back to the scout DRS projection. `def_runs`
        # is the defensive runs that actually flow into WAR; `def_runs_source`
        # records which estimate was used.
        pid = b.get("player_id")
        fld_runs_map = baselines.get("fielding_runs") or {}
        fld_ch_map   = baselines.get("fielding_chances") or {}
        if pid is not None and pid in fld_runs_map \
                and fld_ch_map.get(pid, 0) >= _WAR_FIELDING_MIN_CHANCES:
            b["def_runs"] = fld_runs_map[pid]
            b["def_runs_source"] = "field"      # event-based OAA → regressed FRV
        else:
            b["def_runs"] = b["drs"]
            b["def_runs_source"] = "scout"      # rating-derived projection
        b["dwar"] = b["def_runs"] / rpw if rpw else 0.0

        # Baserunning runs → WAR. O27-native BSR (RE-derived run values), the
        # SAME figure build_baserunning_value() shows on the surface. Un-regressed
        # (it's already a centered, small run value); low-sample runners net ~0.
        bsr_runs = (baselines.get("bsr_runs") or {}).get(pid, 0.0) if pid is not None else 0.0
        b["bsr_runs"] = bsr_runs
        b["bwar_base"] = bsr_runs / rpw if rpw else 0.0

        # bWAR — total batter value = batting + defense + baserunning WAR.
        bwar_off = b["vorp"] / rpw if rpw else 0.0
        b["war_off"] = bwar_off
        b["war"] = bwar_off + b["dwar"] + b["bwar_base"]

        # --- Per-fielder counting stats ---
        # PO/E come straight off the row; chances and fielding% derive from
        # them. fld_pct is None when the player has zero fielding chances
        # (templates render it as "—").
        po_v = b.get("po") or 0
        e_v  = b.get("e")  or 0
        b["po"]      = po_v
        b["e"]       = e_v
        b["chances"] = po_v + e_v
        b["fld_pct"] = (po_v / (po_v + e_v)) if (po_v + e_v) > 0 else None

        # --- XO Crossover (z-anchored to MLB mean+sd) ---
        # See o27v2/analytics/crossover.py. Tier-scoped if available.
        scoped_xo_b = scoped
        if baselines_by_league and team_league_map:
            tid_xo_b = b.get("team_id")
            if tid_xo_b is not None:
                lg_name_xo_b = team_league_map.get(int(tid_xo_b), "")
                tier_b_xo_b = baselines_by_league.get(lg_name_xo_b) or {}
                if tier_b_xo_b.get("xo_ops_sd") is not None:
                    scoped_xo_b = tier_b_xo_b
        from o27v2.analytics.crossover import to_xo, XO_BATTER_STATS
        b_xo: dict[str, float] = {}
        for stat in XO_BATTER_STATS:
            mean = scoped_xo_b.get(f"xo_{stat}_mean") or 0.0
            sd   = scoped_xo_b.get(f"xo_{stat}_sd")   or 0.0
            # The AVG crossover must anchor on traditional batting average
            # (H/AB = bavg), the true 1:1 analog to MLB AVG and the same
            # quantity the league baseline uses (see _compute_xo_league_
            # baselines: avg_vals = h/ab). b["avg"] is O27's headline PAVG
            # (H/PA) — a different denominator — so feeding it here would
            # z-score a plate average against a batting-average distribution.
            native = (b.get("bavg") if stat == "avg" else b.get(stat)) or 0.0
            b_xo[stat] = to_xo(stat, native, mean, sd)
        b["xo"] = b_xo


_LINEAR_WEIGHTS_CACHE: dict | None = None


def _linear_weights() -> dict:
    """Lazy cache for `derive_linear_weights()` — one DB walk per process.

    Recomputed only on `invalidate_linear_weights()` (called after any
    sim that adds games). The output drives both the wOBA weights in
    `_aggregate_batter_rows` and the Game Score coefficients in
    `_pitcher_game_score`, so consumers see consistent league-derived
    constants.
    """
    global _LINEAR_WEIGHTS_CACHE
    if _LINEAR_WEIGHTS_CACHE is None:
        from o27v2.analytics.linear_weights import derive_linear_weights
        _LINEAR_WEIGHTS_CACHE = derive_linear_weights()
    return _LINEAR_WEIGHTS_CACHE


def invalidate_linear_weights() -> None:
    """Drop the cached linear-weights table — call after sim writes."""
    global _LINEAR_WEIGHTS_CACHE
    _LINEAR_WEIGHTS_CACHE = None


def _pitcher_game_score(
    outs: float, k: float, h: float, er: float, uer: float,
    bb: float, hr: float, fo: float,
) -> float:
    """Per-appearance Game Score for an O27 pitcher row.

    Coefficients are O27-empirical: each penalty/bonus equals the event's
    average run-prevention value (derived from the RE matrix in
    `linear_weights.derive_linear_weights`), scaled at 1 GSc point ≈ 0.5
    runs (MLB convention preserved). The base constant is auto-tuned so
    league-mean starter GSc ≈ 50 in this run environment.

    Result is clamped to [0, 100]. The HR penalty is the *additional*
    cost beyond a generic non-HR hit, since `H` already absorbs the
    average-hit penalty.
    """
    c = _linear_weights()["gsc_coeffs"]
    score = (
        c["base"]
        + c["out"]         * outs
        + c["K_over_out"]  * k
        + c["FO_over_out"] * fo
        - c["H"]           * h
        - c["HR_over_H"]   * hr
        - c["BB"]          * bb
        - c["ER"]          * er
        - c["UER"]         * uer
    )
    if score < 0:
        return 0.0
    if score > 100:
        return 100.0
    return float(score)


# xRA seeded linear-weights coefficients. Non-negative — every event
# contributes ≥ 0 expected runs allowed. Outs and Ks contribute zero.
# v2: separate weights per hit type (Tango linear weights, lightly
# rounded). Doubles and triples aren't persisted at the pitcher row
# level, so per-pitcher non-HR hits are apportioned by the league
# share of 1B/2B/3B among non-HR hits (computed once per render in
# `_league_werra_consts`). xra_norm still anchors league xRA to league
# wERA, so introducing the 2B/3B uplift doesn't drift the league mean.
_XRA_W_HR    = 1.40
_XRA_W_1B    = 0.45
_XRA_W_2B    = 0.78
_XRA_W_3B    = 1.05
_XRA_W_HIT   = _XRA_W_1B   # back-compat alias if anything else imports it
_XRA_W_BB    = 0.32
_XRA_W_HBP   = 0.32


def _xra_run_values(hr, h, singles, doubles, triples, bb, hbp, per_non_hr_weight):
    """Per-event xRA run-value sum for a pitcher (before ×27/outs and xra_norm).

    Uses the ACTUAL allowed hit-type breakdown when it's present and consistent
    with the hit total, else the league blended non-HR weight. Shared by the
    league `xra_norm` fit (_league_werra_consts) and the per-pitcher xRA
    (_aggregate_pitcher_rows) so the two agree exactly — this is what keeps
    outs-weighted league xRA anchored to league RA/27 (invariant 8)."""
    non_hr_hits = max(0, (h or 0) - (hr or 0))
    bd = (singles or 0) + (doubles or 0) + (triples or 0)
    if bd > 0 and bd <= non_hr_hits + 2:
        hit_rv = (_XRA_W_1B * (singles or 0)
                  + _XRA_W_2B * (doubles or 0)
                  + _XRA_W_3B * (triples or 0))
    else:
        hit_rv = per_non_hr_weight * non_hr_hits
    return (_XRA_W_HR * (hr or 0) + hit_rv
            + _XRA_W_BB * (bb or 0) + _XRA_W_HBP * (hbp or 0))

# wERA small-sample regularizer. The raw `weighted_er × 27 / outs` rate
# blows up for short outings — a closer who gives up one arc-3 ER in 3
# outs extrapolates to a ~10 wERA. We shrink each pitcher's weighted-ER
# rate toward the league mean with a prior worth one arc (9 outs) of
# league-average ball, so partial outings regress to the mean instead of
# exploding. A league-rate pitcher returns exactly league wERA at any
# out-count, so the league anchor (and wERA+ = 100) is preserved.
_WERA_PRIOR_OUTS = 9.0

# FOP steepness — the exponent on the (DIPS-ERA / league-ERA) ratio
# inside the logistic squash. ~2.2 gives a wide, readable spread: a pitcher at
# half the league DIPS-ERA scores ~82, double scores ~18, league-average
# scores exactly 50.
_FOP_STEEPNESS = 2.2


def _league_werra_consts() -> tuple[float, float, float, float, float, float]:
    """Refit (C_w, xra_norm, league_outs_per_g, share_1b, share_2b, share_3b)
    per call.

    - C_w anchors league wERA to league raw ER per 27 outs so wERA reads
      on the same scale as the old ERA: a pitcher whose ER are spread
      proportionally to the league sees wERA ≈ raw-ER/27, while late-arc
      damage pulls the metric up and early-arc damage pulls it down.
    - xra_norm is a multiplicative scaler: per-pitcher raw_xra (sum of
      seeded run values divided by outs * 27) is multiplied by this so
      league xRA == league wERA. Multiplicative anchor (vs. an additive
      constant) keeps every pitcher's xRA ≥ 0 — no more `xFIP -8.81`
      blow-ups in small samples.
    - league_outs_per_g feeds OS+ (league-relative outs share).
    - share_1b/2b/3b are the league shares of singles/doubles/triples
      within non-HR hits, sourced from game_batter_stats. xRA v2 uses
      these to apportion each pitcher's non-HR hits across hit types
      (the pitcher table doesn't break hits-allowed down by type).
      Defaults to MLB-ish 0.85 / 0.12 / 0.03 on an empty DB.

    Falls back to neutral constants on an empty DB.
    """
    row = db.fetchone(
        f"""SELECT COALESCE(SUM(hr_allowed),0)        AS hr,
                   COALESCE(SUM(hits_allowed),0)      AS h,
                   COALESCE(SUM(singles_allowed),0)   AS s,
                   COALESCE(SUM(doubles_allowed),0)   AS d2,
                   COALESCE(SUM(triples_allowed),0)   AS t3,
                   COALESCE(SUM(bb),0)                AS bb,
                   COALESCE(SUM(hbp_allowed),0)       AS hbp,
                   COALESCE(SUM(k),0)                 AS k,
                   COALESCE(SUM(fo_induced),0)        AS fo,
                   COALESCE(SUM(runs_allowed),0)      AS ra,
                   COALESCE(SUM(outs_recorded),0)     AS outs,
                   COUNT(*)                           AS g
            FROM {_REG_PSTATS_DEDUP_SQL} ps
            JOIN games gm ON gm.id = ps.game_id WHERE gm.played = 1"""
    ) or {}
    outs = row.get("outs") or 0
    g    = row.get("g")    or 0
    # MLB-ish defaults for the 1B/2B/3B shares; only used on an empty DB
    # or when the batter aggregate yields zero non-HR hits.
    _DEFAULT_SHARES = (0.85, 0.12, 0.03)
    if not outs:
        return (1.0, 1.0, 5.0, *_DEFAULT_SHARES)

    # League hit-type shares within non-HR hits (batter side) — the per-pitcher
    # xRA fallback weight when a pitcher has no allowed-hit-type breakdown.
    bat_row = db.fetchone(
        """SELECT COALESCE(SUM(hits),0)    AS h,
                  COALESCE(SUM(doubles),0) AS d2,
                  COALESCE(SUM(triples),0) AS d3,
                  COALESCE(SUM(hr),0)      AS hr
           FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0)"""
    ) or {}
    bat_non_hr = max(0, (bat_row.get("h") or 0) - (bat_row.get("hr") or 0))
    if bat_non_hr > 0:
        share_2b = (bat_row.get("d2") or 0) / bat_non_hr
        share_3b = (bat_row.get("d3") or 0) / bat_non_hr
        share_1b = max(0.0, 1.0 - share_2b - share_3b)
    else:
        share_1b, share_2b, share_3b = _DEFAULT_SHARES

    per_non_hr_weight = (
        _XRA_W_1B * share_1b + _XRA_W_2B * share_2b + _XRA_W_3B * share_3b
    )
    # wERA RETIRED: anchor xRA to the realized run environment — league RA per
    # 27 outs (ALL runs allowed; xRA estimates total runs allowed), no more
    # arc-weighted ER / C_w. Fit xra_norm by summing each pitcher's xRA
    # run-values through the SAME _xra_run_values branch the per-pitcher metric
    # uses, so outs-weighted league xRA reconciles to league RA/27 exactly
    # (no all-actual-vs-blended drift):
    #   Σ(xra_p·outs_p) = xra_norm·27·Σ(run_values_p)  ==  RA·27
    #   ⇒ xra_norm = total_RA / Σ(run_values_p).
    rv_sum = 0.0
    for pr in (db.fetchall(
            f"""SELECT COALESCE(SUM(outs_recorded),0)   AS outs,
                       COALESCE(SUM(hr_allowed),0)      AS hr,
                       COALESCE(SUM(hits_allowed),0)    AS h,
                       COALESCE(SUM(singles_allowed),0) AS s,
                       COALESCE(SUM(doubles_allowed),0) AS d,
                       COALESCE(SUM(triples_allowed),0) AS t,
                       COALESCE(SUM(bb),0)              AS bb,
                       COALESCE(SUM(hbp_allowed),0)     AS hbp
                FROM {_REG_PSTATS_DEDUP_SQL} ps
                JOIN games gm ON gm.id = ps.game_id WHERE gm.played = 1
                GROUP BY ps.player_id""") or []):
        if not (pr["outs"] or 0):
            continue
        rv_sum += _xra_run_values(pr["hr"], pr["h"], pr["s"], pr["d"], pr["t"],
                                  pr["bb"], pr["hbp"], per_non_hr_weight)
    xra_norm = ((row["ra"] or 0) / rv_sum) if rv_sum > 0 else 1.0
    league_outs_per_g = (outs / g) if g else 5.0
    return 1.0, xra_norm, league_outs_per_g, share_1b, share_2b, share_3b


def _league_fip_constant() -> float:
    """League FIP constant so that league FIP == league ERA.

    FIP is the classic DIPS estimator built only from the three true
    outcomes a pitcher controls (HR, BB+HBP, K) plus innings — none of
    which need the per-PA event log, so it survives fast-sim (`detail
    ="lite"`) seasons that skip `game_pa_log`. IP is outs/3; a complete
    27-out frame == 9 IP, so the per-9 ERA scale and this constant line up
    with the existing `era`/`k9`/`whip` columns.

    Falls back to an MLB-ish 3.10 on an empty DB.
    """
    row = db.fetchone(
        f"""SELECT COALESCE(SUM(hr_allowed),0)    AS hr,
                   COALESCE(SUM(bb),0)            AS bb,
                   COALESCE(SUM(hbp_allowed),0)   AS hbp,
                   COALESCE(SUM(k),0)             AS k,
                   COALESCE(SUM(er),0)            AS er,
                   COALESCE(SUM(outs_recorded),0) AS outs
            FROM {_REG_PSTATS_DEDUP_SQL} ps"""
    ) or {}
    outs = row.get("outs") or 0
    if not outs:
        return 3.10
    ip = outs / 3.0
    lg_era = (row.get("er") or 0) * 9.0 / ip
    lg_raw = (
        13.0 * (row.get("hr") or 0)
        + 3.0 * ((row.get("bb") or 0) + (row.get("hbp") or 0))
        - 2.0 * (row.get("k") or 0)
    ) / ip
    return lg_era - lg_raw


def _league_dips_constant() -> float:
    """League constant for the FO-inclusive DIPS-ERA that feeds FOP.

    Identical in spirit to `_league_fip_constant` but folds O27 foul-outs
    into the strikeout term (O27 K% counts foul-outs as Ks, so the
    fielding-independent line should credit them too). Chosen so league
    DIPS-ERA == league ERA, which makes league-average pitching map to
    exactly FOP 50. Like FIP it needs no per-PA log, so it survives
    fast-sim archives. Falls back to an MLB-ish 3.10 on an empty DB.
    """
    row = db.fetchone(
        f"""SELECT COALESCE(SUM(hr_allowed),0)    AS hr,
                   COALESCE(SUM(bb),0)            AS bb,
                   COALESCE(SUM(hbp_allowed),0)   AS hbp,
                   COALESCE(SUM(k),0)             AS k,
                   COALESCE(SUM(fo_induced),0)    AS fo,
                   COALESCE(SUM(er),0)            AS er,
                   COALESCE(SUM(outs_recorded),0) AS outs
            FROM {_REG_PSTATS_DEDUP_SQL} ps"""
    ) or {}
    outs = row.get("outs") or 0
    if not outs:
        return 3.10
    ip = outs / 3.0
    lg_era = (row.get("er") or 0) * 9.0 / ip
    lg_raw = (
        13.0 * (row.get("hr") or 0)
        + 3.0 * ((row.get("bb") or 0) + (row.get("hbp") or 0))
        - 2.0 * ((row.get("k") or 0) + (row.get("fo") or 0))
    ) / ip
    return lg_era - lg_raw


def _pitcher_fop(
    outs: float, k: float, fo: float, bb: float, hbp: float, hr: float,
    league_era: float, dips_const: float,
) -> float:
    """Per-appearance / season FOP — the DIPS sibling of Game Score.

    FOP = Fielding-Omitted Pitching: a fielding-independent pitching
    index on a fixed 0–100 scale (50 = league average, higher = better).
    Built only from the true outcomes a pitcher controls (HR, BB+HBP,
    K+FO) so — unlike Game Score — defense and BABIP luck never touch it,
    and unlike FIP it is bounded, so a dominant 2-out cameo caps near 100
    instead of extrapolating off the chart. The "O" nods to O27's native
    foul-outs, which FOP folds into the strikeout term. The 0–100 squash
    is a logistic on the log of (DIPS-ERA / league-ERA): a pitcher at half
    the league DIPS-ERA scores ~82, league-average exactly 50, double ~18.

    Single-sourced so the season aggregator and the box-score game log
    produce identical values from the same inputs.
    """
    ip = outs / 3.0
    if ip <= 0 or league_era <= 0:
        return 50.0
    dips_era = (
        13.0 * hr + 3.0 * (bb + hbp) - 2.0 * (k + fo)
    ) / ip + dips_const
    if dips_era <= 0:
        return 100.0  # zero (or negative) expected runs — can't do better
    val = 100.0 / (1.0 + (dips_era / league_era) ** _FOP_STEEPNESS)
    return max(0.0, min(100.0, val))


def _league_baselines(league: str | None = None) -> dict[str, float]:
    """Request-cached wrapper around _league_baselines_compute (keyed by the
    league/tier filter). The Scores and Leaders pages relativize many rows
    against the same baseline, so this collapses the repeated full-table
    aggregations to one per league scope per request."""
    return _req_cache(f"baselines:{league or ''}",
                      lambda: _league_baselines_compute(league))


def _league_baselines_compute(league: str | None = None) -> dict[str, float]:
    """Compute league baselines for OPS+/ERA+/wOBA+/WAR/VORP relativization.

    Refit every render cycle so the baselines track wherever the live league
    has actually settled — same pattern as the FIP constant. Falls back to
    sensible defaults if no games have been played yet.

    `league` (optional): when provided, restrict baselines to teams whose
    `teams.league` column matches. Used by `_league_baselines_by_league`
    below to compute per-tier baselines so OPS+/wOBA+ are normalized within
    the offensive context a player ACTUALLY played in (cross-tier and
    cross-config comparability). Pass None to get the all-teams baseline.

    Returns:
      obp, slg, ops, woba         — league-average rate stats
      era, ra27                   — league-average pitching
      replacement_woba            — ~85% of league wOBA (replacement hitter)
      replacement_era             — ~120% of league ERA (replacement pitcher)
      runs_per_win                — Pythagorean-derived; ~18 for O27 vs ~10 MLB
      total_pa, total_outs        — for sample-size sanity in callers
      league                      — the league/tier name this baseline scopes
                                    ("" for the global all-teams baseline)
    """
    # Optional tier filter — joins through the teams table on team_id.
    if league is None:
        bat_where  = ""
        pit_where  = ""
        bat_params = ()
        pit_params = ()
    else:
        bat_where  = " WHERE team_id IN (SELECT id FROM teams WHERE league = ?)"
        pit_where  = " WHERE ps.team_id IN (SELECT id FROM teams WHERE league = ?)"
        bat_params = (league,)
        pit_params = (league,)

    bat = db.fetchone(
        f"""SELECT COALESCE(SUM(pa),0)  AS pa,
                   COALESCE(SUM(ab),0)  AS ab,
                   COALESCE(SUM(hits),0) AS h,
                   COALESCE(SUM(doubles),0) AS d2,
                   COALESCE(SUM(triples),0) AS d3,
                   COALESCE(SUM(hr),0)   AS hr,
                   COALESCE(SUM(bb),0)   AS bb,
                   COALESCE(SUM(hbp),0)  AS hbp,
                   COALESCE(SUM(stay_hits),0) AS stay_hits,
                   COALESCE(SUM(c2_strand_out),0) AS c2_strand_out,
                   COALESCE(SUM(runs),0) AS r
             FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0){bat_where}""",
        bat_params,
    ) or {}
    pit = db.fetchone(
        f"""SELECT COALESCE(SUM(er),0)            AS er,
                   COALESCE(SUM(runs_allowed),0)  AS r,
                   COALESCE(SUM(outs_recorded),0) AS outs,
                   COALESCE(SUM(batters_faced),0) AS bf,
                   COALESCE(SUM(hits_allowed),0)  AS h,
                   COALESCE(SUM(bb),0)            AS bb,
                   COALESCE(SUM(k),0)             AS k,
                   COALESCE(SUM(hr_allowed),0)    AS hr,
                   COALESCE(SUM(fo_induced),0)    AS fo,
                   COALESCE(SUM(unearned_runs),0) AS uer,
                   COALESCE(SUM(er_arc1),0)       AS era1,
                   COALESCE(SUM(er_arc2),0)       AS era2,
                   COALESCE(SUM(er_arc3),0)       AS era3,
                   COALESCE(SUM(k_arc1),0)        AS ka1,
                   COALESCE(SUM(k_arc3),0)        AS ka3,
                   COALESCE(SUM(fo_arc1),0)       AS foa1,
                   COALESCE(SUM(fo_arc3),0)       AS foa3,
                   COALESCE(SUM(bf_arc1),0)       AS bfa1,
                   COALESCE(SUM(bf_arc3),0)       AS bfa3,
                   COUNT(*)                       AS g
              FROM {_REG_PSTATS_DEDUP_SQL} ps{pit_where}""",
        pit_params,
    ) or {}

    out: dict[str, float] = {
        "obp": 0.330, "slg": 0.420, "ops": 0.750, "era": 5.00, "ra27": 5.00,
        "woba": 0.330, "replacement_woba": 0.280, "replacement_era": 6.00,
        "runs_per_win": 10.0,
        "total_pa": 0.0, "total_outs": 0.0,
        # New league-level baselines for the wERA / xRA / GSc+ stack.
        "league_werra": 5.00, "league_xra": 5.00, "gsc_avg": 50.0,
        # Stdev of per-pitcher Game Score averages (qualifiers only). Drives
        # the z-score-based GSc Index so a 130 means the same "+2 stdev"
        # regardless of league size.
        "gsc_std": 10.0,
        # League runs-per-PA — wRC+ numerator anchor (FanGraphs convention).
        "runs_per_pa": 0.15,
        # Provenance — which tier this baseline reflects. "" means global
        # (all-teams) baseline; otherwise the tier/league name. Templates
        # surface this so wOBA+ / OPS+ readers know what they're normalized
        # against.
        "league": (league or ""),
    }

    pa = bat.get("pa", 0) or 0
    ab = bat.get("ab", 0) or 0
    h  = bat.get("h", 0)  or 0
    d2 = bat.get("d2", 0) or 0
    d3 = bat.get("d3", 0) or 0
    hr = bat.get("hr", 0) or 0
    bb = bat.get("bb", 0) or 0
    hbp= bat.get("hbp", 0) or 0
    if pa and ab:
        # PA-denominated rate stats (O27 semantic — see _aggregate_batter_rows).
        singles = h - d2 - d3 - hr
        tb      = singles + 2 * d2 + 3 * d3 + 4 * hr
        out["obp"] = (h + bb + hbp) / pa
        out["slg"] = tb / pa
        out["ops"] = out["obp"] + out["slg"]
        # League wOBA — the wRC+ centering point. Uses the SAME O27-native
        # weights the per-player aggregator uses (derive_linear_weights), so this
        # baseline equals the PA-weighted mean of player wOBAs and wRC+ centers at
        # 100. Previously it hardcoded MLB weights (0.72/0.95/1.30/...), which ran
        # ~5% high and pulled wRC+ down to ~91. Since the 2C rework, 2C hits are
        # real hits of their type already in d2/d3/h, so no stay split.
        # PA-denominated (NOT AB+BB+HBP) — O27 semantic.
        _ww = _linear_weights().get("woba_weights") or {}
        if _ww:
            woba_num = (
                _ww.get("BB", 0.72) * bb + _ww.get("HBP", 0.74) * hbp +
                _ww.get("1B", 0.95) * singles + _ww.get("2B", 1.30) * d2 +
                _ww.get("3B", 1.70) * d3 + _ww.get("HR", 2.05) * hr
            )
            # Runner-out penalty for 2C ABs that ended in an out (see aggregator).
            woba_num -= _ww.get("1B", 0.95) * (bat.get("c2_strand_out", 0) or 0)
        else:
            # No fitted weights (empty DB) — fall back to MLB linear weights.
            woba_num = 0.72 * bb + 0.74 * hbp + 0.95 * singles + 1.30 * d2 + 1.70 * d3 + 2.05 * hr
        out["woba"] = (woba_num / pa) if pa else 0.0
        # Replacement hitter sits ~85% of league wOBA — same convention
        # FanGraphs uses, and it's an easy mental anchor for users.
        out["replacement_woba"] = out["woba"] * 0.85
        out["total_pa"] = float(pa)
        # League runs per PA — wRC+ anchor. Runs scored by batters from
        # this scope, divided by PAs. Used in: wRC+ = ((wOBA − lg_wOBA)/scale + lg_R/PA) / (lg_R/PA × PF) × 100.
        bat_r = bat.get("r", 0) or 0
        out["runs_per_pa"] = (bat_r / pa) if pa else 0.0

    pit_outs = pit.get("outs", 0) or 0
    if pit_outs:
        out["era"]  = (pit.get("er", 0) or 0) * 27.0 / pit_outs
        out["ra27"] = (pit.get("r", 0)  or 0) * 27.0 / pit_outs
        # Replacement pitcher allows ~20% more runs than league average.
        out["replacement_era"] = out["era"] * 1.20
        out["total_outs"] = float(pit_outs)

        # xRA (the run-prevention headline since wERA retired) is anchored to
        # the realized run environment — league RA per 27 outs (all runs) — by
        # xra_norm in _league_werra_consts(). Surface it as a baseline so the
        # aggregator reads it without re-fitting. league_werra is kept as a
        # legacy alias (= league_xra) for any plumbing still referencing it.
        out["league_xra"]   = out["ra27"]
        out["league_werra"] = out["league_xra"]

        # League arc-1 vs arc-3 K% (incl foul-outs) — used as the zero-point
        # for drift-corrected Decay. In O27 the 27-out single inning cycles
        # to weaker hitters, so league arc-3 K% is structurally higher than
        # arc-1 K% (~3-4 pp) regardless of pitcher fatigue. The drift is
        # this delta; subtracting it from raw Decay isolates the
        # fatigue-driven signal from the lineup-cycling signal.
        bfa1 = pit.get("bfa1") or 0
        bfa3 = pit.get("bfa3") or 0
        if bfa1 > 0 and bfa3 > 0:
            la1 = ((pit.get("ka1") or 0) + (pit.get("foa1") or 0)) / bfa1
            la3 = ((pit.get("ka3") or 0) + (pit.get("foa3") or 0)) / bfa3
            out["league_arc1_k_pct"] = la1
            out["league_arc3_k_pct"] = la3
            # Stored in percentage POINTS (×100) to match the units Decay
            # reports — keeps the subtraction unit-clean downstream.
            out["league_decay_drift"] = (la1 - la3) * 100.0
        else:
            out["league_arc1_k_pct"] = 0.0
            out["league_arc3_k_pct"] = 0.0
            out["league_decay_drift"] = 0.0

        # League-average per-appearance Game Score, computed from
        # per-game means (linear in counts so this matches mean(GSc) for
        # un-clamped outings).
        g = pit.get("g") or 0
        if g:
            out["gsc_avg"] = _pitcher_game_score(
                pit_outs / g,
                (pit.get("k") or 0)  / g,
                (pit.get("h") or 0)  / g,
                (pit.get("er") or 0) / g,
                (pit.get("uer") or 0) / g,
                (pit.get("bb") or 0) / g,
                (pit.get("hr") or 0) / g,
                (pit.get("fo") or 0) / g,
            )

        # Stdev of per-pitcher GSc averages — used by the GSc Index
        # (z-score-based "+ index" that's cross-league-size comparable
        # in spread, not just mean). Restrict to pitchers who recorded
        # at least one game's worth of outs (≥ 9) so single-batter cameos
        # don't blow up the distribution.
        per_pitcher = db.fetchall(
            f"""SELECT ps.player_id,
                       COUNT(*) AS g,
                       SUM(ps.outs_recorded) AS outs,
                       SUM(ps.k)             AS k,
                       SUM(ps.hits_allowed)  AS h,
                       SUM(ps.er)            AS er,
                       SUM(ps.unearned_runs) AS uer,
                       SUM(ps.bb)            AS bb,
                       SUM(ps.hr_allowed)    AS hr,
                       SUM(ps.fo_induced)    AS fo
                FROM {_REG_PSTATS_DEDUP_SQL} ps{pit_where}
                GROUP BY ps.player_id
                HAVING SUM(ps.outs_recorded) >= 9""",
            pit_params,
        )
        gsc_values: list[float] = []
        for pp in per_pitcher:
            pg = pp.get("g") or 0
            if pg <= 0:
                continue
            gsc_values.append(_pitcher_game_score(
                (pp.get("outs") or 0) / pg,
                (pp.get("k")    or 0) / pg,
                (pp.get("h")    or 0) / pg,
                (pp.get("er")   or 0) / pg,
                (pp.get("uer")  or 0) / pg,
                (pp.get("bb")   or 0) / pg,
                (pp.get("hr")   or 0) / pg,
                (pp.get("fo")   or 0) / pg,
            ))
        if len(gsc_values) >= 2:
            mean = sum(gsc_values) / len(gsc_values)
            var  = sum((v - mean) ** 2 for v in gsc_values) / len(gsc_values)
            out["gsc_std"] = max(1.0, var ** 0.5)

    # Runs-per-win for WAR. Pythagorean-flavored heuristic computed
    # from the league's actual r_per_game on each render, so it auto-
    # adapts to whatever run environment the current config produces.
    # In MLB (~9 R/G total) it lands ~10; O27 currently runs much higher
    # and the formula scales with sqrt(R/G/4) * 3.5 + 9 (min 8).
    if pit_outs:
        # Total runs across all teams over all games / games-played.
        games_played = db.fetchone("SELECT COUNT(*) AS n FROM games WHERE played=1")["n"] or 0
        if games_played > 0:
            r_per_game = ((pit.get("r", 0) or 0) * 2.0) / games_played   # both teams
            out["runs_per_win"] = max(8.0, 9.0 + (r_per_game / 4.0) ** 0.5 * 3.5)

    # ------------------------------------------------------------------
    # XO Crossover league anchors (mean AND population sd per stat).
    # These feed crossover.to_xo(stat, value, league_mean, league_sd)
    # at row-aggregator time. Both keys exist for every XO-tracked stat:
    #   out["<stat>"]    = league mean
    #   out["<stat>_sd"] = league population sd
    # If sd cannot be computed (no qualifying players), defaults to 0.0
    # and to_xo() falls through to native value.
    # ------------------------------------------------------------------
    out.update(_compute_xo_league_baselines(bat_where, bat_params, pit_where, pit_params))

    # --- Defensive input to WAR: regressed Field Run Value, per player ---------
    # The SAME build_fielding_value() the fielding/Savant surfaces display, so
    # WAR's defensive component and the displayed Field Runs can never diverge
    # (enforced by tests/test_stat_invariants.py). min_chances=1 so every fielder
    # with data is present; the WAR block applies its own qualification gate and
    # falls back to scout-grade DRS for small-sample fielders. Local import keeps
    # the analytics package out of app.py's module-load cycle.
    from o27v2.analytics.expanded import build_fielding_value as _bfv
    if league is None:
        _fld_team_ids = None
    else:
        _fld_team_ids = [r["id"] for r in
                         db.fetchall("SELECT id FROM teams WHERE league = ?", (league,))]
    try:
        _fld = _bfv(min_chances=1, team_ids=_fld_team_ids)["leaders"]
        out["fielding_runs"]    = {f["player_id"]: f["frv"] for f in _fld}
        out["fielding_chances"] = {f["player_id"]: f["chances"] for f in _fld}
    except Exception:
        out["fielding_runs"]    = {}
        out["fielding_chances"] = {}

    # --- Baserunning input to WAR: O27-native BSR, per player ------------------
    # Same build_baserunning_value() the fielding/Savant surface displays. BSR is
    # already a centered, small run value (its run constants are RE-derived from
    # O27's own run environment, so the noisy extra-base term self-zeroes); it
    # flows into WAR un-regressed, matching how real WAR treats BsR. min_op=1 so
    # every baserunner is present (low-opportunity players net ~0 anyway).
    from o27v2.analytics.expanded import build_baserunning_value as _bbv
    try:
        _bsr = _bbv(min_op=1, team_ids=_fld_team_ids)["leaders"]
        out["bsr_runs"] = {b["player_id"]: b["bsr"] for b in _bsr}
    except Exception:
        out["bsr_runs"] = {}

    return out


def _compute_xo_league_baselines(
    bat_where: str, bat_params: tuple,
    pit_where: str, pit_params: tuple,
) -> dict[str, float]:
    """Compute XO league means + population SDs for every XO-tracked stat.

    The means here are MEAN-OF-PER-PLAYER-RATE (qualified players only),
    which is the right notion for "league average player" — distinct from
    the league-wide pooled rate (SUM(num)/SUM(den)) that drives OPS+ /
    wOBA+ in the existing baselines. We keep them under dedicated keys
    `xo_<stat>_mean` and `xo_<stat>_sd` so neither layer steps on the
    other. SDs come from the per-player distribution over qualified
    players (batters ≥ 50 PA, pitchers ≥ 9 outs).

    Returns a flat dict: { "xo_<stat>_mean": float, "xo_<stat>_sd": float, ... }.
    """
    def _mean_sd(values: list[float]) -> tuple[float, float]:
        if not values:
            return 0.0, 0.0
        m = sum(values) / len(values)
        if len(values) < 2:
            return m, 0.0
        var = sum((v - m) ** 2 for v in values) / len(values)
        return m, var ** 0.5

    out: dict[str, float] = {}

    # --- Batter qualifying distribution (per-player rate stats) ---
    # NB: every formula below MUST mirror the per-player computation in
    # _aggregate_batter_rows so the XO z-anchor maps a player's displayed
    # native value against a distribution of the SAME quantity. Drift here
    # silently miscalibrates the crossover (see the AVG/PAVG bug).
    bat_rows = db.fetchall(
        f"""SELECT player_id,
                   SUM(pa)         AS pa,
                   SUM(ab)         AS ab,
                   SUM(hits)       AS h,
                   SUM(doubles)    AS d2,
                   SUM(triples)    AS d3,
                   SUM(hr)         AS hr,
                   SUM(bb)         AS bb,
                   SUM(k)          AS k,
                   SUM(hbp)        AS hbp,
                   COALESCE(SUM(stay_hits),0) AS stay_hits,
                   COALESCE(SUM(c2_strand_out),0) AS c2_strand_out
              FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0){bat_where}
             GROUP BY player_id
            HAVING SUM(pa) >= 50""",
        bat_params,
    )
    ww = _linear_weights()["woba_weights"]
    stay_w = ww.get("STAY", ww["1B"])
    avg_vals: list[float]   = []
    obp_vals: list[float]   = []
    slg_vals: list[float]   = []
    ops_vals: list[float]   = []
    woba_vals: list[float]  = []
    babip_vals: list[float] = []
    for r in bat_rows:
        pa = r["pa"] or 0
        ab = r["ab"] or 0
        h  = r["h"]  or 0
        d2 = r["d2"] or 0
        d3 = r["d3"] or 0
        hr = r["hr"] or 0
        bb = r["bb"] or 0
        k  = r["k"]  or 0
        hbp = r["hbp"] or 0
        stay_h = r["stay_hits"] or 0
        if pa <= 0 or ab <= 0:
            continue
        singles = h - d2 - d3 - hr
        tb      = singles + 2 * d2 + 3 * d3 + 4 * hr
        # AVG = H/AB (batting average), matching the per-player bavg the XO
        # crossover anchors on (NOT the H/PA headline PAVG).
        avg_vals.append(h / ab)
        obp_vals.append((h + bb + hbp) / pa)
        slg_vals.append(tb / pa)
        ops_vals.append((h + bb + hbp) / pa + tb / pa)
        # wOBA uses the same dynamic empirical weights + true-singles/stay
        # split as _aggregate_batter_rows (not fixed MLB weights).
        true_singles = h - d2 - d3 - hr - stay_h
        woba_num = (
            ww["BB"] * bb + ww["HBP"] * hbp + ww["1B"] * true_singles +
            ww["2B"] * d2 + ww["3B"] * d3 + ww["HR"] * hr +
            stay_w * stay_h
        )
        woba_vals.append(woba_num / pa)
        # BABIP excludes strikeouts from the denominator, matching the
        # per-player formula: (H − HR) / (PA − K − BB − HBP − HR).
        bab_den = pa - k - bb - hbp - hr
        if bab_den > 0:
            babip_vals.append((h - hr) / bab_den)

    for stat, vals in (("avg",  avg_vals), ("obp",  obp_vals),
                        ("slg",  slg_vals), ("ops",  ops_vals),
                        ("woba", woba_vals), ("babip", babip_vals)):
        m, sd = _mean_sd(vals)
        out[f"xo_{stat}_mean"] = m
        out[f"xo_{stat}_sd"]   = sd

    # --- Pitcher qualifying distribution (per-player rate stats) ---
    pit_rows = db.fetchall(
        f"""SELECT ps.player_id,
                   SUM(ps.outs_recorded) AS outs,
                   SUM(ps.er)            AS er,
                   SUM(ps.runs_allowed)  AS r,
                   SUM(ps.bb)            AS bb,
                   SUM(ps.k)             AS k,
                   SUM(ps.hits_allowed)  AS h,
                   SUM(ps.hr_allowed)    AS hr,
                   SUM(ps.batters_faced) AS bf,
                   SUM(ps.hbp_allowed)   AS hbp,
                   SUM(ps.doubles_allowed) AS d2,
                   SUM(ps.triples_allowed) AS d3
              FROM {_REG_PSTATS_DEDUP_SQL} ps{pit_where}
             GROUP BY ps.player_id
            HAVING SUM(ps.outs_recorded) >= 9""",
        pit_params,
    )
    era_vals:  list[float] = []
    ra27_vals: list[float] = []
    whip_vals: list[float] = []
    k9_vals:   list[float] = []
    bb9_vals:  list[float] = []
    hr9_vals:  list[float] = []
    oavg_vals: list[float] = []
    oobp_vals: list[float] = []
    oslg_vals: list[float] = []
    oops_vals: list[float] = []
    for r in pit_rows:
        outs = r["outs"] or 0
        ip   = outs / 3.0
        if outs <= 0 or ip <= 0:
            continue
        bf = r["bf"] or 0
        ab_faced = max(0, bf - (r["bb"] or 0) - (r["hbp"] or 0))
        era_vals.append((r["er"] or 0) * 27.0 / outs)
        # RA/27 distribution mirrors the per-player p["ra27"] (all runs).
        ra27_vals.append((r["r"] or 0) * 27.0 / outs)
        whip_vals.append(((r["h"] or 0) + (r["bb"] or 0)) / ip)
        k9_vals.append((r["k"]  or 0) * 9.0 / ip)
        bb9_vals.append((r["bb"] or 0) * 9.0 / ip)
        hr9_vals.append((r["hr"] or 0) * 9.0 / ip)
        if ab_faced > 0:
            oavg_vals.append((r["h"] or 0) / ab_faced)
            # oSLG mirrors _aggregate_pitcher_rows: (H + 3·HR)/AB_faced.
            oslg_vals.append(((r["h"] or 0) + 3 * (r["hr"] or 0)) / ab_faced)
        if bf > 0:
            oobp_vals.append(((r["h"] or 0) + (r["bb"] or 0) + (r["hbp"] or 0)) / bf)
        if ab_faced > 0 and bf > 0:
            oops_vals.append(oobp_vals[-1] + oslg_vals[-1])

    for stat, vals in (("era",  era_vals), ("ra27", ra27_vals),
                        ("whip", whip_vals),
                        ("k9",   k9_vals),  ("bb9",  bb9_vals),
                        ("hr9",  hr9_vals), ("oavg", oavg_vals),
                        ("oobp", oobp_vals), ("oslg", oslg_vals),
                        ("oops", oops_vals)):
        m, sd = _mean_sd(vals)
        out[f"xo_{stat}_mean"] = m
        out[f"xo_{stat}_sd"]   = sd

    return out


def _league_baselines_by_league() -> dict[str, dict[str, float]]:
    """Return per-league baselines so OPS+ / wOBA+ are normalized within
    the offensive context each player actually played in.

    Multi-tier configs assign each team to a tier via `teams.league`.
    In an 8-team config the column is the single league name, so the
    output dict carries one entry. In a tiered config (e.g. Galactic +
    Association) there's one entry per tier — and OPS+ = 120 means
    "20% above this tier's offense" for both tiers, regardless of how
    much the two tiers' raw scoring environments differ.

    Result keys are league/tier names; values are baseline dicts. The
    special key "" holds the all-teams global baseline as a fallback
    for players whose `teams.league` lookup fails.
    """
    leagues = [
        (r["league"] or "")
        for r in db.fetchall("SELECT DISTINCT league FROM teams")
        if r["league"]
    ]
    out: dict[str, dict[str, float]] = {"": _league_baselines(league=None)}
    for lg in leagues:
        out[lg] = _league_baselines(league=lg)
    return out


def _team_league_map() -> dict[int, str]:
    """Map team_id → league name (the tier-scoped key for baselines)."""
    return {
        int(r["id"]): (r["league"] or "")
        for r in db.fetchall("SELECT id, league FROM teams")
    }


def _team_park_map() -> dict[int, float]:
    """Map team_id → combined park factor PF.

    Standard "player park factor" approximation: each player plays
    roughly half home games and half road games. The road games
    average to PF=1.0 (the league as a whole), so the player's
    effective PF is `(home_PF + 1) / 2`. PF here is the average of
    park_hr and park_hits — both are sub-1 = pitcher-friendly,
    above-1 = hitter-friendly. Sentinel 1.0 keeps zero-division-safe
    callers neutral.
    """
    out: dict[int, float] = {}
    for r in db.fetchall("SELECT id, park_hr, park_hits FROM teams"):
        ph = float(r["park_hr"]   if r["park_hr"]   is not None else 1.0)
        pi = float(r["park_hits"] if r["park_hits"] is not None else 1.0)
        home_pf = (ph + pi) / 2.0
        out[int(r["id"])] = (home_pf + 1.0) / 2.0  # half home, half road
    return out


def _aggregate_pitcher_rows(
    rows: list[dict],
    wl: dict[int, dict[str, int]] | None = None,
    werra_consts: tuple[float, float, float] | None = None,
    baselines: dict | None = None,
    baselines_by_league: dict[str, dict] | None = None,
    team_league_map: dict[int, str] | None = None,
    park_map: dict[int, float] | None = None,
) -> None:
    """Compute the O27 pitcher-stat suite onto each row in place.

    Keys produced:
      werra, xra, decay   — three result-tier metrics
      gsc_avg             — mean Game Score (linear approx from aggregates)
      os_pct              — outs share per appearance (outs/g/27)
      os_plus             — league-relative outs share (100 = league avg)
      aor                 — avg outs per appearance
      gsc_plus            — league-relative GSc (100 = league avg, higher = better)
      k_pct, bb_pct, hr_pct (PA-rate; K% includes foul-outs)
      k_minus_bb_pct      — (K - BB) / BF, plain Ks (no foul-outs)
      oavg, babip_allowed, outs_per_pitch, p_per_bf, fo_pct_pit
      vorp, war           — rebased to wERA
      w, l                — from the wl map if provided
    """
    if werra_consts is None:
        werra_consts = _league_werra_consts()
    c_w, xra_norm, league_outs_per_g, share_1b, share_2b, share_3b = werra_consts
    fip_const = _league_fip_constant()
    dips_const = _league_dips_constant()
    # Pre-blend the per-non-HR-hit weight using league shares so each
    # pitcher's xRA picks up the v2 2B/3B uplift without persisting
    # hit-type breakdowns on game_pitcher_stats.
    per_non_hr_weight = (
        _XRA_W_1B * share_1b + _XRA_W_2B * share_2b + _XRA_W_3B * share_3b
    )
    if baselines is None:
        baselines = {"era": 0.0, "league": ""}
    # League means used as fixed anchors below: the wERA shrinkage prior
    # and the FOP 50-point reference. Both equal league ERA (== league
    # wERA by the C_w anchor). Global league is used as the regularizer
    # target even when tier baselines exist — it's a stabilizer, not a
    # relativizer, and 0 disables shrinkage so baseline-less callers keep
    # the legacy rate.
    league_wera_prior = (baselines.get("league_werra")
                         or baselines.get("era") or 0.0)
    league_era_ref = league_wera_prior
    # Lazy-build the park-factor map if the caller didn't pass one.
    # Skipped if the rows don't carry team_id (legacy callers).
    if park_map is None and rows and rows[0].get("team_id") is not None:
        try:
            park_map = _team_park_map()
        except Exception:
            park_map = None
    # Auto-build per-tier dispatch (same pattern as _aggregate_batter_rows).
    if (baselines_by_league is None and team_league_map is None
            and rows and rows[0].get("team_id") is not None):
        try:
            team_league_map = _team_league_map()
            baselines_by_league = _league_baselines_by_league()
        except Exception:
            team_league_map = None
            baselines_by_league = None
    for p in rows:
        outs = p.get("outs") or 0
        h = p.get("h") or 0
        bb = p.get("bb") or 0
        er = p.get("er") or 0
        k = p.get("k") or 0
        hr = p.get("hr_allowed") or p.get("hra") or 0
        bf = p.get("bf") or p.get("batters_faced") or 0
        hbp_a = p.get("hbp_allowed") or 0
        uer = p.get("unearned_runs") or p.get("uer") or 0
        fo = p.get("fo_induced") or 0
        g  = p.get("g") or 0

        er1, er2, er3 = (p.get("er_arc1") or 0,
                         p.get("er_arc2") or 0,
                         p.get("er_arc3") or 0)
        k1, k2, k3    = (p.get("k_arc1") or 0,
                         p.get("k_arc2") or 0,
                         p.get("k_arc3") or 0)
        fo1, fo2, fo3 = (p.get("fo_arc1") or 0,
                         p.get("fo_arc2") or 0,
                         p.get("fo_arc3") or 0)
        bf1, bf2, bf3 = (p.get("bf_arc1") or 0,
                         p.get("bf_arc2") or 0,
                         p.get("bf_arc3") or 0)
        gs = p.get("gs") or p.get("starts") or 0

        # --- Result-tier: xRA / Decay ---
        # wERA RETIRED (2026-06): its arc-weighting premise — that later-arc ER
        # is "harder" (×1.20) than early-arc (×0.85) — isn't a realistic model of
        # run prevention. xRA (RE24-based expected runs allowed, below) replaces
        # it as the headline run-prevention metric. The `werra` key is kept as an
        # internal alias (= xra) so the plumbing/leaderboards/templates that read
        # it keep working; nothing computes the old arc-weighted value anymore.
        # xRA — expected runs allowed from the actual events, on the RA/27
        # scale (xra_norm anchors league xRA to league RA/27). Uses the actual
        # allowed hit-type breakdown when present (sinker- vs four-seam-heavy
        # arms differ), else the league blended weight — via the shared
        # _xra_run_values helper, identical to the league xra_norm fit.
        if outs:
            run_values = _xra_run_values(
                hr, h, p.get("singles_allowed"), p.get("doubles_allowed"),
                p.get("triples_allowed"), bb, hbp_a, per_non_hr_weight,
            )
            p["xra"] = (run_values * 27.0 / outs) * xra_norm
        else:
            p["xra"] = 0.0
        # wERA retired → its key now aliases xRA (the RE24-based metric).
        p["werra"] = p["xra"]
        # Decay: drift-corrected K%_arc1 - K%_arc3 (× 100). K% counts
        # foul-outs as Ks. The drift correction subtracts the league's
        # structural arc-1→arc-3 lift (lineup-cycling weakens hitters
        # late in the 27-out inning), so:
        #   0    = pitcher matches league norm
        #   >0   = fades worse than the lineup naturally lifts K%
        #   <0   = holds up better than the lineup-cycle baseline
        # `decay_raw` keeps the un-corrected delta as a diagnostic
        # field — useful when comparing across configs / seasons where
        # the lineup-cycling magnitude itself shifts.
        league_drift = (baselines or {}).get("league_decay_drift", 0.0) if baselines else 0.0
        if bf1 > 0 and bf3 > 0:
            kp1 = (k1 + fo1) / bf1
            kp3 = (k3 + fo3) / bf3
            raw_delta = (kp1 - kp3) * 100.0
            p["decay_raw"] = raw_delta
            p["decay"] = raw_delta - league_drift
            p["decay_known"] = True
        else:
            # Sentinel that sorts to the worst end of "low is better"
            # leaderboards but doesn't break Jinja sort. Templates check
            # `decay_known` to decide whether to render the value.
            p["decay"] = 999.9
            p["decay_raw"] = 999.9
            p["decay_known"] = False

        # LateK% — arc-3-only K% (incl foul-outs). Visible for short-relief
        # specialists who never see arc-1 sample (so Decay is undefined),
        # and useful as a sibling stat to Decay even for starters: a
        # closer's arc-3 K% relative to league arc-3 K% reads cleaner than
        # a Decay number for someone who only pitched the back half.
        # Sentinel None when no arc-3 sample at all.
        if bf3 > 0:
            p["late_k_pct"]   = (k3 + fo3) / bf3
            p["late_k_known"] = True
        else:
            p["late_k_pct"]   = 0.0
            p["late_k_known"] = False
        # Percent-scaled view for the leader-card macro, which formats raw
        # numbers (no transform). Avoids the 0.305 vs 30.5% display quirk.
        p["late_k_pct_pct"] = p["late_k_pct"] * 100.0

        # --- Finisher / late-arc run prevention ---
        # Earned runs per batter faced in the final arc (outs 19-27), the
        # heavy-leverage third. Lower = better. bf_arc3 is the honest
        # denominator — only batters-faced is bucketed by arc, not outs.
        er3 = p.get("er_arc3") or 0
        p["late_er_per_bf"] = (er3 / bf3) if bf3 > 0 else None

        # --- Inherited runners (IR-Stop%) ---
        ir_inh = p.get("ir_inherited") or 0
        ir_sc  = p.get("ir_scored") or 0
        # Share of inherited runners the reliever stranded. Higher = better.
        # None when he never entered with runners on (e.g. pure starters).
        p["ir_stop_pct"] = ((ir_inh - ir_sc) / ir_inh) if ir_inh else None

        # --- Finisher counting + Lead-Retention% ---
        # terminal_outs / quality_finish pass through as season SUMs; LR% is the
        # share of lead-entries the pitcher held (didn't surrender on his watch).
        le = p.get("lead_entries") or 0
        lh = p.get("lead_held") or 0
        p["lr_pct"] = (lh / le) if le else None

        # --- Workload ---
        p["aor"]    = (outs / g) if g else 0.0
        p["os_pct"] = (p["aor"] / 27.0) if g else 0.0  # avg per appearance
        p["os_plus"] = (
            (p["aor"] / league_outs_per_g) * 100.0
        ) if (g and league_outs_per_g) else 100.0
        # Game Equivalents — total workload in complete-game-worths
        # (one full O27 game == 27 outs). The Out-Share-native synthetic
        # workload number: a starter who threw 240 outs logged ~8.9 game
        # equivalents. Synthetic IP, if ever surfaced, is just GE × 9.
        p["game_equiv"] = (outs / 27.0)
        # Approx GSc avg from per-game means. Linear in counts so the
        # aggregate equals mean-GSc when no individual outing is clamped.
        if g:
            p["gsc_avg"] = _pitcher_game_score(
                outs / g, k / g, h / g, er / g, uer / g, bb / g, hr / g, fo / g
            )
        else:
            p["gsc_avg"] = 0.0

        # --- PA-rate stats (K% includes foul-outs as locked in spec) ---
        p["k_pct"]  = ((k + fo) / bf) if bf else 0.0
        p["bb_pct"] = (bb / bf) if bf else 0.0
        p["hr_pct"] = (hr / bf) if bf else 0.0
        # K-BB% — plain Ks only (no foul-outs), per current spec.
        # Quick-read dominance signal that doesn't need recalibration.
        p["k_minus_bb_pct"] = ((k - bb) / bf) if bf else 0.0

        # --- Opponent profile (kept) ---
        ab_faced = max(0, bf - bb - hbp_a)
        p["oavg"] = (h / ab_faced) if ab_faced > 0 else 0.0
        bip_denom = ab_faced - k - hr
        p["babip_allowed"] = ((h - hr) / bip_denom) if bip_denom > 0 else 0.0
        # oOPS — opponent OPS. oOBP = (H+BB+HBP)/BF; oSLG approx via
        # (H + 3·HR) / AB_faced because doubles/triples allowed aren't
        # persisted on the pitcher row. Read as "approximate slug."
        p["oobp"] = ((h + bb + hbp_a) / bf) if bf else 0.0
        p["oslg"] = ((h + 3 * hr) / ab_faced) if ab_faced > 0 else 0.0
        p["oops"] = p["oobp"] + p["oslg"]

        # --- Per-pitch ---
        pitches = p.get("pitches") or 0
        p["outs_per_pitch"] = (outs / pitches) if pitches else 0.0
        p["p_per_bf"] = (pitches / bf) if bf else 0.0
        p["fo_pct_pit"] = (fo / bf) if bf else 0.0

        # --- GSc+ (league-relative; replaces ERA+ as headline index) ---
        # Tier-scope the baseline if a per-league map was passed, so a
        # GSc+ of 120 means "20% above this player's competitive
        # context" rather than against a cross-tier aggregate.
        scoped_p = baselines
        if baselines_by_league and team_league_map:
            tid_p = p.get("team_id")
            if tid_p is not None:
                lg_name_p = team_league_map.get(int(tid_p), "")
                tier_baselines_p = baselines_by_league.get(lg_name_p)
                if tier_baselines_p and (tier_baselines_p.get("gsc_avg") or 0):
                    scoped_p = tier_baselines_p
        league_gsc = scoped_p.get("gsc_avg") or 0.0
        if league_gsc > 0 and p["gsc_avg"] > 0:
            p["gsc_plus"] = (p["gsc_avg"] / league_gsc) * 100.0
        else:
            p["gsc_plus"] = 100.0
        p["gsc_plus_scope"] = scoped_p.get("league", "")

        # GSc Index — z-score normalization with 100 mean, 15 stdev (IQ
        # scale, matches the spread-normalized "+" stat family). GSc+ tells
        # you how a pitcher ranks against THIS league's mean; GSc Index
        # additionally accounts for the spread of pitcher talent, so a
        # 130 in an 8-team league means the same `+2 σ` as a 130 in a
        # 56-team league regardless of how concentrated the talent pool is.
        league_std = scoped_p.get("gsc_std") or 10.0
        if league_std > 0 and p["gsc_avg"] > 0:
            p["gsc_index"] = 100.0 + 15.0 * (p["gsc_avg"] - league_gsc) / league_std
        else:
            p["gsc_index"] = 100.0

        # xRA+ — park-adjusted league-relative xRA on the ERA+ scale (100 =
        # league avg, >100 = better). (`wera_plus`/`league_werra` keys retained
        # as aliases since wERA retired; both now carry the xRA value.) A
        # hitter's park has PF > 1, so pitchers there get credited by
        # multiplying league xRA by PF in the numerator.
        league_werra_b = scoped_p.get("league_werra") or scoped_p.get("ra27") or scoped_p.get("era") or 0.0
        tid = p.get("team_id")
        pf  = (park_map.get(int(tid)) if tid is not None and park_map else None) or 1.0
        if p["werra"] > 0 and league_werra_b > 0:
            p["wera_plus"] = (league_werra_b * pf / p["werra"]) * 100.0
        else:
            p["wera_plus"] = 100.0
        p["park_factor"] = pf

        # --- VORP / WAR rebased to xRA ---
        # Replacement xRA = league xRA × 1.2 (120% replacement-anchor
        # convention). pWAR VORP = (replacement_xRA − my_xRA) × outs/27.
        league_werra_baseline = baselines.get("league_werra") or baselines.get("ra27") or baselines.get("era") or 0.0
        repl_werra = league_werra_baseline * 1.20
        if outs and repl_werra:
            p["vorp"] = (repl_werra - p["werra"]) * (outs / 27.0)
        else:
            p["vorp"] = 0.0
        rpw = baselines.get("runs_per_win") or 10.0
        p["war"] = p["vorp"] / rpw if rpw else 0.0

        if wl is not None:
            pid = p.get("player_id") or p.get("id")
            d = wl.get(pid, {"w": 0, "l": 0})
            p["w"] = d["w"]
            p["l"] = d["l"]

        # --- Per-9-IP rates + raw ERA (XO display + WHIP surface) ---
        # IP = outs / 3 (per-27-outs scale, but k9/bb9/hr9/whip are
        # MLB-readable per-9-IP). These are computed natively for
        # readability and then z-anchored via the XO block below.
        # ERA (er × 27 / outs) is the raw 27-out-scale ERA; matches the
        # league mean key for OPS+ / wERA+ already. The display layer
        # still surfaces wERA for the headline value; this `era` keeps
        # the XO anchor calculation honest.
        ip = outs / 3.0
        if outs > 0:
            p["era"] = er * 27.0 / outs
            # RA/27 — ALL runs allowed (earned + unearned) on the same
            # 27-out scale as ERA. In O27 the Walk-Back rule manufactures
            # unearned runs that ERA excludes, so RA/27 ≥ ERA and the gap is
            # the walk-back/passed-ball cost. runs_allowed == er + uer; fall
            # back to that sum for callers whose query omits the `r` column.
            r_allowed = p.get("r")
            if r_allowed is None:
                r_allowed = er + uer
            p["ra27"] = (r_allowed or 0) * 27.0 / outs
        else:
            p["era"] = 0.0
            p["ra27"] = 0.0
        if ip > 0:
            p["whip"] = (h + bb) / ip
            p["k9"]   = k  * 9.0 / ip
            p["bb9"]  = bb * 9.0 / ip
            p["hr9"]  = hr * 9.0 / ip
            # FIP — DIPS estimator on the ERA scale. Built only from the
            # three true outcomes (HR / BB+HBP / K) and outs, so unlike
            # wERA/xRA it needs no arc columns and unlike WPA/wRC+ it needs
            # no game_pa_log — it stays correct in fast-sim archives.
            p["fip"]  = (13.0 * hr + 3.0 * (bb + hbp_a) - 2.0 * k) / ip + fip_const
        else:
            p["whip"] = 0.0
            p["k9"]   = 0.0
            p["bb9"]  = 0.0
            p["hr9"]  = 0.0
            p["fip"]  = 0.0
        # FOP (Fielding-Omitted Pitching) — fielding-independent per-game
        # pitching index on a 0–100 scale (50 = league average). The DIPS
        # sibling of Game Score: GSc rewards results (hits/runs, so defense
        # + luck leak in); FOP is built only from K+FO / BB+HBP / HR,
        # bounded so short outings can't explode it. dips_era is the
        # underlying FO-inclusive DIPS ERA (the ERA-scale value the squash
        # maps from).
        p["dips_era"] = (
            (13.0 * hr + 3.0 * (bb + hbp_a) - 2.0 * (k + fo)) / ip + dips_const
        ) if ip > 0 else 0.0
        p["fop"] = _pitcher_fop(
            outs, k, fo, bb, hbp_a, hr, league_era_ref, dips_const
        )
        # K/BB ratio — None when the pitcher hasn't issued a walk (templates
        # render None as "—"; avoids a divide-by-zero / fake-infinite value).
        p["kbb"] = (k / bb) if bb > 0 else None

        # --- Walk-Back Stop% (post-HR rule-placed runner strand rate) ---
        # The Manfred-runner-analog measurement: the rate at which this
        # pitcher strands the HR-hitter on 3B after a previous HR (rule
        # arms a Walk-Back for the next PA only). Higher = better.
        wb_faced = p.get("wb_faced") or 0
        wb_runs  = p.get("wb_runs")  or 0
        p["wb_faced"] = wb_faced
        p["wb_runs"]  = wb_runs
        p["wb_stop_pct"] = ((wb_faced - wb_runs) / wb_faced) if wb_faced else 0.0

        # --- XO Crossover (z-anchored to MLB mean+sd) ---
        # See o27v2/analytics/crossover.py for the rationale (preserves
        # rank AND spread). xo_<stat>_mean and xo_<stat>_sd come from
        # _compute_xo_league_baselines() — tier-scoped if available.
        scoped_xo = baselines
        if baselines_by_league and team_league_map:
            tid_xo = p.get("team_id")
            if tid_xo is not None:
                lg_name_xo = team_league_map.get(int(tid_xo), "")
                tier_b_xo = baselines_by_league.get(lg_name_xo) or {}
                # Tier baseline if it has XO data (post-migration), else global.
                if tier_b_xo.get("xo_era_sd") is not None:
                    scoped_xo = tier_b_xo
        from o27v2.analytics.crossover import to_xo, XO_PITCHER_STATS
        p_xo: dict[str, float] = {}
        for stat in XO_PITCHER_STATS:
            mean = scoped_xo.get(f"xo_{stat}_mean") or 0.0
            sd   = scoped_xo.get(f"xo_{stat}_sd")   or 0.0
            native = p.get(stat) or 0.0
            p_xo[stat] = to_xo(stat, native, mean, sd)
        p["xo"] = p_xo

    # Per-appearance Decay + arc-3 reach rate. One cheap GROUP BY query
    # against game_pitcher_stats; mapped onto every pitcher row in `rows`.
    # decay_pg uses the SAME drift correction as season Decay so both sit
    # in the "0 = league norm" frame. arc3_reach_rate exposes the
    # survivor-bias signal directly: a pitcher whose Decay was computed
    # from only 30% of his appearances is sampling his good days.
    drift = (baselines or {}).get("league_decay_drift", 0.0) if baselines else 0.0
    _stamp_per_game_decay(rows, drift=drift)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

# ---- PWA: manifest + icon ------------------------------------------------
# Served from routes (not a static folder) so the app stays a single
# package with no extra build step. The icon is an SVG so it scales to any
# size and needs no binary asset; Android/Chrome install fully from it.
# Deliberately NO service worker: O27 sim data changes on every "Sim" click,
# and a caching SW would serve stale standings/box scores. Installability +
# standalone display is the win; offline caching would be a footgun here.

# The Super Innings mark: a fastball in white on the red tile. The drawing is
# "Fastball" by Nur Achmadi Yusuf, from Noun Project, credited on the start
# screen's Credits and on the Help page rather than on the mark itself. The
# desktop app icons in desktop/ are made from the same drawing.
_APP_ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">'
    '<rect width="512" height="512" rx="102" fill="#b0413e"/>'
    '<g fill="#ffffff">'
    '<path d="m68.449 51.492c15.801-0.83203 23.387-20.746 11.996-31.938-7.3125-7.3086-19.203-7.3086-26.516 0-12.219 12.188-2.5195 33.234 14.52 31.938zm14.348-18.836c-8.2617 0.12891-15.582-7.1797-15.477-15.453 8.0703-0.26562 15.73 7.3828 15.477 15.453zm-26.66-10.895c2.2852-2.2852 5.1094-3.7109 8.0664-4.2812 0.085937 3.9688 1.4219 7.8125 3.8633 10.996 3.4922 4.5469 8.793 7.1875 14.453 7.3086-0.97266 5.9688-6.3945 11.391-12.367 12.363-0.12109-5.6602-2.7578-10.965-7.3047-14.453-3.1836-2.4414-7.0234-3.7773-10.996-3.8633 0.57031-2.957 2-5.7812 4.2852-8.0664zm-4.5586 11.184c8.2695-0.10156 15.582 7.2109 15.453 15.48-8.0742 0.25391-15.719-7.4102-15.453-15.48z" '
    'transform="translate(40 35.5) scale(4.5)"/>'
    '<path d="m67.188 6.25c-7.0938 0-13.766 2.7617-18.781 7.7812l-40.234 40.23c-4.1328 3.9336-1.0781 11.348 4.6406 11.203 1.75 0 3.3984-0.68359 4.6406-1.9219l9.5-9.5c3.2617-3.1406 8 1.625 4.8633 4.8633l-12.547 12.547c-1.4258 1.4336 0.74609 3.6602 2.2109 2.2109l12.547-12.547c1.2422-1.2383 1.9219-2.8867 1.9219-4.6406 0.12109-5.7227-7.2344-8.7734-11.203-4.6406l-9.5 9.5c-2.0312 2.1094-5.9844 0.54297-5.8672-2.4297 0-0.91797 0.35547-1.7812 1.0078-2.4297l40.234-40.234c4.4258-4.4258 10.312-6.8633 16.574-6.8633 12.598-0.25781 23.699 10.84 23.438 23.438 0 6.2617-2.4375 12.145-6.8633 16.574-0.60938 0.60938-0.60938 1.5977 0 2.2109 0.60938 0.60938 1.5977 0.60938 2.2109 0 5.0156-5.0156 7.7812-11.688 7.7812-18.781 0.29297-14.277-12.285-26.859-26.562-26.562z" '
    'transform="translate(40 35.5) scale(4.5)"/>'
    '<path d="m15.953 79.184c1.4453-1.4492-0.76562-3.6484-2.2109-2.2109-1.6094 1.4141-2.8711 3.3086-2.8047 5.5234-0.13672 5.7109 7.2578 8.7812 11.203 4.6406l13.434-13.43c3.3047-3.0508 7.9844 1.5469 4.8633 4.8633 0 0-3.9766 3.9766-3.9766 3.9766-1.2422 1.2383-1.9219 2.8867-1.9219 4.6406-0.14453 5.7109 7.2656 8.7812 11.203 4.6406l34.711-34.707c0.60938-0.60938 0.60938-1.5977 0-2.2109-0.60938-0.60938-1.5977-0.60938-2.2109 0l-34.711 34.707c-1.2969 1.2969-3.5586 1.3008-4.8633 0-1.3359-1.2812-1.332-3.582 0-4.8633l3.9766-3.9766c5.9375-6.3281-2.9688-15.227-9.2812-9.2812l-13.434 13.43c-3.2969 3.0508-7.9922-1.5508-4.8633-4.8633l0.88281-0.88281z" '
    'transform="translate(40 35.5) scale(4.5)"/>'
    '</g></svg>'
)


@app.route("/manifest.webmanifest")
def webmanifest():
    import json as _json
    manifest = {
        "name": "Super Innings — An O27 Baseball Simulator",
        "short_name": "Super Innings",
        "description": "A text-based baseball simulation game built on O27, a variant played as one continuous 27-out inning instead of nine. Sim entire seasons and read the box scores, standings, leaders, and advanced stats.",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "orientation": "any",
        "background_color": "#f4efe2",
        "theme_color": "#0a3a73",
        "icons": [
            {
                "src": url_for("app_icon"),
                "sizes": "any",
                "type": "image/svg+xml",
                "purpose": "any maskable",
            }
        ],
    }
    return Response(_json.dumps(manifest), mimetype="application/manifest+json")


@app.route("/icon.svg")
def app_icon():
    return Response(
        _APP_ICON_SVG,
        mimetype="image/svg+xml",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.route("/")
@_html_cache
def index():
    team_count = db.fetchone("SELECT COUNT(*) as n FROM teams")
    if not team_count or team_count["n"] == 0:
        return redirect(url_for("new_league_get"))

    # Daily results live on Results. Old /?date= links land on that day.
    requested = request.args.get("date")
    if requested:
        return redirect(url_for("schedule", date=requested))

    leagues = _leagues_with_divisions()
    all_leagues = _all_leagues()
    selected_league = _persisted_league(all_leagues)
    if selected_league != "all" and selected_league in leagues:
        leagues = {selected_league: leagues[selected_league]}
    extras = _team_extras()
    shown = [t for divs_ in leagues.values() for ts in divs_.values() for t in ts
             if extras.get(t["id"], {}).get("g")]
    team_lists = {
        "runs":    sorted(shown, key=lambda t: -extras[t["id"]]["rpg"])[:5],
        "allowed": sorted(shown, key=lambda t: extras[t["id"]]["rapg"])[:5],
        "streaks": sorted(shown, key=lambda t: -extras[t["id"]]["streak_n"])[:5],
    }

    # Top-5 leaders for AVG / HR / RBI / W / ERA / K. Use the shared
    # qualifying threshold so this widget matches /leaders.
    games_played_row = db.fetchone("SELECT COUNT(*) as n FROM games WHERE played = 1")
    games_played = games_played_row["n"] if games_played_row else 0
    min_pa, min_outs = _qualifying_thresholds(games_played)

    top = {"avg": [], "hr": [], "rbi": [], "w": [], "werra": [], "k": []}
    baselines = _league_baselines()
    if games_played > 0:
        batting = db.fetchall(
            """SELECT p.id as player_id, p.name as player_name,
                      t.id as team_id, t.abbrev as team_abbrev,
                      SUM(bs.pa) as pa, SUM(bs.ab) as ab, SUM(bs.hits) as h,
                      SUM(bs.doubles) as d2, SUM(bs.triples) as d3, SUM(bs.hr) as hr,
                      SUM(bs.rbi) as rbi, SUM(bs.bb) as bb
               FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0) bs
               JOIN players p ON bs.player_id = p.id
               JOIN teams   t ON bs.team_id = t.id
               GROUP BY p.id
               HAVING SUM(bs.pa) >= ?""",
            (min_pa,),
        )
        _aggregate_batter_rows(batting, baselines=baselines)
        top["avg"] = sorted(batting, key=lambda x: x["avg"], reverse=True)[:5]
        top["hr"]  = sorted(batting, key=lambda x: x["hr"] or 0, reverse=True)[:5]
        top["rbi"] = sorted(batting, key=lambda x: x["rbi"] or 0, reverse=True)[:5]

        pitching = db.fetchall(
            f"""SELECT p.id as player_id, p.name as player_name,
                      t.id as team_id, t.abbrev as team_abbrev,
                      SUM(ps.outs_recorded) as outs,
                      SUM(ps.batters_faced) as bf,
                      SUM(ps.hits_allowed) as h, SUM(ps.runs_allowed) as r,
                      SUM(ps.er) as er,
                      SUM(ps.bb) as bb, SUM(ps.k) as k,
                      SUM(ps.hr_allowed) as hr_allowed,
                  SUM(ps.wb_faced)   as wb_faced,
                  SUM(ps.wb_runs)    as wb_runs,
                      SUM(ps.pitches) as pitches,
                      SUM(ps.hbp_allowed) as hbp_allowed,
                      SUM(ps.unearned_runs) as unearned_runs,
                      SUM(ps.fo_induced) as fo_induced,
                      SUM(ps.er_arc1) as er_arc1, SUM(ps.er_arc2) as er_arc2, SUM(ps.er_arc3) as er_arc3,
                      SUM(ps.k_arc1)  as k_arc1,  SUM(ps.k_arc2)  as k_arc2,  SUM(ps.k_arc3)  as k_arc3,
                      SUM(ps.fo_arc1) as fo_arc1, SUM(ps.fo_arc2) as fo_arc2, SUM(ps.fo_arc3) as fo_arc3,
                      SUM(ps.bf_arc1) as bf_arc1, SUM(ps.bf_arc2) as bf_arc2, SUM(ps.bf_arc3) as bf_arc3,
                      SUM(ps.is_starter) as gs,
                      COUNT(*) as g
               FROM {_REG_PSTATS_DEDUP_SQL} ps
               JOIN players p ON ps.player_id = p.id
               JOIN teams   t ON ps.team_id = t.id
               GROUP BY p.id
               HAVING SUM(ps.outs_recorded) >= ?""",
            (min_outs,),
        )
        wl = _pitcher_wl_map()
        _aggregate_pitcher_rows(pitching, wl, baselines=baselines)
        top["w"]     = sorted(pitching, key=lambda x: x["w"], reverse=True)[:5]
        top["werra"] = sorted(pitching, key=lambda x: x["werra"])[:5]
        top["k"]     = sorted(pitching, key=lambda x: x["k"] or 0, reverse=True)[:5]

    return _serve("index.html",
                  leagues=leagues, extras=extras, team_lists=team_lists,
                  top=top, win_pct=_win_pct, gb=_gb)


@app.route("/standings")
def standings():
    leagues = _leagues_with_divisions()

    extras = _team_extras()

    cfg = _active_config()
    is_tiered = bool(cfg and cfg.get("schedule_mode") == "tiered")
    tier_meta: dict[str, dict] = {}
    tier_order_list: list[str] = []
    tiered_view: dict[str, list[dict]] = {}
    if is_tiered and cfg is not None:
        tiered_view, tier_meta = _tiered_standings(cfg)
        tier_order_list = list(cfg.get("tier_order") or cfg.get("leagues") or [])

    payrolls = {
        row["team_id"]: int(row["payroll"] or 0)
        for row in db.fetchall(
            "SELECT team_id, COALESCE(SUM(salary), 0) AS payroll "
            "FROM players WHERE team_id IS NOT NULL GROUP BY team_id"
        )
    }

    # Per-league style/locale labels so the peer-league view shows each
    # league's flavour (e.g. "Nippon — contact / command").
    from o27v2.league import style_profile_label
    league_styles: dict[str, str] = {}
    for row in db.fetchall(
        "SELECT league, MAX(COALESCE(style_profile,'')) AS sp FROM teams GROUP BY league"
    ):
        lbl = style_profile_label(row["sp"])
        if lbl:
            league_styles[row["league"]] = lbl

    # League scope — narrow the per-league/division sections to one league.
    # Tiered universes are a single promotion ladder, not peer leagues, so
    # the chooser doesn't apply there.
    all_leagues     = _all_leagues()
    selected_league = _persisted_league(all_leagues)
    if not is_tiered and selected_league != "all" and selected_league in leagues:
        leagues = {selected_league: leagues[selected_league]}

    # Wild-card / playoff picture per league (non-tiered universes only —
    # tiered ladders use promotion/relegation, not a wild-card field).
    playoff_picture = {} if is_tiered else _playoff_picture(leagues)

    return _serve("standings.html",
                           leagues=leagues,
                           playoff_picture=playoff_picture,
                           extras=extras,
                           payrolls=payrolls,
                           win_pct=_win_pct,
                           gb=_gb,
                           is_tiered=is_tiered,
                           tier_order=tier_order_list,
                           tier_meta=tier_meta,
                           tiered_view=tiered_view,
                           league_styles=league_styles,
                           all_leagues=all_leagues,
                           selected_league=selected_league,
                           all_games_played=_all_games_played())


@app.route("/schedule")
def schedule():
    """Day-centric schedule. Rather than dumping the whole season into one long
    scroll, we show a month calendar (days carry a game-count dot) and the games
    for a single selected day as cards — the way real sports sites present a
    league schedule. Navigation: ?date=YYYY-MM-DD picks the day, ?month=YYYY-MM
    flips the calendar without choosing a day. The league/team/status filters
    scope every query (calendar counts, the day list, and the date bounds)."""
    team_id = request.args.get("team", type=int)
    status  = request.args.get("status", "all")

    all_leagues     = _all_leagues()
    league_arg      = request.args.get("league") or "all"
    selected_league = league_arg if league_arg in all_leagues else "all"

    def _valid_iso(d):
        try:
            _dt.date.fromisoformat(d)
            return True
        except (ValueError, TypeError):
            return False

    JOIN = ("FROM games g "
            "JOIN teams ht ON g.home_team_id = ht.id "
            "JOIN teams at ON g.away_team_id = at.id")

    # Shared filter predicate, reused by every query below.
    base_w: list = []
    base_p: list = []
    if team_id:
        base_w.append("(g.home_team_id = ? OR g.away_team_id = ?)")
        base_p += [team_id, team_id]
    # League scope: include a game if either club belongs to the league, so
    # any (rare) interleague game shows under both of its leagues.
    if selected_league != "all":
        base_w.append("(ht.league = ? OR at.league = ?)")
        base_p += [selected_league, selected_league]
    if status == "played":
        base_w.append("g.played = 1")
    elif status == "unplayed":
        base_w.append("g.played = 0")

    def _where(extra=None, extra_params=()):
        ws = base_w + ([extra] if extra else [])
        clause = (" WHERE " + " AND ".join(ws)) if ws else ""
        return clause, tuple(base_p + list(extra_params))

    # Date bounds (within filters) — bound calendar month navigation.
    w, p = _where()
    bounds = db.fetchone(
        f"SELECT MIN(g.game_date) AS lo, MAX(g.game_date) AS hi {JOIN}{w}", p)
    date_lo = bounds["lo"] if bounds else None
    date_hi = bounds["hi"] if bounds else None

    current_date = get_current_sim_date()

    # Which day to show: explicit ?date=, else the current sim date if it has
    # games under the filters, else the most recent prior day with games,
    # else the earliest scheduled day.
    req_date = request.args.get("date")
    view_date = req_date if (req_date and _valid_iso(req_date)) else None
    if view_date is None and date_hi:
        if current_date:
            w, p = _where("g.game_date = ?", (current_date,))
            if db.fetchone(f"SELECT 1 {JOIN}{w} LIMIT 1", p):
                view_date = current_date
        if view_date is None:
            anchor = current_date or date_hi
            w, p = _where("g.game_date <= ?", (anchor,))
            r = db.fetchone(f"SELECT MAX(g.game_date) AS d {JOIN}{w}", p)
            view_date = (r["d"] if r and r["d"] else None) or date_lo

    # Games for the selected day.
    games: list = []
    if view_date:
        w, p = _where("g.game_date = ?", (view_date,))
        games = [dict(g) for g in db.fetchall(
            f"""SELECT g.*,
                       ht.name AS home_name, ht.abbrev AS home_abbrev, ht.league AS home_league,
                       ht.park_name AS home_park_name, ht.city AS home_city,
                       at.name AS away_name, at.abbrev AS away_abbrev, at.league AS away_league,
                       wt.abbrev AS winner_abbrev
                {JOIN} LEFT JOIN teams wt ON g.winner_id = wt.id{w}
                ORDER BY g.start_minute, g.id""", p)]

    # Power-play telemetry: a team "used" power play in a game when it deployed
    # the nickel (pp_deploys > 0). Tag each side so the day cards can flag it.
    if games:
        ids = [g["id"] for g in games]
        qm = ",".join("?" * len(ids))
        dep = {(r["game_id"], r["team_id"]) for r in db.fetchall(
            f"""SELECT DISTINCT game_id, team_id FROM game_power_play_stats
                WHERE pp_deploys > 0 AND game_id IN ({qm})""", tuple(ids))}
        for g in games:
            g["pp_home"] = (g["id"], g["home_team_id"]) in dep
            g["pp_away"] = (g["id"], g["away_team_id"]) in dep

        # Starting-pitcher matchup (ESPN/MLB "Flaherty vs Matz"). O27 picks the
        # starter live by freshness rather than a committed rotation, so there's
        # no reliable "probable" for an unplayed game — but every played game
        # records its actual game-starter (is_starter, phase 0). Populate those.
        sp = {}
        for r in db.fetchall(
            f"""SELECT ps.game_id, ps.team_id, p.name
                FROM game_pitcher_stats ps JOIN players p ON ps.player_id = p.id
                WHERE ps.is_starter = 1 AND ps.phase = 0 AND ps.game_id IN ({qm})""",
            tuple(ids)):
            sp[(r["game_id"], r["team_id"])] = r["name"]
        for g in games:
            g["away_sp"] = sp.get((g["id"], g["away_team_id"]))
            g["home_sp"] = sp.get((g["id"], g["home_team_id"]))

        # Unplayed games get a *projected* starter — the arm the sim would pick
        # given today's rest/roster (can change once intervening games run, like
        # an MLB probable). The pick only depends on (team, view_date), so
        # compute once per team and fan out across that team's games.
        unplayed_teams = set()
        for g in games:
            if not g["played"]:
                unplayed_teams.add(g["away_team_id"])
                unplayed_teams.add(g["home_team_id"])
        proj = {}
        for tid in unplayed_teams:
            s = projected_starter(tid, view_date)
            if s:
                proj[tid] = s["name"]
        for g in games:
            if not g["played"]:
                g["away_sp"] = proj.get(g["away_team_id"])
                g["home_sp"] = proj.get(g["home_team_id"])
                g["sp_projected"] = True

        # Finals carry the b-ref-style W/L decision with each pitcher's season
        # record (the SP matchup is only shown pre-game now). Both sides also
        # carry each club's standing for the card record line.
        _attach_decisions(games)
        _attach_team_records(games, view_date)

    # Day strip (ESPN/NHL model): a rolling 7-day window centered on the
    # selected day — view_date-3 … view_date+3, each cell carrying its game
    # count. The ‹ › arrows step the window a week at a time; a date picker
    # and a "Today" jump (the sim clock) cover longer leaps.
    strip = []
    prev_week = next_week = None
    if view_date:
        vd = _dt.date.fromisoformat(view_date)
        strip_dates = [vd + _dt.timedelta(days=off) for off in range(-3, 4)]
        s_lo, s_hi = strip_dates[0].isoformat(), strip_dates[-1].isoformat()
        w, p = _where("g.game_date BETWEEN ? AND ?", (s_lo, s_hi))
        strip_counts = {r["d"]: r["n"] for r in db.fetchall(
            f"SELECT g.game_date AS d, COUNT(*) AS n {JOIN}{w} GROUP BY g.game_date", p)}
        for d in strip_dates:
            iso = d.isoformat()
            strip.append({
                "date": iso,
                "dow": d.strftime("%a").upper(),
                "md": d.strftime("%-m/%-d"),
                "count": strip_counts.get(iso, 0),
                "is_selected": iso == view_date,
                "is_current": iso == current_date,
            })
        prev_week = (vd - _dt.timedelta(days=7)).isoformat()
        next_week = (vd + _dt.timedelta(days=7)).isoformat()

    view_date_label = (
        _dt.date.fromisoformat(view_date).strftime("%A, %B %-d, %Y")
        if view_date else None)

    # Team chooser is scoped to the selected league and grouped by league so a
    # multi-league universe stays navigable.
    if selected_league != "all":
        teams = db.fetchall(
            "SELECT id, name, abbrev, league FROM teams WHERE league = ? "
            "ORDER BY name", (selected_league,))
    else:
        teams = db.fetchall(
            "SELECT id, name, abbrev, league FROM teams "
            "ORDER BY league, name")
    selected_team = None
    if team_id:
        selected_team = db.fetchone("SELECT * FROM teams WHERE id = ?", (team_id,))

    # The day's best lines, from the games shown.
    day_bat: list[dict] = []
    day_pit: list[dict] = []
    played_ids = [g["id"] for g in games if g.get("played")]
    if played_ids:
        marks = ",".join("?" * len(played_ids))
        day_bat = db.fetchall(
            f"""SELECT p.id AS player_id, p.name, t.id AS team_id, t.abbrev, t.name AS team_name,
                       bs.ab, bs.runs, bs.hits, bs.hr, bs.rbi
                FROM game_batter_stats bs
                JOIN players p ON p.id = bs.player_id
                JOIN teams t ON t.id = bs.team_id
                WHERE bs.game_id IN ({marks})
                ORDER BY bs.rbi * 2 + bs.hr * 3 + bs.hits + bs.runs DESC, p.name
                LIMIT 6""", tuple(played_ids))
        day_pit = db.fetchall(
            f"""SELECT p.id AS player_id, p.name, t.id AS team_id, t.abbrev, t.name AS team_name,
                       ps.outs_recorded AS outs, ps.hits_allowed AS h, ps.runs_allowed AS r,
                       ps.bb, ps.k
                FROM game_pitcher_stats ps
                JOIN players p ON p.id = ps.player_id
                JOIN teams t ON t.id = ps.team_id
                WHERE ps.game_id IN ({marks})
                ORDER BY ps.k * 2 + ps.outs_recorded - ps.runs_allowed * 3 DESC, p.name
                LIMIT 6""", tuple(played_ids))

    return _serve("schedule.html",
                  games=games,
                  teams=teams,
                  selected_team=selected_team,
                  status=status,
                  all_leagues=all_leagues,
                  selected_league=selected_league,
                  view_date=view_date,
                  view_date_label=view_date_label,
                  current_date=current_date,
                  strip=strip,
                  prev_week=prev_week,
                  next_week=next_week,
                  date_lo=date_lo,
                  date_hi=date_hi,
                  day_bat=day_bat, day_pit=day_pit)


# ---------------------------------------------------------------------------
# Daily SP Chart — a FanGraphs-style "Starting Pitcher Chart" for O27.
#
# For a single game day, list each game's two *projected* starters (the arm the
# sim would hand the ball to, via `projected_starter`) ranked into a streaming
# chart: season rate stats (IP/ERA/WHIP/K%/K-BB%), the opponent's offensive
# quality, and a shallow/medium/deep start recommendation. O27 commits no
# rotation, so — exactly like an MLB "probable" — the projection can shift once
# intervening games run; the page labels it as projected. All stats are reused
# from the same aggregators the leaderboards use; no engine/schema changes.
# ---------------------------------------------------------------------------
def _next_unplayed_date(selected_league: str | None) -> str | None:
    """The next game day that still has an unplayed game (the live slate);
    falls back to the most recent day with games so the chart is never empty on
    a fully-simmed save. League-scoped when a league is selected."""
    lg = selected_league if (selected_league and selected_league != "all") else None
    if lg:
        row = db.fetchone(
            "SELECT g.game_date AS d FROM games g "
            "JOIN teams ht ON g.home_team_id = ht.id "
            "JOIN teams at ON g.away_team_id = at.id "
            "WHERE g.played = 0 AND (ht.league = ? OR at.league = ?) "
            "ORDER BY g.game_date, g.id LIMIT 1", (lg, lg))
        if row and row["d"]:
            return row["d"]
        row = db.fetchone(
            "SELECT MAX(g.game_date) AS d FROM games g "
            "JOIN teams ht ON g.home_team_id = ht.id "
            "JOIN teams at ON g.away_team_id = at.id "
            "WHERE (ht.league = ? OR at.league = ?)", (lg, lg))
        return row["d"] if row and row["d"] else None
    row = db.fetchone(
        "SELECT game_date FROM games WHERE played = 0 ORDER BY game_date, id LIMIT 1")
    if row and row["game_date"]:
        return row["game_date"]
    row = db.fetchone("SELECT MAX(game_date) AS d FROM games")
    return row["d"] if row and row["d"] else None


def _build_sp_chart(view_date: str | None, selected_league: str) -> dict:
    """Assemble the ranked SP chart for `view_date`. Returns
    {"starters": [...], "n_teams": int}. Each starter row carries the pitcher's
    season rate stats, the opponent's team-offense rank, a value score, an
    overall rank, and three nested start-tier booleans."""
    if not view_date:
        return {"starters": [], "n_teams": 0}
    lg = selected_league if (selected_league and selected_league != "all") else None

    if lg:
        games = db.fetchall(
            "SELECT g.id, g.played, g.home_team_id, g.away_team_id, "
            "       ht.abbrev AS home_abbrev, at.abbrev AS away_abbrev "
            "FROM games g JOIN teams ht ON g.home_team_id = ht.id "
            "JOIN teams at ON g.away_team_id = at.id "
            "WHERE g.game_date = ? AND (ht.league = ? OR at.league = ?) "
            "ORDER BY g.start_minute, g.id", (view_date, lg, lg))
    else:
        games = db.fetchall(
            "SELECT g.id, g.played, g.home_team_id, g.away_team_id, "
            "       ht.abbrev AS home_abbrev, at.abbrev AS away_abbrev "
            "FROM games g JOIN teams ht ON g.home_team_id = ht.id "
            "JOIN teams at ON g.away_team_id = at.id "
            "WHERE g.game_date = ? ORDER BY g.start_minute, g.id", (view_date,))
    if not games:
        return {"starters": [], "n_teams": 0}

    # Played games record their actual game-starter; unplayed games get the
    # sim's projected starter (the same selection the live engine uses).
    played_ids = [g["id"] for g in games if g["played"]]
    actual_sp: dict = {}
    if played_ids:
        qm = ",".join("?" for _ in played_ids)
        for r in db.fetchall(
            f"SELECT game_id, team_id, player_id FROM game_pitcher_stats "
            f"WHERE is_starter = 1 AND phase = 0 AND game_id IN ({qm})",
            tuple(played_ids)):
            actual_sp[(r["game_id"], r["team_id"])] = r["player_id"]

    # One projected_starter call per distinct unplayed team (≤ one per club on
    # the day), memoized so a club playing a doubleheader isn't recomputed.
    proj_cache: dict = {}

    def _starter_for(game, team_id):
        if game["played"]:
            return actual_sp.get((game["id"], team_id))
        if team_id not in proj_cache:
            s = projected_starter(team_id, view_date)
            proj_cache[team_id] = s["player_id"] if s else None
        return proj_cache[team_id]

    entries = []  # one per projected starter on the slate
    for g in games:
        for tid, tab, opp_tid, opp_ab in (
            (g["away_team_id"], g["away_abbrev"], g["home_team_id"], g["home_abbrev"]),
            (g["home_team_id"], g["home_abbrev"], g["away_team_id"], g["away_abbrev"]),
        ):
            pid = _starter_for(g, tid)
            if pid:
                entries.append({
                    "player_id": pid, "team_id": tid, "team_abbrev": tab,
                    "opp_team_id": opp_tid, "opp_abbrev": opp_ab,
                })
    if not entries:
        return {"starters": [], "n_teams": 0}

    baselines = _league_baselines(lg)

    # Season pitcher aggregates for the charted starters — same column set and
    # aggregator the /leaders pitching board uses, filtered to these arms.
    pids = list({e["player_id"] for e in entries})
    qm = ",".join("?" for _ in pids)
    pit_rows = db.fetchall(
        f"""SELECT p.id as player_id, p.name as player_name, p.throws as throws,
                  t.id as team_id,
                  COUNT(ps.game_id) as g,
                  SUM(ps.batters_faced) as bf, SUM(ps.outs_recorded) as outs,
                  SUM(ps.hits_allowed) as h, SUM(ps.runs_allowed) as r,
                  SUM(ps.er) as er, SUM(ps.bb) as bb, SUM(ps.k) as k,
                  SUM(ps.hr_allowed) as hr_allowed,
                  COALESCE(SUM(ps.hbp_allowed),0) as hbp_allowed,
                  COALESCE(SUM(ps.unearned_runs),0) as uer,
                  COALESCE(SUM(ps.er_arc1),0) as er_arc1, COALESCE(SUM(ps.er_arc2),0) as er_arc2, COALESCE(SUM(ps.er_arc3),0) as er_arc3,
                  COALESCE(SUM(ps.k_arc1),0)  as k_arc1,  COALESCE(SUM(ps.k_arc2),0)  as k_arc2,  COALESCE(SUM(ps.k_arc3),0)  as k_arc3,
                  COALESCE(SUM(ps.fo_arc1),0) as fo_arc1, COALESCE(SUM(ps.fo_arc2),0) as fo_arc2, COALESCE(SUM(ps.fo_arc3),0) as fo_arc3,
                  COALESCE(SUM(ps.bf_arc1),0) as bf_arc1, COALESCE(SUM(ps.bf_arc2),0) as bf_arc2, COALESCE(SUM(ps.bf_arc3),0) as bf_arc3,
                  COALESCE(SUM(ps.is_starter),0) as gs,
                  COALESCE(SUM(ps.singles_allowed),0) as singles_allowed,
                  COALESCE(SUM(ps.doubles_allowed),0) as doubles_allowed,
                  COALESCE(SUM(ps.triples_allowed),0) as triples_allowed
           FROM {_REG_PSTATS_DEDUP_SQL} ps
           JOIN players p ON ps.player_id = p.id
           JOIN teams   t ON ps.team_id = t.id
           WHERE p.id IN ({qm})
           GROUP BY p.id""", tuple(pids))
    _aggregate_pitcher_rows(pit_rows, _pitcher_wl_map(), baselines=baselines)
    by_pid = {r["player_id"]: r for r in pit_rows}
    # Name/throws for every charted starter (a rookie with no log yet won't
    # appear in the aggregate query, but still needs a chart row).
    meta = {r["id"]: r for r in db.fetchall(
        f"SELECT id, name, throws FROM players WHERE id IN ({qm})", tuple(pids))}

    # Opponent offense: rank every team in scope by team wOBA (1 = best
    # offense), reusing the batter aggregator exactly as /teams/stats does.
    lg_where = "WHERE t.league = ? " if lg else ""
    lg_param = (lg,) if lg else ()
    team_bat = db.fetchall(
        f"""SELECT t.id as team_id, t.abbrev as team_abbrev,
                   COUNT(DISTINCT bs.game_id) as g,
                   SUM(bs.pa) as pa, SUM(bs.ab) as ab, SUM(bs.hits) as h,
                   SUM(bs.doubles) as d2, SUM(bs.triples) as d3, SUM(bs.hr) as hr,
                   SUM(bs.runs) as r, SUM(bs.rbi) as rbi,
                   SUM(bs.bb) as bb, SUM(bs.k) as k,
                   COALESCE(SUM(bs.hbp),0) as hbp,
                   COALESCE(SUM(bs.sb),0) as sb, COALESCE(SUM(bs.cs),0) as cs
              FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0)=0) bs
              JOIN teams t ON bs.team_id = t.id
              {lg_where}
             GROUP BY t.id""", lg_param)
    _aggregate_batter_rows(team_bat, baselines=baselines)
    n_teams = len(team_bat)
    ranked = sorted(team_bat, key=lambda r: -(r.get("woba") or 0))
    woba_rank = {r["team_id"]: i + 1 for i, r in enumerate(ranked)}
    team_off = {r["team_id"]: r for r in team_bat}

    # League run reference for the value score (league RA/27 == league mean
    # xRA by the aggregator's anchor; falls back to league ERA, then 0).
    league_ra = baselines.get("league_werra") or baselines.get("era") or 0.0

    starters = []
    for e in entries:
        prow = by_pid.get(e["player_id"])
        m = meta.get(e["player_id"]) or {}
        opp = team_off.get(e["opp_team_id"]) or {}
        opp_woba_plus = opp.get("woba_plus")
        has_stats = bool(prow and (prow.get("outs") or 0) > 0)

        if has_stats:
            outs = prow["outs"]
            ip = outs / 3.0
            era = 27.0 * (prow.get("er") or 0) / outs
            whip = 3.0 * ((prow.get("bb") or 0) + (prow.get("h") or 0)) / outs
            kbb = prow.get("k_minus_bb_pct")
            kpct = prow.get("k_pct")
            xra = prow.get("xra")
            # Value = pitcher skill (K-BB%, run prevention, WHIP) + a matchup
            # nudge from the opponent's offense (tougher offense lowers it).
            skill = (100.0 * (kbb or 0.0)
                     - 8.0 * ((xra if xra is not None else league_ra) - (league_ra or 0.0))
                     - 10.0 * (whip - 1.30))
            ref = opp_woba_plus if opp_woba_plus is not None else 100.0
            matchup = (100.0 - ref) * 0.15
            value = skill + matchup
        else:
            ip = era = whip = kbb = kpct = xra = value = None

        starters.append({
            "player_id": e["player_id"],
            "name": (prow["player_name"] if prow else m.get("name")) or "—",
            "throws": (m.get("throws") or (prow.get("throws") if prow else None) or ""),
            "team": e["team_abbrev"],
            "opp": e["opp_abbrev"],
            "ip": ip, "era": era, "whip": whip,
            "k_pct": kpct, "k_minus_bb_pct": kbb,
            "opp_off_rank": woba_rank.get(e["opp_team_id"]),
            "opp_k_pct": opp.get("k_pct"),
            "value": value, "has_stats": has_stats,
            "rank": None, "t_shallow": False, "t_medium": False, "t_deep": False,
        })

    # Rank the arms with a value score; nest the tiers by rank-percentile so
    # deep ⊇ medium ⊇ shallow (deep = most inclusive, like FanGraphs 15-team).
    scored = [s for s in starters if s["value"] is not None]
    scored.sort(key=lambda s: -s["value"])
    n = len(scored)
    for i, s in enumerate(scored):
        s["rank"] = i + 1
        pct = (i / n) if n else 1.0
        s["t_shallow"] = pct < 0.40
        s["t_medium"] = pct < 0.60
        s["t_deep"] = pct < 0.85
    unscored = [s for s in starters if s["value"] is None]
    return {"starters": scored + unscored, "n_teams": n_teams}


@app.route("/sp-chart")
@_html_cache
def sp_chart():
    """Daily SP Chart — projected starters for a game day, ranked for streaming."""
    all_leagues = _all_leagues()
    league_arg = request.args.get("league") or "all"
    selected_league = league_arg if league_arg in all_leagues else "all"

    def _valid_iso(d):
        try:
            _dt.date.fromisoformat(d)
            return True
        except (ValueError, TypeError):
            return False

    req_date = request.args.get("date")
    view_date = (req_date if (req_date and _valid_iso(req_date))
                 else _next_unplayed_date(selected_league))

    data = _build_sp_chart(view_date, selected_league)

    view_date_label = (_dt.date.fromisoformat(view_date).strftime("%A, %B %-d, %Y")
                       if view_date else None)
    prev_day = next_day = None
    if view_date:
        vd = _dt.date.fromisoformat(view_date)
        prev_day = (vd - _dt.timedelta(days=1)).isoformat()
        next_day = (vd + _dt.timedelta(days=1)).isoformat()

    return _serve("sp_chart.html",
                  starters=data["starters"],
                  n_teams=data["n_teams"],
                  all_leagues=all_leagues,
                  selected_league=selected_league,
                  view_date=view_date,
                  view_date_label=view_date_label,
                  prev_day=prev_day,
                  next_day=next_day)


@app.route("/game/<int:game_id>")
@_html_cache
def game_detail(game_id: int):
    game = db.fetchone(
        """SELECT g.*,
                  ht.name as home_name, ht.abbrev as home_abbrev,
                  ht.city as home_city,
                  ht.park_name as home_park_name,
                  ht.park_dimensions as home_park_dimensions,
                  ht.park_shape as home_park_shape,
                  ht.park_quirks as home_park_quirks,
                  ht.park_hr as home_park_hr, ht.park_hits as home_park_hits,
                  at.name as away_name, at.abbrev as away_abbrev,
                  at.city as away_city,
                  wt.name as winner_name
           FROM games g
           JOIN teams ht ON g.home_team_id = ht.id
           JOIN teams at ON g.away_team_id = at.id
           LEFT JOIN teams wt ON g.winner_id = wt.id
           WHERE g.id = ?""", (game_id,)
    )
    if not game:
        abort(404)

    prev_game = db.fetchone(
        """SELECT id FROM games
           WHERE played = 1
             AND (game_date < ? OR (game_date = ? AND id < ?))
           ORDER BY game_date DESC, id DESC LIMIT 1""",
        (game["game_date"], game["game_date"], game_id),
    )
    next_game = db.fetchone(
        """SELECT id FROM games
           WHERE played = 1
             AND (game_date > ? OR (game_date = ? AND id > ?))
           ORDER BY game_date ASC, id ASC LIMIT 1""",
        (game["game_date"], game["game_date"], game_id),
    )

    # Task #58: pull per-phase rows and group them. Phase 0 = regulation;
    # phase N>=1 = super-inning round N. We also build per-phase totals
    # rows (suitable for the Game Totals section in the template).
    away_batting_rows = db.fetchall(
        """SELECT bs.*, p.name as player_name, p.country as player_country,
                  p.bats as player_bats, p.throws as player_throws,
                  CASE WHEN p.is_joker = 1 THEN 'J' ELSE p.position END as position,
                  COALESCE(NULLIF(bs.game_position, ''),
                           CASE WHEN p.is_joker = 1 THEN 'J' ELSE p.position END) AS box_position,
                  -- Joker-identity fallback: legacy rows from before the
                  -- renderer key-mismatch fix have entry_type='starter' on
                  -- joker insertions. Recover the joker tag from
                  -- players.is_joker so the box score still groups them
                  -- correctly (trailing, not mixed in lineup order).
                  CASE WHEN p.is_joker = 1 THEN 'joker'
                       ELSE COALESCE(bs.entry_type, 'starter') END AS entry_type,
                  bs.replaced_player_id AS replaced_player_id,
                  COALESCE(bs.entered_inning, 0) AS entered_inning
           FROM game_batter_stats bs JOIN players p ON bs.player_id = p.id
           WHERE bs.game_id = ? AND bs.team_id = ? ORDER BY bs.phase, bs.id""",
        (game_id, game["away_team_id"]))
    home_batting_rows = db.fetchall(
        """SELECT bs.*, p.name as player_name, p.country as player_country,
                  p.bats as player_bats, p.throws as player_throws,
                  CASE WHEN p.is_joker = 1 THEN 'J' ELSE p.position END as position,
                  COALESCE(NULLIF(bs.game_position, ''),
                           CASE WHEN p.is_joker = 1 THEN 'J' ELSE p.position END) AS box_position,
                  CASE WHEN p.is_joker = 1 THEN 'joker'
                       ELSE COALESCE(bs.entry_type, 'starter') END AS entry_type,
                  bs.replaced_player_id AS replaced_player_id,
                  COALESCE(bs.entered_inning, 0) AS entered_inning
           FROM game_batter_stats bs JOIN players p ON bs.player_id = p.id
           WHERE bs.game_id = ? AND bs.team_id = ? ORDER BY bs.phase, bs.id""",
        (game_id, game["home_team_id"]))
    away_pitching_rows = db.fetchall(
        """SELECT ps.*, p.name as player_name, p.country as player_country,
                  p.throws as player_throws
           FROM game_pitcher_stats ps JOIN players p ON ps.player_id = p.id
           WHERE ps.game_id = ? AND ps.team_id = ? ORDER BY ps.phase, ps.id""",
        (game_id, game["away_team_id"]))
    home_pitching_rows = db.fetchall(
        """SELECT ps.*, p.name as player_name, p.country as player_country,
                  p.throws as player_throws
           FROM game_pitcher_stats ps JOIN players p ON ps.player_id = p.id
           WHERE ps.game_id = ? AND ps.team_id = ? ORDER BY ps.phase, ps.id""",
        (game_id, game["home_team_id"]))

    team_phase_outs_rows = db.fetchall(
        """SELECT team_id, phase, unattributed_outs FROM team_phase_outs
           WHERE game_id = ?""", (game_id,))

    # Batted-ball physics — BIP events with EV/LA/spray for the spray
    # chart. Joined to players for the hover label. Pre-compute plot
    # (x, y) for the SVG so the template doesn't need math beyond
    # cosmetic rendering.
    spray_bips_raw = db.fetchall(
        """SELECT pa.team_id, pa.batter_id, pa.exit_velocity AS ev,
                  pa.launch_angle  AS la, pa.spray_angle  AS spray,
                  pa.hit_type, p.name AS batter_name
           FROM game_pa_log pa
           JOIN players p ON pa.batter_id = p.id
           WHERE pa.game_id = ?
             AND pa.exit_velocity IS NOT NULL
           ORDER BY pa.ab_seq, pa.swing_idx""",
        (game_id,),
    )

    import math as _math
    _OUT_KINDS = {"ground_out", "fly_out", "line_out", "fielders_choice",
                  "double_play", "triple_play"}

    def _hit_class(ht: str) -> str:
        if ht in ("hr", "home_run"):           return "hr"
        if ht in ("double", "triple"):         return "xbh"
        if ht in ("single", "infield_single"): return "single"
        if ht == "error":                       return "error"
        return "out"

    def _bip_distance_ft(ev: float, la: float) -> float:
        """Shared heuristic with o27.engine.park_effects._proxy_distance.
        Kept in sync deliberately — the SVG dot position and the
        gameplay HR/double cutoff must agree on where the ball landed.
        """
        from o27.engine.park_effects import _proxy_distance as _pd
        return _pd(ev or 0, la or 0)

    # SVG layout constants — match the template.
    _SVG_W, _SVG_H = 560.0, 420.0
    _HP_X, _HP_Y = _SVG_W / 2.0, _SVG_H - 30.0
    _FT_TO_PX = 0.85

    def _bip_xy(spray: float, distance_ft: float) -> tuple[float, float]:
        rad = (spray or 0.0) * _math.pi / 180.0
        dx = distance_ft * _math.sin(rad)
        dy = distance_ft * _math.cos(rad)
        return (_HP_X + dx * _FT_TO_PX, _HP_Y - dy * _FT_TO_PX)

    away_bips, home_bips = [], []
    for r in spray_bips_raw:
        d = dict(r)
        dist = _bip_distance_ft(d.get("ev") or 0, d.get("la") or 0)
        x, y = _bip_xy(d.get("spray") or 0.0, dist)
        d["dist_ft"]   = round(dist)
        d["x"]         = round(x, 1)
        d["y"]         = round(y, 1)
        d["hit_class"] = _hit_class(d.get("hit_type") or "")
        if d["team_id"] == game["away_team_id"]:
            away_bips.append(d)
        elif d["team_id"] == game["home_team_id"]:
            home_bips.append(d)

    # Park dimensions for the spray-chart fence. Both teams batted at
    # the home park, so both charts share the same outline. Pre-compute
    # the 5 fence points (LF → LCF → CF → RCF → RF) in SVG coords so
    # the template can draw a path directly.
    import json as _json_loc
    park_dims = {}
    try:
        if game.get("home_park_dimensions"):
            park_dims = _json_loc.loads(game["home_park_dimensions"]) or {}
    except (ValueError, TypeError):
        park_dims = {}
    fence_points = []
    if park_dims:
        # Angles from CF outward — symmetrical around 0°.
        # Foul lines are ±45°; left-center / right-center sit at ±22.5°.
        for (angle_deg, key) in (
            (-45.0, "lf"),
            (-22.5, "lcf"),
            (  0.0, "cf"),
            ( 22.5, "rcf"),
            ( 45.0, "rf"),
        ):
            d_ft = float(park_dims.get(key, 380))
            x, y = _bip_xy(angle_deg, d_ft)
            fence_points.append((round(x, 1), round(y, 1)))

    # Legacy data (pre-Task-#58) often has duplicate rows for the same
    # (player_id, game_id) because the schema lacked a UNIQUE constraint
    # and re-sims of the same game inserted parallel copies. New rows
    # are unique on (player_id, game_id, phase). Aggregate duplicates
    # here so the box score never shows the same player twice in one
    # phase or double-counts totals.
    _BAT_NUM = ("pa", "ab", "runs", "hits", "doubles", "triples",
                "hr", "rbi", "bb", "k", "stays", "outs_recorded",
                "hbp", "sb", "cs", "fo", "multi_hit_abs", "stay_rbi",
                "stay_hits", "gidp", "gitp", "roe", "po", "e", "sh")
    _PIT_NUM = ("batters_faced", "outs_recorded", "hits_allowed",
                "runs_allowed", "er", "bb", "k", "hr_allowed", "pitches",
                "hbp_allowed", "unearned_runs",
                "sb_allowed", "cs_caught", "fo_induced",
                "er_arc1", "er_arc2", "er_arc3",
                "k_arc1",  "k_arc2",  "k_arc3",
                "fo_arc1", "fo_arc2", "fo_arc3",
                "bf_arc1", "bf_arc2", "bf_arc3",
                "ir_inherited", "ir_scored",
                "is_starter")

    def _dedup_by_player_phase(rows: list, num_fields: tuple) -> list:
        merged: dict[tuple, dict] = {}
        order: list[tuple] = []
        for r in rows:
            key = (r["phase"] or 0, r["player_id"])
            if key not in merged:
                merged[key] = dict(r)
                order.append(key)
            else:
                acc = merged[key]
                for f in num_fields:
                    acc[f] = (acc.get(f) or 0) + (r[f] or 0)
        return [merged[k] for k in order]

    def _group_by_phase(rows: list) -> dict:
        out: dict[int, list] = {}
        for r in rows:
            out.setdefault(r["phase"] or 0, []).append(r)
        return out

    def _aggregate_batting(rows: list) -> dict:
        agg = {f: 0 for f in _BAT_NUM}
        for r in rows:
            for f in agg:
                agg[f] += (r[f] or 0)
        return agg

    def _aggregate_pitching(rows: list) -> dict:
        agg = {f: 0 for f in _PIT_NUM}
        for r in rows:
            for f in agg:
                agg[f] += (r[f] or 0)
        return agg

    away_batting_rows = _dedup_by_player_phase(away_batting_rows, _BAT_NUM)
    home_batting_rows = _dedup_by_player_phase(home_batting_rows, _BAT_NUM)
    away_pitching_rows = _dedup_by_player_phase(away_pitching_rows, _PIT_NUM)
    home_pitching_rows = _dedup_by_player_phase(home_pitching_rows, _PIT_NUM)

    # Per-player Game Totals (one row per player across all phases).
    # Spec: "Game Totals — one consolidated row per player across all
    # phases." Distinct from the team-totals row at the bottom of each
    # per-phase table.
    def _consolidate_per_player(rows: list, num_fields: tuple) -> list:
        merged: dict[int, dict] = {}
        order: list[int] = []
        for r in rows:
            pid = r["player_id"]
            if pid not in merged:
                base = dict(r)
                base["phase"] = None  # consolidated row spans phases
                merged[pid] = base
                order.append(pid)
            else:
                acc = merged[pid]
                for f in num_fields:
                    acc[f] = (acc.get(f) or 0) + (r[f] or 0)
        return [merged[k] for k in order]

    away_batting_consolidated = _consolidate_per_player(away_batting_rows, _BAT_NUM)
    home_batting_consolidated = _consolidate_per_player(home_batting_rows, _BAT_NUM)
    away_pitching_consolidated = _consolidate_per_player(away_pitching_rows, _PIT_NUM)
    home_pitching_consolidated = _consolidate_per_player(home_pitching_rows, _PIT_NUM)

    # Run consolidated rows through the shared aggregator helpers so the
    # box score gets the full sabermetric suite (PAVG/OBP/SLG/OPS/wOBA
    # for batters; ERA/FIP/WHIP/K-27 for pitchers). The aggregators expect
    # short-form keys (h, d2, d3, hr_allowed) — map from the SQL column
    # names in-place before calling them.
    baselines = _league_baselines()
    wl = _pitcher_wl_map()

    def _decorate_batters(rows: list) -> None:
        for r in rows:
            r["h"]  = r.get("hits", 0)
            r["d2"] = r.get("doubles", 0)
            r["d3"] = r.get("triples", 0)
            r["g"]  = 1   # one game; aggregator divides by g for some rates
        _aggregate_batter_rows(rows, baselines=baselines)

    def _decorate_pitchers(rows: list) -> None:
        for r in rows:
            r["bf"]   = r.get("batters_faced", 0)
            r["outs"] = r.get("outs_recorded", 0)
            r["h"]    = r.get("hits_allowed", 0)
            r["r"]    = r.get("runs_allowed", 0)
            r["g"]    = 1
        _aggregate_pitcher_rows(rows, wl=wl, baselines=baselines)

    _decorate_batters(away_batting_consolidated)
    _decorate_batters(home_batting_consolidated)
    _decorate_pitchers(away_pitching_consolidated)
    _decorate_pitchers(home_pitching_consolidated)
    # Decorate per-phase rows too so each row in the box score carries
    # GSc / K-BB% / oOPS for the new column set.
    _decorate_pitchers(away_pitching_rows)
    _decorate_pitchers(home_pitching_rows)

    def _decorate_team_totals(rows: list) -> dict:
        """Build the per-team Totals row used in the pitching macro and
        run it through the aggregator so it carries gsc_avg / werra etc."""
        agg = _aggregate_pitching(rows)
        # _aggregate_pitching only sums the _PIT_NUM fields. Stamp the
        # short keys the aggregator expects, then decorate.
        agg["bf"]   = agg.get("batters_faced", 0)
        agg["outs"] = agg.get("outs_recorded", 0)
        agg["h"]    = agg.get("hits_allowed", 0)
        agg["r"]    = agg.get("runs_allowed", 0)
        agg["g"]    = max(1, len(rows))
        _aggregate_pitcher_rows([agg], wl=wl, baselines=baselines)
        return agg

    away_pitching_total = _decorate_team_totals(away_pitching_rows)
    home_pitching_total = _decorate_team_totals(home_pitching_rows)

    away_batting_by_phase = _group_by_phase(away_batting_rows)
    home_batting_by_phase = _group_by_phase(home_batting_rows)
    away_pitching_by_phase = _group_by_phase(away_pitching_rows)
    home_pitching_by_phase = _group_by_phase(home_pitching_rows)

    # Determine which phases to render. Always include 0; include N>=1
    # only if any side actually played that phase (super-inning round).
    all_phases: set[int] = {0}
    for d in (away_batting_by_phase, home_batting_by_phase,
              away_pitching_by_phase, home_pitching_by_phase):
        all_phases.update(d.keys())
    phases = sorted(all_phases)
    si_rounds = max(0, max(phases) if phases else 0)

    # Line score: runs/hits/outs per phase, plus team errors-committed.
    # Errors are stored per-player in game_batter_stats.e (player as a
    # fielder), so the team's E = sum of `e` across that team's batter rows.
    # Outs per phase show how many outs that team used in that round —
    # implicit at 27 for regulation but meaningful for SD/SI rounds where
    # the cap is the banked-outs count.
    def _line_score(b_by_phase: dict) -> dict:
        runs_per = {ph: sum(r["runs"] or 0 for r in rows)
                    for ph, rows in b_by_phase.items()}
        hits_per = {ph: sum(r["hits"] or 0 for r in rows)
                    for ph, rows in b_by_phase.items()}
        errs_per = {ph: sum((r["e"] or 0) for r in rows)
                    for ph, rows in b_by_phase.items()}
        outs_per = {ph: sum((r["outs_recorded"] or 0) for r in rows)
                    for ph, rows in b_by_phase.items()}
        return {
            "runs":   runs_per,
            "hits":   hits_per,
            "errors": errs_per,
            "outs":   outs_per,
            "total_r": sum(runs_per.values()),
            "total_h": sum(hits_per.values()),
            "total_e": sum(errs_per.values()),
        }

    away_line = _line_score(away_batting_by_phase)
    home_line = _line_score(home_batting_by_phase)

    # Game Notes: per-side unattributed outs by phase (CS / FC / pickoff
    # outs the engine couldn't charge to a specific batter).
    notes: list[dict] = []
    team_name_by_id = {
        game["away_team_id"]: game["away_name"],
        game["home_team_id"]: game["home_name"],
    }
    for r in team_phase_outs_rows:
        if (r["unattributed_outs"] or 0) <= 0:
            continue
        phase_label = "Regulation" if r["phase"] == 0 else f"SI Round {r['phase']}"
        notes.append({
            "team":  team_name_by_id.get(r["team_id"], "?"),
            "phase": r["phase"],
            "phase_label": phase_label,
            "outs":  r["unattributed_outs"],
        })

    from o27.engine.weather import Weather
    weather_label = Weather.from_row(game).short_label()

    # Season 2B/3B/HR totals through this game — for the box-score
    # "2B: Konan 2 (9)" / "HR: Smith (12)" annotations, where the
    # parenthetical is the season-to-date count. One round-trip per side.
    _inject_season_xbh(
        away_batting_consolidated,
        _season_xbh_through(game["away_team_id"], game["game_date"], game_id),
    )
    _inject_season_xbh(
        home_batting_consolidated,
        _season_xbh_through(game["home_team_id"], game["game_date"], game_id),
    )
    # Pitcher season W-L through this game — for "(W, 5-3)" on the decision.
    _season_wl = _pitcher_wl_map(through_game=game)

    # Newspaper-style plaintext box score. Built from the consolidated
    # per-player rows and the line-score totals computed above. Rendered
    # in the template as a single <pre> block — no internal HTML chrome.
    from .box_score import render_box_score as _render_box_score
    game_for_box = dict(game)
    game_for_box["weather_label"] = weather_label
    # Decisions map: pitcher_id → "W" / "L". Uses the same canonical
    # attribution as the season W-L map (_season_wl above), so the labeled
    # pitcher is exactly the one whose record includes this game — a loser
    # never reads "(L, 4-0)".
    _decisions: dict[int, str] = {}
    _w_pid, _l_pid = _game_decision_pids(game)
    if _w_pid is not None:
        _decisions[_w_pid] = "W"
    if _l_pid is not None:
        _decisions[_l_pid] = "L"
    # Finisher (O27's save line): winning-team pitcher who recorded terminal
    # outs, shown with his terminal-outs total through this game — "(F, 33)".
    _f_pid, _f_to = _game_finisher(game)
    # AP-newspaper convention: "HR-Trout (1), off Hernandez". Build a
    # {batter_player_id_str → [pitcher last names]} map from pa_log.
    hr_off_map: dict[str, list[str]] = {}
    for row in db.fetchall(
        """SELECT pa.batter_id, p.name AS pitcher_name
           FROM game_pa_log pa
           JOIN players p ON pa.pitcher_id = p.id
           WHERE pa.game_id = ? AND pa.hit_type IN ('hr','home_run')
           ORDER BY pa.ab_seq, pa.swing_idx""",
        (game_id,),
    ):
        full = (row["pitcher_name"] or "").strip()
        last = full.rsplit(" ", 1)[-1] if full else ""
        if not last:
            continue
        hr_off_map.setdefault(str(row["batter_id"]), []).append(last)

    # Stamp the nickel's window start-out(s) onto his batting row so the
    # Powerplays footer can say WHEN (which team-out) the deployment opened.
    _pp_starts = {
        r["player_id"]: (r["pp_start_outs"] or "")
        for r in db.fetchall(
            "SELECT player_id, pp_start_outs FROM game_power_play_stats "
            "WHERE game_id = ? AND pp_deploys > 0", (game_id,))
    }
    if _pp_starts:
        for _r in (away_batting_consolidated + home_batting_consolidated):
            if _r.get("player_id") in _pp_starts:
                _r["pp_start_outs"] = _pp_starts[_r["player_id"]]

    # Cricket-style RRR/3O "Pressure Curve" for the team batting SECOND (the
    # chaser — could be home or away). Reconstructed at render time from the
    # chaser's regulation PA log; the fielding side has finished batting so its
    # score is fixed and the chaser's running total falls out of score_diff.
    # None on ties / unknown bat order / legacy games without a stamped PA log.
    from .box_score import compute_chase_rrr
    from o27.stats.team import required_run_rate_3o
    rrr_summary = None
    target_runs = None
    chaser_half_label = None
    chaser_is_home = None
    hbf = game.get("home_bats_first")
    if hbf is not None and game.get("home_score") is not None \
            and game.get("away_score") is not None:
        home_bats_first = bool(hbf)
        chaser_is_home = not home_bats_first
        chaser_half_label = "top" if home_bats_first else "bottom"
        chaser_team_id = game["away_team_id"] if home_bats_first else game["home_team_id"]
        first_team_final = game["home_score"] if home_bats_first else game["away_score"]
        target_runs = first_team_final + 1
        chase_rows = db.fetchall(
            """SELECT outs_after, score_diff_after FROM game_pa_log
               WHERE game_id = ? AND phase = 0 AND team_id = ?
               ORDER BY ab_seq, swing_idx""",
            (game_id, chaser_team_id),
        )
        rrr_summary = compute_chase_rrr(chase_rows, first_team_final)

    box_score_text = _render_box_score(
        game=game_for_box,
        phases=phases,
        away_line=away_line,
        home_line=home_line,
        away_batting=away_batting_consolidated,
        home_batting=home_batting_consolidated,
        away_pitching=away_pitching_consolidated,
        home_pitching=home_pitching_consolidated,
        decisions=_decisions,
        hr_off_pitchers=hr_off_map,
        season_wl=_season_wl,
        finisher_pid=_f_pid,
        finisher_to=_f_to,
        rrr_summary=rrr_summary,
    )

    # Cricket-idiom view of the same game (out = wicket, total bases = a
    # batter's innings, pitcher figures = outs-for-runs). Pure render over the
    # persisted tables; never let it break the page.
    try:
        from o27v2.web.cricket_card import render_cricket_card
        cricket_card_text = render_cricket_card(game_id, db)
    except Exception:
        cricket_card_text = None

    # Pesäpallo-style scoring events log — one row per run that crossed
    # the plate during this game. Joined to players for display names.
    scoring_events = db.fetchall(
        """SELECT se.seq, se.half, se.outs_before, se.runner_from_base,
                  se.visitors_score, se.home_score,
                  b.name AS batter_name, b.id AS batter_id,
                  r.name AS runner_name, r.id AS runner_id
           FROM game_scoring_events se
           JOIN players b ON se.batter_id = b.id
           JOIN players r ON se.runner_id = r.id
           WHERE se.game_id = ?
           ORDER BY se.seq""",
        (game_id,),
    )

    # Inline RRR/3O on each run the chaser scored — the required runs-per-3-outs
    # to win, computed at the moment of the run (outs_before, chaser's new score
    # vs the target). Left None for the first-batting side's runs (no target yet)
    # and when bat order / scores are unknown. The key is always present so the
    # template can render a dash uniformly.
    for ev in scoring_events:
        ev["rrr_3o"] = None
    if target_runs is not None:
        for ev in scoring_events:
            if ev.get("half") != chaser_half_label:
                continue
            chaser_runs = ev["home_score"] if chaser_is_home else ev["visitors_score"]
            ev["rrr_3o"] = required_run_rate_3o(
                target_runs, chaser_runs, ev.get("outs_before") or 0)

    # Luck Ledger — estimated-vs-actual bases ("deserve-to-win") from the
    # EV/LA contact physics on game_pa_log. None on legacy games without
    # stamped batted-ball data, in which case the template skips the panel.
    try:
        from o27v2.analytics.luck_ledger import build_game_ledger
        luck_ledger = build_game_ledger(game_id)
    except Exception:
        luck_ledger = None

    # Runs by three out group, from the scoring log. Runs the log does not
    # place in outs 1 to 27 (super innings) go in an Extra column.
    groups = {"away": [0] * 9, "home": [0] * 9, "away_extra": 0, "home_extra": 0, "extra": False}
    if game["played"]:
        pv = ph = 0
        for ev in db.fetchall(
            "SELECT outs_before, visitors_score, home_score FROM game_scoring_events "
            "WHERE game_id = ? ORDER BY seq", (game_id,)):
            i = (ev["outs_before"] or 0) // 3
            dv, dh = (ev["visitors_score"] or 0) - pv, (ev["home_score"] or 0) - ph
            pv, ph = ev["visitors_score"] or 0, ev["home_score"] or 0
            if i < 9:
                groups["away"][i] += max(dv, 0); groups["home"][i] += max(dh, 0)
        groups["away_extra"] = (game["away_score"] or 0) - sum(groups["away"])
        groups["home_extra"] = (game["home_score"] or 0) - sum(groups["home"])
        groups["extra"] = bool(groups["away_extra"] or groups["home_extra"])

    return _serve(
        "game.html",
        game=game,
        phases=phases,
        si_rounds=si_rounds,
        away_batting_by_phase=away_batting_by_phase,
        home_batting_by_phase=home_batting_by_phase,
        away_pitching_by_phase=away_pitching_by_phase,
        home_pitching_by_phase=home_pitching_by_phase,
        away_batting_total=_aggregate_batting(away_batting_rows),
        home_batting_total=_aggregate_batting(home_batting_rows),
        away_pitching_total=away_pitching_total,
        home_pitching_total=home_pitching_total,
        away_batting_consolidated=away_batting_consolidated,
        home_batting_consolidated=home_batting_consolidated,
        away_pitching_consolidated=away_pitching_consolidated,
        home_pitching_consolidated=home_pitching_consolidated,
        away_line=away_line,
        home_line=home_line,
        game_notes=notes,
        weather_label=weather_label,
        box_score_text=box_score_text,
        cricket_card_text=cricket_card_text,
        away_bips=away_bips,
        home_bips=home_bips,
        park_dims=park_dims,
        fence_points=fence_points,
        scoring_events=scoring_events,
        rrr_summary=rrr_summary,
        luck_ledger=luck_ledger,
        groups=groups,
        prev_game_id=(prev_game["id"] if prev_game else None),
        next_game_id=(next_game["id"] if next_game else None),
    )


_PBP_PITCH = {"BALL": "B", "CALLED STRIKE": "C", "SWINGING STRIKE": "S", "FOUL": "F"}


def _parse_pbp(text: str | None) -> list[dict]:
    """Turn the stored play log text into halves of plate appearances for the
    Play log table. Each plate appearance carries the outs and bases when it
    began, the pitch sequence as letters, and what happened in sentences.
    The box score the engine appends after GAME OVER is left out; the Game
    page shows it. Returns [] when nothing parses, and the page then shows
    the stored text as written."""
    import re
    halves: list[dict] = []
    half = pa = None
    for raw in (text or "").split("\n"):
        line = raw.rstrip()
        bare = line.strip()
        if not bare or set(bare) <= set("─=-"):
            continue
        if bare.startswith("GAME OVER") or bare == "LINE SCORE":
            break
        m = re.match(r"--- Now batting: (.+?) ---$", bare)
        if m:
            if half is None:
                half = {"title": "Play log", "pas": [], "summary": ""}
                halves.append(half)
            pa = {"batter": m.group(1), "outs": None, "bases": "", "pitches": [], "events": []}
            half["pas"].append(pa)
            continue
        m = re.match(r"\[(\d+) outs? \| [^|]* \| ([^\]]*)\] (.+)$", bare)
        if m and pa is not None:
            if pa["outs"] is None:
                pa["outs"] = int(m.group(1))
                pa["bases"] = "" if m.group(2).strip() == "empty" else m.group(2).strip()
            ev = m.group(3).strip()
            if ev in _PBP_PITCH:
                pa["pitches"].append(_PBP_PITCH[ev])
            else:
                pa["last"] = ev.capitalize()
            continue
        if line.startswith("  ") and pa is not None:
            if "Count:" in bare:
                continue
            # The engine shouts some phrases (PITCHING CHANGE, WALK). Sentence case them.
            pa["events"].append(re.sub(r"[A-Z][A-Z]+(?: [A-Z][A-Z]+)*", lambda w: w.group(0).capitalize(), bare.rstrip(".")))
            continue
        m = re.match(r"(?:TOP|BOTTOM) HALF \| (.+)$", bare)
        if m or (not line.startswith((" ", "[")) and "|" not in bare and "—" not in bare and len(bare) < 60 and bare.isupper() and bare != "HALFTIME"):
            half = {"title": (m.group(1).capitalize() if m else bare.capitalize()), "pas": [], "summary": ""}
            if m:
                half["title"] = m.group(1)[0].upper() + m.group(1)[1:]
            halves.append(half)
            pa = None
            continue
        if bare.startswith("End of") and half is not None:
            half["summary"] = re.sub(r"\((s)\)", r"\1", bare.split("—", 1)[-1].split("|")[0].strip())
            continue
    for h in halves:
        for x in h["pas"]:
            if not x["events"] and x.get("last"):
                x["events"].append(x["last"])
            if x["outs"] is None:
                x["outs"] = ""
    return [h for h in halves if h["pas"]]


@app.route("/game/<int:game_id>/pbp")
def game_pbp(game_id: int):
    """Read-only full text play-by-play for a completed game. The blob is
    rendered by the engine at sim time and stored in game_pbp; games
    simulated before that landed have no row and get a friendly notice."""
    game = db.fetchone(
        """SELECT g.id, g.played, g.game_date,
                  ht.abbrev as home_abbrev, at.abbrev as away_abbrev,
                  ht.name as home_name, at.name as away_name,
                  g.home_score, g.away_score
           FROM games g
           JOIN teams ht ON g.home_team_id = ht.id
           JOIN teams at ON g.away_team_id = at.id
           WHERE g.id = ?""", (game_id,)
    )
    if not game:
        abort(404)
    row = db.fetchone("SELECT pbp_text FROM game_pbp WHERE game_id = ?", (game_id,))
    return _serve(
        "pbp.html",
        game=game,
        pbp_text=(row["pbp_text"] if row else None),
        halves=_parse_pbp(row["pbp_text"] if row else None),
    )


@app.route("/game/<int:game_id>/scorecard")
def game_scorecard(game_id: int):
    """Read-only visual scorecard (inline SVG) for a completed game.

    Built from the persisted text play-by-play (`game_pbp`) — the same blob
    the /pbp view serves — parsed into per-PA records and laid out by
    `o27.render.svg_scorecard`. Gated behind a link from the box score so the
    parse/render cost never touches the main game page. Games simulated in
    "lite" mode have no stored PBP and get a friendly notice.

    Note: the half→side mapping is by the PBP's "TOP/BOTTOM HALF" label, not
    batting order, so home-bats-first games render on the correct side.
    """
    from o27.render.svg_scorecard import extract_pa_records, render_scorecard

    game = db.fetchone(
        """SELECT g.id, g.played, g.game_date,
                  g.home_team_id, g.away_team_id,
                  g.home_score, g.away_score, g.winner_id,
                  g.away_declared_at, g.home_declared_at,
                  ht.abbrev as home_abbrev, at.abbrev as away_abbrev,
                  ht.name as home_name, at.name as away_name
           FROM games g
           JOIN teams ht ON g.home_team_id = ht.id
           JOIN teams at ON g.away_team_id = at.id
           WHERE g.id = ?""", (game_id,)
    )
    if not game:
        abort(404)

    row = db.fetchone("SELECT pbp_text FROM game_pbp WHERE game_id = ?", (game_id,))
    pbp_text = row["pbp_text"] if row else None

    scorecard_visitors = scorecard_home = ""
    if pbp_text:
        # The 12-row lineup column is the base batting order — jokers render
        # as in-cell glyphs (J), not lineup rows — in first-appearance order.
        # Jokers are tagged by roster_slot='joker' (is_joker is legacy/unset
        # in the modern schema), so exclude both. Names must be the full
        # engine name so they match the PBP's "Now batting: <name>" lines the
        # records are keyed on.
        def _lineup(team_id: int) -> list[dict]:
            lr = db.fetchall(
                """SELECT p.name AS name, p.position AS pos, MIN(bs.id) AS ord
                   FROM game_batter_stats bs JOIN players p ON bs.player_id = p.id
                   WHERE bs.game_id = ? AND bs.team_id = ?
                     AND COALESCE(p.is_joker, 0) = 0
                     AND COALESCE(p.roster_slot, '') <> 'joker'
                   GROUP BY bs.player_id
                   ORDER BY ord
                   LIMIT 12""",
                (game_id, team_id),
            )
            return [{"name": r["name"], "pos": (r["pos"] or "")} for r in lr]

        # Pitcher arc = each opposing pitcher's appearance window on the
        # batting side's out ruler. A team's batters are faced by the OTHER
        # team's pitchers, so the visitors' arc is built from the home staff
        # (and vice-versa). game_pitcher_stats.outs_recorded summed in
        # first-appearance order gives the contiguous windows; a pitcher with
        # split spells collapses to one window (a fair approximation without
        # the live renderer's per-spell tracking).
        def _arc(team_id: int) -> list[tuple[int, int, str]]:
            pr = db.fetchall(
                """SELECT p.name AS name, SUM(ps.outs_recorded) AS outs,
                          MIN(ps.id) AS ord
                   FROM game_pitcher_stats ps JOIN players p ON ps.player_id = p.id
                   WHERE ps.game_id = ? AND ps.team_id = ?
                   GROUP BY ps.player_id
                   HAVING outs > 0
                   ORDER BY ord""",
                (game_id, team_id),
            )
            arc: list[tuple[int, int, str]] = []
            start = 0
            for r in pr:
                end = start + int(r["outs"] or 0)
                last = (r["name"] or "").split()[-1] if r["name"] else ""
                arc.append((start, end, last))
                start = end
            return arc

        try:
            pa_records = extract_pa_records(pbp_text.split("\n"))
            cards = render_scorecard(
                visitors_name=game["away_name"],
                home_name=game["home_name"],
                visitors_lineup=_lineup(game["away_team_id"]),
                home_lineup=_lineup(game["home_team_id"]),
                pa_records=pa_records,
                declared_visitors=game["away_declared_at"],
                declared_home=game["home_declared_at"],
                visitors_pitcher_arc=_arc(game["home_team_id"]),
                home_pitcher_arc=_arc(game["away_team_id"]),
            )
            scorecard_visitors = cards.get("visitors", "")
            scorecard_home = cards.get("home", "")
        except Exception:
            # The scorecard is a nice-to-have; never 500 the page over it.
            scorecard_visitors = scorecard_home = ""

    return _serve(
        "game_scorecard.html",
        game=game,
        scorecard_visitors=scorecard_visitors,
        scorecard_home=scorecard_home,
    )


# ---------------------------------------------------------------------------
# Markdown text-export endpoints — for forum / GitHub / LLM paste.
# Each returns Content-Type: text/plain; charset=utf-8 so browsers display
# the markdown source verbatim instead of trying to render it as HTML.
# ---------------------------------------------------------------------------

def _md_response(text: str):
    return Response(text, mimetype="text/plain; charset=utf-8")


@app.route("/game/<int:game_id>/export.md")
def game_detail_export(game_id: int):
    """Markdown box-score export. Re-uses the same data-prep as the HTML
    route but skips the phase splits, navigation, game notes, etc."""
    game = db.fetchone(
        """SELECT g.*,
                  ht.name as home_name, ht.abbrev as home_abbrev,
                  ht.city as home_city,
                  ht.park_name as home_park_name,
                  at.name as away_name, at.abbrev as away_abbrev,
                  at.city as away_city
           FROM games g
           JOIN teams ht ON g.home_team_id = ht.id
           JOIN teams at ON g.away_team_id = at.id
           WHERE g.id = ?""", (game_id,)
    )
    if not game:
        abort(404)

    away_b = db.fetchall(
        """SELECT bs.*, p.name as player_name,
                  CASE WHEN p.is_joker = 1 THEN 'J' ELSE p.position END as position
           FROM game_batter_stats bs JOIN players p ON bs.player_id = p.id
           WHERE bs.game_id = ? AND bs.team_id = ?""",
        (game_id, game["away_team_id"]))
    home_b = db.fetchall(
        """SELECT bs.*, p.name as player_name,
                  CASE WHEN p.is_joker = 1 THEN 'J' ELSE p.position END as position
           FROM game_batter_stats bs JOIN players p ON bs.player_id = p.id
           WHERE bs.game_id = ? AND bs.team_id = ?""",
        (game_id, game["home_team_id"]))
    away_p = db.fetchall(
        """SELECT ps.*, p.name as player_name
           FROM game_pitcher_stats ps JOIN players p ON ps.player_id = p.id
           WHERE ps.game_id = ? AND ps.team_id = ?""",
        (game_id, game["away_team_id"]))
    home_p = db.fetchall(
        """SELECT ps.*, p.name as player_name
           FROM game_pitcher_stats ps JOIN players p ON ps.player_id = p.id
           WHERE ps.game_id = ? AND ps.team_id = ?""",
        (game_id, game["home_team_id"]))

    # Consolidate per-player across phases. Same shape as game_detail's
    # _consolidate_per_player but inlined here so the export is independent.
    _BAT_NUM = ("pa", "ab", "runs", "hits", "doubles", "triples", "hr",
                "rbi", "bb", "k", "stays", "outs_recorded", "hbp", "sb",
                "cs", "fo", "multi_hit_abs", "stay_rbi", "stay_hits",
                "roe", "po", "e", "gidp", "gitp", "sh")
    _PIT_NUM = ("batters_faced", "outs_recorded", "hits_allowed",
                "runs_allowed", "er", "bb", "k", "hr_allowed", "pitches",
                "hbp_allowed", "unearned_runs", "sb_allowed", "cs_caught",
                "fo_induced",
                "er_arc1", "er_arc2", "er_arc3",
                "k_arc1",  "k_arc2",  "k_arc3",
                "fo_arc1", "fo_arc2", "fo_arc3",
                "bf_arc1", "bf_arc2", "bf_arc3",
                "ir_inherited", "ir_scored", "is_starter")

    def _consolidate(rows, num_fields):
        merged: dict[int, dict] = {}
        order: list[int] = []
        for r in rows:
            pid = r["player_id"]
            if pid not in merged:
                merged[pid] = dict(r)
                order.append(pid)
            else:
                acc = merged[pid]
                for f in num_fields:
                    acc[f] = (acc.get(f) or 0) + (r[f] or 0)
        return [merged[k] for k in order]

    away_b_c = _consolidate(away_b, _BAT_NUM)
    home_b_c = _consolidate(home_b, _BAT_NUM)
    away_p_c = _consolidate(away_p, _PIT_NUM)
    home_p_c = _consolidate(home_p, _PIT_NUM)

    # Season-to-date 2B/3B/HR (parenthetical in the annotations) and the
    # pitcher's season W-L through this game (shown on the decision).
    _inject_season_xbh(
        away_b_c, _season_xbh_through(game["away_team_id"], game["game_date"], game_id))
    _inject_season_xbh(
        home_b_c, _season_xbh_through(game["home_team_id"], game["game_date"], game_id))
    season_wl = _pitcher_wl_map(through_game=game)

    # Decorate the pitcher rows so each carries gsc_avg.
    baselines = _league_baselines()
    for rows in (away_p_c, home_p_c):
        for r in rows:
            r["bf"]   = r.get("batters_faced", 0)
            r["outs"] = r.get("outs_recorded", 0)
            r["h"]    = r.get("hits_allowed", 0)
            r["r"]    = r.get("runs_allowed", 0)
            r["g"]    = 1
        _aggregate_pitcher_rows(rows, baselines=baselines)

    # Line score per phase.
    phases_set = {0}
    for rs in (away_b, home_b, away_p, home_p):
        for r in rs:
            phases_set.add(r["phase"] or 0)
    phases = sorted(phases_set)

    def _line(b_rows):
        runs = {p: 0 for p in phases}
        hits = {p: 0 for p in phases}
        errs = {p: 0 for p in phases}
        for r in b_rows:
            ph = r["phase"] or 0
            runs[ph] = runs.get(ph, 0) + (r["runs"] or 0)
            hits[ph] = hits.get(ph, 0) + (r["hits"] or 0)
            errs[ph] = errs.get(ph, 0) + (r["e"] or 0)
        return {
            "runs":   runs, "hits": hits, "errors": errs,
            "total_r": sum(runs.values()),
            "total_h": sum(hits.values()),
            "total_e": sum(errs.values()),
        }

    # HR-off-pitcher map from pa_log — same shape as game_detail builds.
    hr_off_map_md: dict[str, list[str]] = {}
    for row in db.fetchall(
        """SELECT pa.batter_id, p.name AS pitcher_name
           FROM game_pa_log pa
           JOIN players p ON pa.pitcher_id = p.id
           WHERE pa.game_id = ? AND pa.hit_type IN ('hr','home_run')
           ORDER BY pa.ab_seq, pa.swing_idx""",
        (game_id,),
    ):
        full = (row["pitcher_name"] or "").strip()
        last = full.rsplit(" ", 1)[-1] if full else ""
        if not last:
            continue
        hr_off_map_md.setdefault(str(row["batter_id"]), []).append(last)

    _f_pid_md, _f_to_md = _game_finisher(game)
    return _md_response(text_export.export_box_score(
        dict(game),
        away_p_c, home_p_c,
        away_b_c, home_b_c,
        _line(away_b), _line(home_b),
        phases,
        hr_off_pitchers=hr_off_map_md,
        season_wl=season_wl,
        finisher_pid=_f_pid_md,
        finisher_to=_f_to_md,
    ))


@app.route("/player/<int:player_id>/export.md")
def player_detail_export(player_id: int):
    """Markdown player season card."""
    player = db.fetchone(
        """SELECT p.*, t.abbrev as team_abbrev, t.name as team_name, t.id as team_id
           FROM players p JOIN teams t ON p.team_id = t.id WHERE p.id = ?""",
        (player_id,))
    if not player:
        abort(404)

    bt = db.fetchone(
        """SELECT COUNT(*) as g, SUM(pa) as pa, SUM(ab) as ab, SUM(hits) as h,
                  SUM(doubles) as d2, SUM(triples) as d3, SUM(hr) as hr,
                  SUM(runs) as r, SUM(rbi) as rbi, SUM(bb) as bb, SUM(k) as k,
                  SUM(stays) as stays,
                  COALESCE(SUM(hbp),0) as hbp,
                  COALESCE(SUM(sb),0)  as sb,
                  COALESCE(SUM(cs),0)  as cs,
                  COALESCE(SUM(fo),0)  as fo,
                  COALESCE(SUM(multi_hit_abs),0) as mhab,
                  COALESCE(SUM(stay_rbi),0)     as stay_rbi,
                  COALESCE(SUM(stay_hits),0)    as stay_hits,
                  COALESCE(SUM(c2_strand_out),0)    as c2_strand_out
           FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0) WHERE player_id = ?""", (player_id,))
    fld = db.fetchone(
        """SELECT COALESCE(SUM(po),0) AS po, COALESCE(SUM(a),0) AS a, COALESCE(SUM(e),0) AS e
           FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0) WHERE player_id = ?""", (player_id,))
    pt = db.fetchone(
        f"""SELECT COUNT(*) as g, SUM(batters_faced) as bf, SUM(outs_recorded) as outs,
                   SUM(hits_allowed) as h, SUM(runs_allowed) as r, SUM(er) as er,
                   SUM(bb) as bb, SUM(k) as k, SUM(hr_allowed) as hr_allowed,
                   COALESCE(SUM(hbp_allowed),0) as hbp_allowed,
                   COALESCE(SUM(unearned_runs),0) as unearned_runs,
                   COALESCE(SUM(unearned_runs),0) as uer,
                   COALESCE(SUM(sb_allowed),0) as sb_allowed,
                   COALESCE(SUM(cs_caught),0) as cs_caught,
                   COALESCE(SUM(fo_induced),0) as fo_induced,
                   COALESCE(SUM(pitches),0) as pitches,
                   COALESCE(SUM(er_arc1),0) as er_arc1, COALESCE(SUM(er_arc2),0) as er_arc2, COALESCE(SUM(er_arc3),0) as er_arc3,
                   COALESCE(SUM(k_arc1),0) as k_arc1, COALESCE(SUM(k_arc2),0) as k_arc2, COALESCE(SUM(k_arc3),0) as k_arc3,
                   COALESCE(SUM(fo_arc1),0) as fo_arc1, COALESCE(SUM(fo_arc2),0) as fo_arc2, COALESCE(SUM(fo_arc3),0) as fo_arc3,
                   COALESCE(SUM(bf_arc1),0) as bf_arc1, COALESCE(SUM(bf_arc2),0) as bf_arc2, COALESCE(SUM(bf_arc3),0) as bf_arc3,
                   COALESCE(SUM(is_starter),0) as gs,
                   COALESCE(SUM(singles_allowed),0) as singles_allowed,
                   COALESCE(SUM(doubles_allowed),0) as doubles_allowed,
                   COALESCE(SUM(triples_allowed),0) as triples_allowed,
                   COALESCE(AVG(NULLIF(fastball_pct,0)),0) as fastball_pct,
                   COALESCE(AVG(NULLIF(breaking_pct,0)),0) as breaking_pct,
                   COALESCE(AVG(NULLIF(offspeed_pct,0)),0) as offspeed_pct,
                   COALESCE(SUM(wb_faced),0)   as wb_faced,
                   COALESCE(SUM(wb_runs),0)    as wb_runs,
                   COALESCE(SUM(ir_inherited),0)  as ir_inherited,
                   COALESCE(SUM(ir_scored),0)     as ir_scored,
                   COALESCE(SUM(terminal_outs),0) as terminal_outs,
                   COALESCE(SUM(quality_finish),0) as quality_finish,
                   COALESCE(SUM(lead_entries),0)  as lead_entries,
                   COALESCE(SUM(lead_held),0)     as lead_held
            FROM {_REG_PSTATS_DEDUP_SQL} ps WHERE ps.player_id = ?""", (player_id,))

    baselines = _league_baselines()
    wl = _pitcher_wl_map()

    bt_totals = None
    if bt and bt["pa"]:
        bt_totals = dict(bt)
        bt_totals["position"]         = player.get("position")
        bt_totals["defense"]          = player.get("defense")
        bt_totals["defense_infield"]  = player.get("defense_infield")
        bt_totals["defense_outfield"] = player.get("defense_outfield")
        bt_totals["defense_catcher"]  = player.get("defense_catcher")
        _aggregate_batter_rows([bt_totals], baselines=baselines)

    pt_totals = None
    if pt and pt["outs"]:
        pt_totals = dict(pt)
        pt_totals["player_id"] = player_id
        _aggregate_pitcher_rows([pt_totals], wl=wl, baselines=baselines)

    po_v = (fld["po"] if fld else 0) or 0
    a_v  = (fld["a"]  if fld and "a" in fld.keys() else 0) or 0
    e_v  = (fld["e"]  if fld else 0) or 0
    fld_totals = {
        "po": po_v,
        "a":  a_v,
        "e":  e_v,
        "chances": po_v + a_v + e_v,
        "fld_pct": ((po_v + a_v) / (po_v + a_v + e_v)) if (po_v + a_v + e_v) > 0 else None,
    }

    batting_log = db.fetchall(
        """SELECT bs.*, g.game_date, g.id as game_id, g.home_team_id, g.away_team_id,
                  ht.abbrev as home_abbrev, at.abbrev as away_abbrev
           FROM game_batter_stats bs
           JOIN games g ON bs.game_id = g.id
           JOIN teams ht ON g.home_team_id = ht.id
           JOIN teams at ON g.away_team_id = at.id
           WHERE bs.player_id = ?
           ORDER BY g.game_date DESC, g.id DESC LIMIT 10""", (player_id,))
    pitching_log = db.fetchall(
        f"""SELECT ps.*, g.game_date, g.id as game_id, g.home_team_id, g.away_team_id,
                  ht.abbrev as home_abbrev, at.abbrev as away_abbrev
           FROM {_PSTATS_DEDUP_SQL} ps
           JOIN games g ON ps.game_id = g.id
           JOIN teams ht ON g.home_team_id = ht.id
           JOIN teams at ON g.away_team_id = at.id
           WHERE ps.player_id = ?
           ORDER BY g.game_date DESC, g.id DESC LIMIT 10""", (player_id,))

    return _md_response(text_export.export_player_card(
        dict(player), bt_totals, pt_totals, fld_totals,
        batting_log=[dict(r) for r in batting_log],
        pitching_log=[dict(r) for r in pitching_log],
    ))


@app.route("/standings/export.md")
def standings_export():
    leagues = _leagues_with_divisions()
    return _md_response(text_export.export_standings(
        leagues, _win_pct, _gb, playoff_picture=_playoff_picture(leagues),
    ))


@app.route("/leaders/export.md")
def leaders_export():
    """Reuse the leaders() route's data prep."""
    games_played = db.fetchone("SELECT COUNT(*) as n FROM games WHERE played = 1")["n"]
    if games_played == 0:
        return _md_response("# Leaders\n\n_No games played yet._\n")
    num_teams = db.fetchone("SELECT COUNT(*) as n FROM teams")["n"] or 2
    games_per_team = max(1, (games_played * 2) // num_teams)
    min_pa   = max(3, games_per_team)
    min_outs = max(3, games_per_team)
    baselines = _league_baselines()

    batting = db.fetchall(
        """SELECT p.id as player_id, p.name as player_name, p.position,
                  p.defense as defense, p.arm as arm,
                  p.defense_infield as defense_infield,
                  p.defense_outfield as defense_outfield,
                  p.defense_catcher as defense_catcher,
                  t.id as team_id, t.abbrev as team_abbrev,
                  SUM(bs.pa) as pa, SUM(bs.ab) as ab, SUM(bs.hits) as h,
                  SUM(bs.doubles) as d2, SUM(bs.triples) as d3, SUM(bs.hr) as hr,
                  SUM(bs.runs) as r, SUM(bs.rbi) as rbi,
                  SUM(bs.bb) as bb, SUM(bs.k) as k,
                  COALESCE(SUM(bs.hbp),0) as hbp,
                  COALESCE(SUM(bs.sb),0)  as sb,
                  COALESCE(SUM(bs.cs),0)  as cs,
                  COALESCE(SUM(bs.fo),0)  as fo,
                  COALESCE(SUM(bs.stays),0) as stays,
                  COALESCE(SUM(bs.multi_hit_abs),0) as mhab,
                  COALESCE(SUM(bs.stay_rbi),0)     as stay_rbi,
                  COALESCE(SUM(bs.stay_hits),0)    as stay_hits,
                  COALESCE(SUM(bs.c2_strand_out),0)    as c2_strand_out,
                  COALESCE(SUM(bs.roe),0) as roe,
                  COALESCE(SUM(bs.po),0)  as po,
                  COALESCE(SUM(bs.e),0)   as e
           FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0) bs
           JOIN players p ON bs.player_id = p.id
           JOIN teams   t ON bs.team_id = t.id
           GROUP BY p.id
           HAVING SUM(bs.pa) >= ?""", (min_pa,))
    _aggregate_batter_rows(batting, baselines=baselines)

    pitching = db.fetchall(
        f"""SELECT p.id as player_id, p.name as player_name,
                  p.pitcher_skill as r_stuff, p.command as r_command,
                  p.movement as r_movement, p.stamina as r_stamina,
                  t.abbrev as team_abbrev, t.id as team_id,
                  COUNT(ps.game_id) as g,
                  SUM(ps.batters_faced)  as bf,
                  SUM(ps.outs_recorded)  as outs,
                  SUM(ps.hits_allowed)   as h,
                  SUM(ps.runs_allowed)   as r,
                  SUM(ps.er)             as er,
                  SUM(ps.bb)             as bb,
                  SUM(ps.k)              as k,
                  SUM(ps.hr_allowed)     as hr_allowed,
                  SUM(ps.wb_faced)       as wb_faced,
                  SUM(ps.wb_runs)        as wb_runs,
                  COALESCE(SUM(ps.hbp_allowed),0) as hbp_allowed,
                  COALESCE(SUM(ps.unearned_runs),0) as unearned_runs,
                  COALESCE(SUM(ps.fo_induced),0) as fo_induced,
                  COALESCE(SUM(ps.pitches),0) as pitches,
                  COALESCE(SUM(ps.er_arc1),0) as er_arc1, COALESCE(SUM(ps.er_arc2),0) as er_arc2, COALESCE(SUM(ps.er_arc3),0) as er_arc3,
                  COALESCE(SUM(ps.k_arc1),0) as k_arc1, COALESCE(SUM(ps.k_arc2),0) as k_arc2, COALESCE(SUM(ps.k_arc3),0) as k_arc3,
                  COALESCE(SUM(ps.fo_arc1),0) as fo_arc1, COALESCE(SUM(ps.fo_arc2),0) as fo_arc2, COALESCE(SUM(ps.fo_arc3),0) as fo_arc3,
                  COALESCE(SUM(ps.bf_arc1),0) as bf_arc1, COALESCE(SUM(ps.bf_arc2),0) as bf_arc2, COALESCE(SUM(ps.bf_arc3),0) as bf_arc3,
                  COALESCE(SUM(ps.is_starter),0) as gs
           FROM {_REG_PSTATS_DEDUP_SQL} ps
           JOIN players p ON ps.player_id = p.id
           JOIN teams   t ON ps.team_id = t.id
           GROUP BY p.id
           HAVING SUM(ps.outs_recorded) >= ?""", (min_outs,))
    _aggregate_pitcher_rows(pitching, _pitcher_wl_map(), baselines=baselines)

    return _md_response(text_export.export_leaders(
        [dict(r) for r in batting],
        [dict(r) for r in pitching],
    ))


@app.route("/team/<int:team_id>/export.md")
def team_detail_export(team_id: int):
    """Markdown team summary."""
    team = db.fetchone("SELECT * FROM teams WHERE id = ?", (team_id,))
    if not team:
        abort(404)
    roster = db.fetchall(
        "SELECT * FROM players WHERE team_id = ? ORDER BY is_pitcher, position, id",
        (team_id,))
    ids = [p["id"] for p in roster]
    if not ids:
        return _md_response(text_export.export_team(dict(team), [], [], 0, 0))

    ph = ",".join("?" * len(ids))
    bstats = {
        r["player_id"]: r for r in db.fetchall(
            f"""SELECT bs.player_id, COUNT(bs.game_id) as gp,
                       SUM(bs.pa) as pa, SUM(bs.ab) as ab, SUM(bs.hits) as h,
                       SUM(bs.doubles) as d2, SUM(bs.triples) as d3, SUM(bs.hr) as hr,
                       SUM(bs.runs) as r, SUM(bs.rbi) as rbi,
                       SUM(bs.bb) as bb, SUM(bs.k) as k,
                       COALESCE(SUM(bs.hbp),0) as hbp,
                       COALESCE(SUM(bs.sb),0) as sb, COALESCE(SUM(bs.cs),0) as cs,
                       COALESCE(SUM(bs.fo),0) as fo,
                       COALESCE(SUM(bs.stays),0) as stays
               FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0) bs
               WHERE bs.player_id IN ({ph}) GROUP BY bs.player_id""",
            tuple(ids))
    }
    pstats = {
        r["player_id"]: r for r in db.fetchall(
            f"""SELECT ps.player_id, COUNT(ps.game_id) as gp, COUNT(ps.game_id) as g,
                       SUM(ps.batters_faced) AS bf, SUM(ps.outs_recorded) AS outs,
                       SUM(ps.hits_allowed) AS h, SUM(ps.runs_allowed) AS r,
                       SUM(ps.er) AS er, SUM(ps.bb) AS bb, SUM(ps.k) AS k,
                       SUM(ps.hr_allowed) AS hr_allowed,
                       SUM(ps.wb_faced)   AS wb_faced,
                       SUM(ps.wb_runs)    AS wb_runs,
                       SUM(ps.pitches) AS pitches,
                       COALESCE(SUM(ps.hbp_allowed),0) AS hbp_allowed,
                       COALESCE(SUM(ps.unearned_runs),0) AS unearned_runs,
                       COALESCE(SUM(ps.fo_induced),0) AS fo_induced,
                       COALESCE(SUM(ps.er_arc1),0) AS er_arc1, COALESCE(SUM(ps.er_arc2),0) AS er_arc2, COALESCE(SUM(ps.er_arc3),0) AS er_arc3,
                       COALESCE(SUM(ps.k_arc1),0) AS k_arc1, COALESCE(SUM(ps.k_arc2),0) AS k_arc2, COALESCE(SUM(ps.k_arc3),0) AS k_arc3,
                       COALESCE(SUM(ps.fo_arc1),0) AS fo_arc1, COALESCE(SUM(ps.fo_arc2),0) AS fo_arc2, COALESCE(SUM(ps.fo_arc3),0) AS fo_arc3,
                       COALESCE(SUM(ps.bf_arc1),0) AS bf_arc1, COALESCE(SUM(ps.bf_arc2),0) AS bf_arc2, COALESCE(SUM(ps.bf_arc3),0) AS bf_arc3,
                       COALESCE(SUM(ps.is_starter),0) AS gs
               FROM {_REG_PSTATS_DEDUP_SQL} ps
               WHERE ps.player_id IN ({ph}) GROUP BY ps.player_id""",
            tuple(ids))
    }

    wl = _pitcher_wl_map()
    baselines = _league_baselines()
    batters: list[dict] = []
    pitchers: list[dict] = []
    for p in roster:
        if p["is_pitcher"]:
            row = dict(p)
            row.update(pstats.get(p["id"], {}))
            _aggregate_pitcher_rows([row], wl, baselines=baselines)
            pitchers.append(row)
        else:
            row = dict(p)
            row.update(bstats.get(p["id"], {}))
            _aggregate_batter_rows([row], baselines=baselines)
            batters.append(row)

    # Wins / losses for the team — sum of game-level results.
    record = db.fetchone(
        """SELECT
             SUM(CASE WHEN winner_id = ? THEN 1 ELSE 0 END) as w,
             SUM(CASE WHEN played=1 AND winner_id IS NOT NULL AND winner_id != ?
                       AND (home_team_id = ? OR away_team_id = ?) THEN 1 ELSE 0 END) as l
           FROM games WHERE played = 1
             AND (home_team_id = ? OR away_team_id = ?)""",
        (team_id, team_id, team_id, team_id, team_id, team_id))
    wins = (record or {}).get("w") or 0
    losses = (record or {}).get("l") or 0

    return _md_response(text_export.export_team(
        dict(team), batters, pitchers, wins, losses,
    ))


# ---------------------------------------------------------------------------
# Players index (NEW) + leaders (renamed from /stats)
# ---------------------------------------------------------------------------

@app.route("/players")
def players():
    kind = request.args.get("kind", "batters")
    if kind not in ("batters", "pitchers", "both", "ratings"):
        kind = "batters"
    selected_team_id = request.args.get("team", type=int)
    selected_pos = request.args.get("pos", "") or ""
    q = (request.args.get("q") or "").strip()
    page = max(1, request.args.get("page", 1, type=int))
    per_page = 50

    # Rating-filter URL params. Each is a min threshold on the named
    # column on `players`. Surfaces the scout-grade attributes that
    # otherwise weren't filterable anywhere in the app.
    _RATING_FILTERS = (
        # column,            label,              applies-to (None = anyone)
        ("skill",            "Min Skill",        "hitter"),
        ("power",            "Min Power",        "hitter"),
        ("contact",          "Min Contact",      "hitter"),
        ("eye",              "Min Eye",          "hitter"),
        ("speed",            "Min Speed",        None),
        ("pitcher_skill",    "Min Stuff",        "pitcher"),
        ("command",          "Min Command",      "pitcher"),
        ("movement",         "Min Movement",     "pitcher"),
        ("stamina",          "Min Stamina",      "pitcher"),
        ("defense",          "Min Defense",      None),
        ("arm",              "Min Arm",          None),
        ("defense_infield",  "Min Def-Infield",  None),
        ("defense_outfield", "Min Def-Outfield", None),
        ("defense_catcher",  "Min Def-Catcher",  None),
    )
    rating_filters: dict[str, int] = {}
    for col, _label, _scope in _RATING_FILTERS:
        v = request.args.get(f"min_{col}")
        if v:
            try:
                rating_filters[col] = int(v)
            except ValueError:
                pass

    where = []
    params: list = []
    if selected_team_id:
        where.append("p.team_id = ?")
        params.append(selected_team_id)
    if selected_pos:
        where.append("p.position = ?")
        params.append(selected_pos)
    if q:
        where.append("LOWER(p.name) LIKE ?")
        params.append(f"%{q.lower()}%")
    if kind == "batters":
        where.append("p.is_pitcher = 0")
    elif kind == "pitchers":
        where.append("p.is_pitcher = 1")
    # Ratings view doesn't pre-filter by is_pitcher — show the whole league.
    for col, threshold in rating_filters.items():
        where.append(f"p.{col} >= ?")
        params.append(threshold)

    where_sql = (" WHERE " + " AND ".join(where)) if where else ""

    # Hoisted up so the batter loop below sees baselines too — without
    # this, _aggregate_batter_rows fell through to runs_per_win=10.0,
    # which dramatically inflates WAR in O27's high run environment.
    baselines = _league_baselines()

    total_row = db.fetchone(f"SELECT COUNT(*) AS n FROM players p{where_sql}", tuple(params))
    total = total_row["n"] if total_row else 0
    pages = max(1, math.ceil(total / per_page))
    if page > pages:
        page = pages
    offset = (page - 1) * per_page

    base = db.fetchall(
        f"""SELECT p.id, p.name, p.country, p.team_id, p.position, p.age, p.is_pitcher, p.is_joker, p.pitcher_role,
                   p.skill, p.power, p.contact, p.eye, p.speed,
                   p.pitcher_skill, p.command, p.movement, p.stamina,
                   p.defense, p.arm, p.defense_infield, p.defense_outfield, p.defense_catcher,
                   p.work_ethic,
                   p.archetype,
                   t.abbrev AS team_abbrev
            FROM players p JOIN teams t ON p.team_id = t.id
            {where_sql}
            ORDER BY p.name
            LIMIT ? OFFSET ?""",
        tuple(params) + (per_page, offset),
    )
    page_ids = [p["id"] for p in base]

    # If this is the ratings view, no further per-game-stat aggregation
    # is needed — just hand the base rows to the template.
    if kind == "ratings":
        return _serve(
            "players.html",
            kind=kind,
            ratings_rows=base,
            rating_filters=rating_filters,
            rating_filter_specs=_RATING_FILTERS,
            batters=[], pitchers=[],
            all_teams=db.fetchall("SELECT id, name, abbrev FROM teams ORDER BY name"),
            all_positions=[r["position"] for r in db.fetchall("SELECT DISTINCT position FROM players ORDER BY position")],
            selected_team_id=selected_team_id, selected_pos=selected_pos, q=q,
            total=total, page=page, pages=pages,
        )

    if not page_ids:
        return _serve(
            "players.html",
            kind=kind, batters=[], pitchers=[],
            rating_filters=rating_filters,
            rating_filter_specs=_RATING_FILTERS,
            all_teams=db.fetchall("SELECT id, name, abbrev FROM teams ORDER BY name"),
            all_positions=[r["position"] for r in db.fetchall("SELECT DISTINCT position FROM players ORDER BY position")],
            selected_team_id=selected_team_id, selected_pos=selected_pos, q=q,
            total=total, page=page, pages=pages,
        )

    ph = ",".join("?" * len(page_ids))

    batter_rows = []
    pitcher_rows = []

    if kind in ("batters", "both"):
        bstats = {
            r["player_id"]: r for r in db.fetchall(
                f"""SELECT bs.player_id,
                           COUNT(bs.game_id) AS gp,
                           SUM(bs.pa) AS pa, SUM(bs.ab) AS ab, SUM(bs.hits) AS h,
                           SUM(bs.doubles) AS d2, SUM(bs.triples) AS d3, SUM(bs.hr) AS hr,
                           SUM(bs.runs) AS r, SUM(bs.rbi) AS rbi,
                           SUM(bs.bb) AS bb, SUM(bs.k) AS k
                    FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0) bs
                    WHERE bs.player_id IN ({ph})
                    GROUP BY bs.player_id""",
                tuple(page_ids),
            )
        }
        for p in base:
            if p["is_pitcher"] and kind == "both":
                continue
            row = dict(p)
            s = bstats.get(p["id"], {})
            row.update(s)
            _aggregate_batter_rows([row], baselines=baselines)
            batter_rows.append(row)

    if kind in ("pitchers", "both"):
        pstats = {
            r["player_id"]: r for r in db.fetchall(
                f"""SELECT ps.player_id,
                           COUNT(ps.game_id) AS gp,
                           COUNT(ps.game_id) AS g,
                           SUM(ps.batters_faced) AS bf,
                           SUM(ps.outs_recorded) AS outs,
                           SUM(ps.hits_allowed) AS h, SUM(ps.runs_allowed) AS r,
                           SUM(ps.er) AS er,
                           SUM(ps.bb) AS bb, SUM(ps.k) AS k,
                           SUM(ps.hr_allowed) AS hr_allowed,
                       SUM(ps.wb_faced)   AS wb_faced,
                       SUM(ps.wb_runs)    AS wb_runs,
                           SUM(ps.pitches) AS pitches,
                           SUM(ps.hbp_allowed) AS hbp_allowed,
                           SUM(ps.unearned_runs) AS unearned_runs,
                           SUM(ps.fo_induced) AS fo_induced,
                           SUM(ps.er_arc1) AS er_arc1, SUM(ps.er_arc2) AS er_arc2, SUM(ps.er_arc3) AS er_arc3,
                           SUM(ps.k_arc1)  AS k_arc1,  SUM(ps.k_arc2)  AS k_arc2,  SUM(ps.k_arc3)  AS k_arc3,
                           SUM(ps.fo_arc1) AS fo_arc1, SUM(ps.fo_arc2) AS fo_arc2, SUM(ps.fo_arc3) AS fo_arc3,
                           SUM(ps.bf_arc1) AS bf_arc1, SUM(ps.bf_arc2) AS bf_arc2, SUM(ps.bf_arc3) AS bf_arc3,
                           SUM(ps.is_starter) AS gs
                    FROM {_REG_PSTATS_DEDUP_SQL} ps
                    WHERE ps.player_id IN ({ph})
                    GROUP BY ps.player_id""",
                tuple(page_ids),
            )
        }
        wl = _pitcher_wl_map()
        # baselines hoisted earlier in the route — reuse.
        for p in base:
            if not p["is_pitcher"] and kind == "both":
                continue
            row = dict(p)
            s = pstats.get(p["id"], {})
            row.update(s)
            _aggregate_pitcher_rows([row], wl, baselines=baselines)
            pitcher_rows.append(row)

    return _serve(
        "players.html",
        kind=kind,
        batters=batter_rows,
        pitchers=pitcher_rows,
        rating_filters=rating_filters,
        rating_filter_specs=_RATING_FILTERS,
        all_teams=db.fetchall("SELECT id, name, abbrev FROM teams ORDER BY name"),
        all_positions=[r["position"] for r in db.fetchall("SELECT DISTINCT position FROM players ORDER BY position")],
        selected_team_id=selected_team_id,
        selected_pos=selected_pos,
        q=q,
        total=total, page=page, pages=pages,
    )


@app.route("/stats")
def stats_browse():
    """Full sortable, filterable batting + pitching tables.

    Query params:
      side=bat|pit             — which table to show (default: bat)
      view=standard|advanced|all — column verbosity (default: standard)
      team=<id|all>            — restrict to one team
      pos=<all|hitter|pitcher|C|1B|2B|3B|SS|LF|CF|RF|DH|UT|P>
                                — restrict by position class or specific slot
      min_pa=<int>             — minimum PA gate for batting
      min_outs=<int>           — minimum outs gate for pitching
      qualified=1|0            — convenience: ~3.1 PA per team-game / 1 out per team-game
    """
    side       = (request.args.get("side") or "bat").lower()
    view       = (request.args.get("view") or "standard").lower()
    if view not in ("standard", "advanced", "all", "xo"):
        view = "standard"
    team_arg   = request.args.get("team")  or "all"
    pos_arg    = request.args.get("pos") or "all"
    qualified  = request.args.get("qualified") == "1"
    name_query = (request.args.get("q") or "").strip()

    # All distinct on-field positions, surfaced as filter options.
    _SPECIFIC_POSITIONS = ("P", "C", "1B", "2B", "3B", "SS",
                           "LF", "CF", "RF", "DH", "UT")

    games_played = db.fetchone("SELECT COUNT(*) as n FROM games WHERE played = 1")["n"] or 0
    teams_total  = db.fetchone("SELECT COUNT(*) as n FROM teams")["n"] or 30
    games_per_team = (games_played * 2) // max(1, teams_total)   # both teams play in each game

    # Qualified-only thresholds, MLB-equivalent scaled to O27.
    # Batting: ~3.1 PA per team-game (MLB uses 3.1 PA/G).
    # Pitching: ~1 out per team-game (rough O27 analog of 1 IP/G).
    qual_pa   = max(1, int(round(games_per_team * 3.1))) if games_per_team else 1
    qual_outs = max(1, games_per_team) if games_per_team else 1

    try:
        min_pa = int(request.args.get("min_pa", "0") or 0)
    except ValueError:
        min_pa = 0
    try:
        min_outs = int(request.args.get("min_outs", "0") or 0)
    except ValueError:
        min_outs = 0
    if qualified:
        min_pa   = max(min_pa, qual_pa)
        min_outs = max(min_outs, qual_outs)

    # Team filter param resolution.
    team_filter_id = None
    if team_arg.isdigit():
        team_filter_id = int(team_arg)

    teams_list = db.fetchall(
        "SELECT id, abbrev, name, league, division FROM teams ORDER BY abbrev"
    )

    # League / division filters — a dropdown to narrow a big universe instead
    # of scrolling one giant table. The league filter also recalibrates rate
    # baselines when the universe is independent (each league is its own
    # statistical environment), so wRC+/OPS+ are measured in-league.
    league_arg   = request.args.get("league")   or "all"
    division_arg = request.args.get("division") or "all"
    all_leagues  = sorted({t["league"] for t in teams_list if t["league"]})
    all_divisions = sorted({
        t["division"] for t in teams_list
        if t["division"] and (league_arg == "all" or t["league"] == league_arg)
    })
    sel_lg = league_arg if league_arg in all_leagues else None
    sel_div = division_arg if division_arg in all_divisions else "all"
    _indep = set(_independent_leagues())

    extra_team_clauses: list[str] = []
    extra_team_params: list = []
    if sel_lg:
        extra_team_clauses.append("t.league = ?")
        extra_team_params.append(sel_lg)
    if sel_div != "all":
        extra_team_clauses.append("t.division = ?")
        extra_team_params.append(sel_div)

    baselines = (_league_baselines(league=sel_lg)
                 if sel_lg and sel_lg in _indep else _league_baselines())

    # ----- Batting table -----
    batters: list[dict] = []
    pitchers: list[dict] = []

    if side == "bat":
        where_clauses = ["bs.pa > 0"]
        params: list = []
        if team_filter_id is not None:
            where_clauses.append("bs.team_id = ?")
            params.append(team_filter_id)
        where_clauses += extra_team_clauses
        params       += extra_team_params
        if pos_arg.lower() in ("hitter", "non_pitcher"):
            where_clauses.append("p.is_pitcher = 0")
        elif pos_arg.lower() in ("pitcher",):
            where_clauses.append("p.is_pitcher = 1")
        elif pos_arg in _SPECIFIC_POSITIONS:
            where_clauses.append("p.position = ?")
            params.append(pos_arg)
        if name_query:
            where_clauses.append("p.name LIKE ?")
            params.append(f"%{name_query}%")
        where_sql = " AND ".join(where_clauses)
        params.append(min_pa)

        batters = db.fetchall(
            f"""SELECT p.id as player_id, p.name as player_name,
                       p.position as position, t.abbrev as team_abbrev, t.id as team_id,
                       p.is_pitcher as is_pitcher,
                       p.power as r_power, p.contact as r_contact, p.eye as r_eye,
                       p.defense as defense, p.arm as arm,
                       p.defense_infield as defense_infield,
                       p.defense_outfield as defense_outfield,
                       p.defense_catcher as defense_catcher,
                       COUNT(bs.game_id) as g,
                       SUM(bs.pa) as pa, SUM(bs.ab) as ab, SUM(bs.hits) as h,
                       SUM(bs.doubles) as d2, SUM(bs.triples) as d3, SUM(bs.hr) as hr,
                       SUM(bs.runs) as r, SUM(bs.rbi) as rbi,
                       SUM(bs.bb) as bb, SUM(bs.k) as k, SUM(bs.stays) as stays,
                       COALESCE(SUM(bs.hbp),0) as hbp,
                       COALESCE(SUM(bs.sb),0)  as sb,
                       COALESCE(SUM(bs.cs),0)  as cs,
                       COALESCE(SUM(bs.fo),0)  as fo,
                       COALESCE(SUM(bs.multi_hit_abs),0) as mhab,
                       COALESCE(SUM(bs.stay_rbi),0)     as stay_rbi,
                  COALESCE(SUM(bs.stay_hits),0)    as stay_hits,
                  COALESCE(SUM(bs.c2_strand_out),0)    as c2_strand_out,
                       COALESCE(SUM(bs.risp_pa),0)  as risp_pa,
                       COALESCE(SUM(bs.risp_ab),0)  as risp_ab,
                       COALESCE(SUM(bs.risp_h),0)   as risp_h,
                       COALESCE(SUM(bs.risp_2b),0)  as risp_2b,
                       COALESCE(SUM(bs.risp_3b),0)  as risp_3b,
                       COALESCE(SUM(bs.risp_hr),0)  as risp_hr,
                       COALESCE(SUM(bs.risp_bb),0)  as risp_bb,
                       COALESCE(SUM(bs.risp_hbp),0) as risp_hbp,
                       COALESCE(SUM(bs.risp_rbi),0) as risp_rbi,
                       COALESCE(SUM(bs.sh),0)        as sh,
                       COALESCE(SUM(bs.bunt_att),0)  as bunt_att,
                       COALESCE(SUM(bs.bunt_hits),0) as bunt_hits,
                       COALESCE(SUM(bs.sqz),0)       as sqz,
                       COALESCE(SUM(bs.sqz_rbi),0)   as sqz_rbi,
                       COALESCE(SUM(bs.roe),0)          as roe
                FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0) bs
                JOIN players p ON bs.player_id = p.id
                JOIN teams   t ON bs.team_id = t.id
                WHERE {where_sql}
                GROUP BY p.id
                HAVING SUM(bs.pa) >= ?
                ORDER BY SUM(bs.pa) DESC""",
            tuple(params),
        )
        _aggregate_batter_rows(batters, baselines=baselines)
        stat_team_ids = None
        if team_filter_id is not None:
            stat_team_ids = [team_filter_id]
        elif sel_lg or sel_div != "all":
            stat_team_ids = [
                int(t["id"]) for t in teams_list
                if (not sel_lg or t["league"] == sel_lg)
                and (sel_div == "all" or t["division"] == sel_div)
            ]
        pai_by_player, hdo_by_player = {}, {}
        try:
            from o27v2.analytics import build_pressure_impact, build_hitter_dead_outs_table
            pai_by_player = build_pressure_impact(min_pa=1, team_ids=stat_team_ids)["by_player"]
            hdo_by_player = build_hitter_dead_outs_table(min_pa=1, team_ids=stat_team_ids)["by_player"]
        except Exception:
            app.logger.exception("stat panel: pressure/dead-out builders failed; skipping")
        for b in batters:
            pai = pai_by_player.get(b.get("player_id"), {})
            hdo = hdo_by_player.get(b.get("player_id"), {})
            b["pai"] = pai.get("pai")
            b["pai_per_pa"] = pai.get("pai_per_pa")
            b["trr_plus"] = pai.get("trr_plus")
            b["dead_out_avoid_pct"] = hdo.get("dead_out_avoid_pct")
            b["dead_out_pa_pct_bat"] = hdo.get("dead_out_pa_pct_bat")

    elif side == "pit":
        where_clauses = ["ps.outs_recorded > 0"]
        params = []
        if team_filter_id is not None:
            where_clauses.append("ps.team_id = ?")
            params.append(team_filter_id)
        where_clauses += extra_team_clauses
        params       += extra_team_params
        # Pitching always implies pitchers.
        where_clauses.append("p.is_pitcher = 1")
        if name_query:
            where_clauses.append("p.name LIKE ?")
            params.append(f"%{name_query}%")
        where_sql = " AND ".join(where_clauses)
        params.append(min_outs)

        pitchers = db.fetchall(
            f"""SELECT p.id as player_id, p.name as player_name,
                       p.position as position, t.abbrev as team_abbrev, t.id as team_id,
                       p.pitcher_skill as r_stuff, p.command as r_command,
                       p.movement as r_movement, p.stamina as r_stamina,
                       COUNT(ps.game_id) as g,
                       SUM(ps.batters_faced)  as bf,
                       SUM(ps.outs_recorded)  as outs,
                       SUM(ps.hits_allowed)   as h,
                       SUM(ps.runs_allowed)   as r,
                       SUM(ps.er)             as er,
                       SUM(ps.bb)             as bb,
                       SUM(ps.k)              as k,
                       SUM(ps.hr_allowed)     as hr_allowed,
                  SUM(ps.wb_faced)       as wb_faced,
                  SUM(ps.wb_runs)        as wb_runs,
                       COALESCE(SUM(ps.ir_inherited),0) as ir_inherited,
                       COALESCE(SUM(ps.ir_scored),0)    as ir_scored,
                       COALESCE(SUM(ps.terminal_outs),0)  as terminal_outs,
                       COALESCE(SUM(ps.quality_finish),0) as quality_finish,
                       COALESCE(SUM(ps.lead_entries),0)   as lead_entries,
                       COALESCE(SUM(ps.lead_held),0)      as lead_held,
                       COALESCE(SUM(ps.hbp_allowed),0)   as hbp_allowed,
                       COALESCE(SUM(ps.unearned_runs),0) as unearned_runs,
                       COALESCE(SUM(ps.unearned_runs),0) as uer,
                       COALESCE(SUM(ps.sb_allowed),0)    as sb_allowed,
                       COALESCE(SUM(ps.cs_caught),0)     as cs_caught,
                       COALESCE(SUM(ps.fo_induced),0)    as fo_induced,
                       COALESCE(SUM(ps.pitches),0)       as pitches,
                       COALESCE(SUM(ps.er_arc1),0) as er_arc1, COALESCE(SUM(ps.er_arc2),0) as er_arc2, COALESCE(SUM(ps.er_arc3),0) as er_arc3,
                       COALESCE(SUM(ps.k_arc1),0)  as k_arc1,  COALESCE(SUM(ps.k_arc2),0)  as k_arc2,  COALESCE(SUM(ps.k_arc3),0)  as k_arc3,
                       COALESCE(SUM(ps.fo_arc1),0) as fo_arc1, COALESCE(SUM(ps.fo_arc2),0) as fo_arc2, COALESCE(SUM(ps.fo_arc3),0) as fo_arc3,
                       COALESCE(SUM(ps.bf_arc1),0) as bf_arc1, COALESCE(SUM(ps.bf_arc2),0) as bf_arc2, COALESCE(SUM(ps.bf_arc3),0) as bf_arc3,
                       COALESCE(SUM(ps.is_starter),0) as gs
                FROM {_REG_PSTATS_DEDUP_SQL} ps
                JOIN players p ON ps.player_id = p.id
                JOIN teams   t ON ps.team_id = t.id
                WHERE {where_sql}
                GROUP BY p.id
                HAVING SUM(ps.outs_recorded) >= ?
                ORDER BY SUM(ps.outs_recorded) DESC""",
            tuple(params),
        )
        wl = _pitcher_wl_map()
        _aggregate_pitcher_rows(pitchers, wl, baselines=baselines)
        stat_team_ids = None
        if team_filter_id is not None:
            stat_team_ids = [team_filter_id]
        elif sel_lg or sel_div != "all":
            stat_team_ids = [
                int(t["id"]) for t in teams_list
                if (not sel_lg or t["league"] == sel_lg)
                and (sel_div == "all" or t["division"] == sel_div)
            ]
        from o27v2.analytics import build_expected_outs_table, build_dead_outs_table
        xo_by_player = build_expected_outs_table(min_bf=1, team_ids=stat_team_ids)["by_player"]
        do_by_player = build_dead_outs_table(min_bf=1, team_ids=stat_team_ids)["by_player"]
        for p in pitchers:
            outs = p["outs"] or 0
            p["os_pct"] = (outs / (27.0 * p["g"])) if p["g"] else 0.0
            xo = xo_by_player.get(p.get("player_id"), {})
            do = do_by_player.get(p.get("player_id"), {})
            p["pure_xouts"] = xo.get("pure_xouts")
            p["pure_xouts_per_27"] = xo.get("pure_xouts_per_27")
            p["xouts"] = xo.get("xouts")
            p["xouts_per_27"] = xo.get("xouts_per_27")
            p["outs_minus_xouts"] = xo.get("outs_minus_xouts")
            p["defense_support_xouts"] = xo.get("defense_support_xouts")
            p["dead_out_pct"] = do.get("dead_out_pct")
            p["dead_out_pa_pct"] = do.get("dead_out_pa_pct")
            p["dead_outs"] = do.get("dead_outs")

    return _serve(
        "stats_browse.html",
        side=side,
        view=view,
        team_arg=team_arg,
        pos_arg=pos_arg,
        min_pa=min_pa,
        min_outs=min_outs,
        qualified=qualified,
        qual_pa=qual_pa,
        qual_outs=qual_outs,
        name_query=name_query,
        teams_list=teams_list,
        batters=batters,
        pitchers=pitchers,
        games_played=games_played,
        all_leagues=all_leagues,
        selected_league=league_arg,
        all_divisions=all_divisions,
        selected_division=sel_div,
    )


def _batter_game_score(
    pa: float, h: float, d2: float, d3: float, hr: float,
    rbi: float, r: float, bb: float, k: float,
) -> float:
    """O27 single-game batter score (bGSc).

    Hitter analogue of the pitcher Game Score: a single-number summary
    of a batter's day, clamped to [0, 100], anchored so a 1-for-4 with
    no other production sits near 50. Weights echo wOBA's structure
    (singles ~0.95, doubles 1.30, triples 1.70, HR 2.05 in run terms)
    but the result is a 0–100 readout rather than a rate stat. RBI and
    Runs reward integration with the offense; K penalizes empty outs.
    """
    singles = max(0.0, h - d2 - d3 - hr)
    score = (
        50.0
        + 4.0  * singles
        + 7.0  * d2
        + 10.0 * d3
        + 13.0 * hr
        + 2.0  * bb
        + 2.0  * rbi
        + 1.5  * r
        - 1.5  * k
        - 2.0  * (pa - h - bb)   # outs in the box (rough; PA−H−BB)
    )
    if score < 0:   return 0.0
    if score > 100: return 100.0
    return float(score)


def _top_pitcher_outings(top_n: int = 10, team_ids: list[int] | None = None) -> list[dict]:
    """Top per-appearance Game Scores of the season (regulation only).

    Returns rows ready for template rendering: player + team labels, the
    pitching line (IP, H, BB, K, ER), the GSc, and the box-score link.
    Computed in Python so we share the canonical `_pitcher_game_score()`
    formula with the season aggregator. `team_ids` scopes to one league.
    """
    _tf = (f" AND ps.team_id IN ({','.join(str(int(i)) for i in team_ids)})"
           if team_ids else "")
    # League anchors for the per-game FOP (50 = league average).
    dips_const = _league_dips_constant()
    league_era = _league_baselines().get("era") or 0.0
    rows = db.fetchall(
        f"""
        SELECT ps.player_id, ps.team_id, ps.game_id,
               ps.outs_recorded, ps.hits_allowed, ps.bb, ps.k,
               ps.er, ps.unearned_runs, ps.hr_allowed, ps.fo_induced,
               ps.hbp_allowed, ps.batters_faced,
               g.game_date, g.home_team_id, g.away_team_id,
               g.home_score, g.away_score,
               p.name AS player_name,
               t.abbrev AS team_abbrev,
               ht.abbrev AS home_abbrev,
               at.abbrev AS away_abbrev
        FROM (SELECT * FROM game_pitcher_stats WHERE COALESCE(is_playoff,0) = 0) ps
        JOIN games  g  ON ps.game_id = g.id
        JOIN players p ON ps.player_id = p.id
        JOIN teams   t ON ps.team_id   = t.id
        JOIN teams   ht ON g.home_team_id = ht.id
        JOIN teams   at ON g.away_team_id = at.id
        WHERE ps.phase = 0 AND g.played = 1 AND ps.outs_recorded > 0
        """ + _tf
    )
    enriched: list[dict] = []
    for r in rows:
        outs = float(r["outs_recorded"] or 0)
        gsc = _pitcher_game_score(
            outs,
            float(r["k"]            or 0),
            float(r["hits_allowed"] or 0),
            float(r["er"]           or 0),
            float(r["unearned_runs"] or 0),
            float(r["bb"]           or 0),
            float(r["hr_allowed"]   or 0),
            float(r["fo_induced"]   or 0),
        )
        fop = _pitcher_fop(
            outs,
            float(r["k"]          or 0),
            float(r["fo_induced"] or 0),
            float(r["bb"]         or 0),
            float(r["hbp_allowed"] or 0),
            float(r["hr_allowed"] or 0),
            league_era,
            dips_const,
        )
        enriched.append({
            "player_id":   int(r["player_id"]),
            "player_name": r["player_name"],
            "team_id":     int(r["team_id"]),
            "team_abbrev": r["team_abbrev"],
            "game_id":     int(r["game_id"]),
            "game_date":   r["game_date"],
            "home_abbrev": r["home_abbrev"],
            "away_abbrev": r["away_abbrev"],
            "home_score":  r["home_score"],
            "away_score":  r["away_score"],
            "outs":        int(outs),
            "ip_display":  f"{int(outs // 3)}.{int(outs % 3)}",
            "h":           int(r["hits_allowed"] or 0),
            "bb":          int(r["bb"] or 0),
            "k":           int(r["k"]  or 0),
            "er":          int(r["er"] or 0),
            "hr":          int(r["hr_allowed"] or 0),
            "bf":          int(r["batters_faced"] or 0),
            "gsc":         round(gsc, 1),
            "fop":         round(fop, 1),
        })
    enriched.sort(key=lambda d: (-d["gsc"], -d["outs"], d["game_id"]))
    return enriched[:top_n]


def _top_batter_games(top_n: int = 10, team_ids: list[int] | None = None) -> list[dict]:
    """Top per-game batter Game Scores of the season (regulation only).
    `team_ids` scopes to one league."""
    _tf = (f" AND bs.team_id IN ({','.join(str(int(i)) for i in team_ids)})"
           if team_ids else "")
    rows = db.fetchall(
        f"""
        SELECT bs.player_id, bs.team_id, bs.game_id,
               bs.pa, bs.ab, bs.hits, bs.doubles, bs.triples, bs.hr,
               bs.rbi, bs.runs, bs.bb, bs.k,
               g.game_date, g.home_team_id, g.away_team_id,
               g.home_score, g.away_score,
               p.name AS player_name,
               t.abbrev AS team_abbrev,
               ht.abbrev AS home_abbrev,
               at.abbrev AS away_abbrev
        FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0) bs
        JOIN games  g  ON bs.game_id = g.id
        JOIN players p ON bs.player_id = p.id
        JOIN teams   t ON bs.team_id   = t.id
        JOIN teams   ht ON g.home_team_id = ht.id
        JOIN teams   at ON g.away_team_id = at.id
        WHERE bs.phase = 0 AND g.played = 1 AND bs.pa > 0
        """ + _tf
    )
    enriched: list[dict] = []
    for r in rows:
        bgsc = _batter_game_score(
            float(r["pa"]      or 0),
            float(r["hits"]    or 0),
            float(r["doubles"] or 0),
            float(r["triples"] or 0),
            float(r["hr"]      or 0),
            float(r["rbi"]     or 0),
            float(r["runs"]    or 0),
            float(r["bb"]      or 0),
            float(r["k"]       or 0),
        )
        enriched.append({
            "player_id":   int(r["player_id"]),
            "player_name": r["player_name"],
            "team_id":     int(r["team_id"]),
            "team_abbrev": r["team_abbrev"],
            "game_id":     int(r["game_id"]),
            "game_date":   r["game_date"],
            "home_abbrev": r["home_abbrev"],
            "away_abbrev": r["away_abbrev"],
            "home_score":  r["home_score"],
            "away_score":  r["away_score"],
            "pa":          int(r["pa"]   or 0),
            "ab":          int(r["ab"]   or 0),
            "h":           int(r["hits"] or 0),
            "d2":          int(r["doubles"] or 0),
            "d3":          int(r["triples"] or 0),
            "hr":          int(r["hr"]   or 0),
            "rbi":         int(r["rbi"]  or 0),
            "r":           int(r["runs"] or 0),
            "bb":          int(r["bb"]   or 0),
            "k":           int(r["k"]    or 0),
            "bgsc":        round(bgsc, 1),
        })
    enriched.sort(key=lambda d: (-d["bgsc"], -d["h"], d["game_id"]))
    return enriched[:top_n]


@app.route("/glossary")
def glossary():
    """Stats glossary — definitions for every abbreviation used across the
    app. Leaders-page stat labels deep-link here via `#g-<key>` anchors."""
    from o27v2.web.glossary import GLOSSARY_SECTIONS
    return _serve("glossary.html", sections=GLOSSARY_SECTIONS)


@app.route("/help")
def help_page():
    """In-app quick-start / orientation guide — the gist of
    `docs/user-guide.md` so a newcomer handed the live site can grasp what O27
    is and find their way around. Reached via the ℹ️ button in the topbar."""
    return _serve("help.html")


@app.route("/leaders")
@_html_cache
def leaders():
    # In a multi-league independent universe each league is its own
    # statistical environment, so leaderboards + rate baselines are scoped
    # to one league. Single-league/non-independent configs => no filter.
    leagues         = _independent_leagues()
    selected_league = _selected_league(leagues)
    lg_where = "WHERE t.league = ? " if selected_league else ""
    lg_and   = "AND t.league = ? "   if selected_league else ""
    lg_param = (selected_league,)    if selected_league else ()

    if selected_league:
        games_played = db.fetchone(
            "SELECT COUNT(*) as n FROM games g JOIN teams t "
            "ON g.home_team_id = t.id WHERE g.played = 1 AND t.league = ?",
            (selected_league,),
        )["n"]
    else:
        games_played = db.fetchone(
            "SELECT COUNT(*) as n FROM games WHERE played = 1")["n"]
    if games_played == 0:
        return _serve("leaders.html",
                               games_played=0, batting=[], pitching=[],
                               min_pa=0, min_outs=0,
                               leagues=leagues, selected_league=selected_league)

    # Scale qualifying minimums by games-per-team, not by total league games.
    # MLB rule of thumb: 3.1 PA/team-game for batting, 1 IP/team-game for
    # pitching. Same threshold as the dashboard widget so the two views
    # don't disagree on who qualifies.
    min_pa, min_outs = _qualifying_thresholds(games_played)

    batting = db.fetchall(
        f"""SELECT p.id as player_id, p.name as player_name, p.position,
                  p.power as r_power, p.contact as r_contact, p.eye as r_eye,
                  p.defense as defense, p.arm as arm,
                  p.defense_infield as defense_infield,
                  p.defense_outfield as defense_outfield,
                  p.defense_catcher as defense_catcher,
                  t.abbrev as team_abbrev, t.id as team_id,
                  COUNT(bs.game_id) as g,
                  SUM(bs.pa) as pa, SUM(bs.ab) as ab, SUM(bs.hits) as h,
                  SUM(bs.doubles) as d2, SUM(bs.triples) as d3, SUM(bs.hr) as hr,
                  SUM(bs.runs) as r, SUM(bs.rbi) as rbi,
                  SUM(bs.bb) as bb, SUM(bs.k) as k, SUM(bs.stays) as stays,
                  COALESCE(SUM(bs.hbp),0) as hbp,
                  COALESCE(SUM(bs.sb),0)  as sb,
                  COALESCE(SUM(bs.cs),0)  as cs,
                  COALESCE(SUM(bs.fo),0)  as fo,
                  COALESCE(SUM(bs.multi_hit_abs),0) as mhab,
                  COALESCE(SUM(bs.stay_rbi),0)     as stay_rbi,
                  COALESCE(SUM(bs.stay_hits),0)    as stay_hits,
                  COALESCE(SUM(bs.c2_strand_out),0)    as c2_strand_out,
                  COALESCE(SUM(bs.adv_op_1b),0)   as adv_op_1b,
                  COALESCE(SUM(bs.adv_adv_1b),0)  as adv_adv_1b,
                  COALESCE(SUM(bs.adv_op_2b),0)   as adv_op_2b,
                  COALESCE(SUM(bs.adv_adv_2b),0)  as adv_adv_2b,
                  COALESCE(SUM(bs.adv_op_3b),0)   as adv_op_3b,
                  COALESCE(SUM(bs.adv_adv_3b),0)  as adv_adv_3b,
                  COALESCE(SUM(bs.rad_1b),0)      as rad_1b,
                  COALESCE(SUM(bs.rad_2b),0)      as rad_2b,
                  COALESCE(SUM(bs.rad_3b),0)      as rad_3b,
                  COALESCE(SUM(bs.sh),0)           as sh,
                  COALESCE(SUM(bs.bunt_att),0)     as bunt_att,
                  COALESCE(SUM(bs.bunt_hits),0)    as bunt_hits,
                  COALESCE(SUM(bs.sqz),0)          as sqz,
                  COALESCE(SUM(bs.sqz_rbi),0)      as sqz_rbi,
                  COALESCE(SUM(bs.risp_pa),0)      as risp_pa,
                  COALESCE(SUM(bs.risp_ab),0)      as risp_ab,
                  COALESCE(SUM(bs.risp_h),0)       as risp_h,
                  COALESCE(SUM(bs.risp_2b),0)      as risp_2b,
                  COALESCE(SUM(bs.risp_3b),0)      as risp_3b,
                  COALESCE(SUM(bs.risp_hr),0)      as risp_hr,
                  COALESCE(SUM(bs.risp_bb),0)      as risp_bb,
                  COALESCE(SUM(bs.risp_hbp),0)     as risp_hbp,
                  COALESCE(SUM(bs.risp_rbi),0)     as risp_rbi,
                  COALESCE(SUM(bs.roe),0)          as roe,
                  COALESCE(SUM(bs.po),0)           as po,
                  COALESCE(SUM(bs.e),0)            as e
           FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0) bs
           JOIN players p ON bs.player_id = p.id
           JOIN teams   t ON bs.team_id = t.id
           {lg_where}
           GROUP BY p.id
           HAVING SUM(bs.pa) >= ?""",
        (*lg_param, min_pa),
    )
    baselines = _league_baselines(league=selected_league)
    _aggregate_batter_rows(batting, baselines=baselines)
    # Pressure (PAI / TRR+) + Chase BA + dead-out enrichments. These read
    # game_pa_log, which can be empty or pruned on some saves, so they're all
    # wrapped in one guard — a builder failure degrades those columns to blank
    # instead of 500ing the whole leaderboard. When the log is present the stats
    # render normally.
    pai_by_player, hdo_by_player, chase_by_player = {}, {}, {}
    try:
        from o27v2.analytics import (build_pressure_impact, build_hitter_dead_outs_table,
                                     build_chase_split_table)
        _leader_team_ids = _league_team_ids(selected_league)
        pai_by_player = build_pressure_impact(min_pa=1, team_ids=_leader_team_ids)["by_player"]
        hdo_by_player = build_hitter_dead_outs_table(min_pa=1, team_ids=_leader_team_ids)["by_player"]
        chase_by_player = build_chase_split_table(min_pa=1, team_ids=_leader_team_ids)["by_player"]
    except Exception:
        app.logger.exception("leaders: pressure/chase/dead-out builders failed; skipping")
    for row in batting:
        pid = row.get("player_id")
        pai = pai_by_player.get(pid, {})
        hdo = hdo_by_player.get(pid, {})
        chase = chase_by_player.get(pid, {})
        row["pai"] = pai.get("pai")
        row["pai_per_pa"] = pai.get("pai_per_pa")
        row["trr_plus"] = pai.get("trr_plus")
        row["avg_pressure"] = pai.get("avg_pressure")
        row["chase_ba"] = chase.get("chase_ba")
        row["chase_pa"] = chase.get("chase_pa")
        row["dead_out_avoid_pct"] = hdo.get("dead_out_avoid_pct")
        row["dead_out_pa_pct_bat"] = hdo.get("dead_out_pa_pct_bat")
        row["dead_outs_bat"] = hdo.get("dead_outs_bat")
    # Per-base advancement conversion %, computed post-aggregate so the
    # leaderboard template can render them without the Jinja2 having to
    # do division. Returns None when no opportunity (don't display 0%).
    for row in batting:
        for base in ("1b", "2b", "3b"):
            op  = int(row.get(f"adv_op_{base}") or 0)
            adv = int(row.get(f"adv_adv_{base}") or 0)
            row[f"adv_{base}_pct"] = (adv / op) if op else None
        tot_op  = sum(int(row.get(f"adv_op_{b}") or 0) for b in ("1b", "2b", "3b"))
        tot_adv = sum(int(row.get(f"adv_adv_{b}") or 0) for b in ("1b", "2b", "3b"))
        row["adv_total_pct"] = (tot_adv / tot_op) if tot_op else None
        # RAD total — graded bases gained by runners. MLB Total Bases for
        # the batter's own movement; RAD is the same concept applied to
        # runners. Headline value for the new leaderboard column.
        row["rad_total"] = (
            int(row.get("rad_1b") or 0)
            + int(row.get("rad_2b") or 0)
            + int(row.get("rad_3b") or 0)
        )
        # TRI — own total bases + RAD (see glossary). The runner-moving
        # counterpart to total bases; RBI is its scoring tail.
        row["tri"] = (
            int(row.get("h") or 0)
            + int(row.get("d2") or 0)
            + 2 * int(row.get("d3") or 0)
            + 3 * int(row.get("hr") or 0)
            + row["rad_total"]
        )

    pitching = db.fetchall(
        f"""SELECT p.id as player_id, p.name as player_name,
                  p.pitcher_skill as r_stuff, p.command as r_command,
                  p.movement as r_movement, p.stamina as r_stamina,
                  t.abbrev as team_abbrev, t.id as team_id,
                  COUNT(ps.game_id) as g,
                  SUM(ps.batters_faced)  as bf,
                  SUM(ps.outs_recorded)  as outs,
                  SUM(ps.hits_allowed)   as h,
                  SUM(ps.runs_allowed)   as r,
                  SUM(ps.er)             as er,
                  SUM(ps.bb)             as bb,
                  SUM(ps.k)              as k,
                  SUM(ps.hr_allowed)     as hr_allowed,
                  SUM(ps.wb_faced)       as wb_faced,
                  SUM(ps.wb_runs)        as wb_runs,
                  COALESCE(SUM(ps.ir_inherited),0) as ir_inherited,
                  COALESCE(SUM(ps.ir_scored),0)    as ir_scored,
                  COALESCE(SUM(ps.terminal_outs),0)  as terminal_outs,
                  COALESCE(SUM(ps.quality_finish),0) as quality_finish,
                  COALESCE(SUM(ps.lead_entries),0)   as lead_entries,
                  COALESCE(SUM(ps.lead_held),0)      as lead_held,
                  COALESCE(SUM(ps.hbp_allowed),0)   as hbp_allowed,
                  COALESCE(SUM(ps.unearned_runs),0) as unearned_runs,
                  COALESCE(SUM(ps.unearned_runs),0) as uer,
                  COALESCE(SUM(ps.sb_allowed),0)    as sb_allowed,
                  COALESCE(SUM(ps.cs_caught),0)     as cs_caught,
                  COALESCE(SUM(ps.fo_induced),0)    as fo_induced,
                  COALESCE(SUM(ps.pitches),0)       as pitches,
                  COALESCE(SUM(ps.er_arc1),0) as er_arc1, COALESCE(SUM(ps.er_arc2),0) as er_arc2, COALESCE(SUM(ps.er_arc3),0) as er_arc3,
                  COALESCE(SUM(ps.k_arc1),0)  as k_arc1,  COALESCE(SUM(ps.k_arc2),0)  as k_arc2,  COALESCE(SUM(ps.k_arc3),0)  as k_arc3,
                  COALESCE(SUM(ps.fo_arc1),0) as fo_arc1, COALESCE(SUM(ps.fo_arc2),0) as fo_arc2, COALESCE(SUM(ps.fo_arc3),0) as fo_arc3,
                  COALESCE(SUM(ps.bf_arc1),0) as bf_arc1, COALESCE(SUM(ps.bf_arc2),0) as bf_arc2, COALESCE(SUM(ps.bf_arc3),0) as bf_arc3,
                  COALESCE(SUM(ps.is_starter),0) as gs,
                  COALESCE(SUM(ps.singles_allowed),0) as singles_allowed,
                  COALESCE(SUM(ps.doubles_allowed),0) as doubles_allowed,
                  COALESCE(SUM(ps.triples_allowed),0) as triples_allowed,
                  COALESCE(AVG(NULLIF(ps.fastball_pct,0)) * 100,0) as fastball_pct,
                  COALESCE(AVG(NULLIF(ps.breaking_pct,0)) * 100,0) as breaking_pct,
                  COALESCE(AVG(NULLIF(ps.offspeed_pct,0)) * 100,0) as offspeed_pct
           FROM {_REG_PSTATS_DEDUP_SQL} ps
           JOIN players p ON ps.player_id = p.id
           JOIN teams   t ON ps.team_id = t.id
           {lg_where}
           GROUP BY p.id
           HAVING SUM(ps.outs_recorded) >= ?""",
        (*lg_param, min_outs),
    )
    # Shared helper now produces wERA / xFIP / Decay / GSc / OS+ / AOR / etc.
    wl = _pitcher_wl_map()
    _aggregate_pitcher_rows(pitching, wl, baselines=baselines)
    # Expected-outs / dead-out enrichments also read game_pa_log — guard them so
    # a sparse/pruned log can't 500 the leaderboard (degrade to blank columns).
    xo_by_player, do_by_player = {}, {}
    try:
        from o27v2.analytics import build_expected_outs_table, build_dead_outs_table
        _pit_team_ids = _league_team_ids(selected_league)
        xo_by_player = build_expected_outs_table(min_bf=1, team_ids=_pit_team_ids)["by_player"]
        do_by_player = build_dead_outs_table(min_bf=1, team_ids=_pit_team_ids)["by_player"]
    except Exception:
        app.logger.exception("leaders: pitcher xO/dead-out builders failed; skipping")
    for p in pitching:
        outs = p["outs"] or 0
        # OS% = share of a complete game (27 outs) recorded per appearance.
        p["os_pct"] = (outs / (27.0 * p["g"])) if p["g"] else 0.0
        xo = xo_by_player.get(p.get("player_id"), {})
        do = do_by_player.get(p.get("player_id"), {})
        p["pure_xouts"] = xo.get("pure_xouts")
        p["pure_xouts_per_27"] = xo.get("pure_xouts_per_27")
        p["xouts"] = xo.get("xouts")
        p["xouts_per_27"] = xo.get("xouts_per_27")
        p["outs_minus_xouts"] = xo.get("outs_minus_xouts")
        p["defense_support_xouts"] = xo.get("defense_support_xouts")
        p["dead_out_pct"] = do.get("dead_out_pct")
        p["dead_out_pa_pct"] = do.get("dead_out_pa_pct")
        p["dead_outs"] = do.get("dead_outs")

    # Fielding leaders are sourced from a dedicated query because PO/E are
    # credited to the player who made the play (potentially a pitcher with
    # zero PA), so the PA-qualified batting set would exclude them. We
    # qualify on total chances (PO + E) instead — a single great or terrible
    # play can't top the board.
    num_teams_row = db.fetchone("SELECT COUNT(*) as n FROM teams")
    num_teams = (num_teams_row["n"] if num_teams_row else 0) or 2
    games_per_team = max(1, (games_played * 2) // num_teams)
    min_chances = max(3, games_per_team)
    fielding = db.fetchall(
        f"""SELECT p.id as player_id, p.name as player_name, p.position,
                  t.abbrev as team_abbrev, t.id as team_id,
                  COUNT(bs.game_id) as g,
                  COALESCE(SUM(bs.po),0) as po,
                  COALESCE(SUM(bs.a),0)  as a,
                  COALESCE(SUM(bs.e),0)  as e,
                  COALESCE(SUM(bs.outs_recorded),0) as out_share
           FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0) bs
           JOIN players p ON bs.player_id = p.id
           JOIN teams   t ON bs.team_id = t.id
           {lg_where}
           GROUP BY p.id
           HAVING (COALESCE(SUM(bs.po),0) + COALESCE(SUM(bs.a),0) + COALESCE(SUM(bs.e),0)) > 0""",
        lg_param,
    )
    for f in fielding:
        po_v = f.get("po") or 0
        a_v  = f.get("a")  or 0
        e_v  = f.get("e")  or 0
        f["chances"] = po_v + a_v + e_v
        f["fld_pct"] = ((po_v + a_v) / (po_v + a_v + e_v)) if (po_v + a_v + e_v) > 0 else None
        # Range factor — (PO + A) per 27 outs. Uses the player's own
        # outs_recorded as the denominator proxy (their fielding time).
        # Falls back to chances/9 when out_share is zero (legacy rows).
        out_share = f.get("out_share") or 0
        if out_share > 0:
            f["rf"] = (po_v + a_v) * 27.0 / out_share
        else:
            f["rf"] = None
    fielding_qual = [f for f in fielding if f["chances"] >= min_chances]

    salaries = db.fetchall(
        f"""SELECT p.id as player_id, p.name as player_name, p.position,
                  p.is_pitcher, p.salary,
                  t.abbrev as team_abbrev, t.id as team_id
           FROM players p
           JOIN teams t ON p.team_id = t.id
           WHERE p.salary > 0 {lg_and}
           ORDER BY p.salary DESC
           LIMIT 25""",
        lg_param,
    )

    # ----- Game-log Top 10 (per-outing / per-game) -----------------
    # Each row is one appearance (pitcher) or one game (batter).
    # We compute the per-event Game Score in Python so the pitcher
    # formula stays single-sourced through `_pitcher_game_score`.
    _lg_team_ids = _league_team_ids(selected_league)
    top_outings = _top_pitcher_outings(top_n=10, team_ids=_lg_team_ids)
    top_games   = _top_batter_games(top_n=10, team_ids=_lg_team_ids)

    # ----- Streaks & milestones (hit streaks, no-hitters, perfect) -
    from o27v2.analytics.streaks import (
        longest_hit_streaks, no_hitters_and_perfect_games,
    )
    hit_streaks = longest_hit_streaks(top_n=10, team_ids=_lg_team_ids)
    nohit_data  = no_hitters_and_perfect_games(team_ids=_lg_team_ids)

    # ----- WPA / Leverage Index leaderboard ------------------------
    # Empirical WP built from this league's own outcomes (no MLB
    # crutch). Templates render top 10 by WPA for batters/pitchers
    # and the highest-leverage PA-of-the-season list.
    try:
        from o27v2.analytics.wpa import build_player_wpa
        wpa_data = build_player_wpa(team_ids=_lg_team_ids)
    except Exception:
        app.logger.exception("leaders: WPA builder failed; skipping")
        wpa_data = {"by_batter": {}, "by_pitcher": {}, "top_pa": [], "n_games": 0}
    # Join WPA / LI onto the batting + pitching rows so the existing
    # `card()` macro can render them like any other stat.
    for b in batting:
        pid = b.get("player_id")
        w = wpa_data["by_batter"].get(pid) if pid is not None else None
        b["wpa"]    = w["wpa"]    if w else None
        b["li_avg"] = w["li_avg"] if w else None
    for p in pitching:
        pid = p.get("player_id")
        w = wpa_data["by_pitcher"].get(pid) if pid is not None else None
        p["wpa"]    = w["wpa"]    if w else None
        p["li_avg"] = w["li_avg"] if w else None
        p["gmli"]   = w.get("gmli") if w else None
    # Top-WPA narrative rows: stamp player + game labels so the
    # template doesn't need a second lookup pass.
    pname_map = {
        int(r["id"]): r for r in db.fetchall(
            "SELECT id, name FROM players"
        )
    }
    game_meta_for_wpa = {}
    if wpa_data["top_pa"]:
        gids = sorted({int(e["game_id"]) for e in wpa_data["top_pa"]})
        placeholders = ",".join("?" * len(gids))
        game_meta_for_wpa = {
            int(g["id"]): g for g in db.fetchall(
                f"""SELECT g.id, g.game_date, ht.abbrev AS home_abbrev,
                           at.abbrev AS away_abbrev
                    FROM games g
                    JOIN teams ht ON g.home_team_id = ht.id
                    JOIN teams at ON g.away_team_id = at.id
                    WHERE g.id IN ({placeholders})""",
                tuple(gids),
            )
        }
    top_wpa_events = []
    for e in wpa_data["top_pa"][:10]:
        bid = e["batter_id"]
        pid = e["pitcher_id"]
        gmeta = game_meta_for_wpa.get(int(e["game_id"]), {})
        top_wpa_events.append({
            "game_id":     e["game_id"],
            "game_date":   gmeta.get("game_date", ""),
            "home_abbrev": gmeta.get("home_abbrev", ""),
            "away_abbrev": gmeta.get("away_abbrev", ""),
            "batter_id":   bid,
            "batter_name": (pname_map.get(int(bid), {}) or {}).get("name", f"#{bid}"),
            "pitcher_id":  pid,
            "pitcher_name": (pname_map.get(int(pid), {}) or {}).get("name", f"#{pid}") if pid else "",
            "wpa":         e["wpa"],
            "li":          e["li"],
        })

    # ----- Power Play / short-handed leaderboards ------------------
    # Only populated in leagues that opted into the Power Play rule (the
    # game_power_play_stats table is empty otherwise), so the template
    # renders the whole section conditionally on a non-empty dataset.
    #   pp_defense  — the nickel fielders: deployments, outs covered, XBH
    #                 held, hits run down, putouts.
    #   pp_offense  — short-handed hitters: SH-PA/AB/H and SH-AVG (min PA).
    pp_rows = db.fetchall(
        f"""SELECT p.id as player_id, p.name as player_name,
                  t.abbrev as team_abbrev, t.id as team_id,
                  SUM(pp.pp_deploys)        as pp_deploys,
                  SUM(pp.pp_outs)           as pp_outs,
                  SUM(pp.pp_xbh_held)       as pp_xbh_held,
                  SUM(pp.pp_hits_converted) as pp_hits_converted,
                  SUM(pp.nickel_po)         as nickel_po,
                  SUM(pp.nickel_a)          as nickel_a,
                  SUM(pp.nickel_e)          as nickel_e,
                  SUM(pp.sh_pa)             as sh_pa,
                  SUM(pp.sh_ab)             as sh_ab,
                  SUM(pp.sh_hits)           as sh_hits
           FROM game_power_play_stats pp
           JOIN players p ON pp.player_id = p.id
           JOIN teams   t ON pp.team_id   = t.id
           {lg_where}
           GROUP BY p.id""",
        lg_param,
    )
    pp_defense, pp_offense = [], []
    for r in pp_rows:
        if (r.get("pp_deploys") or 0) > 0:
            pp_defense.append(r)
        sh_ab = int(r.get("sh_ab") or 0)
        if int(r.get("sh_pa") or 0) > 0:
            # SH-AVG = hits / at-bats while short-handed (None when no AB).
            r["sh_avg"] = (int(r.get("sh_hits") or 0) / sh_ab) if sh_ab else None
            pp_offense.append(r)
    power_play_on_in_league = bool(pp_rows)

    # Power Play PITCHING — its own dataset (the pitcher with the nickel behind
    # him). Coverage% needs the pitcher's TOTAL outs (how much of his work had
    # the nickel out there), so join season outs from game_pitcher_stats.
    pp_pitch_rows = db.fetchall(
        f"""SELECT p.id as player_id, p.name as player_name,
                  t.abbrev as team_abbrev, t.id as team_id,
                  SUM(pp.ppp_bf)           as ppp_bf,
                  SUM(pp.ppp_outs)         as ppp_outs,
                  SUM(pp.ppp_k)            as ppp_k,
                  SUM(pp.ppp_bb)           as ppp_bb,
                  SUM(pp.ppp_bip)          as ppp_bip,
                  SUM(pp.ppp_bip_hits)     as ppp_bip_hits,
                  SUM(pp.ppp_tot_bip)      as ppp_tot_bip,
                  SUM(pp.ppp_tot_bip_hits) as ppp_tot_bip_hits,
                  SUM(pp.ppp_hits_saved)   as ppp_hits_saved,
                  SUM(pp.ppp_xbh_saved)    as ppp_xbh_saved,
                  (SELECT COALESCE(SUM(gps.outs_recorded),0)
                     FROM (SELECT * FROM game_pitcher_stats WHERE COALESCE(is_playoff,0) = 0) gps WHERE gps.player_id = p.id) as tot_outs
           FROM game_power_play_stats pp
           JOIN players p ON pp.player_id = p.id
           JOIN teams   t ON pp.team_id   = t.id
           {lg_where}
           GROUP BY p.id
          HAVING SUM(pp.ppp_bf) > 0""",
        lg_param,
    )
    pp_pitching = []
    for r in pp_pitch_rows:
        bf  = int(r.get("ppp_bf") or 0)
        bip = int(r.get("ppp_bip") or 0)
        tot_bip = int(r.get("ppp_tot_bip") or 0)
        non_bip = tot_bip - bip
        # Defense-independent rates (K and BB never reach the nickel's glove).
        r["ppp_k_pct"]  = (int(r.get("ppp_k")  or 0) / bf) if bf else None
        r["ppp_bb_pct"] = (int(r.get("ppp_bb") or 0) / bf) if bf else None
        # BABIP-against with the nickel deployed, and the split vs without it.
        r["ppp_babip"]  = (int(r.get("ppp_bip_hits") or 0) / bip) if bip else None
        non_babip = ((int(r.get("ppp_tot_bip_hits") or 0)
                      - int(r.get("ppp_bip_hits") or 0)) / non_bip) if non_bip else None
        # Negative split = lower BABIP with the nickel = the defense helped him.
        r["ppp_babip_split"] = (r["ppp_babip"] - non_babip) \
            if (r["ppp_babip"] is not None and non_babip is not None) else None
        # Coverage: share of the pitcher's outs taken with the nickel behind him.
        tot_outs = int(r.get("tot_outs") or 0)
        r["ppp_coverage"] = (int(r.get("ppp_outs") or 0) / tot_outs) if tot_outs else None
        pp_pitching.append(r)

    # ----- XO Crossover scale toggle ------------------------------
    # ?scale=xo flips the leaderboard table cells to their MLB-readable
    # values. Rank order is identical (the z-anchor map is monotonic);
    # only the displayed numbers change. Default: native (O27 scale).
    scale = request.args.get("scale", "native")
    if scale not in ("native", "xo"):
        scale = "native"

    return _serve(
        "leaders.html",
        games_played=games_played,
        min_pa=min_pa, min_outs=min_outs, min_chances=min_chances,
        batting=batting, pitching=pitching,
        fielding=fielding, fielding_qual=fielding_qual,
        pp_defense=pp_defense, pp_offense=pp_offense, pp_pitching=pp_pitching,
        power_play_on_in_league=power_play_on_in_league,
        salaries=salaries,
        top_outings=top_outings,
        top_games=top_games,
        hit_streaks=hit_streaks,
        no_hitters=nohit_data["no_hitters"],
        perfect_games=nohit_data["perfect_games"],
        top_wpa_events=top_wpa_events,
        wpa_n_games=wpa_data.get("n_games", 0),
        scale=scale,
        leagues=leagues,
        selected_league=selected_league,
    )


@app.route("/streaks-and-records")
def streaks_and_records():
    """Streaks & Records hub.

    Three families:
      * In-season streaks (consecutive-game HR / hits / on-base, pitcher
        double-digit-K starts, scoreless-outs runs) and the season's
        no-hitters / perfect games. League-scoped, like /leaders.
      * Single-game records — the best individual games of the season.
        League-scoped.
      * All-time records — career totals and best single seasons, aggregated
        across every archived season plus the live one. Universe-wide (a
        player can change leagues between seasons), so NOT league-scoped.
    """
    from o27v2.analytics.streaks import (
        longest_hit_streaks, home_run_streaks, on_base_streaks,
        double_digit_k_streaks, scoreless_outs_streaks,
        no_hitters_and_perfect_games,
    )
    from o27v2.analytics.records import (
        single_game_batter_records, single_game_pitcher_records,
        career_batting_records, career_pitching_records,
        single_season_batting_records, single_season_pitching_records,
    )

    leagues         = _independent_leagues()
    selected_league = _selected_league(leagues)
    team_ids        = _league_team_ids(selected_league)

    if selected_league:
        games_played = db.fetchone(
            "SELECT COUNT(*) as n FROM games g JOIN teams t "
            "ON g.home_team_id = t.id WHERE g.played = 1 AND t.league = ?",
            (selected_league,),
        )["n"]
    else:
        games_played = db.fetchone(
            "SELECT COUNT(*) as n FROM games WHERE played = 1")["n"]

    # In-season streaks + single-game records (league-scoped).
    streaks = {
        "hr":        home_run_streaks(top_n=10, team_ids=team_ids),
        "hits":      longest_hit_streaks(top_n=10, team_ids=team_ids),
        "on_base":   on_base_streaks(top_n=10, team_ids=team_ids),
        "k_starts":  double_digit_k_streaks(top_n=10, team_ids=team_ids),
        "scoreless": scoreless_outs_streaks(top_n=10, team_ids=team_ids),
    }
    nohit = no_hitters_and_perfect_games(team_ids=team_ids)
    sg_bat = single_game_batter_records(top_n=5, team_ids=team_ids)
    sg_pit = single_game_pitcher_records(top_n=5, team_ids=team_ids)

    # All-time records (universe-wide — no league scope).
    career_bat = career_batting_records(top_n=10)
    career_pit = career_pitching_records(top_n=10)
    season_bat = single_season_batting_records(top_n=10)
    season_pit = single_season_pitching_records(top_n=10)

    return _serve(
        "streaks_and_records.html",
        games_played=games_played,
        leagues=leagues,
        selected_league=selected_league,
        streaks=streaks,
        no_hitters=nohit["no_hitters"],
        perfect_games=nohit["perfect_games"],
        sg_bat=sg_bat,
        sg_pit=sg_pit,
        career_bat=career_bat,
        career_pit=career_pit,
        season_bat=season_bat,
        season_pit=season_pit,
    )


@app.route("/teams/stats")
def team_stats():
    """Team-level stat aggregation — the same batting/pitching categories the
    player leaders page carries, but summed per club so team performance is
    comparable across the league.

    Reuses the player aggregators (`_aggregate_batter_rows` /
    `_aggregate_pitcher_rows`) on team-grouped rows, so team rate stats
    (PAVG/OPS/wERA/…) and the league-relative "+" stats are computed exactly
    as they are for players. Adds team 2C effectiveness (2C-Conv% / 2C-RBI%),
    RAD, and Walk-Back runs (scored from the opponent's wb_runs, allowed from
    the team's own). League-scoped like /leaders.
    """
    leagues         = _independent_leagues()
    selected_league = _selected_league(leagues)
    lg_where = "WHERE t.league = ? " if selected_league else ""
    lg_param = (selected_league,) if selected_league else ()

    if selected_league:
        games_played = db.fetchone(
            "SELECT COUNT(*) as n FROM games g JOIN teams t "
            "ON g.home_team_id = t.id WHERE g.played = 1 AND t.league = ?",
            (selected_league,),
        )["n"]
    else:
        games_played = db.fetchone(
            "SELECT COUNT(*) as n FROM games WHERE played = 1")["n"]

    baselines = _league_baselines(selected_league)

    team_bat = db.fetchall(
        f"""SELECT t.id as team_id, t.abbrev as team_abbrev, t.name as team_name,
                   COUNT(DISTINCT bs.game_id) as g,
                   SUM(bs.pa) as pa, SUM(bs.ab) as ab, SUM(bs.hits) as h,
                   SUM(bs.doubles) as d2, SUM(bs.triples) as d3, SUM(bs.hr) as hr,
                   SUM(bs.runs) as r, SUM(bs.rbi) as rbi,
                   SUM(bs.bb) as bb, SUM(bs.k) as k,
                   COALESCE(SUM(bs.hbp),0) as hbp,
                   COALESCE(SUM(bs.sb),0)  as sb,
                   COALESCE(SUM(bs.cs),0)  as cs,
                   COALESCE(SUM(bs.stays),0)     as stays,
                   COALESCE(SUM(bs.stay_hits),0) as stay_hits,
                   COALESCE(SUM(bs.c2_strand_out),0) as c2_strand_out,
                   COALESCE(SUM(bs.stay_rbi),0)  as stay_rbi,
                   COALESCE(SUM(bs.sh),0)        as sh,
                   COALESCE(SUM(bs.bunt_hits),0) as bunt_hits,
                   COALESCE(SUM(bs.sqz),0)       as sqz,
                   COALESCE(SUM(bs.sqz_rbi),0)   as sqz_rbi,
                   COALESCE(SUM(bs.risp_pa),0)  as risp_pa,
                   COALESCE(SUM(bs.risp_ab),0)  as risp_ab,
                   COALESCE(SUM(bs.risp_h),0)   as risp_h,
                   COALESCE(SUM(bs.risp_2b),0)  as risp_2b,
                   COALESCE(SUM(bs.risp_3b),0)  as risp_3b,
                   COALESCE(SUM(bs.risp_hr),0)  as risp_hr,
                   COALESCE(SUM(bs.risp_bb),0)  as risp_bb,
                   COALESCE(SUM(bs.risp_hbp),0) as risp_hbp,
                   COALESCE(SUM(bs.risp_rbi),0) as risp_rbi,
                   COALESCE(SUM(bs.rad_1b),0) + COALESCE(SUM(bs.rad_2b),0)
                     + COALESCE(SUM(bs.rad_3b),0) as rad
              FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0) bs
              JOIN teams t ON bs.team_id = t.id
              {lg_where}
             GROUP BY t.id""",
        lg_param,
    )
    _aggregate_batter_rows(team_bat, baselines=baselines)
    for tr in team_bat:
        st = tr.get("stays") or 0
        rbi = tr.get("rbi") or 0
        tr["c2_conv"]    = (tr["stay_hits"] / st) if st else None
        tr["c2_rbi_pct"] = (tr["stay_rbi"] / rbi) if rbi else None

    team_pit = db.fetchall(
        f"""SELECT t.id as team_id, t.abbrev as team_abbrev, t.name as team_name,
                   COUNT(DISTINCT ps.game_id) as g,
                   SUM(ps.batters_faced) as bf, SUM(ps.outs_recorded) as outs,
                   SUM(ps.hits_allowed) as h, SUM(ps.runs_allowed) as r,
                   SUM(ps.er) as er, SUM(ps.bb) as bb, SUM(ps.k) as k,
                   SUM(ps.hr_allowed) as hr_allowed
              FROM {_REG_PSTATS_DEDUP_SQL} ps
              JOIN teams t ON ps.team_id = t.id
              {lg_where}
             GROUP BY t.id""",
        lg_param,
    )
    _aggregate_pitcher_rows(team_pit, wl=None, baselines=baselines)

    # Team W/L from the games table (a team's record, not a pitcher decision).
    wl = {
        int(r["team_id"]): r
        for r in db.fetchall(
            """SELECT t.id as team_id,
                      SUM(CASE WHEN g.winner_id = t.id THEN 1 ELSE 0 END) as w,
                      SUM(CASE WHEN g.winner_id IS NOT NULL
                                AND g.winner_id != t.id THEN 1 ELSE 0 END) as l
                 FROM teams t
                 JOIN games g ON (g.home_team_id = t.id OR g.away_team_id = t.id)
                              AND g.played = 1
                GROUP BY t.id""",
        )
    }
    for pr in team_pit:
        rec = wl.get(pr["team_id"], {})
        pr["w"] = rec.get("w") or 0
        pr["l"] = rec.get("l") or 0
        outs = pr.get("outs") or 0
        ip = outs / 3.0
        pr["ip_display"] = f"{int(outs) // 3}.{int(outs) % 3}"
        pr["whip"] = (((pr.get("bb") or 0) + (pr.get("h") or 0)) / ip) if ip else None
        pr["k9"]   = ((pr.get("k") or 0) * 9.0 / ip) if ip else None

    # Walk-Back runs (scored = re-attributed from opponents' wb_runs; allowed =
    # the team's own). Both come from the same all-phase aggregation so the two
    # sides reconcile (unlike the deduped pitching totals, which drop
    # super-inning lines).
    from o27v2.analytics.records import team_walkback_runs
    wbr = {r["team_id"]: r for r in team_walkback_runs(
        team_ids=_league_team_ids(selected_league))}
    for tr in team_bat:
        tr["wb_scored"] = (wbr.get(tr["team_id"], {}) or {}).get("scored", 0)
    for pr in team_pit:
        pr["wb_allowed"] = (wbr.get(pr["team_id"], {}) or {}).get("allowed", 0)

    team_bat.sort(key=lambda r: (-(r.get("ops") or 0),))
    team_pit.sort(key=lambda r: (r.get("werra") if r.get("werra") is not None else 1e9,))

    from o27v2.analytics.records import team_pitching_shape
    pitch_shape = team_pitching_shape(team_ids=_league_team_ids(selected_league))

    return _serve(
        "team_stats.html",
        games_played=games_played,
        leagues=leagues,
        selected_league=selected_league,
        team_bat=team_bat,
        team_pit=team_pit,
        pitch_shape=pitch_shape,
    )


def _player_handedness_split_batter(player_id: int, throws: str) -> dict | None:
    """Batter contact-event split vs pitchers of the given handedness.

    Aggregates `game_pa_log` rows where the batter is the given player
    and the pitcher's `throws` matches `L` or `R`. K and BB are NOT
    included (pa_log only captures ball-in-play events), so this reads
    as "contact production vs L/R-handed pitchers."
    """
    row = db.fetchone(
        """SELECT COUNT(*) AS bip,
                  SUM(CASE WHEN pa.hit_type IN ('single','infield_single','double','triple','hr','home_run') THEN 1 ELSE 0 END) AS h,
                  SUM(CASE WHEN pa.hit_type = 'double' THEN 1 ELSE 0 END) AS d2,
                  SUM(CASE WHEN pa.hit_type = 'triple' THEN 1 ELSE 0 END) AS d3,
                  SUM(CASE WHEN pa.hit_type IN ('hr','home_run') THEN 1 ELSE 0 END) AS hr,
                  SUM(CASE WHEN pa.hit_type = 'error' THEN 1 ELSE 0 END) AS roe,
                  SUM(COALESCE(pa.runs_scored, 0)) AS rbi
           FROM game_pa_log pa
           JOIN players pi ON pa.pitcher_id = pi.id
           WHERE pa.batter_id = ? AND pi.throws = ?""",
        (player_id, throws),
    )
    if not row or not (row.get("bip") or 0):
        return None
    bip = row["bip"] or 0
    h   = row["h"]  or 0
    d2  = row["d2"] or 0
    d3  = row["d3"] or 0
    hr  = row["hr"] or 0
    singles = max(0, h - d2 - d3 - hr)
    tb = singles + 2 * d2 + 3 * d3 + 4 * hr
    return {
        "bip":  bip,
        "h":    h,
        "d2":   d2,
        "d3":   d3,
        "hr":   hr,
        "rbi":  row["rbi"] or 0,
        "ba":   (h / bip) if bip else 0.0,
        "iso":  ((tb - h) / bip) if bip else 0.0,
        "slg":  (tb / bip) if bip else 0.0,
    }


def _player_handedness_split_pitcher(player_id: int, bats: str) -> dict | None:
    """Pitcher contact-allowed split vs batters of the given handedness.

    `bats='L'` and `bats='R'` are the standard split buckets. Switch
    hitters (bats='S') are excluded here — they show up in neither L
    nor R column. Could be folded in once the engine resolves their
    effective side per AB.
    """
    row = db.fetchone(
        """SELECT COUNT(*) AS bip,
                  SUM(CASE WHEN pa.hit_type IN ('single','infield_single','double','triple','hr','home_run') THEN 1 ELSE 0 END) AS h,
                  SUM(CASE WHEN pa.hit_type = 'double' THEN 1 ELSE 0 END) AS d2,
                  SUM(CASE WHEN pa.hit_type = 'triple' THEN 1 ELSE 0 END) AS d3,
                  SUM(CASE WHEN pa.hit_type IN ('hr','home_run') THEN 1 ELSE 0 END) AS hr,
                  SUM(COALESCE(pa.runs_scored, 0)) AS r
           FROM game_pa_log pa
           JOIN players ba ON pa.batter_id = ba.id
           WHERE pa.pitcher_id = ? AND ba.bats = ?""",
        (player_id, bats),
    )
    if not row or not (row.get("bip") or 0):
        return None
    bip = row["bip"] or 0
    h   = row["h"]  or 0
    d2  = row["d2"] or 0
    d3  = row["d3"] or 0
    hr  = row["hr"] or 0
    singles = max(0, h - d2 - d3 - hr)
    tb = singles + 2 * d2 + 3 * d3 + 4 * hr
    return {
        "bip":  bip,
        "h":    h,
        "d2":   d2,
        "d3":   d3,
        "hr":   hr,
        "r":    row["r"] or 0,
        "ba":   (h / bip) if bip else 0.0,
        "slg":  (tb / bip) if bip else 0.0,
    }


def _player_batting_split(player_id: int, team_id: int,
                          where_extra: str, params_extra: tuple,
                          baselines: dict) -> dict | None:
    """Aggregate one batting split for a player.

    where_extra: SQL fragment appended to WHERE (must start with ' AND ').
    params_extra: tuple of params bound into where_extra.
    Returns a fully-decorated bt_totals dict (post _aggregate_batter_rows),
    or None if the player has no PA in this split.
    """
    bt = db.fetchone(
        f"""SELECT COUNT(*) as g, SUM(bs.pa) as pa, SUM(bs.ab) as ab,
                   SUM(bs.hits) as h,
                   SUM(bs.doubles) as d2, SUM(bs.triples) as d3,
                   SUM(bs.hr) as hr, SUM(bs.runs) as r, SUM(bs.rbi) as rbi,
                   SUM(bs.bb) as bb, SUM(bs.k) as k, SUM(bs.stays) as stays,
                   COALESCE(SUM(bs.hbp),0) as hbp,
                   COALESCE(SUM(bs.sb),0)  as sb,
                   COALESCE(SUM(bs.cs),0)  as cs,
                   COALESCE(SUM(bs.fo),0)  as fo,
                   COALESCE(SUM(bs.multi_hit_abs),0) as mhab,
                   COALESCE(SUM(bs.stay_rbi),0) as stay_rbi,
                  COALESCE(SUM(bs.stay_hits),0)    as stay_hits,
                  COALESCE(SUM(bs.c2_strand_out),0)    as c2_strand_out,
                   COALESCE(SUM(bs.roe),0) as roe
            FROM game_batter_stats bs
            JOIN games g ON bs.game_id = g.id
            WHERE bs.player_id = ?{where_extra}""",
        (player_id, *params_extra),
    )
    if not bt or not (bt.get("pa") or 0):
        return None
    row = dict(bt)
    # Stamp position info so the aggregator can compute pos_def/DRS/dWAR.
    p = db.fetchone(
        "SELECT position, defense, defense_infield, defense_outfield, defense_catcher "
        "FROM players WHERE id = ?", (player_id,))
    if p:
        row["position"]         = p["position"]
        row["defense"]          = p["defense"]
        row["defense_infield"]  = p["defense_infield"]
        row["defense_outfield"] = p["defense_outfield"]
        row["defense_catcher"]  = p["defense_catcher"]
    _aggregate_batter_rows([row], baselines=baselines)
    return row


def _player_pitching_split(player_id: int,
                           where_extra: str, params_extra: tuple,
                           wl: dict, baselines: dict) -> dict | None:
    """Aggregate one pitching split. Same shape as _player_batting_split."""
    pt = db.fetchone(
        f"""SELECT COUNT(*) as g, SUM(ps.batters_faced) as bf,
                   SUM(ps.outs_recorded) as outs,
                   SUM(ps.hits_allowed) as h, SUM(ps.runs_allowed) as r,
                   SUM(ps.er) as er, SUM(ps.bb) as bb, SUM(ps.k) as k,
                   SUM(ps.hr_allowed) as hr_allowed,
                  SUM(ps.wb_faced)   as wb_faced,
                  SUM(ps.wb_runs)    as wb_runs,
                   COALESCE(SUM(ps.ir_inherited),0) as ir_inherited,
                   COALESCE(SUM(ps.ir_scored),0)    as ir_scored,
                   COALESCE(SUM(ps.terminal_outs),0)  as terminal_outs,
                   COALESCE(SUM(ps.quality_finish),0) as quality_finish,
                   COALESCE(SUM(ps.lead_entries),0)   as lead_entries,
                   COALESCE(SUM(ps.lead_held),0)      as lead_held,
                   COALESCE(SUM(ps.hbp_allowed),0)   as hbp_allowed,
                   COALESCE(SUM(ps.unearned_runs),0) as unearned_runs,
                   COALESCE(SUM(ps.unearned_runs),0) as uer,
                   COALESCE(SUM(ps.sb_allowed),0)    as sb_allowed,
                   COALESCE(SUM(ps.cs_caught),0)     as cs_caught,
                   COALESCE(SUM(ps.fo_induced),0)    as fo_induced,
                   COALESCE(SUM(ps.pitches),0)       as pitches,
                   COALESCE(SUM(ps.er_arc1),0) as er_arc1, COALESCE(SUM(ps.er_arc2),0) as er_arc2, COALESCE(SUM(ps.er_arc3),0) as er_arc3,
                   COALESCE(SUM(ps.k_arc1),0)  as k_arc1,  COALESCE(SUM(ps.k_arc2),0)  as k_arc2,  COALESCE(SUM(ps.k_arc3),0)  as k_arc3,
                   COALESCE(SUM(ps.fo_arc1),0) as fo_arc1, COALESCE(SUM(ps.fo_arc2),0) as fo_arc2, COALESCE(SUM(ps.fo_arc3),0) as fo_arc3,
                   COALESCE(SUM(ps.bf_arc1),0) as bf_arc1, COALESCE(SUM(ps.bf_arc2),0) as bf_arc2, COALESCE(SUM(ps.bf_arc3),0) as bf_arc3,
                   COALESCE(SUM(ps.is_starter),0) as gs
            FROM {_PSTATS_DEDUP_SQL} ps
            JOIN games g ON ps.game_id = g.id
            WHERE ps.player_id = ?{where_extra}""",
        (player_id, *params_extra),
    )
    if not pt or not (pt.get("outs") or 0):
        return None
    row = dict(pt)
    row["player_id"] = player_id
    _aggregate_pitcher_rows([row], wl=wl, baselines=baselines)
    return row


def _fetch_player_overview(player_id: int,
                           baselines: dict | None = None,
                           wl: dict | None = None) -> dict | None:
    """Self-contained fetch of one player's player-row + season totals
    (batting + pitching + fielding). Used by both /player/<id> and
    /compare. Returns None if the player doesn't exist.

    Keep this lean — no game logs, no splits — so /compare with 4
    players doesn't fan out to 12+ extra queries.
    """
    player = db.fetchone(
        """SELECT p.*, t.abbrev as team_abbrev, t.name as team_name,
                  t.id as team_id, t.league as team_league, t.division as team_division
           FROM players p JOIN teams t ON p.team_id = t.id
           WHERE p.id = ?""",
        (player_id,),
    )
    if not player:
        return None
    if baselines is None:
        baselines = _league_baselines()
    if wl is None:
        wl = _pitcher_wl_map()

    bt = db.fetchone(
        """SELECT COUNT(*) as g, SUM(pa) as pa, SUM(ab) as ab, SUM(hits) as h,
                  SUM(doubles) as d2, SUM(triples) as d3, SUM(hr) as hr,
                  SUM(runs) as r, SUM(rbi) as rbi, SUM(bb) as bb, SUM(k) as k,
                  SUM(stays) as stays,
                  COALESCE(SUM(hbp),0) as hbp,
                  COALESCE(SUM(sb),0)  as sb,
                  COALESCE(SUM(cs),0)  as cs,
                  COALESCE(SUM(fo),0)  as fo,
                  COALESCE(SUM(multi_hit_abs),0) as mhab,
                  COALESCE(SUM(stay_rbi),0)     as stay_rbi,
                  COALESCE(SUM(stay_hits),0)    as stay_hits,
                  COALESCE(SUM(c2_strand_out),0)    as c2_strand_out
           FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0) WHERE player_id = ?""", (player_id,))
    fld = db.fetchone(
        """SELECT COALESCE(SUM(po),0) AS po, COALESCE(SUM(a),0) AS a, COALESCE(SUM(e),0) AS e
           FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0) WHERE player_id = ?""", (player_id,))
    pt = db.fetchone(
        f"""SELECT COUNT(*) as g, SUM(batters_faced) as bf, SUM(outs_recorded) as outs,
                   SUM(hits_allowed) as h, SUM(runs_allowed) as r,
                   SUM(er) as er, SUM(bb) as bb, SUM(k) as k,
                   SUM(hr_allowed) as hr_allowed,
                   COALESCE(SUM(hbp_allowed),0)   as hbp_allowed,
                   COALESCE(SUM(unearned_runs),0) as unearned_runs,
                   COALESCE(SUM(unearned_runs),0) as uer,
                   COALESCE(SUM(sb_allowed),0)    as sb_allowed,
                   COALESCE(SUM(cs_caught),0)     as cs_caught,
                   COALESCE(SUM(fo_induced),0)    as fo_induced,
                   COALESCE(SUM(pitches),0)       as pitches,
                   COALESCE(SUM(er_arc1),0) as er_arc1, COALESCE(SUM(er_arc2),0) as er_arc2, COALESCE(SUM(er_arc3),0) as er_arc3,
                   COALESCE(SUM(k_arc1),0)  as k_arc1,  COALESCE(SUM(k_arc2),0)  as k_arc2,  COALESCE(SUM(k_arc3),0)  as k_arc3,
                   COALESCE(SUM(fo_arc1),0) as fo_arc1, COALESCE(SUM(fo_arc2),0) as fo_arc2, COALESCE(SUM(fo_arc3),0) as fo_arc3,
                   COALESCE(SUM(bf_arc1),0) as bf_arc1, COALESCE(SUM(bf_arc2),0) as bf_arc2, COALESCE(SUM(bf_arc3),0) as bf_arc3,
                   COALESCE(SUM(is_starter),0) as gs,
                   COALESCE(SUM(singles_allowed),0) as singles_allowed,
                   COALESCE(SUM(doubles_allowed),0) as doubles_allowed,
                   COALESCE(SUM(triples_allowed),0) as triples_allowed,
                   COALESCE(AVG(NULLIF(fastball_pct,0)),0) as fastball_pct,
                   COALESCE(AVG(NULLIF(breaking_pct,0)),0) as breaking_pct,
                   COALESCE(AVG(NULLIF(offspeed_pct,0)),0) as offspeed_pct,
                   COALESCE(SUM(wb_faced),0)   as wb_faced,
                   COALESCE(SUM(wb_runs),0)    as wb_runs,
                   COALESCE(SUM(ir_inherited),0)  as ir_inherited,
                   COALESCE(SUM(ir_scored),0)     as ir_scored,
                   COALESCE(SUM(terminal_outs),0) as terminal_outs,
                   COALESCE(SUM(quality_finish),0) as quality_finish,
                   COALESCE(SUM(lead_entries),0)  as lead_entries,
                   COALESCE(SUM(lead_held),0)     as lead_held
            FROM {_REG_PSTATS_DEDUP_SQL} ps WHERE ps.player_id = ?""", (player_id,))

    bt_totals = None
    if bt and bt["pa"]:
        bt_totals = dict(bt)
        bt_totals["position"]         = player.get("position")
        bt_totals["defense"]          = player.get("defense")
        bt_totals["defense_infield"]  = player.get("defense_infield")
        bt_totals["defense_outfield"] = player.get("defense_outfield")
        bt_totals["defense_catcher"]  = player.get("defense_catcher")
        _aggregate_batter_rows([bt_totals], baselines=baselines)

    pt_totals = None
    if pt and pt["outs"]:
        pt_totals = dict(pt)
        pt_totals["player_id"] = player_id
        _aggregate_pitcher_rows([pt_totals], wl=wl, baselines=baselines)

    po = (fld["po"] if fld else 0) or 0
    a  = (fld["a"]  if fld and "a" in fld.keys() else 0) or 0
    e  = (fld["e"]  if fld else 0) or 0
    fld_totals = {
        "po": po, "a": a, "e": e, "chances": po + a + e,
        "fld_pct": ((po + a) / (po + a + e)) if (po + a + e) > 0 else None,
    }

    return {
        "player":     dict(player),
        "bt_totals":  bt_totals,
        "pt_totals":  pt_totals,
        "fld_totals": fld_totals,
    }


@app.route("/compare")
def compare():
    """Side-by-side comparison of 2-4 players.

    URL: /compare?ids=123,456,789
    JSON: append &format=json for the structured payload.
    The page also has a name-search picker so callers don't need to
    know IDs in advance.
    """
    raw = request.args.get("ids") or request.args.get("id") or ""
    try:
        ids = [int(x) for x in raw.replace(" ", "").split(",") if x]
    except ValueError:
        ids = []
    ids = ids[:4]  # cap at 4 — table gets unreadable past that

    baselines = _league_baselines()
    wl = _pitcher_wl_map()

    overviews: list[dict] = []
    for pid in ids:
        ov = _fetch_player_overview(pid, baselines=baselines, wl=wl)
        if ov is not None:
            overviews.append(ov)

    # Lightweight roster index for the picker (id, name, team_abbrev,
    # position). Keep this skinny — a 30-team league has ~1400 players
    # and the datalist needs only "name (TM)" labels.
    all_players = db.fetchall(
        """SELECT p.id, p.name, p.position, p.is_pitcher,
                  t.abbrev AS team_abbrev
           FROM players p JOIN teams t ON p.team_id = t.id
           ORDER BY p.name"""
    )

    return _serve(
        "compare.html",
        ids=ids,
        overviews=overviews,
        all_players=all_players,
        baselines=baselines,
    )


@app.route("/player/<int:player_id>")
def player_detail(player_id: int):
    # LEFT JOIN so free agents (team_id IS NULL) still resolve — an inner
    # join silently 404'd every unrostered player, so FA cards were
    # unreachable. team_abbrev / team_name come back NULL for FAs and the
    # template guards on player.team_id.
    player = db.fetchone(
        """SELECT p.*, t.abbrev as team_abbrev, t.name as team_name
           FROM players p LEFT JOIN teams t ON p.team_id = t.id
           WHERE p.id = ?""",
        (player_id,),
    )
    if not player:
        abort(404)

    batting_log = db.fetchall(
        """SELECT bs.*, g.game_date, g.id as game_id, g.home_team_id, g.away_team_id,
                  ht.abbrev as home_abbrev, at.abbrev as away_abbrev
           FROM game_batter_stats bs
           JOIN games g ON bs.game_id = g.id
           JOIN teams ht ON g.home_team_id = ht.id
           JOIN teams at ON g.away_team_id = at.id
           WHERE bs.player_id = ?
           ORDER BY g.game_date DESC, g.id DESC LIMIT 50""",
        (player_id,),
    )
    # Dedup pitching log to one row per game appearance (Task #57 audit).
    pitching_log = db.fetchall(
        f"""SELECT ps.*, g.game_date, g.id as game_id, g.home_team_id, g.away_team_id,
                  ht.abbrev as home_abbrev, at.abbrev as away_abbrev
           FROM {_PSTATS_DEDUP_SQL} ps
           JOIN games g ON ps.game_id = g.id
           JOIN teams ht ON g.home_team_id = ht.id
           JOIN teams at ON g.away_team_id = at.id
           WHERE ps.player_id = ?
           ORDER BY g.game_date DESC, g.id DESC LIMIT 50""",
        (player_id,),
    )

    bt = db.fetchone(
        """SELECT COUNT(*) as g, SUM(pa) as pa, SUM(ab) as ab, SUM(hits) as h,
                  SUM(doubles) as d2, SUM(triples) as d3, SUM(hr) as hr,
                  SUM(runs) as r, SUM(rbi) as rbi, SUM(bb) as bb, SUM(k) as k,
                  SUM(stays) as stays,
                  COALESCE(SUM(hbp),0) as hbp,
                  COALESCE(SUM(sb),0)  as sb,
                  COALESCE(SUM(cs),0)  as cs,
                  COALESCE(SUM(fo),0)  as fo,
                  COALESCE(SUM(multi_hit_abs),0) as mhab,
                  COALESCE(SUM(stay_rbi),0)     as stay_rbi,
                  COALESCE(SUM(stay_hits),0)    as stay_hits,
                  COALESCE(SUM(c2_strand_out),0)    as c2_strand_out,
                  COALESCE(SUM(adv_op_1b),0)   as adv_op_1b,
                  COALESCE(SUM(adv_adv_1b),0)  as adv_adv_1b,
                  COALESCE(SUM(adv_op_2b),0)   as adv_op_2b,
                  COALESCE(SUM(adv_adv_2b),0)  as adv_adv_2b,
                  COALESCE(SUM(adv_op_3b),0)   as adv_op_3b,
                  COALESCE(SUM(adv_adv_3b),0)  as adv_adv_3b,
                  COALESCE(SUM(rad_1b),0)      as rad_1b,
                  COALESCE(SUM(rad_2b),0)      as rad_2b,
                  COALESCE(SUM(rad_3b),0)      as rad_3b,
                  COALESCE(SUM(risp_pa),0)  as risp_pa,
                  COALESCE(SUM(risp_ab),0)  as risp_ab,
                  COALESCE(SUM(risp_h),0)   as risp_h,
                  COALESCE(SUM(risp_2b),0)  as risp_2b,
                  COALESCE(SUM(risp_3b),0)  as risp_3b,
                  COALESCE(SUM(risp_hr),0)  as risp_hr,
                  COALESCE(SUM(risp_bb),0)  as risp_bb,
                  COALESCE(SUM(risp_hbp),0) as risp_hbp,
                  COALESCE(SUM(risp_rbi),0) as risp_rbi,
                  COALESCE(SUM(sh),0)        as sh,
                  COALESCE(SUM(bunt_att),0)  as bunt_att,
                  COALESCE(SUM(bunt_hits),0) as bunt_hits,
                  COALESCE(SUM(sqz),0)       as sqz,
                  COALESCE(SUM(sqz_rbi),0)   as sqz_rbi
           FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0) WHERE player_id = ?""",
        (player_id,),
    )
    fld = db.fetchone(
        """SELECT COALESCE(SUM(po),0) AS po, COALESCE(SUM(a),0) AS a, COALESCE(SUM(e),0) AS e
           FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0) WHERE player_id = ?""",
        (player_id,),
    ) or {"po": 0, "a": 0, "e": 0}

    pt = db.fetchone(
        f"""SELECT COUNT(*) as g, SUM(batters_faced) as bf, SUM(outs_recorded) as outs,
                   SUM(hits_allowed) as h, SUM(runs_allowed) as r,
                   SUM(er) as er,
                   SUM(bb) as bb, SUM(k) as k,
                   SUM(hr_allowed) as hr_allowed,
                   COALESCE(SUM(hbp_allowed),0)   as hbp_allowed,
                   COALESCE(SUM(unearned_runs),0) as unearned_runs,
                   COALESCE(SUM(unearned_runs),0) as uer,
                   COALESCE(SUM(sb_allowed),0)    as sb_allowed,
                   COALESCE(SUM(cs_caught),0)     as cs_caught,
                   COALESCE(SUM(fo_induced),0)    as fo_induced,
                   COALESCE(SUM(pitches),0)       as pitches,
                   COALESCE(SUM(er_arc1),0) as er_arc1, COALESCE(SUM(er_arc2),0) as er_arc2, COALESCE(SUM(er_arc3),0) as er_arc3,
                   COALESCE(SUM(k_arc1),0)  as k_arc1,  COALESCE(SUM(k_arc2),0)  as k_arc2,  COALESCE(SUM(k_arc3),0)  as k_arc3,
                   COALESCE(SUM(fo_arc1),0) as fo_arc1, COALESCE(SUM(fo_arc2),0) as fo_arc2, COALESCE(SUM(fo_arc3),0) as fo_arc3,
                   COALESCE(SUM(bf_arc1),0) as bf_arc1, COALESCE(SUM(bf_arc2),0) as bf_arc2, COALESCE(SUM(bf_arc3),0) as bf_arc3,
                   COALESCE(SUM(is_starter),0) as gs,
                   COALESCE(SUM(singles_allowed),0) as singles_allowed,
                   COALESCE(SUM(doubles_allowed),0) as doubles_allowed,
                   COALESCE(SUM(triples_allowed),0) as triples_allowed,
                   COALESCE(AVG(NULLIF(fastball_pct,0)),0) as fastball_pct,
                   COALESCE(AVG(NULLIF(breaking_pct,0)),0) as breaking_pct,
                   COALESCE(AVG(NULLIF(offspeed_pct,0)),0) as offspeed_pct,
                   COALESCE(SUM(wb_faced),0)   as wb_faced,
                   COALESCE(SUM(wb_runs),0)    as wb_runs,
                   COALESCE(SUM(ir_inherited),0)  as ir_inherited,
                   COALESCE(SUM(ir_scored),0)     as ir_scored,
                   COALESCE(SUM(terminal_outs),0) as terminal_outs,
                   COALESCE(SUM(quality_finish),0) as quality_finish,
                   COALESCE(SUM(lead_entries),0)  as lead_entries,
                   COALESCE(SUM(lead_held),0)     as lead_held
            FROM {_REG_PSTATS_DEDUP_SQL} ps WHERE ps.player_id = ?""",
        (player_id,),
    )

    baselines = _league_baselines()
    wl = _pitcher_wl_map()

    bt_totals = None
    if bt and bt["pa"]:
        # Player-detail batter row needs `position` + the defense ratings
        # for DRS/dWAR; pull them from the player record so the aggregator
        # can compute the full sabermetric suite consistently.
        bt_totals = dict(bt)
        bt_totals["position"]         = player.get("position")
        bt_totals["defense"]          = player.get("defense")
        bt_totals["defense_infield"]  = player.get("defense_infield")
        bt_totals["defense_outfield"] = player.get("defense_outfield")
        bt_totals["defense_catcher"]  = player.get("defense_catcher")
        _aggregate_batter_rows([bt_totals], baselines=baselines)
        # Pesäpallo-style per-base advancement conversion. NULL = no
        # opportunity (don't display as 0%). Total% rolls all three bases
        # into one bucket, weighted by opportunity count.
        _adv_op1 = int(bt_totals.get("adv_op_1b") or 0)
        _adv_op2 = int(bt_totals.get("adv_op_2b") or 0)
        _adv_op3 = int(bt_totals.get("adv_op_3b") or 0)
        _adv_ad1 = int(bt_totals.get("adv_adv_1b") or 0)
        _adv_ad2 = int(bt_totals.get("adv_adv_2b") or 0)
        _adv_ad3 = int(bt_totals.get("adv_adv_3b") or 0)
        bt_totals["adv_1b_pct"]    = (_adv_ad1 / _adv_op1) if _adv_op1 else None
        bt_totals["adv_2b_pct"]    = (_adv_ad2 / _adv_op2) if _adv_op2 else None
        bt_totals["adv_3b_pct"]    = (_adv_ad3 / _adv_op3) if _adv_op3 else None
        _adv_op_total = _adv_op1 + _adv_op2 + _adv_op3
        _adv_ad_total = _adv_ad1 + _adv_ad2 + _adv_ad3
        bt_totals["adv_total_pct"] = (_adv_ad_total / _adv_op_total) if _adv_op_total else None
        # RAD — total bases gained by runners across all PAs.
        bt_totals["rad_total"] = (
            int(bt_totals.get("rad_1b") or 0)
            + int(bt_totals.get("rad_2b") or 0)
            + int(bt_totals.get("rad_3b") or 0)
        )
        # TRI — Total Runner Influence = own total bases + RAD (see glossary).
        # The counting stat for moving runners; credits the advance even when a
        # teammate strands the runner, where RBI would not.
        bt_totals["tb"] = (
            int(bt_totals.get("h") or 0)
            + int(bt_totals.get("d2") or 0)
            + 2 * int(bt_totals.get("d3") or 0)
            + 3 * int(bt_totals.get("hr") or 0)
        )
        bt_totals["tri"] = bt_totals["tb"] + bt_totals["rad_total"]

    # Per-fielder defense totals (PO + A + E). Assist crediting was
    # added when pitch types were activated — the renderer now also
    # credits A on throwing outs and a pivot-fielder on DPs/TPs. Pre-
    # activation games have a=0 by migration default.
    po = fld["po"] or 0
    a  = (fld["a"] if "a" in fld.keys() else 0) or 0
    e  = fld["e"] or 0
    fld_totals = {
        "po": po,
        "a":  a,
        "e":  e,
        "chances": po + a + e,
        "fld_pct": ((po + a) / (po + a + e)) if (po + a + e) > 0 else None,
    }

    pt_totals = None
    if pt and pt["outs"]:
        outs = pt["outs"] or 0
        pt_totals = dict(pt)
        pt_totals["player_id"] = player_id
        _aggregate_pitcher_rows([pt_totals], wl=wl, baselines=baselines)
        pt_totals["os_pct"] = (outs / (27.0 * pt["g"])) if pt["g"] else 0.0
        # Games started (is_starter=1) — from per-row data, the honest count.
        gs_row = db.fetchone(
            f"""SELECT COALESCE(SUM(CASE WHEN is_starter=1 THEN 1 ELSE 0 END),0) AS gs
                FROM {_REG_PSTATS_DEDUP_SQL} ps WHERE ps.player_id = ?""",
            (player_id,),
        ) or {}
        pt_totals["gs"] = gs_row.get("gs") or 0

    # ---------------------------------------------------------------
    # Postseason — playoff-only totals + game logs, kept entirely
    # separate from the regular-season totals above (which are left
    # as-is and still span every game the player appeared in). Reuses
    # the same split aggregation so the rate stats are consistent.
    # ---------------------------------------------------------------
    _po_where = " AND COALESCE(g.is_playoff,0) = 1"
    bt_playoff = _player_batting_split(
        player_id, player["team_id"], _po_where, (), baselines)
    pt_playoff = _player_pitching_split(
        player_id, _po_where, (), wl, baselines)
    if pt_playoff and pt_playoff.get("g"):
        pt_playoff["os_pct"] = (pt_playoff["outs"] / (27.0 * pt_playoff["g"])
                                ) if pt_playoff["g"] else 0.0
    batting_log_playoff = pitching_log_playoff = []
    if bt_playoff:
        batting_log_playoff = db.fetchall(
            """SELECT bs.*, g.game_date, g.id as game_id, g.home_team_id, g.away_team_id,
                      ht.abbrev as home_abbrev, at.abbrev as away_abbrev
               FROM game_batter_stats bs
               JOIN games g ON bs.game_id = g.id
               JOIN teams ht ON g.home_team_id = ht.id
               JOIN teams at ON g.away_team_id = at.id
               WHERE bs.player_id = ? AND COALESCE(g.is_playoff,0) = 1
               ORDER BY g.game_date DESC, g.id DESC LIMIT 50""",
            (player_id,),
        )
    if pt_playoff:
        pitching_log_playoff = db.fetchall(
            f"""SELECT ps.*, g.game_date, g.id as game_id, g.home_team_id, g.away_team_id,
                      ht.abbrev as home_abbrev, at.abbrev as away_abbrev
               FROM {_PSTATS_DEDUP_SQL} ps
               JOIN games g ON ps.game_id = g.id
               JOIN teams ht ON g.home_team_id = ht.id
               JOIN teams at ON g.away_team_id = at.id
               WHERE ps.player_id = ? AND COALESCE(g.is_playoff,0) = 1
               ORDER BY g.game_date DESC, g.id DESC LIMIT 50""",
            (player_id,),
        )

    # ---------------------------------------------------------------
    # Splits (home / away / last 30 days). Computed only if the player
    # has overall stats — saves the extra queries for cold rows.
    # ---------------------------------------------------------------
    splits: dict[str, dict] = {}
    if bt_totals or pt_totals:
        last_played = db.fetchone(
            "SELECT MAX(game_date) AS d FROM games WHERE played = 1"
        )
        last_date = (last_played or {}).get("d")
        last30_cutoff = None
        if last_date:
            try:
                last30_cutoff = (_dt.date.fromisoformat(last_date)
                                 - _dt.timedelta(days=30)).isoformat()
            except Exception:
                last30_cutoff = None

        # Each split is (label, where_extra, params_extra). The team_id
        # comes from the player; "home" means the player's team was home.
        # All splits are regular-season only — the postseason is its own tab.
        team_id = player["team_id"]
        _rs = " AND COALESCE(g.is_playoff,0) = 0"
        split_specs: list[tuple[str, str, tuple]] = [
            ("Home", " AND g.home_team_id = ?" + _rs, (team_id,)),
            ("Away", " AND g.away_team_id = ?" + _rs, (team_id,)),
        ]
        if last30_cutoff:
            split_specs.append(
                ("Last 30 days", " AND g.game_date >= ?" + _rs, (last30_cutoff,))
            )

        for label, extra, ext_params in split_specs:
            split: dict = {}
            if bt_totals:
                split["bt"] = _player_batting_split(
                    player_id, team_id, extra, ext_params, baselines)
            if pt_totals:
                split["pt"] = _player_pitching_split(
                    player_id, extra, ext_params, wl, baselines)
            splits[label] = split


    team_row = db.fetchone(
        "SELECT league FROM teams WHERE id = ?", (player["team_id"],),
    )
    league_name = team_row["league"] if team_row else None
    # Live market value (what the player is worth *now*), deliberately
    # ignoring the persisted salary so it can diverge from the contract.
    player_est_value = valuation.market_value(
        dict(player), league_name=league_name,
    )
    # Surplus/deficit vs the persisted salary: positive ⇒ worth more than
    # he's paid (a bargain), negative ⇒ overpaid relative to market.
    try:
        _player_salary = int(player["salary"] or 0)
    except (TypeError, ValueError, KeyError, IndexError):
        _player_salary = 0
    player_value_pct = None
    player_value_surplus_label = None  # plain-text guilders for the tooltip
    if _player_salary > 0:
        surplus = player_est_value - _player_salary
        player_value_pct = round(surplus / _player_salary * 100)
        player_value_surplus_label = currency.format_money(
            abs(surplus), "guilder",
        )

    handedness_splits: dict = {}
    if bt_totals:
        handedness_splits["bat_vs_lhp"] = _player_handedness_split_batter(player_id, "L")
        handedness_splits["bat_vs_rhp"] = _player_handedness_split_batter(player_id, "R")
    if pt_totals:
        handedness_splits["pit_vs_lhb"] = _player_handedness_split_pitcher(player_id, "L")
        handedness_splits["pit_vs_rhb"] = _player_handedness_split_pitcher(player_id, "R")

    # Stamp WPA / Leverage on the totals dicts so the player page can
    # render them. The WPA model is rebuilt per request — same shape
    # as the /leaders route. Cold-start leagues (n_games < ~50) will
    # have all-None lookups, which the template renders as "—".
    try:
        from o27v2.analytics.wpa import build_player_wpa
        wpa_data = build_player_wpa()
    except Exception:
        wpa_data = {"by_batter": {}, "by_pitcher": {}}
    if bt_totals is not None:
        wb = wpa_data["by_batter"].get(player_id)
        bt_totals["wpa"]    = wb["wpa"]    if wb else None
        bt_totals["li_avg"] = wb["li_avg"] if wb else None
    if pt_totals is not None:
        wp = wpa_data["by_pitcher"].get(player_id)
        if wp:
            pt_totals["gmli"] = wp.get("gmli")
        pt_totals["wpa"]    = wp["wpa"]    if wp else None
        pt_totals["li_avg"] = wp["li_avg"] if wp else None

    # Transfer / promote targets: every other team, grouped by league with
    # its style profile, so the user can move this player into a different
    # statistical environment and watch how he performs. Lets you, e.g.,
    # promote a contact-league standout into the power-leaning Majors.
    from o27v2.league import style_profile_label
    _team_rows = db.fetchall(
        "SELECT id, abbrev, name, league, COALESCE(style_profile,'') AS style_profile "
        "FROM teams ORDER BY league, abbrev"
    )
    transfer_leagues: dict[str, dict] = {}
    for tr in _team_rows:
        if tr["id"] == player["team_id"]:
            continue
        grp = transfer_leagues.setdefault(tr["league"] or "—", {
            "league": tr["league"] or "—",
            "style": tr["style_profile"],
            "style_label": style_profile_label(tr["style_profile"]),
            "teams": [],
        })
        grp["teams"].append(tr)
    cur_team = db.fetchone(
        "SELECT league, COALESCE(style_profile,'') AS style_profile FROM teams WHERE id = ?",
        (player["team_id"],),
    ) or {}
    current_style_label = style_profile_label(cur_team.get("style_profile"))

    # College origin (if this pro was signed from the college tier).
    college_origin = None
    if _table_exists("college_players"):
        from o27v2 import college_league as _cl
        co_row = db.fetchone(
            "SELECT cp.id AS college_player_id, cp.name, cp.position, "
            "       cp.college_year, prog.id AS program_id, "
            "       prog.name AS program_name, prog.short_name "
            "  FROM college_players cp "
            "  JOIN college_programs prog ON prog.id = cp.program_id "
            " WHERE cp.signed_pro_player_id = ?",
            (player_id,),
        )
        if co_row:
            college_origin = dict(co_row)
            college_origin["career"] = _cl.player_season_totals(
                co_row["college_player_id"]
            )

    # Per-player transaction history (signings, trades, transfers, injuries).
    transactions = []
    if _table_exists("transactions"):
        from o27v2.transactions import get_transactions
        transactions = get_transactions(player_id=player_id, limit=200)

    # Nickel (NF) appearances — surfaced distinctly from a player's listed
    # position so a fielder's record shows when he came in as the 10th defender.
    # Compound spots like "SS-NF" count.
    nickel_games = (db.fetchone(
        """SELECT COUNT(DISTINCT game_id) AS g FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0)
           WHERE player_id = ? AND game_position LIKE '%NF%'""",
        (player_id,),
    ) or {}).get("g", 0) or 0

    return _serve(
        "player.html",
        player=player,
        batting_log=batting_log,
        pitching_log=pitching_log,
        bt_totals=bt_totals,
        pt_totals=pt_totals,
        bt_playoff=bt_playoff,
        pt_playoff=pt_playoff,
        batting_log_playoff=batting_log_playoff,
        pitching_log_playoff=pitching_log_playoff,
        fld_totals=fld_totals,
        splits=splits,
        handedness_splits=handedness_splits,
        baselines=baselines,
        player_est_value=player_est_value,
        player_value_pct=player_value_pct,
        player_value_surplus_label=player_value_surplus_label,
        nickel_games=nickel_games,
        transfer_leagues=list(transfer_leagues.values()),
        current_league=cur_team.get("league") or "",
        current_style_label=current_style_label,
        college_origin=college_origin,
        transactions=transactions,
    )


@app.route("/api/player/<int:player_id>/transfer", methods=["POST"])
def api_player_transfer(player_id: int):
    """Move a player to another team (and league). Body: {"team_id": <int>}.

    A direct roster move — sets the player's team and marks him active —
    so you can drop a player into a different style environment and watch
    his stats there. Logs the move to the transactions table when present."""
    data = request.get_json(silent=True) or {}
    target_team_id = data.get("team_id")
    if target_team_id is None:
        return jsonify({"ok": False, "error": "team_id required"}), 400
    player = db.fetchone("SELECT id, name, team_id FROM players WHERE id = ?", (player_id,))
    if not player:
        return jsonify({"ok": False, "error": "player not found"}), 404
    target = db.fetchone(
        "SELECT id, abbrev, name, league FROM teams WHERE id = ?", (target_team_id,))
    if not target:
        return jsonify({"ok": False, "error": "target team not found"}), 404
    from_team_id = player["team_id"]
    db.execute(
        "UPDATE players SET team_id = ?, is_active = 1 WHERE id = ?",
        (target["id"], player_id),
    )
    # Log the move to the canonical transactions table.
    try:
        from o27v2.transactions import log_transaction, current_season
        from datetime import date as _date
        from_row = db.fetchone(
            "SELECT abbrev FROM teams WHERE id = ?", (from_team_id,)
        ) if from_team_id else None
        from_abbrev = (from_row or {}).get("abbrev") or "FA"
        log_transaction(
            current_season(), _date.today().isoformat(),
            "transfer", target["id"], player_id,
            f"Transferred from {from_abbrev} → {target['abbrev']} ({target['league']})",
        )
    except Exception:
        pass
    return jsonify({
        "ok": True,
        "message": f"{player['name']} transferred to {target['name']} ({target['league']}).",
        "team_id": target["id"],
    })


# ---------------------------------------------------------------------------
# /league — commissioner-style dashboard. Aggregates per-player rows into
# per-team rows, then layers league-wide context: percentile ranks,
# Pythagorean residuals, distributions, and outliers.
# ---------------------------------------------------------------------------

def _team_record_rows() -> list[dict]:
    """Per-team W / L / R / RA / RDiff from the games table."""
    return db.fetchall(
        """SELECT t.id, t.name, t.abbrev, t.league, t.division,
                  COALESCE(SUM(CASE WHEN g.winner_id = t.id THEN 1 ELSE 0 END), 0) AS w,
                  COALESCE(SUM(CASE WHEN g.played = 1
                                     AND g.winner_id IS NOT NULL
                                     AND g.winner_id <> t.id
                                     AND (g.home_team_id = t.id OR g.away_team_id = t.id)
                                    THEN 1 ELSE 0 END), 0) AS l,
                  COALESCE(SUM(CASE WHEN g.played = 1 AND g.home_team_id = t.id
                                    THEN g.home_score
                                    WHEN g.played = 1 AND g.away_team_id = t.id
                                    THEN g.away_score
                                    ELSE 0 END), 0) AS r,
                  COALESCE(SUM(CASE WHEN g.played = 1 AND g.home_team_id = t.id
                                    THEN g.away_score
                                    WHEN g.played = 1 AND g.away_team_id = t.id
                                    THEN g.home_score
                                    ELSE 0 END), 0) AS ra,
                  COALESCE(SUM(CASE WHEN g.played = 1
                                     AND (g.home_team_id = t.id OR g.away_team_id = t.id)
                                    THEN 1 ELSE 0 END), 0) AS gp
           FROM teams t
           LEFT JOIN games g ON (g.home_team_id = t.id OR g.away_team_id = t.id)
           GROUP BY t.id
           ORDER BY t.league, t.division, t.abbrev"""
    )


def _team_batting_rows(baselines: dict) -> list[dict]:
    """Per-team batting aggregate, decorated with the rate-stat suite."""
    rows = db.fetchall(
        """SELECT t.id AS team_id, t.name AS team_name, t.abbrev AS team_abbrev,
                  COUNT(DISTINCT bs.game_id) AS g,
                  SUM(bs.pa) AS pa, SUM(bs.ab) AS ab, SUM(bs.hits) AS h,
                  SUM(bs.doubles) AS d2, SUM(bs.triples) AS d3, SUM(bs.hr) AS hr,
                  SUM(bs.runs) AS r, SUM(bs.rbi) AS rbi,
                  SUM(bs.bb) AS bb, SUM(bs.k) AS k,
                  SUM(bs.stays) AS stays,
                  COALESCE(SUM(bs.hbp),0) AS hbp,
                  COALESCE(SUM(bs.sb),0)  AS sb,
                  COALESCE(SUM(bs.cs),0)  AS cs,
                  COALESCE(SUM(bs.fo),0)  AS fo,
                  COALESCE(SUM(bs.multi_hit_abs),0) AS mhab,
                  COALESCE(SUM(bs.stay_rbi),0)     AS stay_rbi,
                  COALESCE(SUM(bs.stay_hits),0)    as stay_hits,
                  COALESCE(SUM(bs.c2_strand_out),0)    as c2_strand_out,
                  COALESCE(SUM(bs.roe),0) AS roe,
                  COALESCE(SUM(bs.po),0) AS po,
                  COALESCE(SUM(bs.e),0)  AS e
           FROM teams t
           LEFT JOIN game_batter_stats bs ON bs.team_id = t.id
           GROUP BY t.id"""
    )
    rows = [dict(r) for r in rows]
    # Decorate each team row with the same sabermetric pipeline a player
    # row gets. The aggregator only needs `position`/defense for DRS;
    # team-level DRS isn't meaningful, so stamp neutral values.
    for r in rows:
        r["position"]         = "TEAM"
        r["defense"]          = 0.5
        r["defense_infield"]  = 0.5
        r["defense_outfield"] = 0.5
        r["defense_catcher"]  = 0.5
    _aggregate_batter_rows(rows, baselines=baselines)
    return rows


def _staff_wera_dispersion(baselines: dict) -> dict[int, dict]:
    """Per-team staff wERA mean + variance, weighted by outs recorded.

    Captures cascade fragility — two teams with identical mean staff wERA
    but different variance have very different floors. In O27's 27-out
    arc, a high-variance staff produces those 21-18 blowouts where a
    single pitcher melts down catastrophically; a low-variance staff
    might allow more average-level damage but doesn't cascade.

    Returns {team_id: {staff_wera_mean, staff_wera_std, staff_wera_cv,
                       staff_wera_min, staff_wera_max, n_pitchers}}.

    Outs-weighted mean and stdev: a starter who pitched 200 outs counts
    more than a mop-up reliever with 6 outs.
    """
    # Per (team, pitcher) wERA — aggregate one row per pitcher per team.
    rows = db.fetchall(
        f"""SELECT ps.team_id AS team_id,
                   ps.player_id AS player_id,
                   COUNT(DISTINCT ps.game_id) AS g,
                   SUM(ps.batters_faced) AS bf,
                   SUM(ps.outs_recorded) AS outs,
                   SUM(ps.hits_allowed) AS h,
                   SUM(ps.runs_allowed) AS r,
                   SUM(ps.er) AS er,
                   SUM(ps.bb) AS bb, SUM(ps.k) AS k,
                   COALESCE(SUM(ps.hr_allowed),0)    AS hr_allowed,
                   COALESCE(SUM(ps.wb_faced),0)      AS wb_faced,
                   COALESCE(SUM(ps.wb_runs),0)       AS wb_runs,
                   COALESCE(SUM(ps.hbp_allowed),0)   AS hbp_allowed,
                   COALESCE(SUM(ps.unearned_runs),0) AS unearned_runs,
                   COALESCE(SUM(ps.sb_allowed),0)    AS sb_allowed,
                   COALESCE(SUM(ps.cs_caught),0)     AS cs_caught,
                   COALESCE(SUM(ps.fo_induced),0)    AS fo_induced,
                   COALESCE(SUM(ps.pitches),0)       AS pitches,
                   COALESCE(SUM(ps.er_arc1),0) AS er_arc1,
                   COALESCE(SUM(ps.er_arc2),0) AS er_arc2,
                   COALESCE(SUM(ps.er_arc3),0) AS er_arc3,
                   COALESCE(SUM(ps.k_arc1),0)  AS k_arc1,
                   COALESCE(SUM(ps.k_arc2),0)  AS k_arc2,
                   COALESCE(SUM(ps.k_arc3),0)  AS k_arc3,
                   COALESCE(SUM(ps.fo_arc1),0) AS fo_arc1,
                   COALESCE(SUM(ps.fo_arc2),0) AS fo_arc2,
                   COALESCE(SUM(ps.fo_arc3),0) AS fo_arc3,
                   COALESCE(SUM(ps.bf_arc1),0) AS bf_arc1,
                   COALESCE(SUM(ps.bf_arc2),0) AS bf_arc2,
                   COALESCE(SUM(ps.bf_arc3),0) AS bf_arc3,
                   COALESCE(SUM(ps.is_starter),0) AS gs
             FROM {_REG_PSTATS_DEDUP_SQL} ps
             GROUP BY ps.team_id, ps.player_id
             HAVING outs > 0"""
    )
    rows = [dict(r) for r in rows]
    _aggregate_pitcher_rows(rows, wl=None, baselines=baselines)

    # Bucket pitchers per team, then compute outs-weighted mean / stdev.
    from collections import defaultdict
    import math
    per_team: dict[int, list[tuple[float, int]]] = defaultdict(list)
    for r in rows:
        wera = r.get("werra")
        outs = r.get("outs") or 0
        if wera is None or outs <= 0:
            continue
        per_team[int(r["team_id"])].append((float(wera), int(outs)))

    out: dict[int, dict] = {}
    for tid, vals in per_team.items():
        total_outs = sum(o for _, o in vals)
        if total_outs <= 0:
            continue
        mean = sum(w * o for w, o in vals) / total_outs
        var  = sum(o * (w - mean) ** 2 for w, o in vals) / total_outs
        std  = math.sqrt(var)
        cv   = (std / mean) if mean > 0 else 0.0
        out[tid] = {
            "staff_wera_mean":  mean,
            "staff_wera_std":   std,
            "staff_wera_cv":    cv,
            "staff_wera_min":   min(w for w, _ in vals),
            "staff_wera_max":   max(w for w, _ in vals),
            "n_pitchers":       len(vals),
        }
    return out


def _team_pitching_rows(baselines: dict) -> list[dict]:
    """Per-team pitching aggregate, decorated with the wERA / xFIP / Decay
    suite."""
    rows = db.fetchall(
        f"""SELECT t.id AS team_id, t.name AS team_name, t.abbrev AS team_abbrev,
                   COUNT(DISTINCT ps.game_id) AS g,
                   SUM(ps.batters_faced) AS bf,
                   SUM(ps.outs_recorded) AS outs,
                   SUM(ps.hits_allowed) AS h,
                   SUM(ps.runs_allowed) AS r,
                   SUM(ps.er) AS er,
                   SUM(ps.bb) AS bb, SUM(ps.k) AS k,
                   SUM(ps.hr_allowed) AS hr_allowed,
                       SUM(ps.wb_faced)   AS wb_faced,
                       SUM(ps.wb_runs)    AS wb_runs,
                   COALESCE(SUM(ps.hbp_allowed),0) AS hbp_allowed,
                   COALESCE(SUM(ps.unearned_runs),0) AS unearned_runs,
                   COALESCE(SUM(ps.sb_allowed),0) AS sb_allowed,
                   COALESCE(SUM(ps.cs_caught),0) AS cs_caught,
                   COALESCE(SUM(ps.fo_induced),0) AS fo_induced,
                   COALESCE(SUM(ps.pitches),0) AS pitches,
                   COALESCE(SUM(ps.er_arc1),0) AS er_arc1,
                   COALESCE(SUM(ps.er_arc2),0) AS er_arc2,
                   COALESCE(SUM(ps.er_arc3),0) AS er_arc3,
                   COALESCE(SUM(ps.k_arc1),0)  AS k_arc1,
                   COALESCE(SUM(ps.k_arc2),0)  AS k_arc2,
                   COALESCE(SUM(ps.k_arc3),0)  AS k_arc3,
                   COALESCE(SUM(ps.fo_arc1),0) AS fo_arc1,
                   COALESCE(SUM(ps.fo_arc2),0) AS fo_arc2,
                   COALESCE(SUM(ps.fo_arc3),0) AS fo_arc3,
                   COALESCE(SUM(ps.bf_arc1),0) AS bf_arc1,
                   COALESCE(SUM(ps.bf_arc2),0) AS bf_arc2,
                   COALESCE(SUM(ps.bf_arc3),0) AS bf_arc3,
                   COALESCE(SUM(ps.is_starter),0) AS gs
           FROM teams t
           LEFT JOIN {_PSTATS_DEDUP_SQL} ps ON ps.team_id = t.id
           GROUP BY t.id"""
    )
    rows = [dict(r) for r in rows]
    _aggregate_pitcher_rows(rows, wl=None, baselines=baselines)
    # Stamp staff wERA dispersion (mean / stdev / coefficient of variation
    # of per-pitcher wERA within the team, outs-weighted). Surfaces
    # cascade fragility — high-variance staffs produce the 21-18
    # blowouts that mean alone can't predict.
    dispersion = _staff_wera_dispersion(baselines)
    for r in rows:
        tid = int(r.get("team_id") or 0)
        d = dispersion.get(tid, {})
        r["staff_wera_mean"] = d.get("staff_wera_mean")
        r["staff_wera_std"]  = d.get("staff_wera_std")
        r["staff_wera_cv"]   = d.get("staff_wera_cv")
        r["staff_wera_min"]  = d.get("staff_wera_min")
        r["staff_wera_max"]  = d.get("staff_wera_max")
        r["staff_n_pitchers"] = d.get("n_pitchers")
    return rows


def _percentile_ranks(rows: list[dict], key: str, reverse: bool = False) -> None:
    """Stamp `<key>_rank` (1 = best) and `<key>_pctile` (0..100, where
    100 = best) onto every row. `reverse=True` means lower is better
    (e.g. wERA, BB%)."""
    valid = [r for r in rows if r.get(key) is not None]
    if not valid:
        return
    valid.sort(key=lambda r: r[key], reverse=not reverse)
    n = len(valid)
    for i, r in enumerate(valid):
        r[f"{key}_rank"] = i + 1
        r[f"{key}_pctile"] = round((1 - i / max(1, n - 1)) * 100, 1) if n > 1 else 100.0


def _league_distribution(rows: list[dict], key: str) -> dict:
    """Min / Q1 / median / Q3 / max / mean / std for a numeric column
    across the rows. Drops None values."""
    import statistics as _st
    vals = sorted([r[key] for r in rows if r.get(key) is not None])
    if not vals:
        return {"n": 0}
    n = len(vals)
    def _q(p):
        # Linear interpolation; matches numpy's default percentile.
        if n == 1:
            return vals[0]
        idx = (n - 1) * p
        lo = int(idx); hi = min(lo + 1, n - 1)
        frac = idx - lo
        return vals[lo] + (vals[hi] - vals[lo]) * frac
    return {
        "n":      n,
        "min":    vals[0],
        "q1":     _q(0.25),
        "median": _q(0.5),
        "q3":     _q(0.75),
        "max":    vals[-1],
        "mean":   sum(vals) / n,
        "std":    _st.pstdev(vals) if n > 1 else 0.0,
    }


# ---------------------------------------------------------------------------
# O27 Index — percentile player pages
# ---------------------------------------------------------------------------
# Each metric: (key, label, fmt, reverse). reverse=True → lower is better, so
# the percentile is flipped (e.g. K%). With physics-first resolution EV now
# DRIVES outcomes, so these contact-quality metrics — and the xwOBA−wOBA gap —
# are real signal rather than an echo of the categorical roll.
_O27I_BATTER_METRICS = [
    ("pai",       "PAI",            "+0.2f", False),
    ("trr_plus",  "TRR+",           "0.0f", False),
    ("chase_ba",  "Chase BA",       "0.3f", False),
    ("dead_out_avoid_pct", "DOA%",  "pct",  False),
    ("xwoba",     "xwOBA",          "0.3f", False),
    ("avg_ev",    "Avg Exit Velo",  "ev",   False),
    ("max_ev",    "Max Exit Velo",  "ev",   False),
    ("hardhit",   "Hard-Hit %",     "pct",  False),
    ("barrel",    "Barrel %",       "pct",  False),
    ("sweetspot", "Sweet-Spot %",   "pct",  False),
    ("bb_pct",    "Walk %",         "pct",  False),
    ("k_pct",     "Strikeout %",    "pct",  True),
    ("stay_pct",  "Second-Chance %", "pct",  False),
    ("risp_ops",  "RISP-OPS",       "0.3f", False),
    ("risp_conv", "RISP Cash-In",   "0.3f", False),
]

# O27-calibrated batted-ball cuts (NOT MLB's 95-mph anchor — see the O27 Index
# feasibility AAR). Read off the live league EV/LA distribution.
_O27I_HARDHIT_EV = 100.0
_O27I_BARREL_EV  = 104.0
_O27I_BARREL_LA  = (10.0, 35.0)
_O27I_SWEET_LA   = (8.0, 32.0)


def _risp_ops_from(rt: dict) -> float | None:
    """PA-denominated RISP-OPS from a row carrying the risp_* component sums
    (the O27 PA-denomination convention, since stays let risp_h exceed risp_ab)."""
    rpa = rt.get("risp_pa") or 0
    if not rpa:
        return None
    rh, r2, r3 = (rt.get("risp_h") or 0), (rt.get("risp_2b") or 0), (rt.get("risp_3b") or 0)
    rhr, rbb, rhbp = (rt.get("risp_hr") or 0), (rt.get("risp_bb") or 0), (rt.get("risp_hbp") or 0)
    singles = rh - r2 - r3 - rhr
    tb = singles + 2 * r2 + 3 * r3 + 4 * rhr
    return round((rh + rbb + rhbp) / rpa + tb / rpa, 3)


def _o27i_batter_rows(team_ids, min_bip: int) -> list[dict]:
    """Per-batter O27 Index metric rows for the whole (scoped) league,
    each stamped with `<key>_pctile` (0..100, 100 = best) so an individual's
    bars are league-relative."""
    team_in = ""
    if team_ids:
        team_in = " AND team_id IN (%s)" % ",".join(str(int(t)) for t in team_ids)
    ev = db.fetchall(
        f"""SELECT batter_id AS player_id, COUNT(*) AS bip,
                   AVG(exit_velocity) AS avg_ev, MAX(exit_velocity) AS max_ev,
                   AVG(CASE WHEN exit_velocity >= {_O27I_HARDHIT_EV} THEN 1.0 ELSE 0.0 END) AS hardhit,
                   AVG(CASE WHEN exit_velocity >= {_O27I_BARREL_EV}
                             AND launch_angle BETWEEN {_O27I_BARREL_LA[0]} AND {_O27I_BARREL_LA[1]}
                            THEN 1.0 ELSE 0.0 END) AS barrel,
                   AVG(CASE WHEN launch_angle BETWEEN {_O27I_SWEET_LA[0]} AND {_O27I_SWEET_LA[1]}
                            THEN 1.0 ELSE 0.0 END) AS sweetspot
            FROM game_pa_log
            WHERE phase = 0 AND exit_velocity IS NOT NULL{team_in}
            GROUP BY batter_id""")
    rate_team_in = team_in.replace("team_id", "b.team_id")
    rate = db.fetchall(
        f"""SELECT b.player_id, SUM(b.pa) AS pa, SUM(b.k) AS k, SUM(b.bb) AS bb,
                   SUM(b.stays) AS stays,
                   COALESCE(SUM(b.risp_pa),0)  AS risp_pa,
                   COALESCE(SUM(b.risp_h),0)   AS risp_h,
                   COALESCE(SUM(b.risp_2b),0)  AS risp_2b,
                   COALESCE(SUM(b.risp_3b),0)  AS risp_3b,
                   COALESCE(SUM(b.risp_hr),0)  AS risp_hr,
                   COALESCE(SUM(b.risp_bb),0)  AS risp_bb,
                   COALESCE(SUM(b.risp_hbp),0) AS risp_hbp,
                   COALESCE(SUM(b.risp_rbi),0) AS risp_rbi
            FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0) b
            WHERE b.phase = 0{rate_team_in}
            GROUP BY b.player_id""")
    rate_by = {r["player_id"]: r for r in rate}
    # Physics-native xwOBA: expected value per (EV, LA) bin. Meaningful now that
    # the trajectory drives the outcome (vs the weak/med/hard quality version).
    # These read game_pa_log / EV-LA bins — guard so a sparse or pruned log can't
    # 500 the O27 Index page (degrade to blank advanced columns instead).
    xwoba_by, pai_by, hdo_by, chase_by = {}, {}, {}, {}
    try:
        from o27v2.analytics import (build_xwoba_ev_table, build_pressure_impact,
                                     build_hitter_dead_outs_table, build_chase_split_table)
        xt = build_xwoba_ev_table(min_pa=1, team_ids=team_ids)
        xwoba_by = {r["player_id"]: r for r in xt["leaders"]}
        pai_by = build_pressure_impact(min_pa=1, team_ids=team_ids)["by_player"]
        hdo_by = build_hitter_dead_outs_table(min_pa=1, team_ids=team_ids)["by_player"]
        chase_by = build_chase_split_table(min_pa=1, team_ids=team_ids)["by_player"]
    except Exception:
        app.logger.exception("o27i batter rows: advanced builders failed; skipping")

    rows = []
    for e in ev:
        if (e["bip"] or 0) < min_bip:
            continue
        pid = e["player_id"]
        rt = rate_by.get(pid, {})
        pa = rt.get("pa") or 0
        xw = xwoba_by.get(pid, {})
        pai = pai_by.get(pid, {})
        hdo = hdo_by.get(pid, {})
        chase = chase_by.get(pid, {})
        rows.append({
            "player_id": pid,
            "bip":       e["bip"],
            "avg_ev":    round(e["avg_ev"], 1) if e["avg_ev"] is not None else None,
            "max_ev":    round(e["max_ev"], 1) if e["max_ev"] is not None else None,
            "hardhit":   round(100 * e["hardhit"], 1),
            "barrel":    round(100 * e["barrel"], 1),
            "sweetspot": round(100 * e["sweetspot"], 1),
            "bb_pct":    round(100 * (rt.get("bb") or 0) / pa, 1) if pa else None,
            "k_pct":     round(100 * (rt.get("k") or 0) / pa, 1) if pa else None,
            "stay_pct":  round(100 * (rt.get("stays") or 0) / pa, 1) if pa else None,
            "risp_ops":  _risp_ops_from(rt),
            "risp_conv": (round((rt.get("risp_rbi") or 0) / rt["risp_pa"], 3)
                          if (rt.get("risp_pa") or 0) else None),
            "woba":      xw.get("woba"),
            "xwoba":     xw.get("xwoba"),
            "pai":       pai.get("pai"),
            "pai_per_pa": pai.get("pai_per_pa"),
            "trr_plus":  pai.get("trr_plus"),
            "chase_ba":  chase.get("chase_ba"),
            "chase_pa":  chase.get("chase_pa"),
            "dead_out_avoid_pct": hdo.get("dead_out_avoid_pct"),
            "dead_out_pa_pct_bat": hdo.get("dead_out_pa_pct_bat"),
        })
    # Attach current name / team for display (leaderboards, panels).
    if rows:
        ids = ",".join(str(r["player_id"]) for r in rows)
        names = {
            n["id"]: n for n in db.fetchall(
                f"""SELECT p.id, p.name, t.abbrev AS team_abbrev
                    FROM players p LEFT JOIN teams t ON t.id = p.team_id
                    WHERE p.id IN ({ids})""")
        }
        for r in rows:
            meta = names.get(r["player_id"], {})
            r["player_name"] = meta.get("name", f"#{r['player_id']}")
            r["team_abbrev"] = meta.get("team_abbrev") or ""

    for key, _label, _fmt, rev in _O27I_BATTER_METRICS:
        _percentile_ranks(rows, key, reverse=rev)
    return rows


# Pitcher metrics: "elite" means suppressing contact, so most are reverse=True
# (lower is better → higher percentile → red marker). K% is the exception.
_O27I_PITCHER_METRICS = [
    ("xwoba_against",  "xwOBA Against",  "0.3f", True),
    ("xouts_per_27",   "xO/27",          "0.2f", False),
    ("dead_out_pct",   "DO%",            "pct",  False),
    ("avg_ev_against", "Avg EV Against", "ev",  True),
    ("hardhit",        "Hard-Hit %",     "pct", True),
    ("barrel",         "Barrel %",       "pct", True),
    ("k_pct",          "Strikeout %",    "pct", False),
    ("bb_pct",         "Walk %",         "pct", True),
    ("hr_pct",         "HR %",           "pct", True),
]


def _o27i_pitcher_rows(team_ids, min_bip: int) -> list[dict]:
    """Per-pitcher O27 Index rows (contact allowed + rate stats),
    percentile-ranked league-wide. Reverse metrics already flip so the
    percentile reads 'elite = high'."""
    pid_in = ""
    if team_ids:
        pid_in = (" AND pitcher_id IN (SELECT id FROM players WHERE team_id IN (%s))"
                  % ",".join(str(int(t)) for t in team_ids))
    ev = db.fetchall(
        f"""SELECT pitcher_id AS player_id, COUNT(*) AS bip,
                   AVG(exit_velocity) AS avg_ev_against,
                   AVG(CASE WHEN exit_velocity >= {_O27I_HARDHIT_EV} THEN 1.0 ELSE 0.0 END) AS hardhit,
                   AVG(CASE WHEN exit_velocity >= {_O27I_BARREL_EV}
                             AND launch_angle BETWEEN {_O27I_BARREL_LA[0]} AND {_O27I_BARREL_LA[1]}
                            THEN 1.0 ELSE 0.0 END) AS barrel
            FROM game_pa_log
            WHERE phase = 0 AND exit_velocity IS NOT NULL{pid_in}
            GROUP BY pitcher_id""")
    team_in = ""
    if team_ids:
        team_in = " AND team_id IN (%s)" % ",".join(str(int(t)) for t in team_ids)
    rate = db.fetchall(
        f"""SELECT player_id, SUM(batters_faced) AS bf, SUM(k) AS k,
                   SUM(bb) AS bb, SUM(hr_allowed) AS hr
            FROM (SELECT * FROM game_pitcher_stats WHERE COALESCE(is_playoff,0) = 0)
            WHERE phase = 0{team_in}
            GROUP BY player_id""")
    rate_by = {r["player_id"]: r for r in rate}
    from o27v2.analytics import build_xwoba_against_table, build_expected_outs_table, build_dead_outs_table
    xwa = build_xwoba_against_table(min_bf=1, team_ids=team_ids)
    xo = build_expected_outs_table(min_bf=1, team_ids=team_ids)["by_player"]
    do = build_dead_outs_table(min_bf=1, team_ids=team_ids)["by_player"]

    rows = []
    for e in ev:
        if (e["bip"] or 0) < min_bip:
            continue
        pid = e["player_id"]
        rt = rate_by.get(pid, {})
        bf = rt.get("bf") or 0
        rows.append({
            "player_id":      pid,
            "bip":            e["bip"],
            "xwoba_against":  (xwa.get(pid) or {}).get("xwoba_against"),
            "woba_against":   (xwa.get(pid) or {}).get("woba_against"),
            "pure_xouts":     (xo.get(pid) or {}).get("pure_xouts"),
            "pure_xouts_per_27": (xo.get(pid) or {}).get("pure_xouts_per_27"),
            "xouts":          (xo.get(pid) or {}).get("xouts"),
            "xouts_per_27":   (xo.get(pid) or {}).get("xouts_per_27"),
            "outs_minus_xouts": (xo.get(pid) or {}).get("outs_minus_xouts"),
            "defense_support_xouts": (xo.get(pid) or {}).get("defense_support_xouts"),
            "dead_out_pct":   (do.get(pid) or {}).get("dead_out_pct"),
            "dead_outs":      (do.get(pid) or {}).get("dead_outs"),
            "avg_ev_against": round(e["avg_ev_against"], 1) if e["avg_ev_against"] is not None else None,
            "hardhit":        round(100 * e["hardhit"], 1),
            "barrel":         round(100 * e["barrel"], 1),
            "k_pct":          round(100 * (rt.get("k") or 0) / bf, 1) if bf else None,
            "bb_pct":         round(100 * (rt.get("bb") or 0) / bf, 1) if bf else None,
            "hr_pct":         round(100 * (rt.get("hr") or 0) / bf, 1) if bf else None,
        })
    if rows:
        ids = ",".join(str(r["player_id"]) for r in rows)
        names = {n["id"]: n for n in db.fetchall(
            f"""SELECT p.id, p.name, t.abbrev AS team_abbrev
                FROM players p LEFT JOIN teams t ON t.id = p.team_id
                WHERE p.id IN ({ids})""")}
        for r in rows:
            meta = names.get(r["player_id"], {})
            r["player_name"] = meta.get("name", f"#{r['player_id']}")
            r["team_abbrev"] = meta.get("team_abbrev") or ""
    for key, _label, _fmt, rev in _O27I_PITCHER_METRICS:
        _percentile_ranks(rows, key, reverse=rev)
    return rows


def _o27i_format(value, fmt: str) -> str:
    if value is None:
        return "—"
    if fmt == "ev":
        return f"{value:.1f}"
    if fmt == "pct":
        return f"{value:.1f}%"
    return format(value, fmt)


@app.route("/player/<int:player_id>/o27i")
def player_o27i(player_id: int):
    """O27 Index percentile page: red→blue slider bars showing
    where the player ranks league-wide on each contact-quality metric."""
    player = db.fetchone(
        """SELECT p.*, t.abbrev AS team_abbrev, t.name AS team_name, t.id AS team_id
           FROM players p JOIN teams t ON p.team_id = t.id WHERE p.id = ?""",
        (player_id,),
    )
    if not player:
        abort(404)

    leagues         = _independent_leagues()
    selected_league = _selected_league(leagues)
    team_ids        = _league_team_ids(selected_league)
    _team_csv       = ",".join(str(i) for i in team_ids) if team_ids else ""
    _gp_where       = f" AND home_team_id IN ({_team_csv})" if _team_csv else ""
    games_played = db.fetchone(
        f"SELECT COUNT(*) AS n FROM games WHERE played = 1{_gp_where}")["n"] or 0
    min_bip = max(15, games_played // 30)

    def _build_sliders(me, metrics):
        out = []
        if not me:
            return out
        for key, label, fmt, _rev in metrics:
            val = me.get(key)
            pct = me.get(f"{key}_pctile")
            if val is None or pct is None:
                continue
            out.append({
                "label":   label,
                "display": _o27i_format(val, fmt),
                "pctile":  pct,
                "rank":    me.get(f"{key}_rank"),
            })
        return out

    bat_rows = _o27i_batter_rows(team_ids, min_bip)
    me_bat = next((r for r in bat_rows if r["player_id"] == player_id), None)
    pit_rows = _o27i_pitcher_rows(team_ids, min_bip)
    me_pit = next((r for r in pit_rows if r["player_id"] == player_id), None)

    sliders = _build_sliders(me_bat, _O27I_BATTER_METRICS)
    pitcher_sliders = _build_sliders(me_pit, _O27I_PITCHER_METRICS)

    # Advanced single-player card (WPA / leverage, fielding OAA, 2C RV,
    # baserunning). The builders compute league context regardless of the min
    # threshold, so min=1 just guarantees this player appears.
    from o27v2.analytics import (
        build_win_probability, build_fielding_value,
        build_second_chance_value, build_baserunning_value,
    )
    _wp = build_win_probability(min_pa=1, team_ids=team_ids)
    _find = lambda xs: next((r for r in xs if r["player_id"] == player_id), None)
    adv = {
        "bat": _find(_wp["batters"]),
        "pit": _find(_wp["pitchers"]),
        "field": _find(build_fielding_value(min_chances=1, team_ids=team_ids)["leaders"]),
        "twoc": _find(build_second_chance_value(min_2c=1, team_ids=team_ids)["leaders"]),
        "bsr": _find(build_baserunning_value(min_op=1, team_ids=team_ids)["leaders"]),
    }
    has_advanced = any(adv.values())

    return _serve(
        "o27i_player.html",
        player=player,
        sliders=sliders,
        pitcher_sliders=pitcher_sliders,
        advanced=adv,
        has_advanced=has_advanced,
        qualified=(me_bat is not None or me_pit is not None),
        bip=(me_bat or {}).get("bip"),
        pitcher_bip=(me_pit or {}).get("bip"),
        min_bip=min_bip,
        woba=(me_bat or {}).get("woba"),
        xwoba=(me_bat or {}).get("xwoba"),
        woba_against=(me_pit or {}).get("woba_against"),
        xwoba_against=(me_pit or {}).get("xwoba_against"),
        pure_xouts=(me_pit or {}).get("pure_xouts"),
        pure_xouts_per_27=(me_pit or {}).get("pure_xouts_per_27"),
        xouts=(me_pit or {}).get("xouts"),
        xouts_per_27=(me_pit or {}).get("xouts_per_27"),
        outs_minus_xouts=(me_pit or {}).get("outs_minus_xouts"),
        defense_support_xouts=(me_pit or {}).get("defense_support_xouts"),
        dead_out_pct=(me_pit or {}).get("dead_out_pct"),
        dead_outs=(me_pit or {}).get("dead_outs"),
        n_qualified=len(bat_rows),
        n_qualified_pitchers=len(pit_rows),
        leagues=leagues, selected_league=selected_league,
    )


# Prospect Index (college / junior players) — the ProspectSavant analog.
# Hitters and pitchers are ranked on tools + potential + production, with a
# composite Prospect Score that rewards youth (a freshman with the same grades
# is the better prospect).
_PROSPECT_BAT_METRICS = [
    ("contact", "Contact", False), ("power", "Power", False),
    ("eye", "Eye", False), ("speed", "Speed", False),
    ("defense", "Defense", False), ("arm", "Arm", False),
    ("potential_power", "Power Ceiling", False),
    ("potential_contact", "Hit Ceiling", False),
    ("ops", "OPS", False),
]
_PROSPECT_PIT_METRICS = [
    ("pitcher_skill", "Stuff", False), ("command", "Command", False),
    ("movement", "Movement", False), ("stamina", "Stamina", False),
    ("potential_pitcher_skill", "Stuff Ceiling", False),
    ("potential_command", "Command Ceiling", False),
    ("k_pct", "K%", False),
]
# Tools whose percentiles feed the composite Prospect Score.
_PS_BAT_KEYS = ["potential_power", "potential_contact", "contact", "power", "eye", "ops"]
_PS_PIT_KEYS = ["potential_pitcher_skill", "potential_command", "pitcher_skill", "command", "k_pct"]


def _latest_college_season() -> int | None:
    row = db.fetchone("SELECT MAX(season) AS s FROM college_programs")
    return row["s"] if row else None


def _prospect_rows(season: int, is_pitcher: bool) -> list[dict]:
    metrics = _PROSPECT_PIT_METRICS if is_pitcher else _PROSPECT_BAT_METRICS
    ps_keys = _PS_PIT_KEYS if is_pitcher else _PS_BAT_KEYS
    players = db.fetchall(
        """SELECT cp.*, prog.name AS program_name, prog.short_name AS program_abbrev
           FROM college_players cp JOIN college_programs prog ON prog.id = cp.program_id
           WHERE cp.is_active = 1 AND cp.is_pitcher = ? AND prog.season = ?""",
        (1 if is_pitcher else 0, season))
    if not players:
        return []
    ids = ",".join(str(p["id"]) for p in players)
    if is_pitcher:
        prod = {r["player_id"]: r for r in db.fetchall(
            f"""SELECT player_id, COALESCE(SUM(bf),0) AS bf, COALESCE(SUM(k),0) AS k
                FROM college_pitcher_stats WHERE player_id IN ({ids}) GROUP BY player_id""")}
    else:
        prod = {r["player_id"]: r for r in db.fetchall(
            f"""SELECT player_id, COALESCE(SUM(pa),0) AS pa, COALESCE(SUM(ab),0) AS ab,
                       COALESCE(SUM(h),0) AS h, COALESCE(SUM(doubles),0) AS d2,
                       COALESCE(SUM(triples),0) AS d3, COALESCE(SUM(hr),0) AS hr,
                       COALESCE(SUM(bb),0) AS bb
                FROM college_batter_stats WHERE player_id IN ({ids}) GROUP BY player_id""")}
    rows = []
    for p in players:
        r = dict(p)
        pr = prod.get(p["id"], {})
        if is_pitcher:
            bf = pr.get("bf", 0) or 0
            r["k_pct"] = round(100 * (pr.get("k", 0) or 0) / bf, 1) if bf else None
        else:
            pa = pr.get("pa", 0) or 0; ab = pr.get("ab", 0) or 0
            if ab:
                singles = (pr["h"] - pr["d2"] - pr["d3"] - pr["hr"])
                tb = singles + 2 * pr["d2"] + 3 * pr["d3"] + 4 * pr["hr"]
                obp = (pr["h"] + pr["bb"]) / pa if pa else 0
                slg = tb / ab
                r["ops"] = round(obp + slg, 3)
            else:
                r["ops"] = None
        rows.append(r)
    for key, _label, rev in metrics:
        _percentile_ranks(rows, key, reverse=rev)
    # Composite Prospect Score: mean of the key-tool percentiles + a youth bump
    # (a younger class year with equal grades is the better prospect).
    for r in rows:
        pcts = [r.get(f"{k}_pctile") for k in ps_keys if r.get(f"{k}_pctile") is not None]
        base = sum(pcts) / len(pcts) if pcts else 0.0
        youth = max(0, 4 - (r.get("college_year") or 4)) * 2.5  # +0..7.5
        r["ps_score"] = round(min(100.0, base + youth), 1)
    rows.sort(key=lambda r: -r["ps_score"])
    return rows


@app.route("/college/prospects")
def college_prospects():
    """Prospect Index — tools + potential + production percentile board for the
    college tier (the ProspectSavant analog)."""
    season = request.args.get("season", type=int) or _latest_college_season()
    ptype = (request.args.get("type") or "bat").lower()
    is_pitcher = ptype == "pit"
    rows = _prospect_rows(season, is_pitcher) if season else []
    metrics = _PROSPECT_PIT_METRICS if is_pitcher else _PROSPECT_BAT_METRICS

    PER_PAGE = 50
    n_total = len(rows)
    page_count = max(1, (n_total + PER_PAGE - 1) // PER_PAGE)
    try:
        page = max(1, int(request.args.get("page", 1)))
    except (TypeError, ValueError):
        page = 1
    page = min(page, page_count)
    start = (page - 1) * PER_PAGE
    page_rows = rows[start:start + PER_PAGE]

    return _serve(
        "college_prospects.html",
        rows=page_rows,
        metrics=metrics,
        ptype=ptype,
        season=season,
        n_total=n_total,
        page=page,
        page_count=page_count,
        rank_offset=start,
        pager_args={"type": ptype, "season": season},
    )


@app.route("/college/prospects/<int:player_id>")
def college_prospect_player(player_id: int):
    """Per-prospect percentile sliders + Prospect Score (the O27i slider UI for
    the college tier)."""
    p = db.fetchone(
        """SELECT cp.*, prog.season AS season, prog.name AS program_name,
                  prog.short_name AS program_abbrev
           FROM college_players cp JOIN college_programs prog ON prog.id = cp.program_id
           WHERE cp.id = ?""", (player_id,))
    if not p:
        abort(404)
    is_pitcher = bool(p["is_pitcher"])
    rows = _prospect_rows(p["season"], is_pitcher)
    me = next((r for r in rows if r["id"] == player_id), None)
    if not me:
        abort(404)
    metrics = _PROSPECT_PIT_METRICS if is_pitcher else _PROSPECT_BAT_METRICS
    sliders = []
    for key, label, _rev in metrics:
        val = me.get(key); pct = me.get(f"{key}_pctile")
        if val is None or pct is None:
            continue
        sliders.append({"label": label, "display": val, "pctile": pct})
    rank = next((i + 1 for i, r in enumerate(rows) if r["id"] == player_id), None)
    return _serve(
        "college_prospect_player.html",
        player=me, sliders=sliders, rank=rank, n_total=len(rows),
        is_pitcher=is_pitcher,
    )


@app.route("/o27i/advanced")
def o27i_advanced():
    """Expanded-metric leaderboards: expected stats, WPA/leverage, pitch
    arsenal, baserunning, TTO, Second-Chance run value, fielding OAA."""
    leagues         = _independent_leagues()
    selected_league = _selected_league(leagues)
    team_ids        = _league_team_ids(selected_league)
    _team_csv       = ",".join(str(i) for i in team_ids) if team_ids else ""
    _gp_where       = f" AND home_team_id IN ({_team_csv})" if _team_csv else ""
    games_played = db.fetchone(
        f"SELECT COUNT(*) AS n FROM games WHERE played = 1{_gp_where}")["n"] or 0
    gp = games_played

    from o27v2.analytics import (
        build_expected_stats, build_pitch_arsenal, build_baserunning_value,
        build_tto_penalty, build_second_chance_value, build_fielding_value,
        build_win_probability,
    )
    expected = build_expected_stats(min_bip=max(15, gp // 30), team_ids=team_ids)
    wp       = build_win_probability(min_pa=max(20, gp // 20), team_ids=team_ids)
    arsenal  = build_pitch_arsenal(min_bip=max(12, gp // 40), team_ids=team_ids)
    bsr      = build_baserunning_value(min_op=max(8, gp // 50), team_ids=team_ids)
    tto      = build_tto_penalty(min_bf=max(40, gp // 15), team_ids=team_ids)
    twoc     = build_second_chance_value(min_2c=max(6, gp // 60), team_ids=team_ids)
    field    = build_fielding_value(min_chances=max(20, gp // 25), team_ids=team_ids)

    top = lambda xs, n=10: xs[:n]
    return _serve(
        "o27i_advanced.html",
        expected=top(expected["leaders"]),
        wpa_bat=top(wp["batters"]), wpa_pit=top(wp["pitchers"]),
        arsenal=top(arsenal["rows"]),
        bsr=top(bsr["leaders"]), league_xbt=bsr["league_xbt_pct"],
        tto=top([l for l in tto["leaders"] if l["penalty"] is not None]),
        tto_league=tto["league"],
        twoc=top(twoc["leaders"]), league_2c=twoc["league_rv_per_2c"],
        fielding=top(field["leaders"]), fielding_exact_pct=field["exact_pct"],
        leagues=leagues, selected_league=selected_league,
    )


@app.route("/o27i")
def o27i_home():
    """O27 Index landing — a player search bar plus EV/contact leader snapshots."""
    leagues         = _independent_leagues()
    selected_league = _selected_league(leagues)
    team_ids        = _league_team_ids(selected_league)
    _team_csv       = ",".join(str(i) for i in team_ids) if team_ids else ""
    _gp_where       = f" AND home_team_id IN ({_team_csv})" if _team_csv else ""
    games_played = db.fetchone(
        f"SELECT COUNT(*) AS n FROM games WHERE played = 1{_gp_where}")["n"] or 0
    min_bip = max(15, games_played // 30)

    bat_rows = _o27i_batter_rows(team_ids, min_bip)
    pit_rows = _o27i_pitcher_rows(team_ids, min_bip)

    def _top(rows, key, reverse, n=5):
        vals = [r for r in rows if r.get(key) is not None]
        vals.sort(key=lambda r: r[key], reverse=not reverse)
        return [{"player_id": r["player_id"], "player_name": r.get("player_name"),
                 "team_abbrev": r.get("team_abbrev"),
                 "display": _o27i_format(r[key], dict((k, f) for k, _l, f, _r
                            in (_O27I_BATTER_METRICS + _O27I_PITCHER_METRICS)).get(key, ""))}
                for r in vals[:n]]

    leaderboards = [
        {"title": "xwOBA",          "rows": _top(bat_rows, "xwoba", False)},
        {"title": "Avg Exit Velo",  "rows": _top(bat_rows, "avg_ev", False)},
        {"title": "Barrel %",       "rows": _top(bat_rows, "barrel", False)},
        {"title": "Lowest xwOBA Against", "rows": _top(pit_rows, "xwoba_against", True)},
        {"title": "xO/27 (P)", "rows": _top(pit_rows, "xouts_per_27", False)},
        {"title": "DO% (P)", "rows": _top(pit_rows, "dead_out_pct", False)},
        {"title": "Strikeout % (P)", "rows": _top(pit_rows, "k_pct", False)},
    ]

    # Player list for the search datalist (scoped to the league when filtered).
    p_where = f" WHERE p.team_id IN ({_team_csv})" if _team_csv else ""
    players = db.fetchall(
        f"""SELECT p.id, p.name, t.abbrev AS team_abbrev
            FROM players p LEFT JOIN teams t ON t.id = p.team_id{p_where}
            ORDER BY p.name""")

    return _serve(
        "o27i_home.html",
        leaderboards=leaderboards,
        players=players,
        n_qualified=len(bat_rows),
        leagues=leagues, selected_league=selected_league,
    )


@app.route("/o27i/leaders")
def o27i_leaders():
    """O27 Index batted-ball leaderboards (Barrel%, Hard-Hit%, EV, ...),
    sortable by any tracked metric."""
    leagues         = _independent_leagues()
    selected_league = _selected_league(leagues)
    team_ids        = _league_team_ids(selected_league)
    _team_csv       = ",".join(str(i) for i in team_ids) if team_ids else ""
    _gp_where       = f" AND home_team_id IN ({_team_csv})" if _team_csv else ""
    games_played = db.fetchone(
        f"SELECT COUNT(*) AS n FROM games WHERE played = 1{_gp_where}")["n"] or 0
    min_bip = max(15, games_played // 30)

    rows = _o27i_batter_rows(team_ids, min_bip)
    pitcher_rows = _o27i_pitcher_rows(team_ids, min_bip)

    # Columns = the same metric sets as the slider page.
    valid_keys = {k: rev for k, _l, _f, rev in _O27I_BATTER_METRICS}
    sort_key = (request.args.get("sort") or "xwoba").lower()
    if sort_key not in valid_keys:
        sort_key = "xwoba"
    reverse = valid_keys[sort_key]   # True → lower is better → ascending
    ranked = [r for r in rows if r.get(sort_key) is not None]
    ranked.sort(key=lambda r: r[sort_key], reverse=not reverse)

    pitcher_valid_keys = {k: rev for k, _l, _f, rev in _O27I_PITCHER_METRICS}
    pit_sort_key = (request.args.get("pit_sort") or "xouts_per_27").lower()
    if pit_sort_key not in pitcher_valid_keys:
        pit_sort_key = "xouts_per_27"
    pit_reverse = pitcher_valid_keys[pit_sort_key]
    ranked_pitchers = [r for r in pitcher_rows if r.get(pit_sort_key) is not None]
    ranked_pitchers.sort(key=lambda r: r[pit_sort_key], reverse=not pit_reverse)

    columns = [
        {"key": k, "label": label, "fmt": fmt}
        for k, label, fmt, _rev in _O27I_BATTER_METRICS
    ]
    pitcher_columns = [
        {"key": k, "label": label, "fmt": fmt}
        for k, label, fmt, _rev in _O27I_PITCHER_METRICS
    ]
    # Pre-format display values so the template stays dumb.
    for r in ranked:
        r["_display"] = {k: _o27i_format(r.get(k), fmt)
                         for k, _l, fmt, _rev in _O27I_BATTER_METRICS}
    for r in ranked_pitchers:
        r["_display"] = {k: _o27i_format(r.get(k), fmt)
                         for k, _l, fmt, _rev in _O27I_PITCHER_METRICS}

    return _serve(
        "o27i_leaders.html",
        rows=ranked,
        pitcher_rows=ranked_pitchers,
        columns=columns,
        pitcher_columns=pitcher_columns,
        sort_key=sort_key,
        pit_sort_key=pit_sort_key,
        min_bip=min_bip,
        n_qualified=len(rows),
        n_qualified_pitchers=len(pitcher_rows),
        leagues=leagues, selected_league=selected_league,
    )


def _outliers(rows: list[dict], key: str, *, n: int = 3,
              reverse: bool = False, label_key: str = "team_abbrev") -> list[dict]:
    """Top-`n` and bottom-`n` rows on a metric, with z-scores. `reverse`
    flips the polarity so "low is better" stats (wERA, BB%) put the
    lowest-value team in the `top` slot.
    """
    import statistics as _st
    valid = [r for r in rows if r.get(key) is not None]
    if not valid:
        return []
    vals = [r[key] for r in valid]
    mean = sum(vals) / len(vals)
    std  = _st.pstdev(vals) if len(vals) > 1 else 1.0
    annotated = [
        {
            "label":  r.get(label_key) or "—",
            "value":  r[key],
            "z":      ((r[key] - mean) / std) if std > 0 else 0.0,
        }
        for r in valid
    ]
    annotated.sort(key=lambda x: x["value"], reverse=not reverse)
    return annotated


def _pythag(r: int, ra: int, exp: float = 1.83) -> float:
    """Pythagorean win expectancy. exp=1.83 is the Bill James-fitted MLB
    exponent; O27 has higher run scoring but the formula's first-order
    insight (luck residual relative to RDiff) carries over."""
    if r <= 0 and ra <= 0:
        return 0.5
    return (r ** exp) / (r ** exp + ra ** exp)


def _league_team_aggregate(baselines: dict) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """Build the per-team data structures shared by /league and
    /distributions?scope=teams.

    Returns (records, batting, pitching, teams_combined) where
    teams_combined has the fully-stitched per-team row with W / L / R /
    RA / Pythag / OPS / wERA / xRA / etc. plus stamped percentile
    ranks. The other three are the raw aggregate sources kept around so
    callers can do their own roll-ups (Pulse uses the batting/pitching
    SUMs).
    """
    records   = [dict(r) for r in _team_record_rows()]
    batting   = _team_batting_rows(baselines)
    pitching  = _team_pitching_rows(baselines)
    bat_by_id = {r["team_id"]: r for r in batting}
    pit_by_id = {r["team_id"]: r for r in pitching}
    teams_combined: list[dict] = []
    for rec in records:
        bat = bat_by_id.get(rec["id"], {})
        pit = pit_by_id.get(rec["id"], {})
        gp  = rec.get("gp") or 0
        r   = rec.get("r")  or 0
        ra  = rec.get("ra") or 0
        pythag_w = _pythag(r, ra)
        actual_w = (rec.get("w") / gp) if gp else 0.0
        teams_combined.append({
            "team_id":     rec["id"],
            "team_abbrev": rec["abbrev"],
            "team_name":   rec["name"],
            "league":      rec.get("league") or "",
            "division":    rec.get("division") or "",
            "gp":          gp,
            "w":           rec.get("w") or 0,
            "l":           rec.get("l") or 0,
            "win_pct":     actual_w,
            "r":           r,
            "ra":          ra,
            "rdiff":       r - ra,
            "pythag_pct":  pythag_w,
            "pythag_w":    round(pythag_w * gp) if gp else 0,
            "pythag_diff": round((pythag_w - actual_w) * gp, 1) if gp else 0.0,
            "ops":         bat.get("ops") or 0,
            "ops_plus":    bat.get("ops_plus") or 100,
            "pavg":        bat.get("pavg") or 0,
            "woba":        bat.get("woba") or 0,
            "iso":         bat.get("iso") or 0,
            "stay_pct":    bat.get("stay_pct") or 0,
            "k_pct_bat":   bat.get("k_pct") or 0,
            "bb_pct_bat":  bat.get("bb_pct") or 0,
            "hr_pct_bat":  bat.get("hr_pct") or 0,
            "war_bat":     bat.get("war") or 0,
            "werra":       pit.get("werra") or 0,
            "xra":         pit.get("xra") or 0,
            "decay":       pit.get("decay"),
            "decay_known": pit.get("decay_known", False),
            "gsc_avg":     pit.get("gsc_avg") or 0,
            "gsc_plus":    pit.get("gsc_plus") or 100,
            "k_pct_pit":   pit.get("k_pct") or 0,
            "bb_pct_pit":  pit.get("bb_pct") or 0,
            "k_minus_bb_pct": pit.get("k_minus_bb_pct") or 0,
            "war_pit":     pit.get("war") or 0,
            # Cascade-fragility — outs-weighted dispersion of staff wERA.
            # Two teams with the same mean wERA can be very different
            # win-floor stories if their variance differs. See
            # _staff_wera_dispersion().
            "staff_wera_std":   pit.get("staff_wera_std"),
            "staff_wera_cv":    pit.get("staff_wera_cv"),
            "staff_wera_min":   pit.get("staff_wera_min"),
            "staff_wera_max":   pit.get("staff_wera_max"),
            "staff_n_pitchers": pit.get("staff_n_pitchers"),
        })
    for k, lower_better in [
        ("ops", False), ("ops_plus", False), ("pavg", False),
        ("woba", False), ("iso", False), ("war_bat", False),
        ("werra", True), ("xra", True), ("gsc_avg", False), ("gsc_plus", False),
        ("war_pit", False), ("rdiff", False), ("pythag_pct", False),
        # Lower staff wERA σ = more stable; rank low-is-better.
        ("staff_wera_std", True),
    ]:
        _percentile_ranks(teams_combined, k, reverse=lower_better)
    return records, batting, pitching, teams_combined


@app.route("/league")
def league():
    """Commissioner dashboard — league-wide aggregates + Pulse + Pythag
    residuals + per-team headline table. Distributions and outlier panels
    moved to /distributions?scope=teams (use that for analytical depth).

    Renders HTML; supports ?format=json via the existing _serve() helper.
    """
    games_played = db.fetchone(
        "SELECT COUNT(*) as n FROM games WHERE played = 1"
    )["n"] or 0
    if games_played == 0:
        return _serve("league.html",
                      games_played=0, pulse=None, teams=[], records=[],
                      batting=[], pitching=[], parity={})

    baselines = _league_baselines()
    records, batting, pitching, teams_combined = _league_team_aggregate(baselines)

    # --- Parity / competitive-balance roll-up.
    win_pcts = [t["win_pct"] for t in teams_combined if t["gp"] > 0]
    n_teams  = len(teams_combined)
    if win_pcts:
        import statistics as _st
        wp_mean   = sum(win_pcts) / len(win_pcts)
        wp_std    = _st.pstdev(win_pcts) if len(win_pcts) > 1 else 0.0
        wp_range  = max(win_pcts) - min(win_pcts)
    else:
        wp_mean = wp_std = wp_range = 0.0
    parity = {
        "win_pct_std":    wp_std,
        "win_pct_spread": wp_range,
        "win_pct_mean":   wp_mean,
    }

    # --- Pulse: TL;DR card at the top of the page.
    total_runs = sum((t["r"] or 0) + (t["ra"] or 0) for t in teams_combined) // 2
    avg_r_per_g = (total_runs / games_played) if games_played else 0
    league_total_pa = sum(b.get("pa") or 0 for b in batting)
    league_total_outs = sum(p.get("outs") or 0 for p in pitching)
    league_total_p = sum(p.get("pitches") or 0 for p in pitching)
    league_total_k_bat = sum(b.get("k") or 0 for b in batting)
    league_total_bb_bat = sum(b.get("bb") or 0 for b in batting)
    league_total_hr_bat = sum(b.get("hr") or 0 for b in batting)
    league_total_stays = sum(b.get("stays") or 0 for b in batting)
    league_total_fo = sum(b.get("fo") or 0 for b in batting)
    pulse = {
        "games_played":       games_played,
        "n_teams":             n_teams,
        "avg_runs_per_game":   round(avg_r_per_g, 2),
        "league_pa":           league_total_pa,
        "league_outs":         league_total_outs,
        "league_pitches":      league_total_p,
        "league_k_pct":        (league_total_k_bat / league_total_pa) if league_total_pa else 0,
        "league_bb_pct":       (league_total_bb_bat / league_total_pa) if league_total_pa else 0,
        "league_hr_pct":       (league_total_hr_bat / league_total_pa) if league_total_pa else 0,
        "league_stay_pct":     (league_total_stays / league_total_pa) if league_total_pa else 0,
        "league_fo_pct":       (league_total_fo / league_total_pa) if league_total_pa else 0,
        "league_pa_per_game":  round((league_total_pa / games_played / 2), 1) if games_played else 0,
        "league_p_per_game":   round((league_total_p / games_played / 2), 1) if games_played else 0,
        "league_werra":        baselines.get("league_werra"),
        "league_gsc_avg":      baselines.get("gsc_avg"),
    }

    return _serve(
        "league.html",
        games_played=games_played,
        pulse=pulse,
        teams=teams_combined,
        records=records,
        batting=batting,
        pitching=pitching,
        parity=parity,
    )


# ---------------------------------------------------------------------------
# /analytics — SABR-flavoured context-tier metrics: RE24-O27, the run-
# expectancy curve by outs-remaining, expected wOBA, and an empirically
# refit Pythagorean exponent. All derived from game_pa_log state stamps
# and team R/RA aggregates — no engine replay required.
# ---------------------------------------------------------------------------

@app.route("/analytics")
def analytics():
    """SABR analytics dashboard. Renders the four context-tier suites
    that sit on top of the rate-tier stats in /leaders and /league:

      * RE24-O27 — Run expectancy by (bases, outs-bucket).
      * RE-by-outs-remaining — 1-D curve, 27 → 1 outs.
      * Expected wOBA — strips BABIP variance via contact-quality bins.
      * Pythagorean exponent — empirically refit for O27's run env.
    """
    # In a multi-league independent universe each league is its own run
    # environment, so all of these tables must be scoped to one league
    # (pooling them is meaningless). Single-league configs => team_ids None.
    leagues         = _independent_leagues()
    selected_league = _selected_league(leagues)
    team_ids        = _league_team_ids(selected_league)
    _team_csv       = ",".join(str(i) for i in team_ids) if team_ids else ""
    _gp_where       = f" AND home_team_id IN ({_team_csv})" if _team_csv else ""

    games_played = db.fetchone(
        f"SELECT COUNT(*) AS n FROM games WHERE played = 1{_gp_where}"
    )["n"] or 0
    if games_played == 0:
        return _serve("analytics.html",
                      games_played=0, re_table=None, re_curve=None,
                      xwoba=None, pythag=None, base_runs=None,
                      lin_w=None, gsc_summary=None, bunting=None,
                      leagues=leagues, selected_league=selected_league)

    from o27v2.analytics import (
        build_re_table, build_re_by_outs_remaining,
        build_xwoba_table, refit_pythag_exponent,
        build_base_runs_table, build_bunting_rates,
    )
    from o27v2.analytics.linear_weights import derive_linear_weights

    # Scale qualifier to season completeness: full-season convention is
    # 162 PA (matches /leaders); 2,430 / 15 = 162.
    min_pa = max(20, games_played // 15)

    re_table  = build_re_table(team_ids=team_ids)
    re_curve  = build_re_by_outs_remaining(team_ids=team_ids)
    xwoba     = build_xwoba_table(min_pa=min_pa, team_ids=team_ids)
    pythag    = refit_pythag_exponent(team_ids=team_ids)
    base_runs = build_base_runs_table(team_ids=team_ids)
    bunting   = build_bunting_rates(team_ids=team_ids, re_table=re_table)
    lin_w     = derive_linear_weights(team_ids=team_ids) if team_ids else _linear_weights()

    # League mean / median Game Score across all starter outings, so the
    # linear-weights panel can show the auto-tune result vs the target of 50.
    gsc_dist = db.fetchall(
        """
        SELECT outs_recorded AS o, k, hits_allowed AS h, er,
               unearned_runs AS uer, bb, hr_allowed AS hr,
               fo_induced AS fo
        FROM (SELECT * FROM game_pitcher_stats WHERE COALESCE(is_playoff,0) = 0)
        WHERE phase = 0 AND is_starter = 1
        """
        + (f" AND team_id IN ({_team_csv})" if _team_csv else "")
    )
    if gsc_dist:
        gscs = sorted(
            _pitcher_game_score(
                r["o"] or 0, r["k"] or 0, r["h"] or 0, r["er"] or 0,
                r["uer"] or 0, r["bb"] or 0, r["hr"] or 0, r["fo"] or 0,
            )
            for r in gsc_dist
        )
        n_g = len(gscs)
        gsc_summary = {
            "n":      n_g,
            "mean":   round(sum(gscs) / n_g, 2),
            "p25":    round(gscs[n_g // 4], 1),
            "median": round(gscs[n_g // 2], 1),
            "p75":    round(gscs[3 * n_g // 4], 1),
            "min":    round(gscs[0], 1),
            "max":    round(gscs[-1], 1),
        }
    else:
        gsc_summary = None

    # ----- XO Crossover calibration panel (blocking check) -----
    # Builds per-stat rows: O27 league mean+sd vs MLB anchor mean+sd.
    # Mean-match: |XO_lg_mean − MLB_anchor_mean| should be ~0 (by
    # construction, since the z-anchor map takes the O27 mean to the MLB
    # anchor mean). Spread-match: XO_lg_sd should equal MLB_anchor_sd
    # (also by construction). Failures indicate sourcing errors.
    from o27v2.analytics.crossover import (
        MLB_ANCHOR_MEAN, MLB_ANCHOR_SD,
        XO_PITCHER_STATS, XO_BATTER_STATS, to_xo,
    )
    lg = _league_baselines()
    xo_calib_rows: list[dict] = []
    _LABELS = {
        "era": "ERA", "whip": "WHIP", "k9": "K/9", "bb9": "BB/9", "hr9": "HR/9",
        "oavg": "oAVG", "oobp": "oOBP", "oslg": "oSLG", "oops": "oOPS",
        "avg": "AVG", "obp": "OBP", "slg": "SLG", "ops": "OPS",
        "woba": "wOBA", "babip": "BABIP",
    }
    for stat in tuple(XO_PITCHER_STATS) + tuple(XO_BATTER_STATS):
        o27_mean = lg.get(f"xo_{stat}_mean") or 0.0
        o27_sd   = lg.get(f"xo_{stat}_sd")   or 0.0
        anchor_m = MLB_ANCHOR_MEAN.get(stat) or 0.0
        anchor_s = MLB_ANCHOR_SD.get(stat) or 0.0
        # By construction, mapping the O27 league mean through to_xo
        # produces the MLB anchor mean exactly (mean OK by definition).
        # The spread match check is: an O27 player at +1 sd lands at
        # MLB anchor + 1 anchor_sd, so the resulting XO sd equals the
        # MLB anchor sd identically. The visible health check is that
        # we have ≥ 2 qualifying players (non-zero sd) at all.
        xo_calib_rows.append({
            "stat":         stat,
            "label":        _LABELS.get(stat, stat),
            "o27_mean":     o27_mean,
            "o27_sd":       o27_sd,
            "anchor_mean":  anchor_m,
            "anchor_sd":    anchor_s,
            "mean_ok":      o27_sd > 0,
            "spread_ok":    o27_sd > 0,
            "is_pitching":  stat in XO_PITCHER_STATS,
        })

    return _serve(
        "analytics.html",
        games_played=games_played,
        re_table=re_table,
        re_curve=re_curve,
        xwoba=xwoba,
        pythag=pythag,
        base_runs=base_runs,
        bunting=bunting,
        lin_w=lin_w,
        gsc_summary=gsc_summary,
        min_pa=min_pa,
        xo_calib_rows=xo_calib_rows,
        leagues=leagues,
        selected_league=selected_league,
    )


# ---------------------------------------------------------------------------
# /distributions — per-stat histograms + percentile tables for the
# qualifying-player population. Pairs with /league (which does the same
# thing at the team level) and answers "where does any one player sit on
# the league shape?"
# ---------------------------------------------------------------------------

def _histogram(values: list[float], n_buckets: int = 12,
               lo: float | None = None, hi: float | None = None) -> dict:
    """Equal-width histogram. Returns
        {"buckets": [{"lo","hi","count","pct"}, ...],
         "min", "max", "n",
         "percentiles": {"p10","p25","p50","p75","p90","p95","p99"}}.
    Drops None values. `pct` is each bucket's count / max-bucket-count
    (0..100), so the template can render bars with `width: NN%`.
    """
    import statistics as _st
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return {"n": 0, "buckets": [], "percentiles": {}, "min": 0, "max": 0}
    v_min = lo if lo is not None else vals[0]
    v_max = hi if hi is not None else vals[-1]
    if v_max <= v_min:
        v_max = v_min + 1e-9
    width = (v_max - v_min) / n_buckets
    buckets = []
    for i in range(n_buckets):
        b_lo = v_min + i * width
        b_hi = v_min + (i + 1) * width
        if i == n_buckets - 1:
            count = sum(1 for v in vals if b_lo <= v <= b_hi)
        else:
            count = sum(1 for v in vals if b_lo <= v < b_hi)
        buckets.append({"lo": b_lo, "hi": b_hi, "count": count})
    max_count = max((b["count"] for b in buckets), default=1) or 1
    for b in buckets:
        b["pct"] = round((b["count"] / max_count) * 100, 1)

    n = len(vals)
    def _q(p):
        if n == 1:
            return vals[0]
        idx = (n - 1) * p
        i = int(idx); j = min(i + 1, n - 1)
        return vals[i] + (vals[j] - vals[i]) * (idx - i)
    return {
        "n":     n,
        "min":   vals[0],
        "max":   vals[-1],
        "mean":  sum(vals) / n,
        "std":   _st.pstdev(vals) if n > 1 else 0.0,
        "buckets": buckets,
        "percentiles": {
            "p10": _q(0.10), "p25": _q(0.25), "p50": _q(0.50),
            "p75": _q(0.75), "p90": _q(0.90), "p95": _q(0.95), "p99": _q(0.99),
        },
    }


@app.route("/distributions")
def distributions():
    """Per-stat histograms + percentile tables.

    URL:  /distributions                       — players (default)
          /distributions?scope=teams           — team-level distributions
                                                 (quartile table + outliers)
          /distributions?highlight=42          — players scope, mark where
                                                 player 42 sits on each chart
          /distributions?format=json           — structured payload
    """
    scope = (request.args.get("scope") or "players").lower()
    if scope not in ("players", "teams"):
        scope = "players"

    games_played = db.fetchone(
        "SELECT COUNT(*) as n FROM games WHERE played = 1"
    )["n"] or 0
    if games_played == 0:
        return _serve("distributions.html",
                      scope=scope, games_played=0,
                      bat_dists={}, pit_dists={},
                      team_dists={}, team_outliers={},
                      highlight=None, highlight_player=None)

    baselines = _league_baselines()

    # Teams scope: pull team-aggregate rows + reuse the
    # _league_distribution + _outliers helpers we already had.
    if scope == "teams":
        _, _, _, teams_combined = _league_team_aggregate(baselines)
        team_dists = {
            "OPS":       _league_distribution(teams_combined, "ops"),
            "OPS+":      _league_distribution(teams_combined, "ops_plus"),
            "PAVG":      _league_distribution(teams_combined, "pavg"),
            "wERA":      _league_distribution(teams_combined, "werra"),
            "xRA":       _league_distribution(teams_combined, "xra"),
            "GSc avg":   _league_distribution(teams_combined, "gsc_avg"),
            "Run diff":  _league_distribution(teams_combined, "rdiff"),
            "Win %":     _league_distribution(teams_combined, "win_pct"),
            "Pythag %":  _league_distribution(teams_combined, "pythag_pct"),
        }
        team_outliers = {
            "Run diff":      _outliers(teams_combined, "rdiff"),
            "OPS":           _outliers(teams_combined, "ops"),
            "wERA":          _outliers(teams_combined, "werra", reverse=True),
            "xRA":           _outliers(teams_combined, "xra", reverse=True),
            "Pythag luck":   _outliers(teams_combined, "pythag_diff"),
        }
        return _serve(
            "distributions.html",
            scope="teams",
            games_played=games_played,
            n_teams=len(teams_combined),
            team_dists=team_dists,
            team_outliers=team_outliers,
            # Player-scope keys still required by the template
            # so the macros don't trip:
            bat_dists={}, pit_dists={},
            n_batters=0, n_pitchers=0,
            min_pa=0, min_outs=0,
            highlight=None, highlight_player=None,
        )

    num_teams      = db.fetchone("SELECT COUNT(*) as n FROM teams")["n"] or 2
    games_per_team = max(1, (games_played * 2) // num_teams)
    min_pa   = max(3, games_per_team)
    min_outs = max(3, games_per_team)

    # Reuse the leaders-style aggregate. Same shape, same threshold.
    batting = db.fetchall(
        """SELECT p.id as player_id, p.name as player_name, p.position,
                  p.defense as defense, p.arm as arm,
                  p.defense_infield as defense_infield,
                  p.defense_outfield as defense_outfield,
                  p.defense_catcher as defense_catcher,
                  t.id as team_id, t.abbrev as team_abbrev,
                  SUM(bs.pa) as pa, SUM(bs.ab) as ab, SUM(bs.hits) as h,
                  SUM(bs.doubles) as d2, SUM(bs.triples) as d3, SUM(bs.hr) as hr,
                  SUM(bs.runs) as r, SUM(bs.rbi) as rbi,
                  SUM(bs.bb) as bb, SUM(bs.k) as k,
                  COALESCE(SUM(bs.hbp),0) as hbp,
                  COALESCE(SUM(bs.sb),0)  as sb,
                  COALESCE(SUM(bs.cs),0)  as cs,
                  COALESCE(SUM(bs.fo),0)  as fo,
                  COALESCE(SUM(bs.stays),0) as stays,
                  COALESCE(SUM(bs.multi_hit_abs),0) as mhab,
                  COALESCE(SUM(bs.stay_rbi),0)     as stay_rbi,
                  COALESCE(SUM(bs.stay_hits),0)    as stay_hits,
                  COALESCE(SUM(bs.c2_strand_out),0)    as c2_strand_out,
                  COALESCE(SUM(bs.risp_pa),0)  as risp_pa,
                  COALESCE(SUM(bs.risp_ab),0)  as risp_ab,
                  COALESCE(SUM(bs.risp_h),0)   as risp_h,
                  COALESCE(SUM(bs.risp_2b),0)  as risp_2b,
                  COALESCE(SUM(bs.risp_3b),0)  as risp_3b,
                  COALESCE(SUM(bs.risp_hr),0)  as risp_hr,
                  COALESCE(SUM(bs.risp_bb),0)  as risp_bb,
                  COALESCE(SUM(bs.risp_hbp),0) as risp_hbp,
                  COALESCE(SUM(bs.risp_rbi),0) as risp_rbi,
                  COALESCE(SUM(bs.roe),0) as roe
           FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0) bs
           JOIN players p ON bs.player_id = p.id
           JOIN teams   t ON bs.team_id = t.id
           GROUP BY p.id
           HAVING SUM(bs.pa) >= ?""",
        (min_pa,),
    )
    batting = [dict(r) for r in batting]
    _aggregate_batter_rows(batting, baselines=baselines)

    pitching = db.fetchall(
        f"""SELECT p.id as player_id, p.name as player_name,
                  p.pitcher_skill as r_stuff, p.command as r_command,
                  p.movement as r_movement, p.stamina as r_stamina,
                  t.abbrev as team_abbrev, t.id as team_id,
                  COUNT(ps.game_id) as g,
                  SUM(ps.batters_faced)  as bf,
                  SUM(ps.outs_recorded)  as outs,
                  SUM(ps.hits_allowed)   as h, SUM(ps.runs_allowed) as r,
                  SUM(ps.er) as er, SUM(ps.bb) as bb, SUM(ps.k) as k,
                  SUM(ps.hr_allowed) as hr_allowed,
                  SUM(ps.wb_faced)   as wb_faced,
                  SUM(ps.wb_runs)    as wb_runs,
                  COALESCE(SUM(ps.hbp_allowed),0) as hbp_allowed,
                  COALESCE(SUM(ps.unearned_runs),0) as unearned_runs,
                  COALESCE(SUM(ps.fo_induced),0) as fo_induced,
                  COALESCE(SUM(ps.pitches),0) as pitches,
                  COALESCE(SUM(ps.er_arc1),0) as er_arc1, COALESCE(SUM(ps.er_arc2),0) as er_arc2, COALESCE(SUM(ps.er_arc3),0) as er_arc3,
                  COALESCE(SUM(ps.k_arc1),0) as k_arc1, COALESCE(SUM(ps.k_arc2),0) as k_arc2, COALESCE(SUM(ps.k_arc3),0) as k_arc3,
                  COALESCE(SUM(ps.fo_arc1),0) as fo_arc1, COALESCE(SUM(ps.fo_arc2),0) as fo_arc2, COALESCE(SUM(ps.fo_arc3),0) as fo_arc3,
                  COALESCE(SUM(ps.bf_arc1),0) as bf_arc1, COALESCE(SUM(ps.bf_arc2),0) as bf_arc2, COALESCE(SUM(ps.bf_arc3),0) as bf_arc3,
                  COALESCE(SUM(ps.is_starter),0) as gs,
                  COALESCE(SUM(ps.singles_allowed),0) as singles_allowed,
                  COALESCE(SUM(ps.doubles_allowed),0) as doubles_allowed,
                  COALESCE(SUM(ps.triples_allowed),0) as triples_allowed,
                  COALESCE(AVG(NULLIF(ps.fastball_pct,0)) * 100,0) as fastball_pct,
                  COALESCE(AVG(NULLIF(ps.breaking_pct,0)) * 100,0) as breaking_pct,
                  COALESCE(AVG(NULLIF(ps.offspeed_pct,0)) * 100,0) as offspeed_pct
           FROM {_REG_PSTATS_DEDUP_SQL} ps
           JOIN players p ON ps.player_id = p.id
           JOIN teams   t ON ps.team_id = t.id
           GROUP BY p.id
           HAVING SUM(ps.outs_recorded) >= ?""",
        (min_outs,),
    )
    pitching = [dict(r) for r in pitching]
    _aggregate_pitcher_rows(pitching, _pitcher_wl_map(), baselines=baselines)

    # Highlight: optionally mark where one specific player sits.
    highlight_id_str = request.args.get("highlight") or request.args.get("h") or ""
    highlight_id = None
    highlight_player = None
    if highlight_id_str.isdigit():
        highlight_id = int(highlight_id_str)
        # Find the row in either dataset.
        for r in batting + pitching:
            if r.get("player_id") == highlight_id:
                highlight_player = {
                    "player_id":   r.get("player_id"),
                    "player_name": r.get("player_name"),
                    "team_abbrev": r.get("team_abbrev"),
                }
                break

    # Stat catalog: (key, label, fmt, side='bat'|'pit', is_pct, hi_lo='lo' if lower-is-better)
    bat_specs = [
        ("pavg",          "PAVG",     "%.3f", False),
        ("ops",           "OPS",      "%.3f", False),
        ("ops_plus",      "OPS+",     "%.0f", False),
        ("woba",          "wOBA",     "%.3f", False),
        ("bavg",          "BAVG",     "%.3f", False),
        ("iso",           "ISO",      "%.3f", False),
        ("babip",         "BABIP",    "%.3f", False),
        ("k_pct",         "K%",       "%.1f%%", True),
        ("bb_pct",        "BB%",      "%.1f%%", True),
        ("stay_rbi_pct",  "2C-RBI%",  "%.1f%%", True),
        ("stay_conv_pct", "2C-Conv%", "%.1f%%", True),
        ("mhab_pct",      "MhAB%",    "%.1f%%", True),
        ("risp_pavg",     "RISP-AVG", "%.3f", False),
        ("risp_ops",      "RISP-OPS", "%.3f", False),
        ("risp_conv",     "RISP-Conv","%.2f", False),
        ("war",           "WAR",      "%.2f", False),
    ]
    pit_specs = [
        ("werra",         "wERA",      "%.2f", False),
        ("xra",           "xRA",       "%.2f", False),
        ("decay",         "Decay",     "%+.1f", False),
        ("gsc_avg",       "GSc avg",   "%.1f", False),
        ("gsc_plus",      "GSc+",      "%.0f", False),
        ("fop",           "FOP",       "%.0f", False),
        ("os_plus",       "OS+",       "%.0f", False),
        ("game_equiv",    "GE",        "%.1f", False),
        ("k_pct",         "K%",        "%.1f%%", True),
        ("bb_pct",        "BB%",       "%.1f%%", True),
        ("hr_pct",        "HR%",       "%.1f%%", True),
        ("k_minus_bb_pct","K-BB%",     "%.1f%%", True),
        ("oavg",          "oAVG",      "%.3f", False),
        ("war",           "WAR",       "%.2f", False),
    ]

    def _build(rows: list[dict], specs: list, side: str) -> dict:
        out: dict[str, dict] = {}
        for key, label, fmt, is_pct in specs:
            vals = [r.get(key) for r in rows if r.get(key) is not None]
            # For Decay specifically, only include rows where the player
            # has cross-arc sample (decay_known).
            if key == "decay":
                vals = [r.get(key) for r in rows
                        if r.get("decay_known") and r.get(key) is not None]
            h = _histogram(vals, n_buckets=12)
            h["label"] = label
            h["fmt"]   = fmt
            h["is_pct"] = is_pct
            h["side"]  = side
            # Where does the highlighted player sit?
            if highlight_id is not None:
                for r in rows:
                    if r.get("player_id") == highlight_id:
                        h["highlight_value"] = r.get(key)
                        break
                else:
                    h["highlight_value"] = None
            out[key] = h
        return out

    bat_dists = _build(batting, bat_specs, "bat")
    pit_dists = _build(pitching, pit_specs, "pit")

    return _serve(
        "distributions.html",
        scope="players",
        games_played=games_played,
        n_batters=len(batting),
        n_pitchers=len(pitching),
        min_pa=min_pa,
        min_outs=min_outs,
        bat_dists=bat_dists,
        pit_dists=pit_dists,
        team_dists={}, team_outliers={},
        highlight=highlight_id,
        highlight_player=highlight_player,
    )


@app.route("/teams")
def teams():
    teams_list = db.fetchall(
        """SELECT t.*, COUNT(p.id) as player_count
           FROM teams t LEFT JOIN players p ON p.team_id = t.id
           GROUP BY t.id
           ORDER BY t.league, t.division, t.name"""
    )
    return _serve("teams.html", teams=teams_list, win_pct=_win_pct)


def _team_honors(team: dict) -> list[dict]:
    """Franchise accolades across archived seasons, each with the years won,
    for the team-page banner. Canonical labels mirror the in-game playoff
    naming (World Series / League Championship / Division Series). The league
    pill is suppressed in a single-league universe, where the league final IS
    the overall title."""
    try:
        from o27v2.season_archive import _ensure_team_honors_backfilled
        _ensure_team_honors_backfilled()
    except Exception:
        pass
    rows = db.fetchall(
        """SELECT season_number, year, division_title, wild_card,
                  league_champion, series_champion
           FROM season_team_honors
           WHERE team_id = ? OR (team_id IS NULL AND team_abbrev = ?)
           ORDER BY COALESCE(year, season_number)""",
        (team["id"], team["abbrev"]),
    )
    if not rows:
        return []
    n_leagues = ((db.fetchone(
        "SELECT COUNT(DISTINCT league) AS n FROM teams "
        "WHERE COALESCE(league,'') <> ''") or {}).get("n")) or 1

    buckets = {"series": [], "league": [], "division": [], "wildcard": []}
    for r in rows:
        label = str(r["year"]) if r["year"] else f"S{r['season_number']}"
        if r["series_champion"]: buckets["series"].append(label)
        if r["league_champion"]: buckets["league"].append(label)
        if r["division_title"]:  buckets["division"].append(label)
        if r["wild_card"]:       buckets["wildcard"].append(label)

    series_label = "World Series Champion" if n_leagues >= 2 else "Champion"
    out: list[dict] = []
    if buckets["series"]:
        out.append({"kind": "series", "label": series_label, "years": buckets["series"]})
    if buckets["league"] and n_leagues >= 2:
        out.append({"kind": "league", "label": "League Champion", "years": buckets["league"]})
    if buckets["division"]:
        out.append({"kind": "division", "label": "Division Title", "years": buckets["division"]})
    if buckets["wildcard"]:
        out.append({"kind": "wildcard", "label": "Wild Card", "years": buckets["wildcard"]})
    return out


@app.route("/team/<int:team_id>")
def team_detail(team_id: int):
    team = db.fetchone("SELECT * FROM teams WHERE id = ?", (team_id,))
    if not team:
        abort(404)

    roster = db.fetchall(
        "SELECT * FROM players WHERE team_id = ? ORDER BY is_pitcher, position, id",
        (team_id,),
    )
    ids = [p["id"] for p in roster]
    bstats: dict[int, dict] = {}
    pstats: dict[int, dict] = {}
    if ids:
        ph = ",".join("?" * len(ids))
        for r in db.fetchall(
            f"""SELECT player_id,
                       COUNT(game_id) AS gp,
                       SUM(pa) AS pa, SUM(ab) AS ab, SUM(hits) AS h,
                       SUM(doubles) AS d2, SUM(triples) AS d3, SUM(hr) AS hr,
                       SUM(runs) AS r, SUM(rbi) AS rbi,
                       SUM(bb) AS bb, SUM(k) AS k,
                       COALESCE(SUM(hbp),0) AS hbp,
                       COALESCE(SUM(sb),0)  AS sb,
                       COALESCE(SUM(cs),0)  AS cs,
                       COALESCE(SUM(fo),0)  AS fo,
                       COALESCE(SUM(multi_hit_abs),0) AS mhab
                FROM (SELECT * FROM game_batter_stats WHERE COALESCE(is_playoff,0) = 0)
                WHERE player_id IN ({ph}) GROUP BY player_id""",
            tuple(ids),
        ):
            bstats[r["player_id"]] = r
        for r in db.fetchall(
            f"""SELECT ps.player_id,
                       COUNT(ps.game_id) AS gp,
                       SUM(ps.batters_faced) AS bf,
                       SUM(ps.outs_recorded) AS outs,
                       SUM(ps.hits_allowed) AS h, SUM(ps.runs_allowed) AS r, SUM(ps.er) AS er,
                       SUM(ps.bb) AS bb, SUM(ps.k) AS k,
                       SUM(ps.hr_allowed) AS hr_allowed,
                       SUM(ps.wb_faced)   AS wb_faced,
                       SUM(ps.wb_runs)    AS wb_runs,
                       SUM(ps.pitches) AS pitches,
                       COUNT(*) AS g,
                       COALESCE(SUM(ps.hbp_allowed),0)   AS hbp_allowed,
                       COALESCE(SUM(ps.unearned_runs),0) AS unearned_runs,
                       COALESCE(SUM(ps.unearned_runs),0) AS uer,
                       COALESCE(SUM(ps.sb_allowed),0)    AS sb_allowed,
                       COALESCE(SUM(ps.cs_caught),0)     AS cs_caught,
                       COALESCE(SUM(ps.fo_induced),0)    AS fo_induced,
                       COALESCE(SUM(ps.er_arc1),0) AS er_arc1, COALESCE(SUM(ps.er_arc2),0) AS er_arc2, COALESCE(SUM(ps.er_arc3),0) AS er_arc3,
                       COALESCE(SUM(ps.k_arc1),0)  AS k_arc1,  COALESCE(SUM(ps.k_arc2),0)  AS k_arc2,  COALESCE(SUM(ps.k_arc3),0)  AS k_arc3,
                       COALESCE(SUM(ps.fo_arc1),0) AS fo_arc1, COALESCE(SUM(ps.fo_arc2),0) AS fo_arc2, COALESCE(SUM(ps.fo_arc3),0) AS fo_arc3,
                       COALESCE(SUM(ps.bf_arc1),0) AS bf_arc1, COALESCE(SUM(ps.bf_arc2),0) AS bf_arc2, COALESCE(SUM(ps.bf_arc3),0) AS bf_arc3,
                       COALESCE(SUM(ps.is_starter),0) AS gs
                FROM {_REG_PSTATS_DEDUP_SQL} ps
                WHERE ps.player_id IN ({ph}) GROUP BY ps.player_id""",
            tuple(ids),
        ):
            pstats[r["player_id"]] = r

    wl = _pitcher_wl_map()
    baselines = _league_baselines()
    # Power Play (nickel) eligibility tag. Active for this team when the rule is
    # on per-league OR globally; eligibility mirrors the engine — a strong arm
    # AND glove (best of general/infield/outfield), graded on the unit scale.
    from o27v2 import scout as _scout
    _eff = engine_config.effective()
    _pp_active = bool(team["power_play_enabled"]) or bool(_eff.get("POWER_PLAY_ENABLED"))
    _arm_min = float(_eff.get("POWER_PLAY_NICKEL_ARM_MIN", 0.62))
    _field_min = float(_eff.get("POWER_PLAY_NICKEL_FIELD_MIN", 0.58))

    def _nickel_ok(p) -> bool:
        if not _pp_active:
            return False
        arm = _scout.to_unit(p.get("arm") or 50)
        glove = max(_scout.to_unit(p.get("defense") or 50),
                    _scout.to_unit(p.get("defense_infield") or 50),
                    _scout.to_unit(p.get("defense_outfield") or 50))
        return arm >= _arm_min and glove >= _field_min

    from o27v2 import rotation as _rotation
    batters: list[dict] = []
    pitchers: list[dict] = []
    for p in roster:
        if p["is_pitcher"]:
            row = dict(p)
            row.update(pstats.get(p["id"], {}))
            _aggregate_pitcher_rows([row], wl, baselines=baselines)
            # Player cards carry only the coarse Starter/Reliever read — the
            # nautical crew role (Helms, Anchor, …) lives on the rotation
            # page, where it belongs as a game-by-game orchestration call.
            row["staff_label"] = (
                "SP" if _rotation.is_steer_role(row.get("pitcher_role", "")) else "RP"
            )
            pitchers.append(row)
        else:
            row = dict(p)
            row.update(bstats.get(p["id"], {}))
            _aggregate_batter_rows([row], baselines=baselines)
            row["nickel_eligible"] = _nickel_ok(p)
            batters.append(row)

    recent = db.fetchall(
        """SELECT g.*,
                  ht.name as home_name, ht.abbrev as home_abbrev,
                  at.name as away_name, at.abbrev as away_abbrev,
                  wt.abbrev as winner_abbrev
           FROM games g
           JOIN teams ht ON g.home_team_id = ht.id
           JOIN teams at ON g.away_team_id = at.id
           LEFT JOIN teams wt ON g.winner_id = wt.id
           WHERE g.played = 1 AND (g.home_team_id = ? OR g.away_team_id = ?)
           ORDER BY g.game_date DESC LIMIT 10""",
        (team_id, team_id),
    )
    team_payroll = valuation.estimate_team_payroll(team_id)
    # Org strength shown here is a *live* roster+bench talent grade,
    # recomputed from the current roster on every load — so trades and
    # call-ups move it immediately. (The persisted teams.org_strength
    # column is a separate front-office/auction knob and is not shown.)
    from o27v2.league import compute_org_strength
    org_strength_live = compute_org_strength(roster)
    # Staff wERA mean + variance — cascade-fragility read. Computed once
    # league-wide; we pull this team's row out for display.
    staff_disp = _staff_wera_dispersion(_league_baselines()).get(int(team_id), {})
    try:
        from o27v2.playoffs import team_postseason_status
        postseason_status = team_postseason_status(team_id)
    except Exception:
        postseason_status = {}
    # Overview modules.
    upcoming = db.fetchall(
        """SELECT g.id, g.game_date, g.home_team_id, g.away_team_id,
                  ht.name AS home_name, at.name AS away_name
           FROM games g
           JOIN teams ht ON g.home_team_id = ht.id
           JOIN teams at ON g.away_team_id = at.id
           WHERE g.played = 0 AND (g.home_team_id = ? OR g.away_team_id = ?)
           ORDER BY g.game_date, g.id LIMIT 6""",
        (team_id, team_id),
    )
    extras = _team_extras()
    league_teams = db.fetchall(
        "SELECT * FROM teams WHERE league = ? ORDER BY wins DESC, losses ASC", (team["league"],))
    division_teams = [t for t in league_teams if t["division"] == team["division"]]
    division_teams.sort(key=lambda t: (-_pct_f(t), -(t["wins"] or 0)))

    def _ordinal(n: int) -> str:
        return f"{n}{'th' if 10 < n % 100 < 14 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"

    def _rank(value_of, higher_is_better=True) -> str:
        mine = value_of(team)
        better = sum(1 for t in league_teams
                     if (value_of(t) > mine if higher_is_better else value_of(t) < mine))
        return _ordinal(better + 1)

    place = ""
    ids = [t["id"] for t in division_teams]
    if team["id"] in ids and (team["wins"] or team["losses"]):
        place = ["First", "Second", "Third", "Fourth", "Fifth", "Sixth", "Seventh", "Eighth"][min(ids.index(team["id"]), 7)]
    ex = extras.get(team["id"], {})
    ranks = []
    if ex.get("g"):
        ranks = [
            ("Winning percentage", _pct3(_pct_f(team)), _rank(_pct_f)),
            ("Runs a game", "%.1f" % ex["rpg"], _rank(lambda t: extras.get(t["id"], {}).get("rpg", 0))),
            ("Runs allowed a game", "%.1f" % ex["rapg"],
             _rank(lambda t: extras.get(t["id"], {}).get("rapg", 0), higher_is_better=False)),
            ("Run difference", ("+" if ex["diff"] > 0 else "") + str(ex["diff"]),
             _rank(lambda t: extras.get(t["id"], {}).get("diff", 0))),
        ]
    moves = db.fetchall(
        """SELECT x.game_date, x.event_type, x.player_id, p.name
           FROM transactions x LEFT JOIN players p ON p.id = x.player_id
           WHERE x.team_id = ? ORDER BY x.id DESC LIMIT 6""",
        (team_id,),
    )

    return _serve("team.html",
                           team=team,
                           batters=batters,
                           pitchers=pitchers,
                           recent=recent,
                           win_pct=_win_pct,
                           team_payroll=team_payroll,
                           org_strength=org_strength_live,
                           honors=_team_honors(team),
                           postseason_status=postseason_status,
                           staff_wera=staff_disp,
                           upcoming=upcoming, extras=extras, division_teams=division_teams,
                           place=place, ranks=ranks, moves=moves, gb=_gb)


@app.route("/team/<int:team_id>/rotation")
def team_rotation(team_id: int):
    """The fleshed-out staff page: the crew, in voyage order. Roles here are
    the team's nominal depth chart (skill-derived, relative to this staff) —
    in-game the engine flexes them by fatigue, Stuff and matchup, and a
    manager keeps a man in a role only while it works."""
    from o27v2 import rotation as _rotation
    team = db.fetchone("SELECT * FROM teams WHERE id = ?", (team_id,))
    if not team:
        abort(404)
    arms = db.fetchall(
        "SELECT id, name, country, throws, age, pitcher_skill, stamina, "
        "movement, command, pitcher_role, rotation_slot "
        "FROM players WHERE team_id = ? AND is_pitcher = 1 AND is_active = 1 "
        "ORDER BY rotation_slot, id",
        (team_id,),
    )
    by_role: dict[str, list] = {r: [] for r in _rotation.ALL_ROLES}
    unroled: list[dict] = []
    for a in arms:
        row = dict(a)
        if row.get("pitcher_role") in by_role:
            by_role[row["pitcher_role"]].append(row)
        else:
            unroled.append(row)
    crew = [
        {
            "code":  code,
            "label": _rotation.ROLE_LABELS[code],
            "blurb": _rotation.ROLE_BLURBS[code],
            "steer": _rotation.is_steer_role(code),
            "arms":  sorted(by_role[code], key=lambda x: x.get("rotation_slot") or 99),
        }
        for code in _rotation.ALL_ROLES
    ]
    reserve = db.fetchall(
        "SELECT id, name, country, throws, age, pitcher_skill, stamina "
        "FROM players WHERE team_id = ? AND is_pitcher = 1 AND is_active = 0 "
        "ORDER BY pitcher_skill DESC, id",
        (team_id,),
    )
    role_choices = [(c, _rotation.ROLE_LABELS[c]) for c in _rotation.ALL_ROLES]
    return _serve("team_rotation.html",
                           team=team, crew=crew, unroled=unroled,
                           reserve=[dict(r) for r in reserve],
                           role_choices=role_choices)


@app.route("/team/<int:team_id>/rotation/auto", methods=["POST"])
def team_rotation_auto(team_id: int):
    """Re-derive the whole crew from current skills (relative to this staff)."""
    from flask import flash
    from o27v2 import rotation as _rotation
    if not db.fetchone("SELECT id FROM teams WHERE id = ?", (team_id,)):
        abort(404)
    n = _rotation.assign_roles_for_team(team_id)
    flash(f"Re-derived crew roles for {n} arm(s) from current skills.", "info")
    return redirect(url_for("team_rotation", team_id=team_id))


@app.route("/team/<int:team_id>/rotation/set", methods=["POST"])
def team_rotation_set(team_id: int):
    """Manual override: pin one arm to a crew role. The next automatic
    re-assignment (trade / season rollover / auto button) can move him
    again — roles are never permanent titles."""
    from flask import flash
    from o27v2 import rotation as _rotation
    if not db.fetchone("SELECT id FROM teams WHERE id = ?", (team_id,)):
        abort(404)
    try:
        player_id = int(request.form.get("player_id", "0"))
    except (TypeError, ValueError):
        player_id = 0
    role = (request.form.get("role", "") or "").strip().upper()
    try:
        slot = int(request.form.get("rotation_slot", "1") or 1)
    except (TypeError, ValueError):
        slot = 1
    owned = db.fetchone(
        "SELECT id, name FROM players WHERE id = ? AND team_id = ? AND is_pitcher = 1",
        (player_id, team_id),
    )
    if not owned:
        flash("That pitcher isn't on this staff.", "error")
    elif _rotation.set_player_role(player_id, role, slot):
        label = _rotation.ROLE_LABELS.get(role, "unassigned")
        flash(f"{owned['name']} set to {label}.", "info")
    else:
        flash("Unknown crew role.", "error")
    return redirect(url_for("team_rotation", team_id=team_id))


@app.route("/hall-of-fame")
def hall_of_fame():
    cfg = hof.load_config()
    inductees = hof.league_hof()
    batters = [r for r in inductees if not r["is_pitcher"]]
    pitchers = [r for r in inductees if r["is_pitcher"]]
    return _serve(
        "hall_of_fame.html",
        inductees=inductees,
        batters=batters,
        pitchers=pitchers,
        threshold=cfg["league_threshold"],
        min_seasons=cfg["league_min_seasons"],
        min_age=cfg["league_min_age"],
    )


@app.route("/hall-of-fame/candidates")
def hof_candidates():
    cfg = hof.load_config()
    cands = hof.candidates(cfg=cfg)
    # Active watch-list: not yet in the Hall, ranked by how close they are.
    active = [c for c in cands if not c["in_league_hof"]]
    return _serve(
        "hof_candidates.html",
        candidates=cands,
        active=active,
        threshold=cfg["league_threshold"],
        min_seasons=cfg["league_min_seasons"],
        min_age=cfg["league_min_age"],
    )


@app.route("/hall-of-fame/settings")
def hof_settings():
    cfg = hof.load_config()
    return _serve(
        "hof_settings.html",
        cfg=cfg,
        defaults=hof.DEFAULTS,
        fields=hof.CONFIG_FIELDS,
        int_keys=sorted(hof._INT_KEYS),
        all_batting_cats=hof.ALL_BATTING_CATS,
        all_pitching_cats=hof.ALL_PITCHING_CATS,
        batting_cats=sorted(cfg["major_batting_cats"]),
        pitching_cats=sorted(cfg["major_pitching_cats"]),
        league_count=len(hof.league_hof()),
    )


@app.route("/hall-of-fame/settings", methods=["POST"])
def hof_settings_post():
    action = (request.form.get("action") or "save").strip()
    if action == "reset":
        hof.reset_config()
        flash("HOF settings reset to defaults.", "info")
        return redirect(url_for("hof_settings"))

    partial = {}
    for k in hof.DEFAULTS:
        raw = request.form.get(k)
        if raw is not None and str(raw).strip() != "":
            partial[k] = raw
    partial["major_batting_cats"] = request.form.getlist("major_batting_cats")
    partial["major_pitching_cats"] = request.form.getlist("major_pitching_cats")
    hof.save_config(partial)

    if action == "save_rebuild":
        # Reconcile: evicts members who no longer qualify (preserves manual
        # team picks). Use after raising a threshold.
        result = hof.rebuild_halls()
        flash(
            f"Settings saved and halls rebuilt from scratch — league Hall now "
            f"has {len(hof.league_hof())} member(s), "
            f"{len(result['team'])} criteria team inductions.",
            "info",
        )
    elif action == "save_recompute":
        # Additive: only adds newly qualifying players. Use after lowering a
        # threshold (won't disturb existing inductees).
        row = db.fetchone("SELECT MAX(season_number) AS n FROM seasons")
        sn = (row or {}).get("n")
        yr = None
        if sn:
            yrow = db.fetchone(
                "SELECT year FROM seasons WHERE season_number = ?", (sn,)
            )
            yr = (yrow or {}).get("year")
        result = hof.run_inductions(sn, yr)
        flash(
            f"Settings saved and inductions recomputed — added "
            f"{len(result['league'])} new league member(s), "
            f"{len(result['team'])} new team induction(s).",
            "info",
        )
    else:
        flash("HOF settings saved. Use Recompute or Rebuild to re-evaluate "
              "the halls.", "info")
    return redirect(url_for("hof_settings"))


@app.route("/engine/settings")
def engine_settings():
    engine_config.ensure_applied()
    eff = engine_config.effective()
    overrides = engine_config.load_overrides()
    envs = engine_config.list_environments()
    return _serve(
        "engine_settings.html",
        fields=engine_config.config_fields(),
        effective=eff,
        defaults=engine_config.DEFAULTS,
        overrides=overrides,
        bool_keys=engine_config.bool_keys(),
        override_count=len(overrides),
        environments={name: len(ov) for name, ov in sorted(envs.items())},
        examples=engine_config.PRESET_LABELS,
        league_configs=sorted(get_league_configs()),
    )


@app.route("/engine/settings", methods=["POST"])
def engine_settings_post():
    action = (request.form.get("action") or "save").strip()

    if action == "reset":
        engine_config.reset_overrides()
        flash("Engine tunables reset to defaults.", "info")
        return redirect(url_for("engine_settings"))

    if action == "load_example":
        name = (request.form.get("preset") or "").strip()
        applied = engine_config.apply_preset(name)
        flash(f"Loaded the {engine_config.PRESET_LABELS.get(name, name)} "
              f"example into your working tuning ({len(applied)} constant(s)). "
              f"Edit freely, then Save as an environment to keep it.", "info")
        return redirect(url_for("engine_settings"))

    if action == "randomize":
        raw_seed = (request.form.get("rand_seed") or "").strip()
        seed = int(raw_seed) if raw_seed.lstrip("-").isdigit() else None
        applied = engine_config.randomize_overrides(seed=seed)
        seed_note = f" (seed {seed})" if seed is not None else ""
        flash(f"Rolled an eclectic random tuning{seed_note} — "
              f"{len(applied)} knob(s) perturbed. It's now your working tuning; "
              f"benchmark it, edit freely, or Save as an environment to keep it.",
              "info")
        return redirect(url_for("engine_settings"))

    if action == "save_env":
        name = (request.form.get("env_name") or "").strip()
        if engine_config.save_environment(name):
            flash(f"Saved current tuning as environment “{name}”.", "info")
        else:
            flash("Give the environment a name before saving.", "error")
        return redirect(url_for("engine_settings"))

    if action == "load_env":
        name = (request.form.get("env_name") or "").strip()
        if engine_config.load_environment(name):
            flash(f"Loaded environment “{name}” — it's now live for new games.",
                  "info")
        else:
            flash("That environment no longer exists.", "error")
        return redirect(url_for("engine_settings"))

    if action == "delete_env":
        name = (request.form.get("env_name") or "").strip()
        engine_config.delete_environment(name)
        flash(f"Deleted environment “{name}”.", "info")
        return redirect(url_for("engine_settings"))

    # Default: save the edited constants as the working tuning.
    partial = {}
    bkeys = engine_config.bool_keys()
    for k in engine_config.DEFAULTS:
        if k in bkeys:
            partial[k] = (request.form.get(k) is not None)
        else:
            raw = request.form.get(k)
            if raw is not None and str(raw).strip() != "":
                partial[k] = raw
    merged = engine_config.save_overrides(partial)

    # Optionally also snapshot under a name in the same submit.
    save_as = (request.form.get("save_as") or "").strip()
    if save_as:
        engine_config.save_environment(save_as)
        flash(f"Tuning saved and stored as environment “{save_as}” — "
              f"{len(merged)} override(s). Live for new games.", "info")
    else:
        flash(f"Tuning saved — {len(merged)} active override(s). "
              f"Live for new games.", "info")
    return redirect(url_for("engine_settings"))


@app.route("/engine/benchmark")
def engine_benchmark():
    """Sim the current working tuning (or a saved env via ?env=Name) in an
    isolated subprocess and return the run-environment stats it produces."""
    import subprocess
    import json
    env_name = (request.args.get("env") or "").strip()
    if env_name:
        envs = engine_config.list_environments()
        if env_name not in envs:
            return jsonify({"ok": False, "error": "unknown environment"}), 404
        overrides = envs[env_name]
    else:
        overrides = engine_config.load_overrides()

    try:
        games = max(8, min(120, int(request.args.get("games", 40))))
    except (TypeError, ValueError):
        games = 40

    workspace = os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))
    child_env = {k: v for k, v in os.environ.items()
                 if k != "O27V2_DB_PATH"}
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "o27v2.bench",
             "--games", str(games), "--config", "8teams",
             "--overrides", json.dumps(overrides)],
            cwd=workspace, env=child_env,
            capture_output=True, text=True, timeout=180,
        )
    except subprocess.TimeoutExpired:
        return jsonify({"ok": False, "error": "benchmark timed out"}), 504

    line = (proc.stdout or "").strip().splitlines()
    payload = None
    for ln in reversed(line):
        try:
            payload = json.loads(ln)
            break
        except ValueError:
            continue
    if payload is None:
        return jsonify({"ok": False,
                        "error": (proc.stderr or "no output")[:300]}), 500
    return jsonify(payload)


@app.route("/team/<int:team_id>/hall-of-fame")
def team_hall_of_fame(team_id: int):
    team = db.fetchone("SELECT * FROM teams WHERE id = ?", (team_id,))
    if not team:
        abort(404)
    inductees = hof.team_hof(team_id)
    inducted_ids = {r["player_id"] for r in inductees}

    # Manual-induction pool: anyone who has played for this franchise (has a
    # career line tagged to this abbrev) or is on the current roster, minus
    # those already enshrined here. Annotated with their team-context points.
    metrics_by_id = {c["player_id"]: c for c in hof.compute_all()}
    pool: dict[int, dict] = {}
    for pid, c in metrics_by_id.items():
        if pid in inducted_ids:
            continue
        tinfo = c["teams"].get(team["abbrev"])
        if tinfo:
            pool[pid] = {
                "player_id": pid,
                "name": c["player_name"],
                "summary": c["career_summary"],
                "team_points": tinfo["points"],
                "seasons_with_team": tinfo["seasons"],
            }
    for p in db.fetchall(
        "SELECT id, name FROM players WHERE team_id = ?", (team_id,)
    ):
        if p["id"] not in inducted_ids and p["id"] not in pool:
            pool[p["id"]] = {
                "player_id": p["id"], "name": p["name"], "summary": "",
                "team_points": 0.0, "seasons_with_team": 0,
            }
    inductable = sorted(
        pool.values(),
        key=lambda d: (-d["team_points"], d["name"]),
    )
    return _serve(
        "team_hof.html",
        team=team,
        inductees=inductees,
        inductable=inductable,
        team_threshold=hof.TEAM_THRESHOLD,
        team_min_seasons=hof.TEAM_MIN_SEASONS,
    )


@app.route("/team/<int:team_id>/hall-of-fame/induct", methods=["POST"])
def team_hof_induct(team_id: int):
    try:
        player_id = int(request.form.get("player_id", "") or 0)
    except (TypeError, ValueError):
        player_id = 0
    if not player_id:
        flash("Pick a player to induct.", "error")
        return redirect(url_for("team_hall_of_fame", team_id=team_id))

    sn = db.fetchone("SELECT MAX(season_number) AS n FROM seasons")
    season_number = (sn or {}).get("n")
    year = None
    if season_number:
        yr = db.fetchone(
            "SELECT year FROM seasons WHERE season_number = ?", (season_number,)
        )
        year = (yr or {}).get("year")

    ok = hof.induct_into_team_manual(team_id, player_id, season_number, year)
    if ok:
        flash("Player inducted into the team Hall of Fame.", "info")
    else:
        flash("Could not induct that player (already in, or unknown).", "error")
    return redirect(url_for("team_hall_of_fame", team_id=team_id))


@app.route("/team/<int:team_id>/hall-of-fame/remove", methods=["POST"])
def team_hof_remove(team_id: int):
    try:
        player_id = int(request.form.get("player_id", "") or 0)
    except (TypeError, ValueError):
        player_id = 0
    if player_id:
        hof.remove_from_team(team_id, player_id)
        flash("Removed from the team Hall of Fame.", "info")
    return redirect(url_for("team_hall_of_fame", team_id=team_id))


def _team_climate(team) -> str:
    """Archetype for a team row — coords first ("nearest city"), then the
    city-name lookup as a fallback."""
    from o27.engine.weather import archetype_for_coords, archetype_for_city
    lat, lon = team["lat"], team["lon"]
    if lat is not None and lon is not None:
        return archetype_for_coords(lat, lon)
    return archetype_for_city(team["city"] or "")


def _parse_park_dims(team) -> dict:
    """Parse a team's stored park_dimensions JSON into a dict with all six
    keys present (blank string when missing) for the editor inputs."""
    import json as _json
    raw = team["park_dimensions"] if "park_dimensions" in team.keys() else ""
    try:
        d = _json.loads(raw) if raw else {}
    except (ValueError, TypeError):
        d = {}
    return {k: d.get(k, "") for k in ("lf", "lcf", "cf", "rcf", "rf", "wall_h")}


@app.route("/team/<int:team_id>/edit", methods=["GET"])
def team_edit_get(team_id: int):
    from o27.engine.weather import city_gazetteer
    from o27v2.league import get_park_shapes, get_quirk_catalog
    import json as _json
    team = db.fetchone("SELECT * FROM teams WHERE id = ?", (team_id,))
    if not team:
        abort(404)
    try:
        cur_quirks = _json.loads(team["park_quirks"]) if team["park_quirks"] else []
    except (ValueError, TypeError):
        cur_quirks = []
    cur_quirk_keys = [q.get("key") for q in cur_quirks if isinstance(q, dict)]
    return _serve("team_edit.html",
                           team=team,
                           current_archetype=_team_climate(team),
                           city_gazetteer=city_gazetteer(),
                           park_shapes=get_park_shapes(),
                           quirk_catalog=get_quirk_catalog(),
                           park_dims=_parse_park_dims(team),
                           current_quirk_keys=cur_quirk_keys)


def _reroll_weather_for_team(team_id: int, city: str, lat, lon) -> int:
    """Re-roll stamped weather for this team's unplayed home games using
    the (possibly new) location. Returns the count re-rolled."""
    from o27.engine.weather import draw_weather
    from o27.engine.gametime import draw_game_time
    import random as _random
    unplayed_home = db.fetchall(
        "SELECT id, game_date FROM games WHERE home_team_id = ? AND played = 0",
        (team_id,),
    )
    if not unplayed_home:
        return 0
    rng = _random.Random(team_id ^ 0xCAFE_BABE)
    n = 0
    for g in unplayed_home:
        w = draw_weather(rng, city, g["game_date"], lat=lat, lon=lon)
        gt = draw_game_time(rng, g["game_date"], lat=lat, lon=lon, city=city)
        db.execute(
            """UPDATE games SET temperature_tier=?, wind_tier=?,
               humidity_tier=?, precip_tier=?, cloud_tier=?,
               temperature_f=?, start_minute=?, start_utc_offset=?, low_light=?
               WHERE id=?""",
            (w.temperature, w.wind, w.humidity, w.precip, w.cloud,
             w.temperature_f, gt.start_minute, gt.utc_offset, int(gt.low_light),
             g["id"]),
        )
        n += 1
    return n


@app.route("/team/<int:team_id>/edit", methods=["POST"])
def team_edit_post(team_id: int):
    from flask import flash
    from o27.engine.weather import archetype_for_coords, archetype_for_city, city_gazetteer
    from o27v2.league import roll_park, quirk_meta
    import json as _json
    import random as _random

    team = db.fetchone("SELECT * FROM teams WHERE id = ?", (team_id,))
    if not team:
        abort(404)

    action = (request.form.get("action") or "save").strip()

    # ---- Re-roll the ballpark in place (keeps identity fields) ----------
    if action == "reroll_park":
        dims, shape, quirks = roll_park(_random.Random())
        db.execute(
            "UPDATE teams SET park_dimensions=?, park_shape=?, park_quirks=? WHERE id=?",
            (_json.dumps(dims), shape, _json.dumps(quirks), team_id),
        )
        from o27v2.league import get_park_shape_meta
        flash(f"Re-rolled ballpark — {get_park_shape_meta(shape).get('label') or shape} "
              f"with {len(quirks)} quirk(s).", "info")
        return redirect(url_for("team_edit_get", team_id=team_id))

    new_name   = (request.form.get("name", "") or "").strip()
    new_abbrev = (request.form.get("abbrev", "") or "").strip().upper()
    new_city   = (request.form.get("city", "") or "").strip()

    # Validation: bounce back to the form with a flash on error so the
    # user keeps their typed values via the rendered form fields.
    err: str | None = None
    if not new_name:
        err = "Team name cannot be blank."
    elif not (2 <= len(new_abbrev) <= 4) or not new_abbrev.isalnum():
        err = "Abbreviation must be 2-4 alphanumeric characters."
    if err:
        flash(err, "error")
        return redirect(url_for("team_edit_get", team_id=team_id))

    # Detect collision: another team already using this abbrev.
    clash = db.fetchone(
        "SELECT id FROM teams WHERE abbrev = ? AND id != ?",
        (new_abbrev, team_id),
    )
    if clash:
        flash(f"Abbreviation {new_abbrev} is already used by another team.", "error")
        return redirect(url_for("team_edit_get", team_id=team_id))

    # ---- Coordinates: explicit lat/lon win; otherwise resolve from the
    # city name via the gazetteer; otherwise keep whatever we had. -------
    def _coord(name: str):
        s = (request.form.get(name, "") or "").strip()
        if s == "":
            return None
        try:
            return float(s)
        except ValueError:
            return None

    new_lat = _coord("lat")
    new_lon = _coord("lon")
    if new_lat is None or new_lon is None:
        gaz = {c["name"].lower(): c for c in city_gazetteer()}
        hit = gaz.get(new_city.lower())
        if hit:
            new_lat = hit["lat"] if new_lat is None else new_lat
            new_lon = hit["lon"] if new_lon is None else new_lon
    # Fall back to the existing coords if still unresolved.
    if new_lat is None:
        new_lat = team["lat"]
    if new_lon is None:
        new_lon = team["lon"]

    # ---- Ballpark fields ------------------------------------------------
    def _dim(name: str, fallback) -> int:
        s = (request.form.get(name, "") or "").strip()
        try:
            return int(round(float(s)))
        except (ValueError, TypeError):
            return fallback

    cur_dims = _parse_park_dims(team)
    def _cur(k):
        v = cur_dims.get(k)
        return v if isinstance(v, (int, float)) else 0
    dims = {
        "lf":     max(220, _dim("lf",     _cur("lf"))),
        "lcf":    max(260, _dim("lcf",    _cur("lcf"))),
        "cf":     max(300, _dim("cf",     _cur("cf"))),
        "rcf":    max(260, _dim("rcf",    _cur("rcf"))),
        "rf":     max(220, _dim("rf",     _cur("rf"))),
        "wall_h": max(2, min(80, _dim("wall_h", _cur("wall_h") or 8))),
    }
    new_shape = (request.form.get("park_shape", "") or team["park_shape"] or "").strip()
    new_park_name = (request.form.get("park_name", "") or "").strip() or team["park_name"]
    quirk_keys = request.form.getlist("quirks")
    quirks = [quirk_meta(k) for k in quirk_keys if k]

    def _factor(name: str, fallback: float) -> float:
        s = (request.form.get(name, "") or "").strip()
        try:
            return max(0.80, min(1.20, float(s)))
        except (ValueError, TypeError):
            return fallback
    new_park_hr   = _factor("park_hr",   team["park_hr"])
    new_park_hits = _factor("park_hits", team["park_hits"])

    location_changed = (
        new_city != (team["city"] or "")
        or new_lat != team["lat"]
        or new_lon != team["lon"]
    )

    db.execute(
        "UPDATE teams SET name=?, abbrev=?, city=?, lat=?, lon=?, "
        "park_name=?, park_dimensions=?, park_shape=?, park_quirks=?, "
        "park_hr=?, park_hits=? WHERE id=?",
        (new_name, new_abbrev, new_city, new_lat, new_lon,
         new_park_name, _json.dumps(dims), new_shape, _json.dumps(quirks),
         new_park_hr, new_park_hits, team_id),
    )

    # Re-roll weather for unplayed home games when the location changes.
    # Played games keep their stamped conditions.
    if location_changed:
        rerolled = _reroll_weather_for_team(team_id, new_city, new_lat, new_lon)
        if new_lat is not None and new_lon is not None:
            arch = archetype_for_coords(new_lat, new_lon)
        else:
            arch = archetype_for_city(new_city)
        flash(
            f"Team updated. Re-rolled weather for {rerolled} unplayed home games "
            f"({arch} archetype).",
            "info",
        )
    else:
        flash("Team updated.", "info")

    return redirect(url_for("team_detail", team_id=team_id))


@app.route("/transactions")
def transactions():
    from o27v2.transactions import get_transactions
    team_id    = request.args.get("team", type=int)
    event_type = request.args.get("type")

    all_leagues     = _all_leagues()
    selected_league = _persisted_league(all_leagues)

    txns  = get_transactions(team_id=team_id, event_type=event_type or None, limit=300)
    # League scope — transactions carry a team_id, so map each to its league
    # and keep only this league's moves (team-less, league-wide rows fall out
    # of a single-league view, which is what the user is asking to see).
    if selected_league != "all":
        team_league = {r["id"]: r["league"]
                       for r in db.fetchall("SELECT id, league FROM teams")}
        txns = [tx for tx in txns
                if team_league.get(tx.get("team_id")) == selected_league]
        teams = db.fetchall(
            "SELECT id, name, abbrev FROM teams WHERE league = ? ORDER BY name",
            (selected_league,))
    else:
        teams = db.fetchall("SELECT id, name, abbrev FROM teams ORDER BY name")

    event_types = ["injury", "return", "promotion", "penalty",
                   "auction_sign", "fa_sign", "prospect_sign",
                   "college_sign", "manual_assign", "transfer",
                   "trade_block_breaking", "trade_injury_backfill",
                   "trade_deadline_buyer", "trade_deadline_seller",
                   "trade_salary_dump", "trade_rebuild_fire_sale",
                   "trade_win_now_overpay", "trade_gm_noise",
                   "trade_star_demand",
                   "deadline_trade", "inseason_trade",
                   "waiver_claim", "waiver_release"]
    selected_team = None
    if team_id:
        selected_team = db.fetchone("SELECT * FROM teams WHERE id = ?", (team_id,))

    counts = {et: 0 for et in event_types}
    all_txns = get_transactions(limit=50000)
    for tx in all_txns:
        et = tx.get("event_type", "")
        if et in counts:
            counts[et] += 1

    return _serve("transactions.html",
                           transactions=txns,
                           teams=teams,
                           selected_team=selected_team,
                           event_type=event_type or "",
                           event_types=event_types,
                           all_leagues=all_leagues,
                           selected_league=selected_league,
                           counts=counts)


@app.route("/playoffs")
def playoffs_view():
    """Per-league brackets + World Series + awards for the current season.

    Each league runs its own bracket; the two league champions (when a save
    has exactly two leagues and the WS is enabled) meet in the World Series.
    Before initiation, surfaces the projected per-league field and a live
    control to set qualifiers-per-league and series lengths.
    """
    from o27v2.playoffs import (
        get_bracket_by_league, champion as _champion, league_champions,
        compute_fields_by_league, playoffs_initiated, regular_season_complete,
        playoff_settings, round_label, postseason_disabled,
        table_winner_champions,
    )
    from o27v2.awards import get_awards, get_award_results, award_labels

    grouped = get_bracket_by_league()

    # Attach the list of games played (or scheduled) to each series so each
    # tile can render clickable G1/G2/… rows. One bulk query, grouped in Python.
    all_series: list[dict] = []
    for rounds in grouped["leagues"].values():
        for rnd in rounds:
            all_series.extend(rnd["series"])
    all_series.extend(grouped["world_series"])
    series_ids = [s["id"] for s in all_series]
    games_by_series: dict[int, list[dict]] = {}
    if series_ids:
        qmarks = ",".join("?" * len(series_ids))
        game_rows = db.fetchall(
            f"""SELECT id, series_id, game_date, played,
                       home_team_id, away_team_id,
                       home_score, away_score, winner_id
                FROM games
                WHERE series_id IN ({qmarks})
                ORDER BY series_id, game_date, id""",
            tuple(series_ids),
        )
        for r in game_rows:
            games_by_series.setdefault(r["series_id"], []).append(r)
    for s in all_series:
        s["games"] = games_by_series.get(s["id"], [])

    team_rows = db.fetchall(
        "SELECT id, name, abbrev, league, division, wins, losses FROM teams"
    )
    team_abbrev = {t["id"]: t["abbrev"] for t in team_rows}

    initiated = playoffs_initiated()
    reg_complete = regular_season_complete()
    settings = playoff_settings()

    # Projected per-league field before the bracket locks.
    projected_by_league: dict[str, list[dict]] = {}
    if not initiated:
        try:
            projected_by_league = compute_fields_by_league(
                team_rows, settings["teams_per_league"])
        except Exception:
            projected_by_league = {}

    # BBWAA-style top-5 per category. Falls through to the single-winner list.
    award_results: dict[str, list[dict]] = {}
    try:
        for cat in ("mvp", "cy_young", "roy", "ws_mvp"):
            rows = get_award_results(category=cat, limit=5)
            if rows:
                award_results[cat] = rows
    except Exception:
        award_results = {}

    return _serve(
        "playoffs.html",
        leagues=grouped["leagues"],
        world_series=grouped["world_series"],
        round_label=round_label,
        champion=_champion(),
        league_champions=league_champions(),
        awards=get_awards(),
        award_results=award_results,
        cat_labels=award_labels(),
        team_abbrev=team_abbrev,
        projected_by_league=projected_by_league,
        settings=settings,
        allowed_best_of=[3, 5, 7, 9],
        playoffs_initiated=initiated,
        regular_season_complete=reg_complete,
        postseason_disabled=postseason_disabled(),
        table_champions=table_winner_champions(),
    )


@app.route("/playoffs/settings", methods=["POST"])
def playoffs_settings_save():
    """Persist the live postseason settings (qualifiers per league + series
    lengths + World Series toggle). Only effective before the bracket is
    initiated — once series exist the seeds and lengths are locked."""
    from o27v2.playoffs import (
        set_playoff_settings, playoffs_initiated, _DEFAULT_SERIES_LENGTHS,
    )
    if playoffs_initiated():
        flash("Playoffs are already underway — settings are locked for this season.", "warning")
        return redirect(url_for("playoffs_view"))

    form = request.form
    try:
        tpl = int(form.get("teams_per_league", 4))
    except (TypeError, ValueError):
        tpl = 4
    lengths: dict[str, int] = {}
    for kind in _DEFAULT_SERIES_LENGTHS:
        v = form.get(f"bestof_{kind}")
        if v is not None:
            try:
                lengths[kind] = int(v)
            except (TypeError, ValueError):
                pass
    ws = form.get("world_series") in ("1", "on", "true", "yes")
    set_playoff_settings(teams_per_league=tpl, series_lengths=lengths,
                         world_series=ws)
    flash("Postseason settings saved.", "success")
    return redirect(url_for("playoffs_view"))


@app.route("/postseason/stats")
def postseason_stats():
    """Postseason-only stat leaderboards — computed exclusively from playoff
    games, kept separate from the regular-season leaders at /leaders."""
    baselines = _league_baselines()
    wl = _pitcher_wl_map()

    batting = db.fetchall(
        """SELECT p.id as player_id, p.name as player_name, p.position,
                  p.defense, p.defense_infield, p.defense_outfield, p.defense_catcher,
                  t.abbrev as team_abbrev, t.id as team_id,
                  COUNT(DISTINCT bs.game_id) as g,
                  SUM(bs.pa) as pa, SUM(bs.ab) as ab, SUM(bs.hits) as h,
                  SUM(bs.doubles) as d2, SUM(bs.triples) as d3, SUM(bs.hr) as hr,
                  SUM(bs.runs) as r, SUM(bs.rbi) as rbi,
                  SUM(bs.bb) as bb, SUM(bs.k) as k, SUM(bs.stays) as stays,
                  COALESCE(SUM(bs.hbp),0) as hbp, COALESCE(SUM(bs.sb),0) as sb,
                  COALESCE(SUM(bs.cs),0) as cs, COALESCE(SUM(bs.fo),0) as fo,
                  COALESCE(SUM(bs.multi_hit_abs),0) as mhab,
                  COALESCE(SUM(bs.stay_rbi),0) as stay_rbi,
                  COALESCE(SUM(bs.stay_hits),0) as stay_hits,
                  COALESCE(SUM(bs.c2_strand_out),0) as c2_strand_out,
                  COALESCE(SUM(bs.roe),0) as roe
           FROM game_batter_stats bs
           JOIN players p ON bs.player_id = p.id
           JOIN teams   t ON bs.team_id = t.id
           JOIN games   g ON bs.game_id = g.id
           WHERE COALESCE(g.is_playoff,0) = 1
           GROUP BY p.id
           HAVING SUM(bs.pa) >= 1""",
    )
    _aggregate_batter_rows(batting, baselines=baselines)
    batting.sort(key=lambda r: (r.get("ops") or 0), reverse=True)

    pitching = db.fetchall(
        f"""SELECT p.id as player_id, p.name as player_name,
                  t.abbrev as team_abbrev, t.id as team_id,
                  COUNT(ps.game_id) as g,
                  SUM(ps.batters_faced) as bf, SUM(ps.outs_recorded) as outs,
                  SUM(ps.hits_allowed) as h, SUM(ps.runs_allowed) as r,
                  SUM(ps.er) as er, SUM(ps.bb) as bb, SUM(ps.k) as k,
                  SUM(ps.hr_allowed) as hr_allowed,
                  SUM(ps.wb_faced) as wb_faced, SUM(ps.wb_runs) as wb_runs,
                  COALESCE(SUM(ps.ir_inherited),0) as ir_inherited,
                  COALESCE(SUM(ps.ir_scored),0)    as ir_scored,
                  COALESCE(SUM(ps.terminal_outs),0)  as terminal_outs,
                  COALESCE(SUM(ps.quality_finish),0) as quality_finish,
                  COALESCE(SUM(ps.lead_entries),0)   as lead_entries,
                  COALESCE(SUM(ps.lead_held),0)      as lead_held,
                  COALESCE(SUM(ps.hbp_allowed),0) as hbp_allowed,
                  COALESCE(SUM(ps.unearned_runs),0) as unearned_runs,
                  COALESCE(SUM(ps.unearned_runs),0) as uer,
                  COALESCE(SUM(ps.sb_allowed),0) as sb_allowed,
                  COALESCE(SUM(ps.cs_caught),0) as cs_caught,
                  COALESCE(SUM(ps.fo_induced),0) as fo_induced,
                  COALESCE(SUM(ps.pitches),0) as pitches,
                  COALESCE(SUM(ps.er_arc1),0) as er_arc1, COALESCE(SUM(ps.er_arc2),0) as er_arc2, COALESCE(SUM(ps.er_arc3),0) as er_arc3,
                  COALESCE(SUM(ps.k_arc1),0)  as k_arc1,  COALESCE(SUM(ps.k_arc2),0)  as k_arc2,  COALESCE(SUM(ps.k_arc3),0)  as k_arc3,
                  COALESCE(SUM(ps.fo_arc1),0) as fo_arc1, COALESCE(SUM(ps.fo_arc2),0) as fo_arc2, COALESCE(SUM(ps.fo_arc3),0) as fo_arc3,
                  COALESCE(SUM(ps.bf_arc1),0) as bf_arc1, COALESCE(SUM(ps.bf_arc2),0) as bf_arc2, COALESCE(SUM(ps.bf_arc3),0) as bf_arc3,
                  COALESCE(SUM(ps.is_starter),0) as gs
           FROM {_PSTATS_DEDUP_SQL} ps
           JOIN players p ON ps.player_id = p.id
           JOIN teams   t ON ps.team_id = t.id
           JOIN games   g ON ps.game_id = g.id
           WHERE COALESCE(g.is_playoff,0) = 1
           GROUP BY p.id
           HAVING SUM(ps.outs_recorded) >= 1""",
    )
    _aggregate_pitcher_rows(pitching, wl=wl, baselines=baselines)
    pitching.sort(key=lambda r: (r.get("werra") if r.get("werra") is not None else 99))

    from o27v2.playoffs import champion as _champion, playoffs_initiated
    return _serve(
        "postseason_stats.html",
        batting=batting,
        pitching=pitching,
        champion=_champion(),
        playoffs_initiated=playoffs_initiated(),
    )


@app.route("/free-agents")
def free_agents():
    """Browse the free-agent pool. Players in this list have team_id NULL
    and are eligible to be claimed by the weekly Sunday match-day sweep
    (see o27v2/waivers.py)."""
    from o27v2.waivers import _last_sweep_date

    pos_filter = (request.args.get("pos") or "").strip().upper()
    kind       = (request.args.get("kind") or "all").strip().lower()  # all|hitters|pitchers
    sort       = (request.args.get("sort") or "ovr").strip().lower()

    PER_PAGE = 50
    try:
        page = max(1, int(request.args.get("page", 1)))
    except (TypeError, ValueError):
        page = 1

    where = ["team_id IS NULL"]
    params: list = []
    if pos_filter:
        where.append("position = ?")
        params.append(pos_filter)
    if kind == "hitters":
        where.append("is_pitcher = 0")
    elif kind == "pitchers":
        where.append("is_pitcher = 1")

    rows = db.fetchall(
        f"SELECT * FROM players WHERE {' AND '.join(where)}",
        tuple(params),
    )
    for r in rows:
        r["overall"] = _player_overall_display(r)

    if sort == "name":
        rows.sort(key=lambda r: r["name"])
    elif sort == "pos":
        rows.sort(key=lambda r: (r["position"], -r["overall"]))
    else:  # default: best-overall first
        rows.sort(key=lambda r: -r["overall"])

    # Distinct positions present in the pool — feeds the filter dropdown.
    positions = sorted({r["position"] for r in db.fetchall(
        "SELECT DISTINCT position FROM players WHERE team_id IS NULL")})

    # Paginate the (already filtered + sorted) result set.
    total_matched = len(rows)
    page_count = max(1, (total_matched + PER_PAGE - 1) // PER_PAGE)
    page = min(page, page_count)
    start = (page - 1) * PER_PAGE
    page_rows = rows[start:start + PER_PAGE]

    return _serve("free_agents.html",
                  free_agents=page_rows,
                  total=total_matched,
                  positions=positions,
                  selected_pos=pos_filter,
                  kind=kind,
                  sort=sort,
                  page=page,
                  page_count=page_count,
                  per_page=PER_PAGE,
                  showing_from=(start + 1 if page_rows else 0),
                  showing_to=start + len(page_rows),
                  last_sweep=_last_sweep_date())


@app.route("/new-league", methods=["GET"])
def new_league_get():
    from o27v2.league import get_name_region_presets, get_name_regions
    configs = get_league_configs()
    if _no_active_save():
        current_team_count = None
    else:
        current_team_count = db.fetchone("SELECT COUNT(*) as n FROM teams")
    current_n = current_team_count["n"] if current_team_count else 0
    return _serve("new_league.html",
                           configs=configs,
                           current_team_count=current_n,
                           name_region_presets=get_name_region_presets(),
                           name_regions=get_name_regions(),
                           style_options=_universe_style_options(),
                           locale_options=_universe_locale_options(),
                           park_options=_universe_park_options())


def _create_and_seed_save(save_name, meta_cfg_id, rng_seed, *, config_id, config):
    """Register a new save and seed its league + schedule, rolling back on any
    failure.

    Seeding a large league/universe can fail deep inside seed_league /
    seed_schedule (e.g. the finite team-definition pool can't supply enough
    teams for an oversized universe, a FOREIGN KEY constraint, an out-of-memory
    on a huge schedule). Those used to bubble up as a raw 500 AND leave the
    freshly-created (but empty/partial) save active, so the dashboard was
    broken too. This wraps the whole create-then-seed sequence: on failure it
    deletes the half-built save and lets delete_save() repoint the active save
    back to the previously-active one, then returns the error message for the
    caller to flash. Returns (ok: bool, error_message: str | None).
    """
    from o27v2 import saves as _saves
    from o27v2.league import seed_league
    from o27v2.schedule import seed_schedule
    from o27v2.season_archive import set_active_league_meta

    prev_active = _saves.get_active_id()
    new_id = _saves.new_save(save_name, meta_cfg_id, rng_seed)
    try:
        db.init_db()
        seed_league(rng_seed=rng_seed, config_id=config_id, config=config)
        seed_schedule(rng_seed=rng_seed, config_id=config_id, config=config)
        set_active_league_meta(rng_seed, meta_cfg_id)
        return True, None
    except Exception as e:
        app.logger.exception("league seed failed for save %s: %s", new_id, e)
        # Drop the half-built save. delete_save() automatically repoints the
        # active save to the most-recent remaining one (the previous league),
        # so the user lands back on a working save instead of a broken one.
        try:
            _saves.delete_save(new_id)
        except ValueError:
            pass
        # Belt-and-suspenders: if we somehow lost the active pointer, restore it.
        if prev_active and _saves.get_active_id() is None:
            try:
                _saves.set_active(prev_active)
            except KeyError:
                pass
        return False, str(e)


@app.route("/new-league", methods=["POST"])
def new_league_post():
    from o27v2.league import seed_league, build_custom_config
    from o27v2.schedule import seed_schedule
    from o27v2.season_archive import set_active_league_meta, multi_season_status
    from flask import flash

    # Refuse to start if the multi-season runner is active. Both flows
    # call db.drop_all() / seed_league / seed_schedule on the same DB
    # without coordination — running them concurrently produces a race
    # where the runner's drop wipes teams between this flow's seed_league
    # and seed_schedule, surfacing as `FOREIGN KEY constraint failed` on
    # the games-table insert.
    status = multi_season_status()
    if status.get("running"):
        cur = status.get("current_season_index") or 0
        tgt = status.get("target_seasons") or 0
        flash(
            f"Multi-season test sim is running (season {cur}/{tgt}). "
            f"Wait for it to finish before creating a new league.",
            "error",
        )
        return redirect(url_for("new_league_get"))

    rng_seed = int(request.form.get("rng_seed", 42) or 42)
    mode     = (request.form.get("mode") or "preset").strip()

    # Two paths: a named preset (the JSON files in data/league_configs/)
    # or a custom config built from the form fields.
    if mode == "preset":
        config_id = request.form.get("config_id", "30teams")
        configs   = get_league_configs()
        if config_id not in configs:
            abort(400, f"Unknown config: {config_id}")
        custom_cfg  = None
        meta_cfg_id = config_id
    else:
        # Custom: build a config dict from the form. Validation lives in
        # build_custom_config; surface the message to the user instead of
        # showing a 400 page.
        try:
            dows = request.form.getlist("weekly_off_dows")
            custom_cfg = build_custom_config(
                team_count           = int(request.form.get("team_count", 30) or 30),
                leagues_count        = int(request.form.get("leagues_count", 2) or 2),
                divisions_per_league = int(request.form.get("divisions_per_league", 3) or 3),
                games_per_team       = int(request.form.get("games_per_team", 162) or 162),
                season_days          = int(request.form.get("season_days", 186) or 186),
                intra_division_weight = float(request.form.get("intra_division_weight", 0.46) or 0.46),
                inter_division_weight = float(request.form.get("inter_division_weight", 0.54) or 0.54),
                season_year          = int(request.form.get("season_year", 2026) or 2026),
                season_start_month   = int(request.form.get("season_start_month", 4) or 4),
                season_start_day     = int(request.form.get("season_start_day", 1) or 1),
                weekly_off_dows      = [int(d) for d in dows if d.strip().isdigit()],
                max_consecutive_game_days = int(request.form.get("max_consecutive_game_days", 20) or 20),
                target_stand_length       = int(request.form.get("target_stand_length", 3) or 3),
                level                = request.form.get("level", "MLB") or "MLB",
                label                = request.form.get("label") or None,
                gender               = request.form.get("gender", "male") or "male",
                name_region_preset   = request.form.get("name_region_preset") or None,
                style                = request.form.get("cf_style") or None,
                home_region          = request.form.get("cf_home_region") or None,
                park                 = request.form.get("cf_park") or None,
            )
        except (ValueError, TypeError) as e:
            flash(f"League configuration error: {e}", "error")
            return redirect(url_for("new_league_get"))
        meta_cfg_id = "custom"

    # Create a NEW save file and switch to it instead of wiping the active
    # league — old leagues stay on disk and remain reachable from /saves.
    from o27v2 import saves as _saves
    league_name = (request.form.get("league_name") or "").strip() \
        or f"Save {len(_saves.list_saves()) + 1}"
    ok, err = _create_and_seed_save(
        league_name, meta_cfg_id, rng_seed,
        config_id=(meta_cfg_id if custom_cfg is None else "custom"),
        config=custom_cfg,
    )
    if not ok:
        flash(f"Could not create the league: {err}", "error")
        return redirect(url_for("new_league_get"))

    # Postseason format — the per-save source of truth for whether this league
    # runs a playoff bracket or crowns its regular-season table winner. Stamped
    # into sim_meta so the choice sticks even for custom configs (whose dict
    # isn't reloadable by id at runtime). playoffs.postseason_disabled() reads
    # this key first, falling back to the config's `postseason` field.
    pf = (request.form.get("postseason_format") or "").strip().lower()
    if pf in ("bracket", "none"):
        db.execute(
            "INSERT OR REPLACE INTO sim_meta (key, value) VALUES "
            "('postseason_format', ?)", (pf,))

    # Power Play (optional rule) — opt-in at league creation via the checkbox
    # on new_league.html. Stamp it onto every team so sim.py can read the
    # per-league flag at game time. Applies to whichever config (preset or
    # custom) was just seeded; off by default leaves the column at 0.
    if request.form.get("power_play_enabled"):
        db.execute("UPDATE teams SET power_play_enabled = 1")

    # Cricket Batting Order (optional rule) — same opt-in shape as Power Play.
    # Stamp it onto every team so sim.py can read the per-league flag at game
    # time; off by default leaves the column at 0.
    if request.form.get("cricket_order_enabled"):
        db.execute("UPDATE teams SET cricket_order_enabled = 1")

    # Optional pre-season auction. Opt-in at league creation via the
    # checkbox on new_league.html; works for any preset or custom config
    # (the auction module is mode-agnostic — it reads teams off the DB).
    # If the picked config has no `auction:` block, we synthesize one so
    # apply_auction picks up its built-in defaults.
    if request.form.get("run_auction_on_start"):
        from o27v2 import auction as _auction
        from o27v2.league import get_config
        cfg_for_auction = custom_cfg if custom_cfg is not None else get_config(meta_cfg_id)
        if cfg_for_auction is not None:
            cfg_for_auction = dict(cfg_for_auction)
            cfg_for_auction.setdefault("auction", {"enabled": True})
            try:
                report = _auction.apply_auction(
                    cfg_for_auction, rng_seed=rng_seed, season=1,
                )
                if report.get("ok") is False:
                    flash(f"Pre-season auction skipped: {report.get('reason', 'unknown')}", "warning")
                else:
                    sold = sum(1 for r in (report.get("results") or []) if r.get("winner_team_id"))
                    flash(f"Pre-season auction complete: {sold} players sold across "
                          f"{len(report.get('results') or [])} lots.", "info")
            except Exception as e:
                app.logger.exception("pre-season auction failed: %s", e)
                flash(f"Pre-season auction failed: {e}", "error")

    # Optional college tier — 195 NCAA-style programs in their own pool,
    # alongside the pro league. The college sim co-runs on the pro clock
    # so the new graduating class clears through FA/auction each offseason.
    if request.form.get("seed_college_on_start"):
        from o27v2 import college_league as _cl
        # College gender: dedicated knob ("college_gender" on the form),
        # or fall back to the pro league's gender, or "mixed".
        college_gender = (request.form.get("college_gender")
                          or request.form.get("gender")
                          or "mixed")
        if college_gender == "same":
            college_gender = request.form.get("gender") or "mixed"
        try:
            summary = _cl.seed_college_league(season=2026, rng_seed=rng_seed,
                                               gender=college_gender)
            if summary["created_programs"] > 0:
                _cl.generate_schedule(season=2026)
                flash(f"College tier seeded: {summary['created_programs']} programs, "
                      f"{summary.get('created_players', 0)} players. "
                      f"View at /college.", "info")
            else:
                flash("College tier already exists for season 2026 — skipped.",
                      "info")
        except Exception as e:
            app.logger.exception("college tier seed failed: %s", e)
            flash(f"College tier seed failed: {e}", "error")

    # Surface a schedule-quality report so the user sees imbalance
    # warnings (uneven opponent counts, off-day spread, etc.) before
    # they get deep into a season and notice a lopsided play sample.
    try:
        from o27v2.schedule import verify_opponent_balance
        teams_rows = db.fetchall("SELECT id, division FROM teams")
        games_rows = db.fetchall("SELECT game_date, home_team_id, away_team_id FROM games")
        report = verify_opponent_balance(
            [dict(g) for g in games_rows],
            [dict(t) for t in teams_rows],
            custom_cfg,
        )
        msg = (f"League ready: {len(games_rows)} games · "
               f"{report['intra_avg']:.1f} games per intra-div opponent · "
               f"{report['inter_avg']:.1f} per inter-div · "
               f"off-days {report['off_day_min']}-{report['off_day_max']}/team.")
        flash(msg, "info")
        for w in report.get("warnings", []):
            flash(f"Schedule warning: {w}", "warning")
    except Exception as e:
        app.logger.exception("verify_opponent_balance failed: %s", e)

    # Warm the almanac cache in the background. A new save switches the DB
    # the almanac reads from, so the first /almanac request would otherwise
    # pay the full cold-load aggregation (seconds on a large league) before
    # anything renders. All DB writes above are done, so the warmed dataset
    # matches what the next request will read.
    try:
        import threading
        from o27.almanac.blueprint import warm_cache
        threading.Thread(target=warm_cache, name="almanac-warm",
                         daemon=True).start()
    except Exception as e:
        app.logger.exception("almanac cache warm failed to start: %s", e)

    return redirect(url_for("index"))


# ---------------------------------------------------------------------------
# Peer-universe builder. Lets the user author an interoperable world of
# several co-equal, fully-independent major leagues — each its own size,
# locale and playing style — and seed it. Saved as a first-class config
# preset so it works everywhere (dashboard, pre-sim history, etc.).
# ---------------------------------------------------------------------------

_BUILTIN_CONFIG_IDS = {
    "8teams", "12teams", "16teams", "24teams", "30teams", "36teams",
    "56teams_tiered", "international", "custom",
}


def _universe_style_options():
    from o27v2.league import style_profile_label
    keys = [
        "balanced", "mlb",
        # Talent styles — how the generated PLAYERS come out (see _STYLE_PROFILES).
        "sluggers", "pure_hitters", "on_base", "speedsters", "defenders",
        "power_arms", "finesse_arms", "five_tool", "polished",
        "hitting_rich", "pitching_rich",
        # Regional flavor profiles.
        "npb", "dominican", "european", "caribbean", "athletic",
    ]
    return [{"key": k, "label": style_profile_label(k)} for k in keys]


# Ordered attribute knobs for the custom-league builder, with a short plain
# hint of what each one pushes in the league's output. `group` splits the
# panel into Hitters / Pitchers; `key` matches the names _make_hitter /
# _make_pitcher read (see o27v2.league._CUSTOM_STYLE_ATTRS).
_CUSTOM_ATTR_META = [
    ("contact",            "Contact",  "hitter",  "batting average / contact"),
    ("power",              "Power",    "hitter",  "home runs & extra-base hits"),
    ("eye",                "Eye",      "hitter",  "walks / on-base"),
    ("speed",              "Speed",    "hitter",  "steals & triples"),
    ("baserunning",        "Baserun",  "hitter",  "extra bases taken"),
    ("run_aggressiveness", "Run agg",  "hitter",  "steal & advance attempts"),
    ("defense",            "Defense",  "hitter",  "fielding / runs saved"),
    ("arm",                "Arm",      "hitter",  "outfield arm / holding runners"),
    ("pitcher_skill",      "Stuff",    "pitcher", "velocity / strikeouts"),
    ("command",            "Command",  "pitcher", "fewer walks"),
    ("movement",           "Movement", "pitcher", "ground balls / HR suppression"),
    ("stamina",            "Stamina",  "pitcher", "innings / deep starts"),
]


def _universe_custom_meta():
    """Baseline/range context for the custom-style builder: the per-knob
    attribute metadata and the named presets' bias values, so the UI can
    show what neutral is and let users start from a known profile."""
    from o27v2.league import _STYLE_PROFILES, _CUSTOM_STYLE_MAX, style_profile_label
    hitter = [{"key": k, "label": lbl, "hint": h}
              for (k, lbl, g, h) in _CUSTOM_ATTR_META if g == "hitter"]
    pitcher = [{"key": k, "label": lbl, "hint": h}
               for (k, lbl, g, h) in _CUSTOM_ATTR_META if g == "pitcher"]
    preset_keys = [
        "mlb",
        "sluggers", "pure_hitters", "on_base", "speedsters", "defenders",
        "power_arms", "finesse_arms", "five_tool", "polished",
        "hitting_rich", "pitching_rich",
        "npb", "dominican", "european", "caribbean", "athletic",
    ]
    presets = [{"key": k,
                "label": style_profile_label(k),
                "biases": dict(_STYLE_PROFILES.get(k) or {})}
               for k in preset_keys]
    return {
        "hitter_attrs": hitter,
        "pitcher_attrs": pitcher,
        "style_presets": presets,
        "custom_style_max": _CUSTOM_STYLE_MAX,
        "attr_labels": {k: lbl for (k, lbl, _g, _h) in _CUSTOM_ATTR_META},
    }


def _universe_locale_options():
    from o27v2.league import get_name_regions, get_name_region_presets
    regions = [{"id": rid, "label": (meta.get("label") or rid), "group": "Region"}
               for rid, meta in sorted(get_name_regions().items())]
    presets = [{"id": pid, "label": (meta.get("label") or pid), "group": "Preset (blend)"}
               for pid, meta in get_name_region_presets().items()]
    return presets + regions


def _universe_region_only_options():
    """Pure regions (no presets) — the building blocks for a custom blend.
    Presets aren't valid INSIDE a blend; they're already blends."""
    from o27v2.league import get_name_regions
    return [{"id": rid, "label": (meta.get("label") or rid)}
            for rid, meta in sorted(get_name_regions().items())]


def _universe_park_options():
    # Park SOURCE menu: procedural geometry profiles + the realistic-but-varied
    # generator + real stadiums by tier, grouped for the dropdown. The chosen
    # token is routed by league._apply_park_source (profile key / "realistic" /
    # "real:<tier>").
    from o27v2.league import get_park_source_options
    return get_park_source_options()


@app.route("/universe/new", methods=["GET"])
def universe_new_get():
    return _serve("universe_new.html",
                  style_options=_universe_style_options(),
                  locale_options=_universe_locale_options(),
                  region_options=_universe_region_only_options(),
                  park_options=_universe_park_options(),
                  **_universe_custom_meta())


@app.route("/universe/new", methods=["POST"])
def universe_new_post():
    import os as _os, re as _re, json as _json
    from o27v2.league import build_universe_config, _CONFIGS_DIR, seed_league
    from o27v2.schedule import seed_schedule
    from o27v2.season_archive import set_active_league_meta, multi_season_status
    from flask import flash

    if multi_season_status().get("running"):
        flash("A multi-season run is in progress — wait for it to finish.", "error")
        return redirect(url_for("universe_new_get"))

    raw_id = (request.form.get("universe_id") or "").strip().lower()
    uid = _re.sub(r"[^a-z0-9_]", "", raw_id.replace("-", "_").replace(" ", "_"))
    if not uid:
        flash("Universe needs an id (letters, numbers, underscores).", "error")
        return redirect(url_for("universe_new_get"))
    if uid in _BUILTIN_CONFIG_IDS:
        flash(f"'{uid}' is a built-in config id — pick another.", "error")
        return redirect(url_for("universe_new_get"))

    names     = request.form.getlist("lg_name")
    teams     = request.form.getlist("lg_teams")
    divisions = request.form.getlist("lg_divisions")
    styles    = request.form.getlist("lg_style")
    customs   = request.form.getlist("lg_custom")
    locales   = request.form.getlist("lg_locale")
    parks     = request.form.getlist("lg_park")
    # Per-league Power Play opt-in. A <select> (Off/On) rather than a checkbox
    # so every league row submits exactly one value, keeping this list aligned
    # by index with lg_name/lg_teams/etc. (unchecked checkboxes don't submit and
    # would break the positional getlist correspondence).
    power_plays = request.form.getlist("lg_power_play")
    # Per-league Cricket Batting Order opt-in — a <select> (Off/On) for the
    # same positional-alignment reason as lg_power_play above.
    cricket_orders = request.form.getlist("lg_cricket_order")
    # Per-league team-form regime — a <select> (Default / Talent-pure / Standard
    # / High drama), same positional-alignment shape. Maps to the form_* columns.
    form_regimes = request.form.getlist("lg_form_regime")
    leagues = []
    for i, nm in enumerate(names):
        if not (nm or "").strip():
            continue
        style_val: object = (styles[i] if i < len(styles) else "") or ""
        # A "custom" style ships its per-attribute biases as a JSON blob in
        # the parallel lg_custom field; pass the parsed dict through.
        if style_val == "custom":
            raw = customs[i] if i < len(customs) else ""
            try:
                style_val = _json.loads(raw) if raw else {}
            except ValueError:
                flash(f"League '{nm.strip()}': custom style biases were malformed.", "error")
                return redirect(url_for("universe_new_get"))
        # `lg_locale` can be a single preset/region id OR a JSON-encoded
        # {region: weight} blend (the UI's "blend mode" packs the weights
        # this way). Try to parse as JSON dict first; fall back to string.
        loc_raw = (locales[i] if i < len(locales) else "") or ""
        loc_val: object = loc_raw
        if loc_raw.startswith("{"):
            try:
                parsed = _json.loads(loc_raw)
            except ValueError:
                flash(f"League '{nm.strip()}': locale blend was malformed.", "error")
                return redirect(url_for("universe_new_get"))
            if isinstance(parsed, dict):
                loc_val = parsed
        leagues.append({
            "name":      nm.strip(),
            "teams":     int(teams[i]) if i < len(teams) and teams[i] else 0,
            "divisions": int(divisions[i]) if i < len(divisions) and divisions[i] else 1,
            "style":     style_val,
            "locale":    loc_val,
            "park":      (parks[i] if i < len(parks) else "") or "",
            "power_play_enabled": (i < len(power_plays) and power_plays[i] == "1"),
            "cricket_order_enabled": (i < len(cricket_orders) and cricket_orders[i] == "1"),
            "form_regime": (form_regimes[i] if i < len(form_regimes) else "default"),
        })

    try:
        cfg = build_universe_config(
            universe_id=uid,
            label=(request.form.get("label") or None),
            leagues=leagues,
            games_per_team=int(request.form.get("games_per_team", 60) or 60),
            season_days=int(request.form.get("season_days", 150) or 150),
            season_year=int(request.form.get("season_year", 2026) or 2026),
            gender=(request.form.get("gender", "male") or "male"),
            postseason=((request.form.get("postseason_format") or "none").strip().lower()),
        )
    except (ValueError, TypeError) as e:
        flash(f"Universe configuration error: {e}", "error")
        return redirect(url_for("universe_new_get"))

    # Persist as a first-class preset so it's reusable everywhere.
    path = _os.path.join(_CONFIGS_DIR, f"{uid}.json")
    try:
        with open(path, "w", encoding="utf-8") as fh:
            _json.dump(cfg, fh, indent=2)
    except OSError as e:
        flash(f"Could not save universe config: {e}", "error")
        return redirect(url_for("universe_new_get"))

    # Create a new save and seed the universe (mirrors /new-league).
    rng_seed = int(request.form.get("rng_seed", 42) or 42)
    save_name = (request.form.get("league_name") or "").strip() or (cfg["label"])
    ok, err = _create_and_seed_save(
        save_name, uid, rng_seed, config_id=uid, config=None,
    )
    if not ok:
        flash(f"Could not build the universe: {err}", "error")
        return redirect(url_for("universe_new_get"))
    # Postseason format — stamp the per-save override so the choice sticks
    # (mirrors /new-league). The written config also carries `postseason`, but
    # this keeps the source of truth uniform across every creation path.
    upf = (request.form.get("postseason_format") or "none").strip().lower()
    if upf in ("bracket", "none"):
        db.execute(
            "INSERT OR REPLACE INTO sim_meta (key, value) VALUES "
            "('postseason_format', ?)", (upf,))
    # Power Play (per-league) — stamp only the teams of leagues that opted in.
    # teams.league holds the league NAME verbatim (build_universe_config keeps
    # it unchanged), so the name match is exact.
    for lg in leagues:
        if lg.get("power_play_enabled"):
            db.execute("UPDATE teams SET power_play_enabled = 1 WHERE league = ?",
                       (lg["name"],))
        if lg.get("cricket_order_enabled"):
            db.execute("UPDATE teams SET cricket_order_enabled = 1 WHERE league = ?",
                       (lg["name"],))
        # Team-form regime — stamp the chosen band onto every team in the league
        # (skip "default" so those teams keep NULLs → global engine config).
        _fr = lg.get("form_regime") or "default"
        if _fr != "default":
            from o27v2.league import resolve_form_regime
            _fv = resolve_form_regime(_fr)
            db.execute("UPDATE teams SET form_sigma = ?, form_min = ?, form_max = ? "
                       "WHERE league = ?",
                       (_fv["form_sigma"], _fv["form_min"], _fv["form_max"], lg["name"]))
    flash(f"Built universe '{cfg['label']}' — {len(leagues)} leagues, "
          f"{cfg['team_count']} teams.", "info")
    return redirect(url_for("index"))


@app.route("/league/edit", methods=["GET"])
def league_edit_get():
    """Rename leagues and divisions. Lists the distinct league/division
    names currently on the teams table, each editable in place."""
    leagues = [r["league"] for r in db.fetchall(
        "SELECT DISTINCT league FROM teams ORDER BY league")]
    div_rows = db.fetchall(
        "SELECT division, league, COUNT(*) AS n FROM teams "
        "GROUP BY division, league ORDER BY league, division")
    # Current Power Play state per league (a league is "on" if its teams carry
    # the flag). Lets the user see and flip the optional rule for an existing
    # league without recreating it.
    pp_by_league = {
        r["league"]: bool(r["pp"]) for r in db.fetchall(
            "SELECT league, MAX(power_play_enabled) AS pp FROM teams GROUP BY league")
    }
    # Same, for the Cricket Batting Order optional rule.
    co_by_league = {
        r["league"]: bool(r["co"]) for r in db.fetchall(
            "SELECT league, MAX(cricket_order_enabled) AS co FROM teams GROUP BY league")
    }
    # Team-form regime per league (reverse-mapped from the form_* columns), plus
    # the (key, label) options for the dropdown.
    from o27v2.league import form_regime_key, FORM_REGIME_LABELS
    form_by_league = {
        r["league"]: form_regime_key(r["form_sigma"], r["form_min"], r["form_max"])
        for r in db.fetchall(
            "SELECT league, form_sigma, form_min, form_max FROM teams GROUP BY league")
    }
    form_regime_options = list(FORM_REGIME_LABELS.items())
    return _serve("league_edit.html", leagues=leagues, divisions=div_rows,
                  pp_by_league=pp_by_league, co_by_league=co_by_league,
                  form_by_league=form_by_league,
                  form_regime_options=form_regime_options)


@app.route("/league/edit", methods=["POST"])
def league_edit_post():
    from flask import flash

    league_old = request.form.getlist("league_old")
    league_new = request.form.getlist("league_new")
    league_pp  = request.form.getlist("league_pp")   # "1"/"0" per league, aligned
    league_co  = request.form.getlist("league_co")   # cricket order, same shape
    league_fr  = request.form.getlist("league_form_regime")  # regime key, same shape
    div_old    = request.form.getlist("division_old")
    div_new    = request.form.getlist("division_new")

    renamed_lg = 0
    pp_changed = 0
    for i, old in enumerate(league_old):
        new = (league_new[i] if i < len(league_new) else "") or ""
        new = new.strip()
        # Resolve the league's name after any rename, so the optional-rule
        # updates below target the right rows.
        name = old
        if new and new != old:
            db.execute("UPDATE teams SET league = ? WHERE league = ?", (new, old))
            renamed_lg += 1
            name = new
        # Power Play toggle (always submitted as 0/1 by the select).
        if i < len(league_pp):
            want = 1 if league_pp[i] == "1" else 0
            cur = db.fetchone(
                "SELECT MAX(power_play_enabled) AS p FROM teams WHERE league = ?", (name,))
            if cur is not None and int(cur["p"] or 0) != want:
                db.execute("UPDATE teams SET power_play_enabled = ? WHERE league = ?",
                           (want, name))
                pp_changed += 1
        # Cricket Batting Order toggle (always submitted as 0/1 by the select).
        if i < len(league_co):
            want = 1 if league_co[i] == "1" else 0
            cur = db.fetchone(
                "SELECT MAX(cricket_order_enabled) AS c FROM teams WHERE league = ?", (name,))
            if cur is not None and int(cur["c"] or 0) != want:
                db.execute("UPDATE teams SET cricket_order_enabled = ? WHERE league = ?",
                           (want, name))
        # Team-form regime (always submitted as a regime key by the select).
        if i < len(league_fr):
            from o27v2.league import resolve_form_regime
            _fv = resolve_form_regime(league_fr[i])
            db.execute("UPDATE teams SET form_sigma = ?, form_min = ?, form_max = ? "
                       "WHERE league = ?",
                       (_fv["form_sigma"], _fv["form_min"], _fv["form_max"], name))

    renamed_div = 0
    for old, new in zip(div_old, div_new):
        new = (new or "").strip()
        if new and new != old:
            db.execute("UPDATE teams SET division = ? WHERE division = ?", (new, old))
            renamed_div += 1

    bits = []
    if renamed_lg:  bits.append(f"renamed {renamed_lg} league(s)")
    if renamed_div: bits.append(f"renamed {renamed_div} division(s)")
    if pp_changed:  bits.append(f"changed Power Play on {pp_changed} league(s)")
    flash(("Saved: " + ", ".join(bits) + ".") if bits else "No changes made.", "info")
    return redirect(url_for("league_edit_get"))


# ---------------------------------------------------------------------------
# Save slots (multiple concurrent leagues)
# ---------------------------------------------------------------------------

def _saves_runner_busy() -> str | None:
    """Return a user-facing message if the multi-season runner is active, in
    which case switching/deleting the active DB out from under it is unsafe."""
    from o27v2.season_archive import multi_season_status
    status = multi_season_status()
    if status.get("running"):
        cur = status.get("current_season_index") or 0
        tgt = status.get("target_seasons") or 0
        return (f"Multi-season test sim is running (season {cur}/{tgt}). "
                f"Wait for it to finish before changing the active league.")
    return None


@app.route("/saves", methods=["GET"])
def saves_index():
    from o27v2 import saves as _saves
    rows = _saves.list_saves()
    active_id = _saves.get_active_id()
    return _serve("saves.html", saves=rows, active_id=active_id,
                  league_configs=_config_options())


def _saves_back():
    """Where a save action returns to: the start screen when it was done
    there (the form carries next=start), otherwise the Saves page."""
    if request.values.get("next") == "start":
        return redirect(url_for("start_screen", panel="load"))
    return redirect(url_for("saves_index"))


@app.route("/saves/<save_id>/activate", methods=["POST"])
def saves_activate(save_id):
    from flask import flash
    from o27v2 import saves as _saves
    busy = _saves_runner_busy()
    if busy:
        flash(busy, "error")
        return _saves_back()
    try:
        _saves.set_active(save_id)
    except KeyError:
        flash("That save no longer exists.", "error")
        return _saves_back()
    db.init_db()           # idempotent: ensure schema/WAL on the now-active file
    resync_sim_clock()
    s = _saves.get_active_save()
    if request.form.get("next") == "start":
        return redirect(url_for("index"))
    flash(f"Switched to “{s['name']}”." if s else "League switched.", "info")
    return _saves_back()


@app.route("/saves/<save_id>/rename", methods=["POST"])
def saves_rename(save_id):
    from flask import flash
    from o27v2 import saves as _saves
    new_name = (request.form.get("name") or "").strip()
    if not new_name:
        flash("Name cannot be empty.", "error")
        return _saves_back()
    try:
        _saves.rename_save(save_id, new_name)
        flash("League renamed.", "info")
    except KeyError:
        flash("That save no longer exists.", "error")
    return _saves_back()


@app.route("/saves/<save_id>/delete", methods=["POST"])
def saves_delete(save_id):
    from flask import flash
    from o27v2 import saves as _saves
    if not request.form.get("confirm"):
        flash("Delete not confirmed.", "error")
        return _saves_back()
    busy = _saves_runner_busy()
    if busy:
        flash(busy, "error")
        return _saves_back()
    was_active = (_saves.get_active_id() == save_id)
    try:
        _saves.delete_save(save_id)
    except KeyError:
        flash("That save no longer exists.", "error")
        return _saves_back()
    except ValueError as e:
        flash(str(e), "error")
        return _saves_back()
    if _saves.get_active_id() is None:
        # That was the last save. Nothing is loaded now, so the start screen
        # is the only place left to go.
        return redirect(url_for("start_screen"))
    if was_active:
        db.init_db()
        resync_sim_clock()
    flash("League deleted.", "info")
    return _saves_back()


@app.route("/saves/<save_id>/export", methods=["GET"])
def saves_export(save_id):
    import tempfile
    from flask import flash, send_file, after_this_request
    from o27v2 import saves as _saves
    s = next((x for x in _saves.list_saves() if x["id"] == save_id), None)
    if not s:
        flash("That save no longer exists.", "error")
        return _saves_back()
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    _saves.snapshot_to(save_id, tmp)

    @after_this_request
    def _cleanup(response):
        try:
            os.remove(tmp)
        except OSError:
            pass
        return response

    return send_file(tmp, as_attachment=True,
                     download_name=f"{_saves.slug(s['name'])}.o27save.db",
                     mimetype="application/x-sqlite3")


@app.route("/saves/import", methods=["POST"])
def saves_import():
    import tempfile
    from flask import flash
    from o27v2 import saves as _saves
    f = request.files.get("file")
    if not f or not f.filename:
        flash("No file uploaded.", "error")
        return _saves_back()
    name = (request.form.get("name") or "").strip() \
        or os.path.splitext(os.path.basename(f.filename))[0] or "Imported league"
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        f.save(tmp)
        if not _saves.is_valid_save_db(tmp):
            flash("That file is not a valid O27 league save.", "error")
            return _saves_back()
        _saves.register_existing_file(tmp, name)
        flash(f"Imported “{name}”. " + (
            "It is in your saved games." if request.form.get("next") == "start"
            else "Activate it from the list to play."), "info")
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    return _saves_back()


# ---------------------------------------------------------------------------
# Start screen: continue, new game, load game
# ---------------------------------------------------------------------------

# Background pictures for the start screen, in o27v2/web/static/si/start/.
# Each visit shows one of the ballpark pictures at random; ?art=<name> shows
# a particular one (including the two kept out of the rotation).
_START_ROTATION = ["dusk-skyline", "grandstand", "night-aerial", "vaughn-street",
                   "green-aerial", "day-aerial", "seaside-park", "green-roof-park"]
_START_ART = _START_ROTATION + ["future-park", "city-street"]
# The picture shown while a new league is being built.
_BUSY_ART = "future-park"

# Which group a league setup is listed under on the New game panel.
_SETUP_WORLDS = {"international", "o27_global", "world_pool", "56teams_tiered"}


def _setup_rows() -> list[dict]:
    """Every league setup as a row for the New game list: a name, one line
    saying what it is, and its size. Grouped the way a player would look for
    them, with the plain leagues first."""
    groups = {"Leagues": [], "Regional leagues": [], "Worlds": [], "Other": []}
    for cid, cfg in get_league_configs().items():
        label = (cfg.get("label") or cid).strip()
        name, note = label, ""
        if "(" in label and label.endswith(")"):
            name, note = label[:label.index("(")].strip(), label[label.index("(") + 1:-1].strip()
        if " — " in name:
            # "30-Team League — Real MLB Ballparks": the second half is part
            # of what it is called, or two rows read the same.
            head, tail = [x.strip() for x in name.split(" — ", 1)]
            if len(tail) <= 20:
                name = f"{head}, {tail[0].lower()}{tail[1:]}"
            else:
                name, note = head, tail
        if note and " " not in note:
            # A one-word tag such as Standard or Expanded says nothing the
            # team count does not; the size line reads better alone.
            note = ""
        if note:
            note = note[0].upper() + note[1:]
        teams = cfg.get("team_count")
        games = cfg.get("games_per_team")
        lg = cfg.get("leagues")
        n_leagues = len(lg) if isinstance(lg, (list, tuple, dict)) else lg
        facts = []
        if teams:
            facts.append(f"{teams} teams")
        if isinstance(n_leagues, int) and n_leagues > 1:
            facts.append(f"{n_leagues} leagues")
        if games:
            facts.append(f"{games} games each")
        # The labelled facts shown beside the list for the selected setup.
        detail = []
        if teams:
            detail.append(("Teams", str(teams)))
        if isinstance(n_leagues, int) and n_leagues:
            detail.append(("Leagues", str(n_leagues)))
        if cfg.get("divisions_per_league") and cfg.get("teams_per_division"):
            detail.append(("Divisions", f"{cfg['divisions_per_league']} per league, "
                                        f"{cfg['teams_per_division']} teams each"))
        if games:
            detail.append(("Schedule", f"{games} games per team"))
        if cfg.get("season_days"):
            detail.append(("Season length", f"{cfg['season_days']} days"))
        try:
            opening = _dt.date(int(cfg.get("season_year") or 2026),
                               int(cfg.get("season_start_month") or 4),
                               int(cfg.get("season_start_day") or 1))
            detail.append(("Opening day", f"{opening.strftime('%B')} {opening.day}, {opening.year}"))
        except (TypeError, ValueError):
            pass
        if cfg.get("schedule_mode") == "tiered":
            detail.append(("Format", "Tiers with promotion and relegation"))
        detail.append(("Postseason", "None, the table decides it"
                       if (cfg.get("postseason") or "") == "none" else "Playoff bracket"))
        row = {"id": cid, "name": name, "note": note, "facts": ", ".join(facts),
               "teams": teams or 0, "detail": detail}
        if cid == "tu" or cid == "custom":
            groups["Other"].append(row)
        elif cid.startswith("region_"):
            groups["Regional leagues"].append(row)
        elif cid in _SETUP_WORLDS or (isinstance(n_leagues, int) and n_leagues > 2):
            groups["Worlds"].append(row)
        else:
            groups["Leagues"].append(row)
    out = []
    for title, rows in groups.items():
        if rows:
            rows.sort(key=lambda r: (r["teams"], r["name"]))
            out.append({"title": title, "rows": rows})
    return out


@app.route("/start")
def start_screen():
    """The first thing the game shows: continue the last game, start a new
    one from a list of setups, or load, rename, export and delete saves.
    Stands outside the league pages, so it works with no game loaded."""
    from o27v2 import saves as _saves
    active_id = _saves.get_active_id()
    configs = get_league_configs()
    rows = []
    for sv in _saves.list_saves():
        cfg = configs.get(sv.get("config_id") or "")
        setup = (cfg or {}).get("label") or (
            "Custom league" if sv.get("config_id") == "custom" else (sv.get("config_id") or ""))
        if "(" in setup:
            setup = setup[:setup.index("(")].strip()
        rows.append({**sv, **_saves.save_summary(sv["id"]), "setup": setup,
                     "active": sv["id"] == active_id})
    rows = ([r for r in rows if r["active"]] +
            sorted([r for r in rows if not r["active"]],
                   key=lambda r: r.get("last_played_at") or "", reverse=True))
    current = next((r for r in rows if r["active"]), None)
    art = request.args.get("art")
    if art not in _START_ART:
        import random as _random
        art = _random.choice(_START_ROTATION)
    panel = request.args.get("panel")
    if panel not in ("new", "load", "file", "credits"):
        panel = ""
    return render_template(
        "start.html", saves=rows, current=current, setups=_setup_rows(),
        art=art, panel=panel, next_name=f"Save {len(rows) + 1}",
        saves_folder=_saves.saves_dir(),
        busy_art=_BUSY_ART,
        legacy_league=(current is None and not _no_active_save()),
    )


@app.route("/start/new", methods=["POST"])
def start_new_game():
    """Start a new game from the start screen: one setup from the list, a
    name, and optionally some seasons of history played first. Always makes a
    new save; no existing game is touched."""
    from o27v2 import saves as _saves
    back = redirect(url_for("start_screen", panel="new"))
    busy = _saves_runner_busy()
    if busy:
        flash(busy, "error")
        return back
    config_id = (request.form.get("config_id") or "30teams").strip()
    if config_id not in get_league_configs():
        flash("Pick a league setup from the list.", "error")
        return back
    try:
        rng_seed = int(request.form.get("rng_seed") or 42)
        history = max(0, min(20, int(request.form.get("history") or 0)))
    except ValueError:
        flash("The seed and the seasons of history have to be whole numbers.", "error")
        return back
    name = (request.form.get("name") or "").strip() \
        or f"Save {len(_saves.list_saves()) + 1}"

    if history:
        # Seasons of history are played by the background history builder,
        # which seeds the league itself, so hand it an empty new save and
        # show its progress on the Seasons page.
        from o27v2.season_archive import start_history, history_status
        if history_status().get("running"):
            flash("A history build is already running. Wait for it to finish.", "error")
            return back
        prev_active = _saves.get_active_id()
        new_id = _saves.new_save(name, config_id, rng_seed)
        try:
            db.init_db()
            started, msg = start_history(history, base_seed=rng_seed,
                                         config_id=config_id, detail="lite")
        except Exception as e:
            app.logger.exception("history start failed for save %s: %s", new_id, e)
            started, msg = False, str(e)
        if not started:
            _saves.delete_save(new_id)
            if prev_active and _saves.get_active_id() != prev_active:
                try:
                    _saves.set_active(prev_active)
                except KeyError:
                    pass
            flash(f"Could not start the game: {msg}", "error")
            return back
        return redirect(url_for("seasons_index"))

    ok, err = _create_and_seed_save(name, config_id, rng_seed,
                                    config_id=config_id, config=None)
    if not ok:
        flash(f"Could not start the game: {err}", "error")
        return back
    resync_sim_clock()
    return redirect(url_for("index"))


# ---------------------------------------------------------------------------
# API endpoints
# ---------------------------------------------------------------------------

@app.route("/api/sim", methods=["POST"])
def api_sim():
    data      = request.get_json(silent=True) or {}
    n         = int(data.get("n", 5))
    n         = max(1, min(n, 50))
    seed_base = data.get("seed_base")
    results   = simulate_next_n(n, seed_base=seed_base)
    resync_sim_clock()
    invalidate_linear_weights()
    return jsonify({"simulated": len(results), "results": results})


@app.route("/api/sim/today", methods=["POST"])
def api_sim_today():
    if is_season_complete():
        return jsonify(_sim_response(None, None, []))
    current = get_current_sim_date()
    results = simulate_date(current)
    # Only advance the clock if every game on `current` actually played.
    # Otherwise we'd desync: schedule shows unplayed games on a past day
    # and the user has no obvious way to retry them.
    if not _had_errors(results):
        next_day = (_dt.date.fromisoformat(current) + _dt.timedelta(days=1)).isoformat()
        advance_sim_clock(_clamp_to_last(next_day))
        # Also catch the clock up to reality. If a previous bulk sim
        # request was dropped by the proxy / mobile Safari but the Flask
        # thread kept running, games may have been played far past the
        # clock — resync jumps the clock forward to the earliest
        # un-played day so the standings match the date again.
        resync_sim_clock()
    invalidate_linear_weights()
    return jsonify(_sim_response(current, current, results))


# Bulk-sim chunk budget. Each /api/sim/{week,month,all-star,season} call
# bails out of simulate_through after this many seconds and returns
# `done=False` so the JS can immediately POST the same endpoint again.
# Keeps each round-trip well under both the Fly proxy idle window and
# mobile Safari's fetch timeout (the original "Load failed" symptom).
_BULK_SIM_MAX_SECONDS = 4.5


def _run_bulk_sim_chunk(current: str, target: str) -> tuple[list, bool]:
    """Sim toward `target` for up to _BULK_SIM_MAX_SECONDS, then advance the
    clock to reflect actual progress. Returns (results, done) where
    `done=True` means no unplayed games <= target remain."""
    results = simulate_through(target, max_seconds=_BULK_SIM_MAX_SECONDS)
    if _had_errors(results):
        resync_sim_clock()
        # Errors stop the loop on the JS side regardless of done flag.
        return results, True
    earliest = get_earliest_unplayed_date()
    done = earliest is None or earliest > target
    if done:
        next_day = (_dt.date.fromisoformat(target) + _dt.timedelta(days=1)).isoformat()
        advance_sim_clock(_clamp_to_last(next_day))
    else:
        # Partial chunk: advance the clock to the next unplayed day so the
        # dashboard badge updates between chunks. `earliest` is the next
        # unplayed day's date (= the day the user is "currently on").
        advance_sim_clock(earliest)
    return results, done


@app.route("/api/sim/week", methods=["POST"])
def api_sim_week():
    if is_season_complete():
        return jsonify(_sim_response(None, None, []))
    current = get_current_sim_date()
    target  = (_dt.date.fromisoformat(current) + _dt.timedelta(days=6)).isoformat()
    results, done = _run_bulk_sim_chunk(current, target)
    invalidate_linear_weights()
    return jsonify(_sim_response(current, target, results, done=done))


@app.route("/api/sim/month", methods=["POST"])
def api_sim_month():
    if is_season_complete():
        return jsonify(_sim_response(None, None, []))
    current = get_current_sim_date()
    target  = _end_of_month(_dt.date.fromisoformat(current)).isoformat()
    results, done = _run_bulk_sim_chunk(current, target)
    invalidate_linear_weights()
    return jsonify(_sim_response(current, target, results, done=done))


@app.route("/api/sim/all-star", methods=["POST"])
def api_sim_all_star():
    if is_season_complete():
        return jsonify(_sim_response(None, None, []))
    current = get_current_sim_date()
    target  = get_all_star_date()
    if target is None or current > target:
        return jsonify(_sim_response(current, target, []))
    results, done = _run_bulk_sim_chunk(current, target)
    invalidate_linear_weights()
    return jsonify(_sim_response(current, target, results, done=done))


@app.route("/api/sim/season", methods=["POST"])
def api_sim_season():
    from o27v2.season_archive import archive_current_season
    if is_season_complete():
        # Already complete — archive if we haven't snapshotted this season yet.
        sid = archive_current_season(run_invariants=True)
        resp = _sim_response(None, None, [])
        resp["archived_season_id"] = sid
        return jsonify(resp)
    current = get_current_sim_date()
    target  = get_last_scheduled_date()

    # Sim one chunk's worth toward the schedule's current end. The JS
    # loops until done — each call also re-targets `get_last_scheduled_date`,
    # which grows as playoff initiation + post-game series scheduling
    # add games dated after the regular-season finale.
    if target is None:
        return jsonify(_sim_response(current, None, [], done=True))
    results = simulate_through(target, max_seconds=_BULK_SIM_MAX_SECONDS)

    # Done = the season is fully complete (regular + all playoff rounds).
    # Note: at the end of a chunk, the schedule may have grown (a series
    # advanced and added a game). We always loop again until is_season_complete.
    archived_id = None
    if _had_errors(results):
        resync_sim_clock()
        done = True  # stop the JS loop on errors
    else:
        earliest = get_earliest_unplayed_date()
        if earliest is not None:
            advance_sim_clock(earliest)
            done = False
        else:
            final_last = get_last_scheduled_date() or target
            next_day = (_dt.date.fromisoformat(final_last) + _dt.timedelta(days=1)).isoformat()
            advance_sim_clock(next_day)
            done = is_season_complete()
            if done:
                try:
                    archived_id = archive_current_season(run_invariants=True)
                except Exception as e:
                    archived_id = None
                    app.logger.exception("auto-archive after /api/sim/season failed: %s", e)
    invalidate_linear_weights()
    resp = _sim_response(current, target, results, done=done)
    resp["archived_season_id"] = archived_id
    return jsonify(resp)


# ---------------------------------------------------------------------------
# Task #62: season lifecycle (reset + multi-season + history)
# ---------------------------------------------------------------------------

@app.route("/api/sim/multi-season", methods=["POST"])
def api_sim_multi_season():
    """Start an N-season run in the background. Returns 202; the dashboard
    polls /api/sim/multi-season/status for progress (current season number,
    games simmed) and redirects to /seasons when the run completes."""
    from o27v2.season_archive import start_multi_season
    data = request.get_json(silent=True) or {}
    n         = int(data.get("n", 3))
    base_seed = int(data.get("seed", 42))
    config_id = (data.get("config_id") or "30teams").strip()
    # "detail" mirrors the per-game sim flag. Accept the friendly "fast"
    # checkbox (boolean) as well as an explicit "lite"/"full" string.
    if "fast" in data:
        detail = "lite" if data.get("fast") else "full"
    else:
        detail = "lite" if (data.get("detail") or "lite") == "lite" else "full"
    if config_id not in get_league_configs():
        return jsonify({"ok": False, "error": f"unknown config: {config_id}"}), 400
    started, msg = start_multi_season(n, base_seed=base_seed, config_id=config_id,
                                      detail=detail)
    return jsonify({"ok": started, "message": msg}), (202 if started else 409)


@app.route("/api/sim/multi-season/status")
def api_sim_multi_season_status():
    from o27v2.season_archive import multi_season_status
    return jsonify(multi_season_status())


@app.route("/api/history/presim", methods=["POST"])
def api_history_presim():
    """Start a carry-forward pre-sim history run in the background. Builds a
    fresh league and plays N consecutive seasons with the same franchises,
    aging rosters between seasons. The /seasons page polls
    /api/history/presim/status for progress."""
    from o27v2.season_archive import start_history
    data = request.get_json(silent=True) or {}
    n         = int(data.get("n", 5))
    base_seed = int(data.get("seed", 42))
    config_id = (data.get("config_id") or "30teams").strip()
    if "fast" in data:
        detail = "lite" if data.get("fast") else "full"
    else:
        detail = "lite" if (data.get("detail") or "lite") == "lite" else "full"
    if config_id not in get_league_configs():
        return jsonify({"ok": False, "error": f"unknown config: {config_id}"}), 400
    started, msg = start_history(n, base_seed=base_seed, config_id=config_id,
                                 detail=detail)
    return jsonify({"ok": started, "message": msg}), (202 if started else 409)


@app.route("/api/history/presim/status")
def api_history_presim_status():
    from o27v2.season_archive import history_status
    return jsonify(history_status())


@app.route("/api/season/promote-relegate", methods=["POST"])
def api_season_promote_relegate():
    """Run the tiered-config promotion/relegation pass.

    Body (all optional):
      {
        "dry_run":   bool,   # default false — apply DB updates if false
        "rng_seed":  int,    # seeds the playoff Bernoulli draw
      }

    Returns the structured report produced by
    `o27v2.promotion.apply_promotion_relegation`. 400s if the active
    league config isn't tiered.
    """
    from o27v2 import promotion
    cfg = _active_config()
    if not cfg or cfg.get("schedule_mode") != "tiered":
        return jsonify({
            "ok": False,
            "error": "Active league config is not tiered. Pick a "
                     "promotion/relegation config from /new-league first.",
        }), 400

    data = request.get_json(silent=True) or {}
    dry_run = bool(data.get("dry_run", False))
    rng_seed = int(data.get("rng_seed") or 0)

    try:
        report = promotion.apply_promotion_relegation(
            cfg, rng_seed=rng_seed, dry_run=dry_run,
        )
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    return jsonify({"ok": True, "report": report})


@app.route("/api/season/archive", methods=["POST"])
def api_season_archive():
    """Snapshot the current DB into the seasons history (no reset)."""
    from o27v2.season_archive import archive_current_season
    sid = archive_current_season(run_invariants=True)
    if sid is None:
        return jsonify({"ok": False, "message": "Nothing to archive (no played games)."}), 400
    return jsonify({"ok": True, "season_id": sid})


@app.route("/api/season/<int:season_id>", methods=["DELETE"])
def api_season_delete(season_id: int):
    """Delete a single archived season + its standings/leaders rows.

    If the season being deleted is the one marked as the current league's
    archive (`current_season_archived_id` in sim_meta), clear that marker
    so a fresh archive can be written for the live league.
    """
    row = db.fetchone("SELECT id FROM seasons WHERE id = ?", (season_id,))
    if not row:
        return jsonify({"ok": False, "error": "not found"}), 404
    db.execute("DELETE FROM season_standings        WHERE season_id = ?", (season_id,))
    db.execute("DELETE FROM season_batting_leaders  WHERE season_id = ?", (season_id,))
    db.execute("DELETE FROM season_pitching_leaders WHERE season_id = ?", (season_id,))
    db.execute("DELETE FROM seasons                 WHERE id = ?",        (season_id,))
    marker = db.fetchone(
        "SELECT value FROM sim_meta WHERE key = 'current_season_archived_id'"
    )
    if marker and str(marker.get("value")) == str(season_id):
        db.execute("DELETE FROM sim_meta WHERE key = 'current_season_archived_id'")
    return jsonify({"ok": True, "deleted_id": season_id})


@app.route("/api/seasons/clear", methods=["POST"])
def api_seasons_clear():
    """Delete every archived season. Used when starting fresh."""
    db.execute("DELETE FROM season_standings")
    db.execute("DELETE FROM season_batting_leaders")
    db.execute("DELETE FROM season_pitching_leaders")
    db.execute("DELETE FROM seasons")
    db.execute("DELETE FROM sim_meta WHERE key = 'current_season_archived_id'")
    return jsonify({"ok": True})


@app.route("/api/season/advance", methods=["POST"])
def api_season_advance():
    """Advance to the next season — preserves rosters / team identities,
    ages every player +1, runs the development pass (per-attribute
    growth/decline driven by age + org_strength), rolls new org_strength
    for each team via the bond-market formula, resets W-L, wipes the
    games + playoff_series tables, and re-generates the schedule for
    the new year. This is the dynasty-mode rollover.

    Body: {rng_seed: int (optional — defaults to a per-season hash)}

    Returns a summary including the org_strength deltas (so the UI can
    show "your org climbed from 64 to 71 after the championship run")
    and per-team development counts.
    """
    from o27v2.season_archive import (multi_season_status,
                                       archive_current_season,
                                       set_active_league_meta)
    from o27v2.development import run_offseason
    from o27v2.schedule import seed_schedule
    from o27v2.playoffs import champion as _champion, playoffs_initiated

    status = multi_season_status()
    if status.get("running"):
        return jsonify({"ok": False, "error": "multi-season runner is active"}), 409

    # Allow advance only after playoffs have crowned a champion.
    ch = _champion()
    if ch is None:
        return jsonify({"ok": False,
                        "error": "no champion yet — finish the playoffs first"}), 400

    data = request.get_json(silent=True) or {}
    rng_seed = data.get("rng_seed")

    # Read the current season number off sim_meta; bump it.
    cur_row = db.fetchone(
        "SELECT value FROM sim_meta WHERE key = 'season_number'")
    season_no = int((cur_row or {}).get("value") or 1)
    next_season = season_no + 1

    # Optionally archive the just-completed season.
    archived_id = None
    try:
        archived_id = archive_current_season(run_invariants=False)
    except Exception:
        pass

    # Run the off-season development + org-strength roll.
    summary = run_offseason(season=season_no, rng_seed=rng_seed or season_no * 17)

    # Youth league: run the season's tournament (group stage + knockout)
    # FIRST so the prospects play their tournament with this year's
    # rosters; THEN run aging + graduation. If the tournament was
    # already run mid-season via the manual button, run_youth_tournament
    # is a no-op.
    youth_tournament_summary = None
    youth_summary = None
    try:
        from o27v2 import youth
        youth_tournament_summary = youth.run_youth_tournament(
            rng_seed=(rng_seed or season_no * 17),
        )
        # Frontier Cup (16 emerging nations) runs alongside the World Cup,
        # before aging, so its prospects also play with this year's rosters.
        youth.run_frontier_cup(rng_seed=(rng_seed or season_no * 17))
        youth_summary = youth.advance_youth_year(
            rng_seed=(rng_seed or season_no * 17),
            new_season_year=next_season,
        )
        # Pro World Cup runs against the pro pool AS IT STANDS at season
        # end (after the regular season but before off-season aging /
        # development / waivers move players around). Auto-rolled
        # rosters; the /pro-worldcup page exposes a reset + manual
        # roster editor for the user to re-run with custom selections.
        try:
            from o27v2 import pro_worldcup as _wc
            _wc.run_full_world_cup(season=season_no,
                                   rng_seed=(rng_seed or season_no * 17))
        except Exception:
            pass
    except Exception:
        # Either the youth tables don't exist (legacy save) or one of
        # the steps blew up. We deliberately swallow so the pro-side
        # rollover still completes.
        pass

    # Tiered configs: apply promotion/relegation BEFORE wiping wins/losses.
    # The function reads live standings off the teams table, so it must
    # run while the just-completed season's W-L is still there.
    # Auction (also tiered-only) runs immediately AFTER promotion/relegation
    # so the auction pool is sized against the final tier slots.
    pr_report = None
    auction_report = None
    cfg_active = _active_config()
    if cfg_active and cfg_active.get("schedule_mode") == "tiered":
        from o27v2 import promotion
        try:
            pr_report = promotion.apply_promotion_relegation(
                cfg_active, rng_seed=(rng_seed or season_no * 17),
                dry_run=False,
            )
        except Exception:
            pr_report = None
        if (cfg_active.get("auction") or {}).get("enabled", True):
            from o27v2 import auction as _auction
            try:
                auction_report = _auction.apply_auction(
                    cfg_active,
                    rng_seed=(rng_seed or season_no * 17),
                    season=season_no,
                )
            except Exception:
                auction_report = None

    # Reset W-L and wipe per-game tables; the league + roster stay.
    db.execute("UPDATE teams SET wins = 0, losses = 0")
    db.execute("DELETE FROM game_pa_log")
    db.execute("DELETE FROM game_pitcher_stats")
    db.execute("DELETE FROM game_batter_stats")
    db.execute("DELETE FROM team_phase_outs")
    db.execute("DELETE FROM games")
    db.execute("DELETE FROM playoff_series")
    db.execute("DELETE FROM season_awards")
    db.execute("DELETE FROM transactions")
    db.execute("DELETE FROM sim_meta WHERE key IN ('sim_date', 'last_match_day')")

    # Bump season counter.
    db.execute(
        "INSERT OR REPLACE INTO sim_meta (key, value) VALUES ('season_number', ?)",
        (str(next_season),),
    )

    # Re-seed the schedule for the new year. Re-use whatever config was
    # last used; bump season_year forward so the calendar lands in a
    # new year.
    cfg_row = db.fetchone("SELECT value FROM sim_meta WHERE key = 'league_config'")
    cfg_id  = (cfg_row or {}).get("value") or "30teams"
    seed_row = db.fetchone("SELECT value FROM sim_meta WHERE key = 'league_seed'")
    last_seed = int((seed_row or {}).get("value") or 42)
    new_seed = last_seed + 1   # rotate per season so weather / sim differ

    # Bump the season year on the config (only matters when a custom cfg
    # was supplied; presets rebuild from disk and roll their own year).
    seed_schedule(rng_seed=new_seed, config_id=cfg_id)
    set_active_league_meta(new_seed, cfg_id)

    return jsonify({
        "ok":              True,
        "from_season":     season_no,
        "to_season":       next_season,
        "archived_season": archived_id,
        "champion":        ch,
        "development":     summary,
        "promotion_relegation":   pr_report,
        "auction":                auction_report,
        "youth_league":           youth_summary,
        "youth_tournament":       youth_tournament_summary,
    })


@app.route("/api/season/reset", methods=["POST"])
def api_season_reset():
    """One-click 'New season' — optionally archive first, then drop+reseed.

    Body: {archive: bool, config_id: str, rng_seed: int}
    """
    from o27v2.league import seed_league
    from o27v2.schedule import seed_schedule
    from o27v2.season_archive import (archive_current_season, set_active_league_meta,
                                       multi_season_status)

    # Same drop-during-runner race as /new-league — refuse if the
    # multi-season runner is active.
    status = multi_season_status()
    if status.get("running"):
        return jsonify({
            "ok": False,
            "error": "multi-season test sim is running — wait for it to finish",
            "current_season_index": status.get("current_season_index"),
            "target_seasons": status.get("target_seasons"),
        }), 409

    data = request.get_json(silent=True) or {}
    new_config_id = (data.get("config_id") or "30teams").strip()
    new_rng_seed  = int(data.get("rng_seed", 42))
    do_archive    = bool(data.get("archive", True))

    if new_config_id not in get_league_configs():
        return jsonify({"ok": False, "error": f"unknown config: {new_config_id}"}), 400

    # Archive the *current* season FIRST, attributed to the seed/config that
    # actually produced it (read from sim_meta inside archive_current_season).
    # Do not pass the new seed/config — that would mislabel the archived row.
    archived_id = None
    if do_archive:
        try:
            archived_id = archive_current_season(run_invariants=True)
        except Exception as e:
            return jsonify({"ok": False, "error": f"archive failed: {e}"}), 500

    # Now drop + reseed for the new season, and record the new meta so the
    # *next* archive will be attributed correctly.
    db.drop_all()
    db.init_db()
    seed_league(rng_seed=new_rng_seed, config_id=new_config_id)
    seed_schedule(config_id=new_config_id, rng_seed=new_rng_seed)
    set_active_league_meta(new_rng_seed, new_config_id)
    resync_sim_clock()
    return jsonify({"ok": True, "archived_season_id": archived_id})


@app.route("/api/league/reseed-with-style", methods=["POST"])
def api_reseed_with_style():
    """Wipe the current league and regenerate a fresh one UNDER a chosen style,
    so the style's GEN_SHIFT_* talent-pool knobs actually shape the new players.

    Body/form: {style: <preset key | env name | "" for current working tuning>,
                config_id: str, rng_seed: int}

    Sequencing matters: db.drop_all() drops sim_meta (where the engine tuning
    lives), so we resolve the style bundle BEFORE the wipe and re-store + apply
    it AFTER init_db() but BEFORE seed_league() reads GEN_SHIFT_*.
    """
    from o27v2.league import seed_league
    from o27v2.schedule import seed_schedule
    from o27v2.season_archive import set_active_league_meta, multi_season_status

    status = multi_season_status()
    if status.get("running"):
        return jsonify({
            "ok": False,
            "error": "multi-season test sim is running — wait for it to finish",
        }), 409

    data = request.get_json(silent=True) or request.form
    style = (data.get("style") or "").strip()
    config_id = (data.get("config_id") or "30teams").strip()
    try:
        rng_seed = int(data.get("rng_seed", 42))
    except (TypeError, ValueError):
        rng_seed = 42

    if config_id not in get_league_configs():
        return jsonify({"ok": False, "error": f"unknown config: {config_id}"}), 400

    # 1. Resolve the style bundle now, before the wipe drops it.
    if style in engine_config.PRESETS:
        bundle = {k: v for k, v in engine_config.PRESETS[style].items()
                  if k in engine_config.DEFAULTS}
        style_label = engine_config.PRESET_LABELS.get(style, style)
    elif style in engine_config.list_environments():
        bundle = engine_config.list_environments()[style]
        style_label = f"environment “{style}”"
    elif style:
        return jsonify({"ok": False, "error": f"unknown style: {style}"}), 400
    else:
        bundle = engine_config.load_overrides()  # current working tuning
        style_label = "current working tuning"

    # 2. Rebuild the DB (this drops sim_meta — the style is now gone from disk).
    db.drop_all()
    db.init_db()

    # 3. Re-store + force-apply the style before any player is generated.
    engine_config.save_overrides(bundle)

    # 4. Generate the league + schedule under the live style.
    seed_league(rng_seed=rng_seed, config_id=config_id)
    seed_schedule(config_id=config_id, rng_seed=rng_seed)
    set_active_league_meta(rng_seed, config_id)
    resync_sim_clock()
    return jsonify({
        "ok": True,
        "style": style_label,
        "config_id": config_id,
        "rng_seed": rng_seed,
        "overrides": len(engine_config.load_overrides()),
    })


@app.route("/seasons")
def seasons_index():
    from o27v2.season_archive import compute_live_season
    rows = db.fetchall(
        "SELECT * FROM seasons ORDER BY season_number DESC"
    )
    live = compute_live_season()
    return _serve("seasons.html", seasons=rows, live=live,
                  league_configs=_config_options())


@app.route("/seasons/<int:season_id>")
def season_detail(season_id: int):
    season = db.fetchone("SELECT * FROM seasons WHERE id = ?", (season_id,))
    if not season:
        abort(404)
    standings = db.fetchall(
        """SELECT * FROM season_standings
            WHERE season_id = ?
            ORDER BY league, division,
                     (wins * 1.0 / NULLIF(wins+losses,0)) DESC,
                     wins DESC""",
        (season_id,),
    )
    bat = db.fetchall(
        """SELECT * FROM season_batting_leaders
            WHERE season_id = ? ORDER BY category, rank""",
        (season_id,),
    )
    pit = db.fetchall(
        """SELECT * FROM season_pitching_leaders
            WHERE season_id = ? ORDER BY category, rank""",
        (season_id,),
    )
    bat_by_cat: dict[str, list[dict]] = {}
    for r in bat:
        bat_by_cat.setdefault(r["category"], []).append(r)
    pit_by_cat: dict[str, list[dict]] = {}
    for r in pit:
        pit_by_cat.setdefault(r["category"], []).append(r)

    # Group standings by league/division
    leagues: dict[str, dict[str, list[dict]]] = {}
    for r in standings:
        leagues.setdefault(r["league"] or "—", {}).setdefault(
            r["division"] or "—", []
        ).append(r)

    # "Stars of the Season" — pull the rank-1 leader from a few headline
    # categories so the page opens with the season's standout players, not
    # just category tables. Each entry is the top row already stored by the
    # leader snapshot (no extra query).
    def _top(by_cat: dict, category: str) -> dict | None:
        rows = by_cat.get(category) or []
        return rows[0] if rows else None

    stars = {
        "avg": _top(bat_by_cat, "avg"),
        "hr":  _top(bat_by_cat, "hr"),
        "rbi": _top(bat_by_cat, "rbi"),
        "ops": _top(bat_by_cat, "ops"),
        "wins": _top(pit_by_cat, "w"),
        "era":  _top(pit_by_cat, "werra"),
        "k":    _top(pit_by_cat, "k"),
    }

    # Per-league champions (soccer model): for configs that run no
    # postseason, each league's table winner is its champion. Computed
    # from the standings snapshot — top team per league by win pct.
    # Left empty for bracket configs, where the single playoff champion
    # (season.champion_*) is the meaningful headline.
    league_champions: list[dict] = []
    try:
        from o27v2.league import get_config
        cfg = get_config(season["config_id"]) if season["config_id"] else {}
        if (cfg.get("postseason") or "").lower() == "none":
            best: dict[str, dict] = {}
            for r in standings:
                lg = r["league"] or "—"
                pct = (r["wins"] or 0) / max(1, (r["wins"] or 0) + (r["losses"] or 0))
                if lg not in best or pct > best[lg]["_pct"]:
                    best[lg] = {
                        "league": lg,
                        "team_name": r["team_name"],
                        "team_abbrev": r["team_abbrev"],
                        "wins": r["wins"],
                        "losses": r["losses"],
                        "_pct": pct,
                    }
            league_champions = [best[k] for k in sorted(best)]
    except Exception:
        league_champions = []

    # Phase E AAR: archived transactions + auction ledger. Both queries
    # return [] for legacy seasons that pre-date the snapshot wiring,
    # so the template gracefully degrades.
    season_txs = db.fetchall(
        "SELECT * FROM season_transactions "
        "WHERE season_id = ? ORDER BY id",
        (season_id,),
    )
    tx_counts: dict[str, int] = {}
    for r in season_txs:
        tx_counts[r["event_type"]] = tx_counts.get(r["event_type"], 0) + 1

    # Group post-auction trade events by detail string so each fired
    # trade renders once (rather than once per moved player).
    trade_groups: dict[str, list[dict]] = {}
    trade_order: list[str] = []
    for r in season_txs:
        if r["event_type"] != "trade":
            continue
        key = f"{r['game_date']}|{r['detail']}"
        if key not in trade_groups:
            trade_groups[key] = []
            trade_order.append(key)
        trade_groups[key].append(dict(r))
    recon_trades = [{"date":   trade_groups[k][0]["game_date"],
                     "detail": trade_groups[k][0]["detail"],
                     "moves":  trade_groups[k]}
                    for k in trade_order]

    season_auction = db.fetchall(
        "SELECT * FROM season_auction_results "
        "WHERE season_id = ? ORDER BY winning_bid DESC NULLS LAST "
        "LIMIT 30",
        (season_id,),
    )
    return _serve(
        "season_detail.html",
        season=season,
        leagues=leagues,
        league_champions=league_champions,
        batting=bat_by_cat,
        pitching=pit_by_cat,
        stars=stars,
        season_txs=season_txs,
        tx_counts=tx_counts,
        recon_trades=recon_trades,
        season_auction=season_auction,
    )


@app.route("/api/sim/<int:game_id>", methods=["POST"])
def api_sim_game(game_id: int):
    data = request.get_json(silent=True) or {}
    seed = data.get("seed")
    try:
        result = simulate_game(game_id, seed=seed)
        resync_sim_clock()
        return jsonify(result)
    except ValueError as e:
        # Expected: e.g. "Game already played" / "Game not found"
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        # Unexpected engine/DB failure. Log a full traceback server-side
        # so deployments surface the actual cause, and return enough info
        # for the schedule-page JS to show a useful error to the user.
        app.logger.exception("simulate_game(%s) failed", game_id)
        return jsonify({
            "error": f"{type(e).__name__}: {e}",
            "game_id": game_id,
        }), 500


@app.route("/youth")
def youth_view():
    from o27v2 import youth as _youth
    archetype = (request.args.get("archetype") or "bat").strip()
    if archetype not in ("bat", "arm", "stars"):
        archetype = "bat"
    teams_rows  = _youth.youth_teams()
    prospects   = _youth.top_prospects(limit=25, archetype=archetype)

    # Bucket teams by geographic region. Empty regions get dropped so a
    # config without African teams (say) doesn't render an empty header.
    by_region: dict[str, list[dict]] = {r: [] for r in _youth.REGION_ORDER}
    by_region["Other"] = []
    for t in teams_rows:
        by_region.setdefault(_youth.country_region(t.get("country_code", "")), []).append(t)
    region_groups = [(r, by_region[r]) for r in _youth.REGION_ORDER + ["Other"]
                     if by_region.get(r)]

    return _serve("youth.html",
                  teams=teams_rows,
                  region_groups=region_groups,
                  prospects=prospects,
                  archetype=archetype,
                  archetype_options=("bat", "arm", "stars"))


@app.route("/youth/graduates")
def youth_graduates_view():
    """The youth-to-pro talent-discovery feed: who graduated, from where,
    and where they landed."""
    from o27v2 import youth as _youth
    grads = _youth.recent_graduations(limit=200)
    return _serve("youth_graduates.html", graduates=grads)


@app.route("/youth/team/<int:team_id>")
def youth_team_view(team_id: int):
    from o27v2 import youth as _youth
    team = db.fetchone(
        "SELECT * FROM youth_teams WHERE id = ?", (team_id,)
    )
    if not team:
        abort(404)
    roster = _youth.youth_roster(team_id)
    # Attach observed tournament stats per player so the page can show
    # stats without revealing ratings.
    enriched: list[dict] = []
    for p in roster:
        stats = _youth.player_observed_stats(p["id"])
        merged = dict(p)
        merged["bat_obs"] = stats.get("bat") or {}
        merged["pit_obs"] = stats.get("pit") or {}
        enriched.append(merged)
    return _serve("youth_team.html", team=dict(team), roster=enriched)


@app.route("/youth/player/<int:player_id>")
def youth_player_view(player_id: int):
    from o27v2 import youth as _youth
    player = db.fetchone(
        """SELECT p.*, t.id AS team_id, t.name AS team_name,
                  t.abbrev AS team_abbrev, t.country_code AS team_country
           FROM youth_players p
           JOIN youth_teams t ON t.id = p.youth_team_id
           WHERE p.id = ?""",
        (player_id,),
    )
    if not player:
        abort(404)

    obs = _youth.player_observed_stats(player_id)

    bat_log = db.fetchall(
        """SELECT gb.*, g.bracket_round, g.season,
                  ht.abbrev AS home_abbrev, at.abbrev AS away_abbrev,
                  g.home_team_id, g.away_team_id, g.home_score, g.away_score
           FROM game_youth_batter_stats gb
           JOIN youth_games g ON g.id = gb.game_id
           JOIN youth_teams ht ON ht.id = g.home_team_id
           JOIN youth_teams at ON at.id = g.away_team_id
           WHERE gb.player_id = ?
           ORDER BY g.id DESC""",
        (player_id,),
    )
    pit_log = db.fetchall(
        """SELECT gp.*, g.bracket_round, g.season,
                  ht.abbrev AS home_abbrev, at.abbrev AS away_abbrev,
                  g.home_team_id, g.away_team_id, g.home_score, g.away_score
           FROM game_youth_pitcher_stats gp
           JOIN youth_games g ON g.id = gp.game_id
           JOIN youth_teams ht ON ht.id = g.home_team_id
           JOIN youth_teams at ON at.id = g.away_team_id
           WHERE gp.player_id = ?
           ORDER BY g.id DESC""",
        (player_id,),
    )

    return _serve("youth_player.html",
                  player=dict(player),
                  bat_obs=obs.get("bat") or {},
                  pit_obs=obs.get("pit") or {},
                  bat_log=[dict(r) for r in bat_log],
                  pit_log=[dict(r) for r in pit_log],
                  region=_youth.country_region(player.get("team_country") or ""))


@app.route("/api/youth/bulk-import", methods=["POST"])
def api_youth_bulk_import():
    """One-click: push youth players into the pro free-agent pool so
    they're available for the next auction / FA signing round. Same
    end state as the natural age-out graduation, just on-demand."""
    from o27v2 import youth as _youth
    min_age = request.form.get("min_age", type=int) or 17
    max_age = request.form.get("max_age", type=int) or 19
    result = _youth.bulk_import_to_pro(min_age=min_age, max_age=max_age)
    flash(f"Imported {result['imported']} youth players to pro FA pool "
          f"(ages {min_age}-{max_age}). "
          f"{result['skipped']} skipped. "
          f"They'll show up in the next auction / FA signing round.",
          "info")
    return redirect(url_for("youth_view"))


@app.route("/api/youth/seed", methods=["POST"])
def api_youth_seed():
    """Manually attach the youth league to an existing save (for users
    who created their league before the youth feature shipped, or who
    opted out at seed time and changed their mind)."""
    from o27v2 import youth as _youth
    data = request.get_json(silent=True) or {}
    rng_seed = int(data.get("rng_seed") or 0)
    n = _youth.seed_youth_league(rng_seed=rng_seed, seed_year=1)
    return jsonify({"ok": True, "teams_inserted": n})


@app.route("/youth/tournament")
def youth_tournament_view():
    from o27v2 import youth as _youth
    summary = _youth.get_tournament(competition="world")
    return _serve("youth_tournament.html",
                  tournament=summary,
                  competition="world",
                  page_title="O27 Youth World Cup",
                  page_subtitle="48 nations · 8 groups of 6 → top 2 advance → R16 → QF → SF → Final.",
                  sibling_url=url_for("youth_frontier_view"),
                  sibling_label="Frontier Cup →",
                  season=(summary or {}).get("season"))


@app.route("/youth/frontier")
def youth_frontier_view():
    from o27v2 import youth as _youth
    _youth.ensure_frontier_teams()
    summary = _youth.get_tournament(competition="frontier")
    return _serve("youth_tournament.html",
                  tournament=summary,
                  competition="frontier",
                  page_title="O27 Youth Frontier Cup",
                  page_subtitle="28 emerging nations vie for 24 berths · 4 groups of 6 → top 2 advance → 8-team knockout (QF → SF → Final).",
                  sibling_url=url_for("youth_tournament_view"),
                  sibling_label="← World Cup",
                  season=(summary or {}).get("season"))


@app.route("/youth/game/<int:game_id>")
def youth_game_view(game_id: int):
    from o27v2 import youth_sim
    from .box_score import render_box_score as _render_box_score
    box = youth_sim.get_box_score(game_id)
    if not box:
        abort(404)
    g = box["game"]
    away_id, home_id = g["away_team_id"], g["home_team_id"]
    away_batting = [dict(r) for r in box["batters"]  if r["team_id"] == away_id]
    home_batting = [dict(r) for r in box["batters"]  if r["team_id"] == home_id]
    away_pitching = [dict(r) for r in box["pitchers"] if r["team_id"] == away_id]
    home_pitching = [dict(r) for r in box["pitchers"] if r["team_id"] == home_id]
    # Youth schema lacks the optional pro fields the renderer reads; the
    # renderer falls back to 0/blank via .get() so we only need to plug
    # the defaults that affect layout (position label, season HR caption).
    for r in away_batting + home_batting:
        r.setdefault("entry_type", "starter")
        r.setdefault("entered_inning", 0)
        r.setdefault("box_position", r.get("position") or "")
        # Tournament boxes have no cross-game season context; every
        # parenthetical falls back to the game count.
        for _f in _SEASON_ANNOT_FIELDS:
            r[f"season_{_f}"] = r.get(_f) or 0
    line_for = lambda rows: {
        "runs":    {0: sum((r.get("runs") or 0) for r in rows)},
        "hits":    {0: sum((r.get("hits") or 0) for r in rows)},
        "errors":  {0: 0},
        "total_r": sum((r.get("runs") or 0) for r in rows),
        "total_h": sum((r.get("hits") or 0) for r in rows),
        "total_e": 0,
    }
    away_line = line_for(away_batting)
    home_line = line_for(home_batting)
    decisions: dict[int, str] = {}
    winner_id = g.get("winner_id")
    if winner_id is not None:
        win_pitchers  = away_pitching if winner_id == away_id else home_pitching
        lose_pitchers = home_pitching if winner_id == away_id else away_pitching
        _w, _l = _decide_pitchers(win_pitchers, lose_pitchers)
        if _w is not None:
            decisions[_w] = "W"
        if _l is not None:
            decisions[_l] = "L"
    box_score_text = _render_box_score(
        game=g,
        phases=[0],
        away_line=away_line,
        home_line=home_line,
        away_batting=away_batting,
        home_batting=home_batting,
        away_pitching=away_pitching,
        home_pitching=home_pitching,
        decisions=decisions,
    )
    return _serve("youth_box_score.html", box=box, box_score_text=box_score_text)


@app.route("/api/youth/tournament/run", methods=["POST"])
def api_youth_tournament_run():
    """Run (or re-run via reset=true) a youth tournament for the current
    season. `competition` selects the World Cup ('world', default) or the
    Frontier Cup ('frontier')."""
    from o27v2 import youth as _youth
    data = request.get_json(silent=True) or {}
    reset       = bool(data.get("reset"))
    rng_seed    = int(data.get("rng_seed") or 0)
    competition = data.get("competition") or "world"
    if competition not in ("world", "frontier"):
        competition = "world"
    if reset:
        _youth.reset_youth_tournament(competition=competition)
    summary = _youth.run_youth_tournament(rng_seed=rng_seed, competition=competition)
    return jsonify({"ok": True, "tournament": summary})


# ===========================================================================
# Pro World Cup
# ===========================================================================

@app.route("/pro-worldcup")
def pro_worldcup_view():
    from o27v2 import pro_worldcup as _wc
    summary = _wc.summarise()
    return _serve("pro_worldcup.html",
                  summary=summary,
                  season=(summary or {}).get("season"))


@app.route("/pro-worldcup/team/<int:wc_team_id>")
def pro_worldcup_team_view(wc_team_id: int):
    from o27v2 import pro_worldcup as _wc
    from o27v2 import nation_talent as _talent
    team = _wc.get_team(wc_team_id)
    if not team:
        abort(404)
    summary = _wc.summarise(season=team["season"])
    roster = _wc.get_roster(wc_team_id)
    eligible = _wc.get_eligible_for_team(wc_team_id)
    locked = bool(summary and summary.get("rosters_locked"))
    talent = _talent.describe(team["country_code"])
    return _serve("pro_worldcup_team.html",
                  team=team, roster=roster, eligible=eligible, locked=locked,
                  roster_size=_wc.WC_ROSTER_SIZE, talent=talent)


@app.route("/pro-worldcup/game/<int:game_id>")
def pro_worldcup_game_view(game_id: int):
    from o27v2 import pro_worldcup as _wc
    from .box_score import render_box_score as _render_box_score
    box = _wc.get_box_score(game_id)
    if not box:
        abort(404)
    g = box["game"]
    away_id, home_id = g["away_wc_team_id"], g["home_wc_team_id"]
    away_batting = [dict(r) for r in box["batters"]  if r["wc_team_id"] == away_id]
    home_batting = [dict(r) for r in box["batters"]  if r["wc_team_id"] == home_id]
    away_pitching = [dict(r) for r in box["pitchers"] if r["wc_team_id"] == away_id]
    home_pitching = [dict(r) for r in box["pitchers"] if r["wc_team_id"] == home_id]
    for r in away_batting + home_batting:
        r.setdefault("entry_type", "starter")
        r.setdefault("entered_inning", 0)
        r.setdefault("box_position", r.get("position") or "")
        # Tournament boxes have no cross-game season context; every
        # parenthetical falls back to the game count.
        for _f in _SEASON_ANNOT_FIELDS:
            r[f"season_{_f}"] = r.get(_f) or 0
    line_for = lambda rows: {
        "runs":    {0: sum((r.get("runs") or 0) for r in rows)},
        "hits":    {0: sum((r.get("hits") or 0) for r in rows)},
        "errors":  {0: 0},
        "total_r": sum((r.get("runs") or 0) for r in rows),
        "total_h": sum((r.get("hits") or 0) for r in rows),
        "total_e": 0,
    }
    away_line = line_for(away_batting)
    home_line = line_for(home_batting)
    decisions: dict[int, str] = {}
    winner_id = g.get("winner_wc_team_id")
    if winner_id is not None:
        win_pitchers  = away_pitching if winner_id == away_id else home_pitching
        lose_pitchers = home_pitching if winner_id == away_id else away_pitching
        _w, _l = _decide_pitchers(win_pitchers, lose_pitchers)
        if _w is not None:
            decisions[_w] = "W"
        if _l is not None:
            decisions[_l] = "L"
    box_score_text = _render_box_score(
        game=g,
        phases=[0],
        away_line=away_line,
        home_line=home_line,
        away_batting=away_batting,
        home_batting=home_batting,
        away_pitching=away_pitching,
        home_pitching=home_pitching,
        decisions=decisions,
    )
    return _serve("pro_worldcup_box_score.html",
                  box=box, box_score_text=box_score_text)


@app.route("/api/pro-worldcup/start-qualifying", methods=["POST"])
def api_pro_worldcup_start_qualifying():
    from o27v2 import pro_worldcup as _wc
    data = request.get_json(silent=True) or {}
    rng_seed = int(data.get("rng_seed") or 0)
    info = _wc.initialize_qualifying(rng_seed=rng_seed)
    _wc.simulate_qualifying(season=info["season"], rng_seed=rng_seed)
    return jsonify({"ok": True, "info": info})


@app.route("/api/pro-worldcup/finish-qualifying", methods=["POST"])
def api_pro_worldcup_finish_qualifying():
    from o27v2 import pro_worldcup as _wc
    data = request.get_json(silent=True) or {}
    rng_seed = int(data.get("rng_seed") or 0)
    # Make sure any still-unplayed qualifying games are run first.
    _wc.simulate_qualifying(rng_seed=rng_seed)
    info = _wc.lock_qualifiers(rng_seed=rng_seed)
    _wc.auto_pick_rosters(season=info["season"], overwrite=False)
    return jsonify({"ok": True, "info": info})


@app.route("/api/pro-worldcup/auto-rosters", methods=["POST"])
def api_pro_worldcup_auto_rosters():
    from o27v2 import pro_worldcup as _wc
    data = request.get_json(silent=True) or {}
    overwrite = bool(data.get("overwrite"))
    info = _wc.auto_pick_rosters(overwrite=overwrite)
    return jsonify({"ok": True, "info": info})


@app.route("/api/pro-worldcup/team/<int:wc_team_id>/auto", methods=["POST"])
def api_pro_worldcup_team_auto(wc_team_id: int):
    from o27v2 import pro_worldcup as _wc
    team = _wc.get_team(wc_team_id)
    if not team:
        return jsonify({"ok": False, "error": "team not found"}), 404
    pool = _wc._country_pool(team["country_code"], include_secondary=False)
    picks = _wc._pick_auto_roster(pool)
    try:
        _wc.set_roster(wc_team_id, picks)
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify({"ok": True, "size": len(picks)})


@app.route("/api/pro-worldcup/team/<int:wc_team_id>/roster", methods=["POST"])
def api_pro_worldcup_team_roster(wc_team_id: int):
    from o27v2 import pro_worldcup as _wc
    data = request.get_json(silent=True) or {}
    ids = data.get("player_ids") or []
    try:
        ids = [int(x) for x in ids]
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "player_ids must be integers"}), 400
    try:
        info = _wc.set_roster(wc_team_id, ids)
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify({"ok": True, "info": info})


@app.route("/api/pro-worldcup/team/<int:wc_team_id>/talent", methods=["POST"])
def api_pro_worldcup_team_talent(wc_team_id: int):
    from o27v2 import pro_worldcup as _wc
    from o27v2 import nation_talent as _talent
    team = _wc.get_team(wc_team_id)
    if not team:
        return jsonify({"ok": False, "error": "team not found"}), 404
    data = request.get_json(silent=True) or {}
    try:
        investment = int(data.get("investment"))
        grassroots = int(data.get("grassroots"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "investment/grassroots must be integers"}), 400
    if not (0 <= investment <= 100 and 0 <= grassroots <= 100):
        return jsonify({"ok": False, "error": "ratings must be 0-100"}), 400
    _talent.set_rating(team["country_code"], investment, grassroots)
    return jsonify({"ok": True, "talent": _talent.describe(team["country_code"])})


@app.route("/api/pro-worldcup/run-tournament", methods=["POST"])
def api_pro_worldcup_run_tournament():
    from o27v2 import pro_worldcup as _wc
    data = request.get_json(silent=True) or {}
    rng_seed = int(data.get("rng_seed") or 0)
    _wc.lock_rosters()
    summary = _wc.run_main_tournament(rng_seed=rng_seed)
    return jsonify({"ok": True, "summary": summary})


@app.route("/api/pro-worldcup/reset", methods=["POST"])
def api_pro_worldcup_reset():
    from o27v2 import pro_worldcup as _wc
    n = _wc.reset_world_cup()
    return jsonify({"ok": True, "deleted_games": n})


# ---------------------------------------------------------------------------
# College tier — landing, program detail, player detail, postseason,
# admin actions (seed / sim season / run postseason / roll over)
# ---------------------------------------------------------------------------

def _college_current_season() -> int | None:
    """Latest season present in college_programs, or None if unseeded."""
    row = db.fetchone(
        "SELECT MAX(season) AS s FROM college_programs"
    ) if _table_exists("college_programs") else None
    return (row or {}).get("s")


def _table_exists(name: str) -> bool:
    row = db.fetchone(
        "SELECT 1 AS x FROM sqlite_master WHERE type='table' AND name=?", (name,)
    )
    return bool(row)


@app.route("/college")
def college_view():
    from o27v2 import college_league as _cl
    _cl.init_college_schema()
    season = request.args.get("season", type=int) or _college_current_season()
    if season is None:
        return _serve("college_index.html",
                      season=None, conferences={}, meta=None,
                      unplayed_count=0)
    meta = db.fetchone("SELECT * FROM college_meta WHERE season = ?", (season,))
    s = _cl.standings(season)
    by_conf: dict[str, list[dict]] = {}
    for row in s:
        by_conf.setdefault(row["conference"], []).append(row)
    unplayed = db.fetchone(
        "SELECT COUNT(*) AS n FROM college_games "
        "WHERE season=? AND phase='regular' AND played=0",
        (season,),
    )
    next_date = _cl.next_sim_date(season)
    return _serve("college_index.html",
                  season=season, conferences=by_conf, meta=meta,
                  unplayed_count=(unplayed or {}).get("n") or 0,
                  next_date=next_date)


@app.route("/college/program/<int:program_id>")
def college_program_view(program_id: int):
    program = db.fetchone(
        "SELECT * FROM college_programs WHERE id = ?", (program_id,)
    )
    if not program:
        abort(404)
    roster = db.fetchall(
        "SELECT * FROM college_players WHERE program_id = ? AND is_active = 1 "
        "ORDER BY is_pitcher, college_year DESC, name", (program_id,)
    )
    sched = db.fetchall(
        """SELECT g.*,
                  ph.name AS home_name, ph.short_name AS home_short,
                  pa.name AS away_name, pa.short_name AS away_short
             FROM college_games g
             JOIN college_programs ph ON ph.id = g.home_program_id
             JOIN college_programs pa ON pa.id = g.away_program_id
            WHERE (g.home_program_id = ? OR g.away_program_id = ?)
              AND g.season = ?
            ORDER BY g.game_date, g.id""",
        (program_id, program_id, program["season"]),
    )
    # Quick win/loss count
    wins = losses = 0
    for g in sched:
        if not g["played"]: continue
        if g["home_program_id"] == program_id:
            if g["home_score"] > g["away_score"]: wins += 1
            elif g["home_score"] < g["away_score"]: losses += 1
        else:
            if g["away_score"] > g["home_score"]: wins += 1
            elif g["away_score"] < g["home_score"]: losses += 1
    # Team totals + top players for this program in the active season.
    from o27v2 import college_league as _cl
    team_totals = _cl.program_team_totals(program_id, program["season"])
    team_bat_top = _cl.batter_leaders(program["season"], sort="hr",
                                       min_pa=1, limit=8,
                                       program_id=program_id)
    team_pit_top = _cl.pitcher_leaders(program["season"], sort="era",
                                        min_outs=1, limit=8,
                                        program_id=program_id)
    return _serve("college_program.html",
                  program=program, roster=roster, schedule=sched,
                  wins=wins, losses=losses,
                  team_totals=team_totals,
                  team_bat_top=team_bat_top,
                  team_pit_top=team_pit_top)


# ---------------------------------------------------------------------------
# College scouting "Perspective" — god-mode dropdown.
#
# The college fog-of-war is a deliberate design (per the Sideline Engineering
# blog): the user sees displayed grades + two independent scouting projections
# (Service + a single team), NOT the truth. Showing every team's report
# averages out the fog visually and lets the user back-derive true potential.
#
# Since the sim has no concept of a logged-in "home team," we expose the
# choice as a session-scoped dropdown. Default = "service" (only the public
# consensus shows). Switching to a team renders Service + that team's draw,
# nothing more. Same dropdown drives the player card and the draft board so
# selecting once persists across navigation.
# ---------------------------------------------------------------------------

def _get_perspective() -> str:
    """Return the current scouting perspective: 'service' (default) or
    'team:<id>'. Invalid stored values fall back to 'service'."""
    val = session.get("scout_perspective") or "service"
    if val == "service":
        return val
    if val.startswith("team:"):
        try:
            tid = int(val.split(":", 1)[1])
        except ValueError:
            return "service"
        # Validate the team still exists (saves can churn).
        ok = db.fetchone("SELECT 1 AS x FROM teams WHERE id = ?", (tid,))
        if ok:
            return val
    return "service"


def _perspective_options() -> list[tuple[str, str]]:
    """[(value, label), ...] for the perspective dropdown."""
    out = [("service", "League Scouting Service")]
    rows = db.fetchall("SELECT id, abbrev, name FROM teams ORDER BY abbrev")
    for r in rows:
        out.append((f"team:{r['id']}", f"{r['abbrev']} · {r['name']}"))
    return out


@app.route("/api/scout-perspective", methods=["POST"])
def api_scout_perspective():
    """Persist the perspective dropdown choice in the user's session.
    Form posts here from the dropdown on /college/player/<id> and
    /college/draft; Referer-redirect so the page reloads in place."""
    val = (request.form.get("value") or "service").strip()
    if val == "service" or val.startswith("team:"):
        session["scout_perspective"] = val
    return redirect(request.referrer or url_for("college_view"))


@app.route("/college/player/<int:player_id>")
def college_player_view(player_id: int):
    player = db.fetchone(
        "SELECT * FROM college_players WHERE id = ?", (player_id,)
    )
    if not player:
        abort(404)
    program = db.fetchone(
        "SELECT * FROM college_programs WHERE id = ?", (player["program_id"],)
    )
    # Fog-of-war scouting: ONLY render Service + the team the user has
    # picked from the perspective dropdown. Default = Service alone.
    perspective = _get_perspective()
    service_row = db.fetchone(
        "SELECT * FROM college_scouting_reports "
        "WHERE player_id = ? AND source = 'service' "
        "ORDER BY season DESC LIMIT 1",
        (player_id,),
    )
    team_row = None
    if perspective.startswith("team:"):
        team_row = db.fetchone(
            "SELECT * FROM college_scouting_reports "
            "WHERE player_id = ? AND source = ? "
            "ORDER BY season DESC LIMIT 1",
            (player_id, perspective),
        )
    visible_reports: list[dict] = []
    if service_row:
        visible_reports.append({**dict(service_row),
                                "label": "League Service"})
    if team_row:
        team_id = int(perspective.split(":", 1)[1])
        team = db.fetchone("SELECT abbrev FROM teams WHERE id = ?",
                           (team_id,)) or {}
        visible_reports.append({**dict(team_row),
                                "label": f"{team.get('abbrev', 'Team')} Scout"})
    # Per-attribute variance flags (>= 15 between Service and Team draw).
    variance_flags: dict[str, bool] = {}
    if len(visible_reports) == 2:
        a, b = visible_reports[0], visible_reports[1]
        for k in ("grade_skill", "grade_contact", "grade_power",
                  "grade_eye", "grade_speed", "grade_pitcher_skill",
                  "grade_command", "grade_movement", "grade_stamina"):
            va, vb = a.get(k) or 0, b.get(k) or 0
            if va and vb and abs(va - vb) >= 15:
                variance_flags[k] = True
    debug = request.args.get("debug") == "true"
    return _serve("college_player.html",
                  player=player, program=program,
                  reports=visible_reports,
                  perspective=perspective,
                  perspective_options=_perspective_options(),
                  variance_flags=variance_flags,
                  debug=debug)


@app.route("/college/postseason")
def college_postseason_view():
    import json as _json
    season = request.args.get("season", type=int) or _college_current_season()
    if season is None:
        return _serve("college_postseason.html",
                      season=None, regional=[], super_regional=[], cws=[])

    def _games_for_phase(phase: str) -> list[dict]:
        rows = db.fetchall(
            """SELECT g.*, ph.short_name AS home_short, pa.short_name AS away_short,
                      ph.name AS home_name, pa.name AS away_name
                 FROM college_games g
                 JOIN college_programs ph ON ph.id = g.home_program_id
                 JOIN college_programs pa ON pa.id = g.away_program_id
                WHERE g.season = ? AND g.phase = ?
                ORDER BY g.id""",
            (season, phase),
        )
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["meta"] = _json.loads(d.get("bracket_meta") or "{}")
            except Exception:
                d["meta"] = {}
            d["bracket_idx"] = d["meta"].get("bracket", 0)
            d["game_no"]     = d["meta"].get("game_no", 0)
            d["home_won"]    = (d["home_score"] or 0) > (d["away_score"] or 0)
            out.append(d)
        return out

    def _group_brackets(games: list[dict]) -> list[dict]:
        """Group games by bracket index. For each bracket compute:
        the team list (in the order they first appear), per-team
        wins/losses, and the winner (last team still alive)."""
        by_idx: dict[int, list[dict]] = {}
        for g in games:
            by_idx.setdefault(g["bracket_idx"], []).append(g)
        brackets = []
        for idx in sorted(by_idx.keys()):
            bracket_games = sorted(by_idx[idx], key=lambda g: g["game_no"])
            teams_seen: dict[int, dict] = {}
            for g in bracket_games:
                for tid, abbrev, name in (
                    (g["home_program_id"], g["home_short"], g["home_name"]),
                    (g["away_program_id"], g["away_short"], g["away_name"]),
                ):
                    if tid not in teams_seen:
                        teams_seen[tid] = {
                            "id": tid, "abbrev": abbrev, "name": name,
                            "wins": 0, "losses": 0,
                        }
                w_id = (g["home_program_id"] if g["home_won"]
                        else g["away_program_id"])
                l_id = (g["away_program_id"] if g["home_won"]
                        else g["home_program_id"])
                teams_seen[w_id]["wins"]   += 1
                teams_seen[l_id]["losses"] += 1
            standings = sorted(teams_seen.values(),
                                key=lambda t: (-t["wins"], t["losses"]))
            winner = standings[0] if standings else None
            brackets.append({
                "idx":       idx,
                "games":     bracket_games,
                "standings": standings,
                "winner":    winner,
            })
        return brackets

    return _serve(
        "college_postseason.html",
        season=season,
        regional_brackets=_group_brackets(_games_for_phase("regional")),
        super_regional_brackets=_group_brackets(_games_for_phase("super_regional")),
        cws_brackets=_group_brackets(_games_for_phase("cws")),
    )


@app.route("/api/college/seed", methods=["POST"])
def api_college_seed():
    from o27v2 import college_league as _cl
    season = request.form.get("season", type=int) or 2026
    summary = _cl.seed_college_league(season=season,
                                       rng_seed=request.form.get("rng_seed", type=int) or 0)
    if summary["created_programs"] > 0:
        _cl.generate_schedule(season=season)
    return redirect(url_for("college_view", season=season))


@app.route("/api/college/rename-synthetic", methods=["POST"])
def api_college_rename_synthetic():
    """One-shot backfill for existing college DBs seeded before the
    pro-name pool was wired in — replaces synthetic names like
    'FSU 3B' / 'FSU bk-CF' / 'FSU P12' with real US-pool draws."""
    from o27v2 import college_league as _cl
    season = request.form.get("season", type=int) or 2026
    result = _cl.rename_synthetic_names(
        rng_seed=request.form.get("rng_seed", type=int) or 0,
    )
    flash(f"Renamed {result['renamed']} of {result['scanned']} college "
          f"players (synthetic → real names from US pool).", "info")
    return redirect(url_for("college_view", season=season))


@app.route("/api/college/sim-season", methods=["POST"])
def api_college_sim_season():
    from o27v2 import college_league as _cl
    season = request.form.get("season", type=int) or _college_current_season()
    if season is None:
        abort(400, "no college league seeded")
    result = _cl.sim_all_unplayed(season, rng_seed=request.form.get("rng_seed", type=int) or 0)
    flash(f"Sim'd {result['games_played']} games (full remainder of regular season).",
          "info")
    return redirect(url_for("college_view", season=season))


@app.route("/api/college/abstract-season", methods=["POST"])
def api_college_abstract_season():
    """Skip the per-game sim entirely — generate full season W-L records
    + per-player season stat lines directly from grades. ~10,000× faster
    than per-game sim; the only way to keep college responsive when the
    pro clock gets ahead and we don't actually want to watch college
    games. Postseason still runs game-by-game (small volume) after this."""
    from o27v2 import college_league as _cl
    season = request.form.get("season", type=int) or _college_current_season()
    if season is None:
        abort(400, "no college league seeded")
    rng_seed = request.form.get("rng_seed", type=int) or 0
    result = _cl.run_abstract_season(season, rng_seed=rng_seed)
    parts = [f"Auto-cycle complete · {result['programs']} programs"]
    if result.get("postseason_run"):
        parts.append("postseason → champion picked")
    if result.get("scouting_reports"):
        parts.append(f"{result['scouting_reports']} scouting reports")
    if result.get("graduated"):
        parts.append(f"{result['graduated']} graduates ready for the draft board")
    if result.get("rollover_next_season"):
        parts.append(f"rolled to season {result['rollover_next_season']}")
    flash(" · ".join(parts), "info")
    return redirect(url_for("college_view", season=season))


@app.route("/api/college/sim-day", methods=["POST"])
def api_college_sim_day():
    from o27v2 import college_league as _cl
    season = request.form.get("season", type=int) or _college_current_season()
    if season is None:
        abort(400, "no college league seeded")
    seed = request.form.get("rng_seed", type=int) or 0
    result = _cl.sim_day(season, rng_seed=seed)
    if result["date"] is None:
        flash("Regular season complete — nothing to sim.", "info")
    else:
        flash(f"Sim'd {result['games_played']} games on {result['date']} "
              f"({result['remaining']} unplayed remaining).", "info")
    return redirect(url_for("college_view", season=season))


@app.route("/api/college/sim-week", methods=["POST"])
def api_college_sim_week():
    from o27v2 import college_league as _cl
    season = request.form.get("season", type=int) or _college_current_season()
    if season is None:
        abort(400, "no college league seeded")
    seed = request.form.get("rng_seed", type=int) or 0
    result = _cl.sim_week(season, rng_seed=seed)
    if result["start"] is None:
        flash("Regular season complete — nothing to sim.", "info")
    else:
        flash(f"Sim'd {result['games_played']} games "
              f"({result['start']} → {result['end']}) — "
              f"{result['remaining']} unplayed remaining.", "info")
    return redirect(url_for("college_view", season=season))


@app.route("/api/college/sim-game/<int:game_id>", methods=["POST"])
def api_college_sim_game(game_id: int):
    from o27v2 import college_league as _cl
    try:
        result = _cl.sim_game(game_id,
                              rng_seed=request.form.get("rng_seed", type=int) or 0)
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for("college_view"))
    if result.get("already_played"):
        flash("That game is already played.", "info")
    else:
        flash(f"Sim'd game #{game_id}: "
              f"home {result['home_score']} – {result['away_score']} away.", "info")
    return redirect(request.referrer or url_for("college_game_view", game_id=game_id))


@app.route("/api/college/run-postseason", methods=["POST"])
def api_college_run_postseason():
    from o27v2 import college_league as _cl
    season = request.form.get("season", type=int) or _college_current_season()
    if season is None:
        abort(400, "no college league seeded")
    _cl.run_postseason(season, rng_seed=request.form.get("rng_seed", type=int) or 0)
    _cl.generate_scouting_reports(season,
                                    rng_seed=request.form.get("rng_seed", type=int) or 0)
    return redirect(url_for("college_postseason_view", season=season))


@app.route("/college/leaders")
def college_leaders_view():
    from o27v2 import college_league as _cl
    season = request.args.get("season", type=int) or _college_current_season()
    if season is None:
        return _serve("college_leaders.html",
                      season=None, batters=[], pitchers=[],
                      bat_sort="hr", pit_sort="era",
                      conference=None, conferences=[])
    bat_sort = request.args.get("bat_sort", "hr")
    pit_sort = request.args.get("pit_sort", "era")
    conference = request.args.get("conf") or None
    # Adaptive qualifying threshold — fixed 20 PA / 30 outs excluded
    # everyone early in the season. Use 2.0 PA per team-game (college
    # rosters rotate more than MLB so per-player PA growth is slower
    # than the 3.1 rule of thumb) and 2.5 outs per team-game.
    gp_row = db.fetchone(
        "SELECT COUNT(*) AS n FROM college_games "
        "WHERE season = ? AND played = 1", (season,))
    progs_row = db.fetchone(
        "SELECT COUNT(*) AS n FROM college_programs WHERE season = ?",
        (season,))
    games_played = (gp_row or {}).get("n") or 0
    n_progs = (progs_row or {}).get("n") or 1
    games_per_team = max(1, (games_played * 2) // max(1, n_progs))
    min_pa = max(5, int(2.0 * games_per_team))
    min_outs = max(5, int(2.5 * games_per_team))
    class_year = request.args.get("class_year", type=int)
    if class_year not in (1, 2, 3, 4):
        class_year = None
    batters  = _cl.batter_leaders(season,  sort=bat_sort,
                                  min_pa=min_pa, limit=50,
                                  conference=conference,
                                  class_year=class_year)
    pitchers = _cl.pitcher_leaders(season, sort=pit_sort,
                                  min_outs=min_outs, limit=50,
                                  conference=conference,
                                  class_year=class_year)
    return _serve("college_leaders.html",
                  season=season, batters=batters, pitchers=pitchers,
                  bat_sort=bat_sort, pit_sort=pit_sort,
                  conference=conference, class_year=class_year,
                  conferences=_cl.list_conferences(season),
                  min_pa=min_pa, min_outs=min_outs,
                  games_per_team=games_per_team)


@app.route("/college/game/<int:game_id>")
def college_game_view(game_id: int):
    from o27v2 import college_league as _cl
    box = _cl.game_box(game_id)
    if box is None:
        abort(404)
    away_id = box["game"]["away_program_id"]
    home_id = box["game"]["home_program_id"]
    box["away_batters"]  = [b for b in box["batters"]  if b["program_id"] == away_id]
    box["home_batters"]  = [b for b in box["batters"]  if b["program_id"] == home_id]
    box["away_pitchers"] = [p for p in box["pitchers"] if p["program_id"] == away_id]
    box["home_pitchers"] = [p for p in box["pitchers"] if p["program_id"] == home_id]
    return _serve("college_game.html", box=box)


@app.route("/college/draft")
def college_draft_view():
    from o27v2 import college_league as _cl
    # The draft pool spans every unsigned graduate across ALL seasons —
    # after the annual rollover, the new current season has fresh
    # freshmen on its programs, but the graduates still belong to their
    # ORIGINAL (last-season) program row. Filtering to current season
    # by default returned an empty board for the most common use case
    # (right after rollover, when you actually want to sign the new
    # class). Now we default to None (= every unsigned graduate). The
    # `season` URL param still lets the user scope to a specific class
    # year for narrative views.
    requested_season = request.args.get("season", type=int)
    current_season = _college_current_season()
    position = request.args.get("position") or None
    if position not in _cl.DRAFT_POSITIONS:
        position = None
    perspective = _get_perspective()
    draft = _cl.draft_class(season=requested_season, position=position)

    # Paginate before the per-player report processing below — no point
    # building variance flags for rows we won't render.
    PER_PAGE = 50
    n_total = len(draft)
    page_count = max(1, (n_total + PER_PAGE - 1) // PER_PAGE)
    try:
        page = max(1, int(request.args.get("page", 1)))
    except (TypeError, ValueError):
        page = 1
    page = min(page, page_count)
    start = (page - 1) * PER_PAGE
    draft = draft[start:start + PER_PAGE]

    for p in draft:
        by_src: dict[str, dict] = {}
        for r in p["reports"]:
            by_src[r["source"]] = r
        p["report_service"] = by_src.get("service")
        # Only render the team report matching the current perspective —
        # no more "first team we found" which leaked an arbitrary team's
        # truth-projection. Default Service-only = single column view.
        p["report_perspective"] = by_src.get(perspective) if perspective.startswith("team:") else None
        # Per-attribute variance flags between Service and the picked team.
        flags: dict[str, bool] = {}
        if p["report_service"] and p["report_perspective"]:
            for k in ("grade_skill", "grade_contact", "grade_power",
                      "grade_eye", "grade_speed", "grade_pitcher_skill",
                      "grade_command", "grade_movement", "grade_stamina"):
                va = p["report_service"].get(k) or 0
                vb = p["report_perspective"].get(k) or 0
                if va and vb and abs(va - vb) >= 15:
                    flags[k] = True
        p["variance_flags"] = flags
    perspective_label = None
    if perspective.startswith("team:"):
        tid = int(perspective.split(":", 1)[1])
        row = db.fetchone("SELECT abbrev FROM teams WHERE id = ?", (tid,))
        if row:
            perspective_label = f"{row['abbrev']} Scout"
    pager_args: dict = {}
    if position:
        pager_args["position"] = position
    if requested_season is not None:
        pager_args["season"] = requested_season
    return _serve("college_draft.html", draft=draft,
                  position=position, positions=_cl.DRAFT_POSITIONS,
                  season=requested_season or current_season,
                  scoped_to_season=requested_season is not None,
                  perspective=perspective,
                  perspective_label=perspective_label,
                  perspective_options=_perspective_options(),
                  n_total=n_total, page=page, page_count=page_count,
                  pager_args=pager_args)


@app.route("/api/college/sign/<int:college_player_id>", methods=["POST"])
def api_college_sign(college_player_id: int):
    from o27v2 import college_league as _cl
    try:
        pro_id = _cl.sign_graduate_to_pro(college_player_id)
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for("college_draft_view"))
    flash(f"Signed → pro player #{pro_id}", "info")
    return redirect(url_for("player_detail", player_id=pro_id))


@app.route("/college/import")
def college_import_view():
    """Bulk-import workflow — preview every draft-eligible senior with
    their reports, and choose where to land them: FA pool (auction-
    ready) or directly on a specific team's roster.

    Like the draft board, the default pool spans every unsigned
    graduate (not just the current-season class) — after rollover, the
    just-graduated seniors are still tagged to their last-season
    program row, so filtering to current season would hide them.
    """
    from o27v2 import college_league as _cl
    requested_season = request.args.get("season", type=int)
    current_season = _college_current_season()
    position = request.args.get("position") or None
    if position not in _cl.DRAFT_POSITIONS:
        position = None
    draft = _cl.draft_class(season=requested_season, position=position)

    PER_PAGE = 50
    n_total = len(draft)
    page_count = max(1, (n_total + PER_PAGE - 1) // PER_PAGE)
    try:
        page = max(1, int(request.args.get("page", 1)))
    except (TypeError, ValueError):
        page = 1
    page = min(page, page_count)
    start = (page - 1) * PER_PAGE
    draft = draft[start:start + PER_PAGE]

    for p in draft:
        by_src: dict[str, dict] = {}
        for r in p["reports"]:
            by_src[r["source"]] = r
        p["report_service"] = by_src.get("service")
        p["report_first_team"] = next((v for k, v in by_src.items()
                                       if k.startswith("team:")), None)
    teams = db.fetchall(
        "SELECT id, name, league FROM teams ORDER BY league, name"
    ) if _table_exists("teams") else []
    pager_args: dict = {}
    if position:
        pager_args["position"] = position
    if requested_season is not None:
        pager_args["season"] = requested_season
    return _serve("college_import.html", draft=draft, teams=teams,
                  position=position, positions=_cl.DRAFT_POSITIONS,
                  season=requested_season or current_season,
                  scoped_to_season=requested_season is not None,
                  n_total=n_total, page=page, page_count=page_count,
                  pager_args=pager_args)


@app.route("/api/college/bulk-sign", methods=["POST"])
def api_college_bulk_sign():
    from o27v2 import college_league as _cl
    ids_raw = request.form.getlist("college_player_ids")
    if not ids_raw:
        flash("Pick at least one player to import.", "warning")
        return redirect(url_for("college_import_view"))
    try:
        ids = [int(s) for s in ids_raw]
    except (TypeError, ValueError):
        flash("Bad college player ids in form.", "error")
        return redirect(url_for("college_import_view"))
    mode = request.form.get("mode", "fa")
    team_id = request.form.get("team_id", type=int)
    if mode == "assigned" and not team_id:
        flash("Pick a team to assign these players to.", "warning")
        return redirect(url_for("college_import_view"))

    # 'fa_and_sign' = sign all to FA pool, then run the FA signing round
    # so teams actually pick them up. Internally still 'fa' for the
    # bulk_import_graduates call.
    base_mode = "fa" if mode in ("fa", "fa_and_sign") else mode
    result = _cl.bulk_import_graduates(ids, mode=base_mode, team_id=team_id)
    n = len(result["signed"])
    msg_parts = [f"Imported {n} college graduates"]
    if result["errors"]:
        msg_parts.append(f"({len(result['errors'])} errors)")

    if mode == "fa_and_sign":
        from o27v2 import fa_signing as _fas
        report = _fas.run_signing_round(scope="all",
            rng_seed=request.form.get("rng_seed", type=int) or 0)
        signed = report["total_signed"]
        msg_parts.append(f"→ FA signing round picked up {signed} (prospects + existing)")
        flash(" ".join(msg_parts) + ".", "info")
        return redirect(url_for("free_agents"))

    where = ("free-agent pool" if mode == "fa" else f"team #{team_id}")
    flash(" ".join(msg_parts) + f" → {where}.", "info")
    return redirect(url_for("free_agents") if mode == "fa"
                    else url_for("team_detail", team_id=team_id))


@app.route("/api/fa/sign-round", methods=["POST"])
def api_fa_sign_round():
    """Run a free-agent signing round across the current league.

    Scope ('all' default) covers both newly-signed college prospects
    (signed-from-college FAs) and the broader FA pool. Non-destructive:
    rostered players aren't touched, only FA pool entries move.
    """
    from o27v2 import fa_signing as _fas
    scope = request.form.get("scope") or request.args.get("scope") or "all"
    rng_seed = request.form.get("rng_seed", type=int) or 0
    report = _fas.run_signing_round(scope=scope, rng_seed=rng_seed)
    flash(f"FA signing round ({scope}): {report['total_signed']} signed across "
          f"{len(report['rounds'])} phase(s).", "info")
    return redirect(url_for("free_agents"))


@app.route("/api/college/rollover", methods=["POST"])
def api_college_rollover():
    from o27v2 import college_league as _cl
    season = request.form.get("season", type=int) or _college_current_season()
    if season is None:
        abort(400, "no college league seeded")
    next_season = season + 1
    _cl.annual_rollover(season, next_season,
                         rng_seed=request.form.get("rng_seed", type=int) or 0)
    _cl.generate_schedule(season=next_season)
    return redirect(url_for("college_view", season=next_season))


@app.route("/auction")
def auction_view():
    from o27v2 import auction as _auction
    from o27v2.transactions import current_season
    summary = _auction.get_auction()
    cfg = _active_config()
    # Phase E reconciliation history: group trade transactions from the
    # current season by detail-string (all moves in one fired trade share
    # the same detail), so the UI can render each trade as one row.
    season = current_season() if cfg else 1
    rows = db.fetchall(
        "SELECT t.game_date, t.event_type, t.detail, t.team_id, t.player_id, "
        "       p.name AS player_name, p.position AS player_position, "
        "       tm.abbrev AS team_abbrev "
        "FROM transactions t "
        "LEFT JOIN players p ON p.id = t.player_id "
        "LEFT JOIN teams tm ON tm.id = t.team_id "
        "WHERE t.season = ? AND t.event_type = 'trade' "
        "ORDER BY t.id DESC",
        (season,),
    )
    trade_groups: dict[str, list[dict]] = {}
    trade_order: list[str] = []
    for r in rows:
        key = f"{r['game_date']}|{r['detail']}"
        if key not in trade_groups:
            trade_groups[key] = []
            trade_order.append(key)
        trade_groups[key].append(dict(r))
    recon_trades = [{"date":   trade_groups[k][0]["game_date"],
                     "detail": trade_groups[k][0]["detail"],
                     "moves":  trade_groups[k]}
                    for k in trade_order]
    # When no auction has been run yet, render an eligibility preview
    # so the user can see exactly who'll be auctioned + the current FA
    # pool BEFORE pulling the trigger. Skip when an auction already
    # exists for this season — the results panels take over.
    preview = None
    if cfg and not summary:
        n_keepers = int((cfg.get("auction") or {}).get("keepers_per_team", 3))
        preview = _auction.preview_auction(n_keepers=n_keepers)
    return _serve("auction.html",
                  auction=summary,
                  has_league=bool(cfg),
                  recon_trades=recon_trades,
                  preview=preview,
                  config_summary=(cfg.get("auction") if cfg else None))


@app.route("/auction/live")
def auction_live_view():
    from o27v2 import auction as _auction
    feed = _auction.get_live_auction()
    cfg = _active_config()
    return _serve("auction_live.html",
                  feed=feed,
                  has_league=bool(cfg))


@app.route("/api/auction/live")
def api_auction_live():
    from o27v2 import auction as _auction
    feed = _auction.get_live_auction()
    if feed is None:
        return jsonify({"ok": False, "error": "No auction has been run yet."}), 404
    return jsonify({"ok": True, "feed": feed})


@app.route("/api/auction/run", methods=["POST"])
def api_auction_run():
    """Run the Vickrey auction against the current league state. Works
    for any league config; if the config has no `auction:` block we
    synthesize a minimal one so apply_auction's built-in defaults apply."""
    from o27v2 import auction as _auction
    cfg = _active_config()
    if not cfg:
        return jsonify({
            "ok": False,
            "error": "No active league. Create one from /new-league first.",
        }), 400
    cfg = dict(cfg)
    cfg.setdefault("auction", {"enabled": True})
    data = request.get_json(silent=True) or {}
    rng_seed = int(data.get("rng_seed") or 0)
    try:
        report = _auction.apply_auction(cfg, rng_seed=rng_seed)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    return jsonify({"ok": True, "auction": report})


@app.route("/api/auction/full-cycle", methods=["POST"])
def api_auction_full_cycle():
    """One-shot mid-season testing hook that chains the three steps the
    off-season engine doesn't run on its own: bulk-import every unsigned
    college graduate into the FA pool, run an FA signing round across
    prospects + existing FAs, then run the pro auction. Without this,
    college grads only land on rosters by manually clicking through
    college import → FA sign → auction or by waiting for a full season
    rollover."""
    from o27v2 import college_league as _cl
    from o27v2 import fa_signing as _fas
    from o27v2 import auction as _auction
    cfg = _active_config()
    if not cfg:
        return jsonify({
            "ok": False,
            "error": "No active league. Create one from /new-league first.",
        }), 400
    cfg = dict(cfg)
    cfg.setdefault("auction", {"enabled": True})
    data = request.get_json(silent=True) or {}
    rng_seed = int(data.get("rng_seed") or 0)

    grads = _cl.draft_class()
    grad_ids = [int(g["id"]) for g in grads]
    import_result = (_cl.bulk_import_graduates(grad_ids, mode="fa")
                     if grad_ids else
                     {"signed": [], "errors": []})

    signing_report = _fas.run_signing_round(scope="all", rng_seed=rng_seed)

    try:
        auction_report = _auction.apply_auction(cfg, rng_seed=rng_seed)
    except Exception as e:
        return jsonify({
            "ok": False,
            "error": f"auction failed: {e}",
            "imported_grads": len(import_result["signed"]),
            "fa_signings": signing_report["total_signed"],
        }), 500

    cut_report = _auction.apply_roster_cut()

    # Counts only — full structures (auction log, fa-round signings,
    # cut list) can balloon to MB-scale JSON for a full league, which
    # delays the browser's parse-then-redirect by tens of seconds and
    # makes the page feel hung. The reloaded /auction view pulls the
    # detail straight from the DB.
    return jsonify({
        "ok": True,
        "imported_grads": len(import_result["signed"]),
        "import_errors": len(import_result["errors"]),
        "fa_signings": signing_report["total_signed"],
        "auction": {
            "ok":        auction_report.get("ok"),
            "season":    auction_report.get("season"),
            "n_keepers": auction_report.get("n_keepers"),
            "n_pool":    auction_report.get("n_pool"),
            "n_sold":    auction_report.get("n_sold"),
            "n_unsold":  auction_report.get("n_unsold"),
        },
        "roster_cut": {
            "n_cut": cut_report.get("n_cut"),
            "cap":   cut_report.get("cap"),
        },
    })


@app.route("/api/names/backfill", methods=["POST"])
def api_names_backfill():
    """Buckshot rename pass over players + college_players. Renames any
    row whose `name` is empty / NULL / contains a junk token (e.g.
    'CB FF', 'PSV Arias', 'Roscoe sisters'). Replacement names come
    from the same US-region mixed-gender picker the rest of the league
    uses. Idempotent — re-running on a clean DB renames nothing."""
    from o27v2 import name_backfill as _nb
    data = request.get_json(silent=True) or {}
    rng_seed = int(data.get("rng_seed") or 0)
    try:
        report = _nb.backfill_junk_names(rng_seed=rng_seed)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    return jsonify({"ok": True, "report": report})


@app.route("/api/roster/cut", methods=["POST"])
def api_roster_cut():
    """Roster cut day — trim every team from the ROSTER_DRAFT_CAP=50
    post-auction window back to the ROSTER_FINAL_CAP=47 regular-season
    cap. Releases lowest-overall reserves to the FA pool; actives are
    never touched. Idempotent."""
    from o27v2 import auction as _auction
    try:
        report = _auction.apply_roster_cut()
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    return jsonify({"ok": True, "report": report})


@app.route("/api/trades/reconcile", methods=["POST"])
def api_trades_reconcile():
    """Run the Phase E post-auction trade reconciliation pass. Iteratively
    finds blockbuster / star-for-star / 3-cycle / surplus / arbitrage
    trades that fix depth-chart pathologies the auction couldn't unwind,
    rescoring from current state after each fire so no double-dips."""
    from o27v2 import post_auction_trades as _pat
    cfg = _active_config()
    if not cfg:
        return jsonify({
            "ok": False,
            "error": "No active league.",
        }), 400
    data = request.get_json(silent=True) or {}
    rng_seed = int(data.get("rng_seed") or 0)
    per_team_cap = int(data.get("per_team_cap") or _pat.PER_TEAM_CAP)
    try:
        report = _pat.run_post_auction_trades(
            rng_seed=rng_seed,
            per_team_cap=per_team_cap,
        )
    except Exception as e:
        app.logger.exception("post-auction trades failed: %s", e)
        return jsonify({"ok": False, "error": str(e)}), 500
    return jsonify({"ok": True, "report": report})


@app.route("/api/league-configs")
def api_league_configs():
    return jsonify(list(get_league_configs().values()))


@app.route("/api/health")
def api_health():
    return jsonify({"status": "ok"})


# ---------------------------------------------------------------------------
# League economy — budgets + demand + bid aggression
# ---------------------------------------------------------------------------

@app.route("/economy")
def economy_view():
    from o27v2 import economy as _econ
    from o27v2.transactions import current_season
    season = request.args.get("season", type=int) or current_season()
    cfg = _econ.get_config(season)
    budgets = _econ.all_budgets(season)
    # Sample asking prices at common overall grades so the user can
    # see what the demand_scale knob translates to.
    sample_grades = [(g, _econ.player_ask(g, season))
                     for g in (30, 40, 50, 55, 60, 65, 70, 75, 80)]
    return _serve("economy.html",
                  season=season, cfg=cfg, budgets=budgets,
                  sample_grades=sample_grades)


@app.route("/api/economy/save", methods=["POST"])
def api_economy_save():
    from o27v2 import economy as _econ
    from o27v2.transactions import current_season
    season = request.form.get("season", type=int) or current_season()
    budget = request.form.get("budget_per_team", type=int) or _econ.DEFAULT_BUDGET_PER_TEAM
    demand = request.form.get("demand_scale", type=float) or _econ.DEFAULT_DEMAND_SCALE
    aggro  = request.form.get("bid_aggression", type=float) or _econ.DEFAULT_BID_AGGRESSION
    # Clamp to sane ranges
    budget = max(1_000, min(10_000_000, budget))
    demand = max(0.1, min(5.0, demand))
    aggro  = max(0.1, min(2.0, aggro))
    _econ.set_config(season, budget, demand, aggro)
    flash(f"Economy updated for season {season} · "
          f"ƒ{budget:,}/team · demand ×{demand} · aggression ×{aggro}.",
          "info")
    return redirect(url_for("economy_view", season=season))


@app.route("/api/economy/init-budgets", methods=["POST"])
def api_economy_init_budgets():
    from o27v2 import economy as _econ
    from o27v2.transactions import current_season
    season = request.form.get("season", type=int) or current_season()
    force = bool(request.form.get("force"))
    n = _econ.init_budgets(season, force=force)
    action = "Reset" if force else "Initialized"
    flash(f"{action} budgets for {n} teams (season {season}).", "info")
    return redirect(url_for("economy_view", season=season))


# ---------------------------------------------------------------------------
# Financials — live FX board for the two in-game fictional currencies
# (guilder, zora) plus every real-world currency the game references.
# ---------------------------------------------------------------------------

@app.route("/financials", methods=["GET", "POST"])
def financials_view():
    from o27v2 import currency as cur
    from o27v2 import fx as _fx
    force = (request.method == "POST"
             and request.form.get("action") == "refresh")
    snap = _fx.apply_to_zora_basket(force=force)

    # ---- Zora basket: live math, per-component breakdown ----
    zora_components = []
    mult_total = 0.0
    for code, weight in cur.ZORA_BASKET_WEIGHTS.items():
        baseline = cur.ZORA_BASELINE_RATES.get(code, 1.0)
        current  = cur.ZORA_CURRENT_RATES.get(code, baseline) or baseline
        index    = baseline / current
        contrib  = weight * index
        mult_total += contrib
        zora_components.append({
            "code": code, "weight": weight,
            "baseline": baseline, "current": current,
            "index": index, "contrib": contrib,
        })
    raw_rate = cur.ZORA_USD_BASELINE * mult_total
    rate_clamped = cur.zora_usd()
    clamped = abs(raw_rate - rate_clamped) > 1e-6
    zora_panel = {
        "components": zora_components,
        "baseline_rate": cur.ZORA_USD_BASELINE,
        "multiplier":    mult_total,
        "raw_rate":      raw_rate,
        "rate":          rate_clamped,
        "floor":         cur.ZORA_USD_FLOOR,
        "ceil":          cur.ZORA_USD_CEIL,
        "clamped":       clamped,
        "reserve":       list(cur.ZORA_RESERVE_ASSETS),
    }

    # ---- Guilder basket: informational only (fixed-anchor currency) ----
    rates = (snap or {}).get("rates") or {}
    guilder_components = []
    for code, weight in cur.BASKET_WEIGHTS.items():
        nominal = cur.BASKET_NOMINAL_RATES.get(code)
        live    = rates.get(code)
        guilder_components.append({
            "code": code, "weight": weight,
            "nominal": nominal, "live": live,
        })
    guilder_panel = {
        "components":  guilder_components,
        "anchor":      f"ƒ{int(cur.GUILDER_PER_USD)} = $1 USD",
        "synthetic":   cur.basket_synthetic_usd_per_guilder(),
    }

    # ---- Cross-rate table: pairwise of the four headline currencies ----
    # Build a 4×4 grid of "1 row-unit = N column-units".
    cross_codes = [("ƒ", "Guilder", "guilder"),
                   ("₳", "Zora",    "zora"),
                   ("$", "USD",     "usd"),
                   ("€", "EUR",     "eur")]
    # Convert each into USD value of 1 unit, then derive cross.
    usd_per = {
        "guilder": 1.0 / cur.GUILDER_PER_USD,
        "zora":    cur.zora_usd(),
        "usd":     1.0,
        "eur":     1.0 / (cur.GUILDER_PER_EUR / cur.GUILDER_PER_USD),
    }
    cross = []
    for row_sym, row_label, row_key in cross_codes:
        row = {"sym": row_sym, "label": row_label, "cells": []}
        for _, _col_label, col_key in cross_codes:
            row["cells"].append(usd_per[row_key] / usd_per[col_key])
        cross.append(row)

    # ---- Full FX list (all tracked real-world rates) ----
    CURRENCY_NAMES = {
        "JPY": "Japanese Yen",          "KRW": "South Korean Won",
        "CNY": "Chinese Yuan",          "EUR": "Euro",
        "HTG": "Haitian Gourde",        "JMD": "Jamaican Dollar",
        "PHP": "Philippine Peso",       "GYD": "Guyanese Dollar",
        "TTD": "Trinidad & Tobago Dollar", "DOP": "Dominican Peso",
        "FJD": "Fijian Dollar",         "XCD": "Eastern Caribbean Dollar",
        "VUV": "Vanuatu Vatu",          "SGD": "Singapore Dollar",
        "CHF": "Swiss Franc",           "GBP": "British Pound",
        "CAD": "Canadian Dollar",       "AUD": "Australian Dollar",
        "BRL": "Brazilian Real",        "MXN": "Mexican Peso",
        "INR": "Indian Rupee",          "ZAR": "South African Rand",
        "TRY": "Turkish Lira",          "RUB": "Russian Ruble",
    }
    fx_rows = []
    for code in _fx.TRACKED_SYMBOLS:
        fx_rows.append({
            "code": code,
            "name": CURRENCY_NAMES.get(code, code),
            "rate": rates.get(code),
            "in_zora_basket":    code in cur.ZORA_BASKET_WEIGHTS,
            "in_guilder_basket": code in cur.BASKET_WEIGHTS,
            "in_reserve":        code in cur.ZORA_RESERVE_ASSETS,
            "excluded_ruble":    code == "RUB",
        })

    # ---- Format the as-of / age strings for display ----
    import datetime as _dt
    as_of_str = (snap or {}).get("as_of") or "no live fetch yet"
    fetched_at = (snap or {}).get("fetched_at") or 0
    if fetched_at:
        age_sec = int(_dt.datetime.utcnow().timestamp() - fetched_at)
    else:
        age_sec = None

    return _serve(
        "financials.html",
        snap=snap,
        as_of=as_of_str,
        fetched_age_sec=age_sec,
        zora_panel=zora_panel,
        guilder_panel=guilder_panel,
        cross=cross,
        fx_rows=fx_rows,
        zora_symbol=cur.ZORA_SYMBOL,
        zora_code=cur.ZORA_CODE,
        guilder_symbol=cur.GUILDER,
    )
