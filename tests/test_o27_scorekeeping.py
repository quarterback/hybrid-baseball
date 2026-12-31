"""Cross-check the engine, rendered lines, old saves and season summaries."""
import sqlite3

import pytest

from o27.engine.game import _set_fielding_pitcher
from o27.engine.pa import apply_event
from o27.engine.state import GameState
from o27.engine.weather import Weather
from o27.main import make_bears, make_foxes
from o27.render.render import Renderer
from o27v2 import db
from o27v2.web.box_score import render_line_score


def play(event):
    state = GameState(visitors=make_foxes(), home=make_bears())
    state.first_batting_team, state.second_batting_team = state.visitors, state.home
    _set_fielding_pitcher(state)
    if event["type"] == "sac_bunt":
        runner = state.visitors.lineup[1].player_id
        state.bases[2 if event["outcome"].startswith("squeeze") else 0] = runner
    if event["type"] == "catchers_balk":
        state.count.balls = 3
    renderer = Renderer()
    ctx = renderer.capture_context(state)
    apply_event(state, event)
    renderer.render_event(event, ctx, state)
    batter = renderer.batter_stats[ctx["batter"].player_id]
    assert batter.pa == state.pitcher_spell_count == 1
    assert sum(state.pitcher_bf_tto_this_spell) == sum(state.pitcher_bf_arc_this_spell) == 1
    return state, batter


@pytest.mark.parametrize("outcome", [
    "hit", "sacrifice", "lead_out", "out_productive", "fail",
    "squeeze_score_hit", "squeeze_score", "squeeze_hold", "squeeze_miss",
])
def test_bunt_is_one_completed_appearance(outcome):
    state, batter = play(dict(type="sac_bunt", outcome=outcome, bunt_type="sac"))
    assert state.pitcher_pitches_this_spell == 1
    assert batter.ab + batter.sh == 1
    assert batter.bunt_att == 1
    assert state.pitcher_h_this_spell == batter.hits == batter.bunt_hits == int(
        outcome in ("hit", "squeeze_score_hit")
    )


@pytest.mark.parametrize("safe", [True, False])
def test_dropped_strike(safe):
    state, batter = play(dict(type="dropped_third_strike", safe=safe))
    assert batter.k == state.pitcher_k_this_spell == batter.ab == 1
    assert batter.outs_recorded == state.outs == int(not safe)


def test_catcher_awards():
    state, batter = play(dict(type="catcher_interference"))
    assert batter.ci == state.pitcher_ci_this_spell == 1
    assert batter.ab == batter.bb == 0
    state, batter = play(dict(type="catchers_balk"))
    assert batter.bb == state.pitcher_bb_this_spell == 1
    assert batter.ab == 0


def test_returns_and_tiebreakers():
    def line(runs):
        return dict(runs=dict(enumerate(runs)), total_r=sum(runs), total_h=0, total_e=0)

    game = dict(away_seconds_used=4, home_seconds_used=3, super_inning=0)
    score = render_line_score(game, [0, 1, 2], line([10, 0, 4]), line([62, 0, 0]))
    assert score.splitlines()[0].split() == ["REG", "SEC", "R", "H", "E"]
    assert score.splitlines()[1].split()[1:4] == ["10", "4", "14"]
    game.update(super_inning=3)
    assert "SEC  SI1" in render_line_score(game, [0, 1, 2, 3], line([6, 0, 0, 0]), line([6, 0, 0, 1]))
    game.update(away_seconds_used=0, home_seconds_used=0, super_inning=1)
    score = render_line_score(game, [0, 1], line([6, 0]), line([6, 1]))
    assert "SI1" in score and "SEC" not in score
    game.update(super_inning=0)
    score = render_line_score(game, [0, 1], line([6]), line([6, 1]))
    assert "SEC" in score and score.splitlines()[1].split()[2] == "-"


@pytest.fixture
def ledger():
    conn = sqlite3.connect(":memory:")
    conn.executescript(db.SCHEMA)
    yield conn
    conn.close()


@pytest.mark.parametrize("pa,h,bf,ha", [
    (41, 18, 37, 16), (78, 41, 76, 41), (32, 3, 31, 2),
    (34, 9, 32, 7), (23, 3, 21, 2),
])
def test_repair_requires_complete_bunt_log(ledger, pa, h, bf, ha):
    ledger.execute("""INSERT INTO game_batter_stats
        (game_id,team_id,player_id,phase,pa,ab,hits,bunt_att,bunt_hits)
        VALUES (1,1,10,0,?,?,?,?,?)""", (pa, pa, h, pa-bf, h-ha))
    ledger.execute("""INSERT INTO game_pitcher_stats
        (game_id,team_id,player_id,phase,batters_faced,hits_allowed)
        VALUES (1,2,20,0,?,?)""", (bf, ha))
    for i in range(pa-bf):
        assert db._restore_logged_bunts(ledger) == 0
        ledger.execute("""INSERT INTO game_bunt_log
            (game_id,team_id,batter_id,pitcher_id,phase,outcome,outs_before)
            VALUES (1,1,10,20,0,?,?)""", ("hit" if i < h-ha else "fail", i * 7))
    assert db._restore_logged_bunts(ledger) == 1
    assert db._restore_logged_bunts(ledger) == 0
    assert ledger.execute("""SELECT batters_faced,hits_allowed,singles_allowed,pitches,
        bf_arc1+bf_arc2+bf_arc3,bf_unclassified FROM game_pitcher_stats""").fetchone() == (
        pa, h, h-ha, pa-bf, pa-bf, pa-bf)


def test_regulation_expectancy_includes_non_contact_runs(ledger, monkeypatch):
    from o27v2.analytics.run_expectancy import _iter_halves, build_re_table
    from o27v2.analytics.linear_weights import _build_re_full

    ledger.row_factory = sqlite3.Row
    monkeypatch.setattr(db, "fetchall", lambda sql: [dict(r) for r in ledger.execute(sql)])
    ledger.execute("""INSERT INTO games (id, game_date, home_team_id, away_team_id, home_bats_first)
        VALUES (1, '2026-07-12', 1, 2, 1)""")
    ledger.executemany("""INSERT INTO game_batter_stats (game_id,team_id,player_id,phase,runs)
        VALUES (1,?,?,?,?)""", [(1,10,0,6), (2,20,0,6), (2,20,1,1)])
    ledger.executemany("""INSERT INTO game_pa_log
        (game_id,team_id,batter_id,phase,ab_seq,swing_idx,choice,outs_before,bases_before,
         score_diff_before,runs_scored) VALUES (1,2,?,0,?,1,'run',?,0,?,1)""",
        [(20,2,8,-5), (21,1,10,-3)])
    assert [r["future_runs"] for r in next(_iter_halves([2]))] == [5, 3]
    assert build_re_table([2])["league_avg_runs_per_half"] == 6
    assert _build_re_full([2])[0] == {(0,8): 5, (0,10): 3}


def test_rank_uncapped_games_and_describe_rain():
    from o27v2.web.app import _batter_game_score
    big = _batter_game_score(11, 10, 0, 0, 5, 18, 16, 0, 0)
    smaller = _batter_game_score(9, 8, 0, 0, 3, 12, 9, 0, 2)
    assert big > smaller > 100
    weather = Weather(cloud="clear", precip="heavy", humidity="dry")
    for label in (weather.short_label(), weather.box_score_line()):
        assert "rain" in label and "clear" not in label and "dry" not in label
