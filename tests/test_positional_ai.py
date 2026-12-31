"""Game-day cards are temporary. Only offseason assignments touch the save."""
import itertools
from types import SimpleNamespace

import pytest

from o27.engine import defense, power_play, prob
from o27v2 import db, development, positions, ratings, scout, sim


def player(pid, pos, bat=50, glove=40, **extra):
    return dict(id=pid, name=f"Player {pid}", position=pos, is_pitcher=int(pos == "P"),
                skill=bat, contact=bat, power=bat, eye=bat, speed=50, baserunning=50,
                defense=glove, defense_infield=glove, defense_outfield=glove,
                defense_catcher=glove, game_calling=glove, arm=glove, pitcher_skill=50,
                stay_aggressiveness=.5, contact_quality_threshold=.5, **extra)


def starters():
    return [player(i, pos) for i, pos in enumerate(positions.FIELD, 1)]


def test_optimal_unique_assignment():
    scores = [[9, 8, 2, 0], [9, 1, 0, 1], [1, 2, 2, 0]]
    jobs = positions._match(scores)
    assert len(set(jobs.values())) == 3
    assert sum(row[jobs[i]] for i, row in enumerate(scores)) == max(
        sum(row[assignment[i]] for i, row in enumerate(scores))
        for assignment in itertools.permutations(range(4), 3))


def test_sticky_close_call_and_clear_upgrade():
    regulars = starters()
    utility = player(9, "UT", 55, role_field_pos="SS")
    # Hold tactical coverage constant while comparing two candidates for SS.
    rows = regulars + [utility] + [player(i, "UT", 60, 20) for i in range(10, 13)]
    assert dict(positions.assign(rows))["SS"] == 5
    assert dict(positions.assign(rows, offseason=True))["SS"] == 9
    utility.update(skill=56, contact=56, power=56, eye=56)
    assert dict(positions.assign(rows))["SS"] == 9
    utility.update(habit_cup=0, hits=0, age=40)
    assert dict(positions.assign(rows[::-1]))["SS"] == 9
    assert utility["position"] == "UT"


def test_two_shortstops_open_third_and_emergency():
    rows = starters()
    rows[3] = player(4, "SS", glove=90, role_field_pos="3B")
    rows[4].update(role_field_pos="3B")
    plan = dict(positions.assign(rows))
    assert (plan["SS"], plan["3B"]) == (4, 5)
    assert positions.assign(rows[::-1]) == positions.assign(rows)
    for p in rows:
        p["role_field_pos"] = ""
    assert set(dict(positions.assign(rows))) == set(positions.FIELD)
    assert rows[3]["position"] == rows[4]["position"] == "SS"


def test_game_rest_injury_and_actual_catcher():
    rows = starters() + [player(9, "P"), player(10, "UT", 45, 55, role_field_pos="C")]
    rows[1]["defense_catcher"] = 95
    team = dict(name="Test", id=12)
    def build(pool, **kw):
        return sim._db_team_to_engine(team, pool, "home", **kw)
    def lineup(t):
        return {p.game_position: int(p.player_id) for p in t.lineup}
    healthy = build(rows)
    assert lineup(healthy)["C"] == 1
    injured = build(rows[1:])
    assert lineup(injured)["C"] == 10
    assert injured.catcher_arm == scout.to_unit(55)
    state = SimpleNamespace(fielding_team=injured)
    assert prob._fielding_catcher(state).player_id == "10"
    assert prob._catcher_arm_eff(state) == scout.to_unit(55)
    assert injured.defense_weight_sum == pytest.approx(
        sum(defense.positional_weight(slot) for slot in positions.FIELD))
    assert injured.defense_weighted_sum == pytest.approx(sum(
        defense.positional_weight(p.game_position) * defense.position_defense_rating(p, p.game_position)
        for p in injured.lineup if p.game_position != "P"))
    rested = build(rows, game_date="2026-07-12", position_workload={1: {"consecutive_starts": 10}})
    assert lineup(rested)["C"] == 10
    assert lineup(build(rows)) == lineup(healthy)
    assert rows[-1]["position"] == "UT"
    assert not {p.player_id for p in healthy.lineup} & {p.player_id for p in healthy.jokers_available}


@pytest.mark.parametrize("flags", [{"is_joker": 1}, {"roster_slot": "joker"},
                                    {"position": "DH"}, {"position": "J"}])
