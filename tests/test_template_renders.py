"""Verify every modified template renders without Jinja errors against
the tiny fixture DB. Catches missing fields, typos, and {% if %} bugs."""
import os
import tempfile

import pytest


@pytest.fixture(scope="module")
def tiny_db_app():
    """Build a tiny DB and yield a Flask test client."""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    os.unlink(path)
    previous_path = os.environ.get("O27V2_DB_PATH")
    os.environ["O27V2_DB_PATH"] = path
    import importlib
    import o27v2.db as db_mod
    importlib.reload(db_mod)
    db_mod.init_db()

    with db_mod.get_conn() as conn:
        c = conn.cursor()
        c.execute(
            "INSERT INTO teams(name, abbrev, city, division, league, park_hr, park_hits)"
            " VALUES ('Astros','HOU','Houston','AL West','AL', 1.05, 1.02)"
        )
        c.execute(
            "INSERT INTO teams(name, abbrev, city, division, league, park_hr, park_hits)"
            " VALUES ('Tigers','DET','Detroit','AL Central','AL', 0.92, 0.97)"
        )
        c.execute("INSERT INTO players(team_id, name, position, is_pitcher) VALUES (1, 'A. Bat', 'SS', 0)")
        c.execute("INSERT INTO players(team_id, name, position, is_pitcher) VALUES (1, 'P. Cher', 'P', 1)")
        c.execute("INSERT INTO players(team_id, name, position, is_pitcher) VALUES (2, 'D. Bat', 'OF', 0)")
        c.execute("INSERT INTO players(team_id, name, position, is_pitcher) VALUES (2, 'E. Cher', 'P', 1)")

        for i in range(3):
            c.execute(
                "INSERT INTO games(season, game_date, home_team_id, away_team_id, home_score, away_score, winner_id, played)"
                " VALUES (?, ?, 2, 1, 2, 5, 1, 1)",
                (1, f"2026-04-{i+1:02d}"),
            )
        for gid in (1, 2, 3):
            c.execute(
                "INSERT INTO game_pitcher_stats(game_id, team_id, player_id, phase, batters_faced, outs_recorded, hits_allowed, runs_allowed, er, bb, k, hr_allowed, fo_induced, hbp_allowed, unearned_runs, is_starter)"
                " VALUES (?, 1, 2, 0, 30, 27, 5, 2, 2, 1, 8, 1, 1, 0, 0, 1)",
                (gid,),
            )
            c.execute(
                "INSERT INTO game_pitcher_stats(game_id, team_id, player_id, phase, batters_faced, outs_recorded, hits_allowed, runs_allowed, er, bb, k, hr_allowed, fo_induced, hbp_allowed, unearned_runs, is_starter)"
                " VALUES (?, 2, 4, 0, 33, 27, 8, 5, 5, 3, 5, 1, 0, 0, 0, 1)",
                (gid,),
            )
            c.execute(
                "INSERT INTO game_batter_stats(game_id, team_id, player_id, phase, pa, ab, runs, hits, doubles, hr, rbi, bb, k)"
                " VALUES (?, 1, 1, 0, 5, 5, 1, 2, 1, 0, 1, 0, 1)",
                (gid,),
            )
            c.execute(
                "INSERT INTO game_batter_stats(game_id, team_id, player_id, phase, pa, ab, hits)"
                " VALUES (?, 2, 3, 0, 3, 3, 0)",
                (gid,),
            )
        conn.commit()

    # Re-import so the app picks up the new DB.
    import o27v2.web.app as web_app
    importlib.reload(web_app)
    web_app.app.config["TESTING"] = True
    client = web_app.app.test_client()
    yield client

    os.unlink(path)
    if previous_path is None:
        os.environ.pop("O27V2_DB_PATH", None)
    else:
        os.environ["O27V2_DB_PATH"] = previous_path
    importlib.reload(db_mod)


def test_leaders_page_renders(tiny_db_app):
    r = tiny_db_app.get("/leaders")
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert "wRC+" in body
    assert "xRA+" in body
    assert "GSc Index" in body or "GSc Idx" in body
    assert "WPA" in body
    assert "Hit Streak" in body or "Streak" in body


def test_player_page_renders_for_pitcher(tiny_db_app):
    r = tiny_db_app.get("/player/2")  # P. Cher
    assert r.status_code == 200, r.get_data(as_text=True)[:500]
    body = r.get_data(as_text=True)
    assert "xRA+" in body
    assert "GSc Idx" in body


def test_player_page_renders_for_batter(tiny_db_app):
    r = tiny_db_app.get("/player/1")  # A. Bat
    assert r.status_code == 200, r.get_data(as_text=True)[:500]
    body = r.get_data(as_text=True)
    assert "wRC+" in body


def test_team_page_renders(tiny_db_app):
    r = tiny_db_app.get("/team/1")
    assert r.status_code == 200, r.get_data(as_text=True)[:500]
    body = r.get_data(as_text=True)
    assert "wRC+" in body
    assert "xRA+" in body


def test_stats_browse_renders(tiny_db_app):
    for view in ("default", "advanced", "all"):
        r = tiny_db_app.get(f"/stats?view={view}")
        assert r.status_code == 200, f"view={view}: {r.get_data(as_text=True)[:500]}"


def test_schedule_renders_with_league_filter(tiny_db_app):
    # Bare page, a league scope, and a team scope must all render cleanly.
    for qs in ("", "?league=AL", "?team=1", "?league=AL&status=played"):
        r = tiny_db_app.get(f"/schedule{qs}")
        assert r.status_code == 200, f"qs={qs!r}: {r.get_data(as_text=True)[:500]}"


def test_standings_renders_with_league_filter(tiny_db_app):
    for qs in ("", "?league=AL", "?league=all"):
        r = tiny_db_app.get(f"/standings{qs}")
        assert r.status_code == 200, f"qs={qs!r}: {r.get_data(as_text=True)[:500]}"


def test_transactions_renders_with_league_filter(tiny_db_app):
    for qs in ("", "?league=AL", "?league=all", "?team=1&league=AL"):
        r = tiny_db_app.get(f"/transactions{qs}")
        assert r.status_code == 200, f"qs={qs!r}: {r.get_data(as_text=True)[:500]}"


def test_league_scope_cookie_persists(tiny_db_app):
    # An explicit ?league= is written to the league_pref cookie so the scope
    # follows the user to the next page.
    r = tiny_db_app.get("/standings?league=AL")
    cookie = r.headers.get("Set-Cookie", "")
    assert "league_pref=AL" in cookie, cookie


def test_compare_page_renders(tiny_db_app):
    r = tiny_db_app.get("/compare?ids=1,2")
    assert r.status_code == 200, r.get_data(as_text=True)[:500]
    body = r.get_data(as_text=True)
    assert "wRC+" in body
    assert "xRA+" in body


def test_season_archive_schema_has_new_columns(tiny_db_app):
    """The migration on init_db must add the new columns to existing
    season_batting_leaders / season_pitching_leaders rows, even on
    pre-existing DBs that were created before this batch.
    """
    from o27v2 import db
    bcols = {r["name"] for r in db.fetchall(
        "SELECT name FROM pragma_table_info('season_batting_leaders')"
    )}
    assert {"wrc_plus", "wpa", "li_avg"} <= bcols
    pcols = {r["name"] for r in db.fetchall(
        "SELECT name FROM pragma_table_info('season_pitching_leaders')"
    )}
    assert {"wera_plus", "gsc_index", "wpa", "li_avg"} <= pcols


def test_season_archive_writer_runs_end_to_end(tiny_db_app):
    """Snapshotting a season must not raise (regression: pre-fix code
    sorted pitching rows by `xfip`, which `_aggregate_pitcher_rows`
    never stamps — it stamps `xra`. The writer crashed with KeyError).
    """
    from o27v2 import db
    from o27v2 import season_archive
    db.execute(
        "INSERT INTO seasons(id, season_number, year) VALUES (?, ?, ?)",
        (1, 1, 2026),
    )
    # Should not raise.
    season_archive._snapshot_leaders(season_id=1)

    bat = db.fetchall("SELECT * FROM season_batting_leaders WHERE season_id = 1")
    pit = db.fetchall("SELECT * FROM season_pitching_leaders WHERE season_id = 1")
    assert bat, "writer produced no batting leaders"
    assert pit, "writer produced no pitching leaders"
    # New sort categories are present.
    bat_cats = {r["category"] for r in bat}
    pit_cats = {r["category"] for r in pit}
    # New archives use OPS+ for both full and lite sims. Legacy archives
    # retain wRC+ and the season page falls back to it when OPS+ is absent.
    assert "ops_plus" in bat_cats
    assert all(r["ops_plus"] is not None for r in bat if r["category"] == "ops_plus")
    assert "wera_plus" in pit_cats
    assert "gsc_index" in pit_cats
    assert "xra"       in pit_cats   # renamed from "xfip"
    assert "xfip"     not in pit_cats