def test_legacy_roles_never_limit_fielding(flags):
    p = dict(player(9, "C", 95, 95, role_field_pos="SS,C"), **flags)
    values = ratings.Pool(starters(), False).grade(p)["values"]
    assert values["overall"] > values["off"]
    assert ratings.defensive_value(ratings.tools(p), "J") == 0
    assert dict(positions.assign(starters() + [p]))["C"] == 9


def test_joker_exchange_and_power_play():
    rows = starters()
    rows[0] = player(1, "C", bat=45, glove=20)
    rows.append(player(9, "1B", bat=65, glove=90, is_joker=1, roster_slot="joker"))
    rows.append(player(10, "LF", bat=20, glove=80))
    assert "N" not in dict(positions.assign(rows, offseason=True))
    roles = {r[-1]: r[:4] for r in positions._offseason_rows(rows, True)}
    assert all(not tag[1] and tag[2] != "joker" for tag in roles.values())
    assert roles[9][0:2] == ("C", 0)
    rows.extend([player(11, "UT", 40, 20), player(12, "UT", 40, 20)])
    assert dict(positions.assign(rows, offseason=True, power_play=True))["N"] == 10
    assert all("N" not in r[3].split(",") for r in positions._offseason_rows(rows, True))
    rows[9]["arm"] = 20
    rows[-1]["arm"] = 20
    assert "N" not in dict(positions.assign(rows, offseason=True, power_play=True))
    n = SimpleNamespace(player_id="10", role_field_pos="LF,N")
    sub = SimpleNamespace(player_id="8", defense=.95, arm=.95)
    team = SimpleNamespace(bench=[sub, n], lineup=[])
    state = SimpleNamespace()
    assert power_play.find_nickel(state, team) == "10"
    team.lineup.append(n)
    assert power_play.find_nickel(state, team) == "8"


def test_permanent_switch_and_curve_refresh(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "_DB_PATH", str(tmp_path / "offseason.db"))
    db.init_db()
    db.execute("INSERT INTO teams(name,abbrev,city,league,division) VALUES ('Test','TST','Test','AL','West')")
    rows = starters()
    rows[3].update(defense_infield=75, role_field_pos="SS")
    rows[4].update(defense_infield=25, role_field_pos="3B")
    for p in rows:
        db.execute("""INSERT INTO players(id, team_id, name, position, role_field_pos, defense_infield,
                      is_pitcher, is_active, age) VALUES (?,1,?,?,?,?,0,1,35)""",
                   (p["id"], p["name"], p["position"], p.get("role_field_pos", ""), p["defense_infield"]))
    before = ratings.active_curves()
    assert dict(positions.assign(rows))["SS"] == 5
    moves = positions.realign_rosters()
    assert {(m["player_id"], m["position"]) for m in moves} >= {(4, "SS"), (5, "3B")}
    assert db.fetchone("SELECT position FROM players WHERE id=5")["position"] == "3B"
    after = ratings.active_curves()
    assert after is not before
    assert after[False].cards[5]["overall"]["potential"] == after[False].cards[5]["overall"]["current"]
    calls = []
    monkeypatch.setattr(positions, "realign_rosters", lambda: calls.append(True) or [])
    development.run_offseason(1, rng_seed=1, realign=False)
    assert not calls
    development.run_offseason(2, rng_seed=2)
    assert calls == [True]


def test_tactical_glove_change_uses_actual_position_and_keeps_batting_slot():
    from o27.engine import manager
    from o27.engine.state import GameState
    rows = starters() + [player(9, "P"), player(10, "UT", 35, 92, role_field_pos="C,N"),
                         player(11, "UT", 50, 20, is_joker=1), player(12, "UT", 50, 20),
                         player(13, "UT", 50, 20)]
    rows[0].update(position="1B", role_field_pos="C")
    team = sim._db_team_to_engine(dict(name="Home", id=1), rows, "home")
    other = sim._db_team_to_engine(dict(name="Away", id=2), rows, "visitors")
    state = GameState(home=team, visitors=other)
    state.half = "top"
    starter = next(p for p in team.lineup if p.game_position == "C")
    sub = team.bench[0]
    assert starter.position == "1B"
    manager.defensive_sub(state, starter, sub)
    assert starter in team.lineup and team.is_available(starter.player_id)
    assert prob._fielding_catcher(state) is sub
    assert prob._catcher_arm_eff(state) == sub.arm
    assert power_play.find_nickel(state, team) != sub.player_id
    field = [sub if p is starter else p for p in team.lineup]
    assert team.defense_weighted_sum == pytest.approx(sim._team_defense_components(field, rows)[0])