# ---------------------------------------------------------------------------
# Substitution model — schema, renderer, and footnote tests
# ---------------------------------------------------------------------------

def test_entered_inning_column_migrated(tiny_db_app):
    """The substitution model adds entered_inning to game_batter_stats.
    Init must run the ALTER for existing DBs, not just CREATE."""
    from o27v2 import db
    cols = {r["name"] for r in db.fetchall(
        "SELECT name FROM pragma_table_info('game_batter_stats')"
    )}
    assert "entered_inning" in cols
    assert "entry_type" in cols
    assert "replaced_player_id" in cols


def _row(pid, name, pos, **kw):
    """Minimal batting row stub for renderer tests."""
    base = dict(
        player_id=pid, player_name=name, position=pos, box_position=pos,
        ab=0, runs=0, hits=0, doubles=0, triples=0, hr=0, rbi=0, bb=0,
        k=0, stays=0, pa=0, entry_type="starter", replaced_player_id=None,
        entered_inning=0,
    )
    base.update(kw)
    return base


def test_box_score_indents_ph_with_footnote():
    """A PH row indents under the replaced starter, shows position 'ph',
    gets a footnote letter prefix 'a-', and the footnote block emits
    the outcome (struck out / singled / walked) + replaced player + inning."""
    from o27v2.web.box_score import render_batting_table, _sub_footnotes_for
    rows = [
        _row(1, "Rodriguez", "3b", ab=3, hits=1, pa=3),
        _row(2, "Matsui", "3b", ab=1, k=1, pa=1,
             entry_type="PH", replaced_player_id=1, entered_inning=7),
        _row(3, "Sheffield", "rf", ab=4, hits=2, pa=4),
    ]
    out = render_batting_table("Yankees", rows)
    assert "Rodriguez" in out
    # PH row indented and labeled "ph", lettered 'a-'.
    assert "  a-Matsui" in out
    assert " ph " in out

    fn = _sub_footnotes_for(rows)
    assert "a-Struck out for Rodriguez in the 7th." in fn


def test_box_score_pr_row_labeled_and_footnoted():
    """A PR with 0 AB renders position 'pr' and the footnote reads
    'Ran for X in the Yth.' Sanity: lineup-order letter assignment."""
    from o27v2.web.box_score import render_batting_table, _sub_footnotes_for
    rows = [
        _row(10, "Skanes", "cf", ab=2, hits=1, pa=2),
        _row(11, "Vargas", "cf", ab=0, pa=0, sb=1,
             entry_type="PR", replaced_player_id=10, entered_inning=8),
    ]
    out = render_batting_table("PawSox", rows)
    assert "  a-Vargas" in out
    assert " pr " in out
    fn = _sub_footnotes_for(rows)
    assert fn == "  a-Ran for Skanes in the 8th."


def test_box_score_multiple_subs_get_sequential_letters():
    """Two subs on the same team get a-, b- in lineup order."""
    from o27v2.web.box_score import _sub_footnotes_for
    rows = [
        _row(1, "Jeter", "ss", ab=4, hits=2, pa=4),
        _row(2, "Rodriguez", "3b", ab=3, pa=3),
        _row(3, "Matsui", "3b", ab=1, hits=1, pa=1,
             entry_type="PH", replaced_player_id=2, entered_inning=7),
        _row(4, "Sheffield", "rf", ab=3, hits=1, pa=4),
        _row(5, "Posada", "c", ab=2, pa=2),
        _row(6, "Stinnett", "c", ab=0, pa=0,
             entry_type="DEF", replaced_player_id=5, entered_inning=9),
    ]
    fn = _sub_footnotes_for(rows)
    assert "a-Singled for Rodriguez in the 7th." in fn
    assert "b-Replaced Posada at C in the 9th." in fn


def test_box_score_chained_sub_names_prior_sub():
    """A sub that comes in for another sub (chained substitution) must
    name the prior sub, not render '—'. Regression: the footnote lookup
    map was built from starters only, so a PR-for-a-PH (and the next sub
    in the same slot) resolved to an em-dash."""
    from o27v2.web.box_score import _sub_footnotes_for
    rows = [
        _row(1, "Macarambon", "p", ab=2, hits=2, pa=2),
        # PH comes in for the starter.
        _row(2, "Romato", "ph", ab=1, hits=1, pa=1,
             entry_type="PH", replaced_player_id=1, entered_inning=5),
        # PR comes in for the PH — replaced_player_id points at the sub.
        _row(3, "Tiu", "pr", ab=0, pa=0,
             entry_type="PR", replaced_player_id=2, entered_inning=5),
    ]
    fn = _sub_footnotes_for(rows)
    assert "a-Singled for Macarambon in the 5th." in fn
    assert "b-Ran for Romato in the 5th." in fn
    assert "—" not in fn


def test_box_score_annotations_show_season_xbh_totals():
    """2B/3B/HR annotation lines carry the player's season-to-date total in
    parens (newspaper convention), not the game count. A multi-XBH game
    renders as 'Konan 2 (9)' = two doubles today, nine on the season."""
    from o27v2.web.box_score import render_batting_annotations
    rows = [
        _row(1, "Konan", "3b", doubles=2, hr=1, cs=1, e=1, hbp=1, gidp=1,
             **{"season_doubles": 9, "season_hr": 8, "season_cs": 2,
                "season_e": 3, "season_hbp": 5, "season_gidp": 2}),
        _row(2, "Beard", "rf", doubles=1, **{"season_doubles": 3}),
        _row(3, "Yongwa", "cf", triples=1, sb=2,
             **{"season_triples": 2, "season_sb": 7}),
    ]
    out = render_batting_annotations(rows)
    assert "2B: Konan 2 (9), Beard (3)." in out
    assert "3B: Yongwa (2)." in out
    assert "HR: Konan (8)." in out
    assert "SB: Yongwa 2 (7)." in out
    # Every remaining counting line is season-accumulated too.
    assert "CS: Konan (2)." in out
    assert "E: Konan (3)." in out
    assert "HBP: Konan (5)." in out
    assert "GIDP: Konan (2)." in out


def test_box_score_pitcher_decision_carries_season_record():
    """The W/L decision shows the pitcher's season W-L through this game —
    '(W, 5-3)' — when a season_wl map is supplied, and degrades to a bare
    '(W)' when it isn't (e.g. tournament boxes)."""
    from o27v2.web.box_score import render_pitching_table
    pit = [{"player_id": 10, "player_name": "S. Morii", "batters_faced": 33,
            "outs_recorded": 27, "hits_allowed": 13, "runs_allowed": 5,
            "er": 5, "bb": 5, "k": 14, "hr_allowed": 0, "pitches": 116}]
    with_rec = render_pitching_table("Brewers", pit, decisions={10: "W"},
                                     season_wl={10: {"w": 5, "l": 3}})
    assert "Morii (W, 5-3)" in with_rec
    bare = render_pitching_table("Brewers", pit, decisions={10: "W"})
    assert "Morii (W)" in bare and "Morii (W," not in bare


def test_box_text_annotations_and_decision_are_cumulative():
    """The plaintext export renderer (box_text) accumulates season totals
    too: 2B/3B/HR parentheticals and the pitcher decision's W-L record."""
    from o27v2.web.box_text import _batting_annotations, _pitching_block
    rows = [
        {"player_id": 1, "player_name": "E. Konan", "doubles": 2, "hr": 1,
         "cs": 1, "gidp": 1, "season_doubles": 9, "season_hr": 8,
         "season_cs": 2, "season_gidp": 4},
        {"player_id": 3, "player_name": "N. Yongwa", "triples": 1, "sb": 1,
         "season_triples": 2, "season_sb": 7},
    ]
    ann = "\n".join(_batting_annotations(rows))
    assert "2B: E. Konan 2 (9)." in ann
    assert "3B: N. Yongwa (2)." in ann
    assert "SB: N. Yongwa (7)." in ann
    assert "HR: E. Konan (8)" in ann
    assert "CS: E. Konan (2)." in ann
    assert "GIDP: E. Konan (4)." in ann

    pit = [{"player_id": 10, "player_name": "S. Morii", "batters_faced": 33,
            "pitches": 116, "outs_recorded": 27, "hits_allowed": 13,
            "runs_allowed": 5, "er": 5, "bb": 5, "k": 14, "hr_allowed": 0,
            "gsc_avg": 63}]
    block = "\n".join(_pitching_block("Brewers", pit, win_pid=10,
                                      lose_pid=None, denom_outs=27,
                                      season_wl={10: {"w": 5, "l": 3}}))
    assert "S. Morii (W, 5-3)" in block


def test_game_notes_state_batting_order():
    """The notes footer spells out whether the home team batted first or
    second so a reader can't misread an un-batted line-score cell. Omitted
    when the choice is unknown (legacy rows)."""
    from o27v2.web.box_score import render_game_notes
    second = render_game_notes(
        dict(home_bats_first=0, home_name="Ho Chi Minh", away_name="Bangkok"))
    assert "Ho Chi Minh (home) batted second; Bangkok batted first." in second
    first = render_game_notes(
        dict(home_bats_first=1, home_name="Ho Chi Minh", away_name="Bangkok"))
    assert "Ho Chi Minh (home) batted first; Bangkok batted second." in first
    unknown = render_game_notes(dict(home_name="X", away_name="Y"))
    assert "Batting order" not in unknown


def test_pr_with_ab_but_no_pa_raises():
    """The PR=AB=0 invariant: a PR with ab>0 but pa==0 indicates a
    sim-side stat-accounting bug. Renderer must surface this loudly
    rather than silently emit a corrupt box score."""
    import pytest
    from o27v2.web.box_score import render_batting_table
    rows = [
        _row(10, "Skanes", "cf", ab=2, hits=1, pa=2),
        _row(11, "Vargas", "cf", ab=3, pa=0,  # corrupt: AB without PA
             entry_type="PR", replaced_player_id=10, entered_inning=8),
    ]
    with pytest.raises(AssertionError, match="ab=3 but pa=0"):
        render_batting_table("PawSox", rows)


def test_phase_delta_preserves_entry_type_tags():
    """Regression: _stat_delta() must propagate entry_type,
    replaced_player_id, and entered_inning from the cumulative bstat to
    the per-phase delta row, not just the counter fields. Previously
    the delta was constructed as a fresh BatterStats — losing every
    PH/PR/DEF/joker tag between the renderer's _batter_stats dict and
    the rows o27v2/sim.py persists to the DB."""
    from dataclasses import replace
    from o27.stats.batter import BatterStats
    from o27.render.render import Renderer

    end = BatterStats(player_id="42", name="Hobby")
    end.entry_type = "joker"
    end.replaced_player_id = "17"
    end.entered_inning = 5
    end.pa = 8
    end.ab = 7
    end.hits = 3

    delta = Renderer._stat_delta(end, None)
    assert delta.entry_type == "joker"
    assert delta.replaced_player_id == "17"
    assert delta.entered_inning == 5
    # Counter fields should still diff correctly.
    assert delta.pa == 8
    assert delta.ab == 7

    # And against a prior snapshot (mid-game): counter fields diff,
    # identity tags keep the current value (entry_type can flip a player
    # from 'starter' to 'PH' partway through but never back).
    prev = replace(end)
    prev.entry_type = "starter"   # mid-PA snapshot before they were subbed
    prev.pa = 0
    prev.ab = 0
    prev.hits = 0
    delta2 = Renderer._stat_delta(end, prev)
    assert delta2.entry_type == "joker"   # current tag, not prev
    assert delta2.pa == 8


def test_starter_with_no_entry_has_no_letter():
    """Starters never get a footnote letter. Subs without lineup
    indentation context (legacy rows missing replaced_player_id) still
    get assigned a letter so the indent-block reads consistently."""
    from o27v2.web.box_score import render_batting_table, _sub_footnotes_for
    rows = [
        _row(1, "Jeter", "ss", ab=4, hits=2, pa=4),
        _row(2, "Cano", "2b", ab=4, hits=1, pa=4),
    ]
    out = render_batting_table("Yankees", rows)
    # Starters should NOT have "a-" or "b-" prefixes.
    for line in out.splitlines():
        assert not line.lstrip().startswith("a-")
        assert not line.lstrip().startswith("b-")
    fn = _sub_footnotes_for(rows)
    assert fn == ""
