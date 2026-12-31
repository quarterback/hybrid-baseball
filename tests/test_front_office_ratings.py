"""The front office and the manager see the same tools as the scouting card."""
import random

import pytest

from o27v2 import (auction, db, league, positions, pro_worldcup, sim,
                   talent, waivers)


@pytest.fixture
def club(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "_DB_PATH", str(tmp_path / "roles.db"))
    db.init_db()
    config = dict(league.get_config("8teams"), attach_youth_league=False)
    league.seed_league(rng_seed=40, config=config)
    db.execute("UPDATE teams SET power_play_enabled=1")
    return db.fetchone("SELECT * FROM teams ORDER BY id LIMIT 1")


def test_market_uses_tool_curve_and_freezes_until_decision_ends(club):
    roster = db.fetchall("SELECT * FROM players WHERE team_id=? AND is_active=1", (club["id"],))
    with talent.market() as board:
        for p in roster:
            card = board.pools[bool(p["is_pitcher"])].cards[p["id"]]
            assert talent.stars(p) == card["overall"]["current"]
            assert talent.evaluate(p)[2] == card["values"]["overall"]
            changed = dict(p, age=39, hits=420, war=40, is_joker=1, habit_cup=1, salary=1)
            assert talent.evaluate(changed) == talent.evaluate(p)
            assert auction._player_overall(p) == league._player_overall(p) == waivers._player_overall(p)
            assert round(pro_worldcup._player_composite(p)) == talent.overall(p)
        best = max(roster, key=talent.rank_key)
        assert auction._select_keepers(club["id"], 1)[0]["id"] == max(
            db.fetchall("SELECT * FROM players WHERE team_id=?", (club["id"],)),
            key=talent.rank_key)["id"]
        old = talent.stars(best)
        db.execute("UPDATE players SET is_active=0")
        assert talent.stars(best) == old
    assert talent.stars(best) is None


def test_auction_stars_and_waiver_depth(club):
    def active():
        return db.fetchall("""SELECT team_id, count(*) n FROM players WHERE is_active=1
                              AND team_id IS NOT NULL GROUP BY team_id""")
    before = active()
    assert waivers.run_match_day(1, "2026-07-12")["claims"]
    assert active() == before
    people = db.fetchall("SELECT * FROM players WHERE team_id IS NOT NULL")
    with talent.market():
        expected = {p["id"]: talent.stars(p) for p in people}
    auction.apply_auction({"auction": {"enabled": True}}, season=1, rng_seed=17)
    db.execute("UPDATE players SET contact=20, eye=20, power=20")
    lots = auction.get_live_auction(1)["stage_lots"]
    assert lots
    rows = db.fetchall("SELECT player_id,player_stars FROM auction_results ORDER BY lot_order")
    assert all(r["player_stars"] == expected[r["player_id"]] for r in rows)
    assert [lot["stars"] for lot in lots] == [r["player_stars"] for r in rows[:len(lots)]]


def test_legacy_save_is_idempotent_and_uses_todays_card(club):
    pid = db.fetchone("SELECT id FROM players WHERE team_id=? AND is_pitcher=0 AND is_active=1",
                      (club["id"],))["id"]
    db.execute("""UPDATE players SET is_joker=1, roster_slot='joker', position='RF',
                  defense_outfield=95, role_field_pos='RF,N', contact=95, power=95, eye=95
                  WHERE id=?""", (pid,))
    db.init_db()
    player = db.fetchone("SELECT * FROM players WHERE id=?", (pid,))
    assert player["roster_slot"] != "joker" and not player["is_joker"]
    assert "N" not in player["role_field_pos"]
    assert player["defense_outfield"] == player["contact"] == 95
    db.init_db()
    assert db.fetchone("SELECT * FROM players WHERE id=?", (pid,)) == player
    roles = sim.projected_roles(club["id"])
    assert roles[pid] in positions.FIELD
    assert list(roles.values()).count("Joker") == 3
    players = sim._get_active_players(club["id"], "2026-07-12")
    card = sim._db_team_to_engine(club, players, "home")
    assert len(card.lineup) == 9
    assert len(card.jokers_available) == 3
    assert len({p.player_id for p in card.lineup + card.bench + card.jokers_available}) == 12 + len(card.bench)
    assert all(p.game_position == "J" and p.position != "J" for p in card.jokers_available)


def test_tactical_roles_are_reversible():
    rows = [dict(p, id=i) for i, p in enumerate(league.generate_players(1, random.Random(41)), 1)
            if p["is_active"] and not p["is_pitcher"]]
    for p in rows:
        p.update(contact=50, power=50, skill=50, eye=50, speed=50, baserunning=50,
                 defense=45, defense_infield=45, defense_outfield=45, arm=45)
    rows[-1].update(position="UT", arm=95, defense_outfield=95, contact=20, power=20, skill=20, eye=20)
    rows[-2].update(position="UT", contact=60, power=60, skill=60, eye=60, role_field_pos="")
    plan = dict(positions.assign(rows, power_play=True))
    assert plan["N"] == rows[-1]["id"]
    assert rows[-2]["id"] in {pid for job, pid in plan.items() if job.startswith("J_")}
    for p in rows[-2:]:
        p.update(contact=95, power=95, skill=95, eye=95, defense_outfield=95)
    for offseason in (True, False):
        new = dict(positions.assign(rows, offseason=offseason, power_play=True))
        assert {p["id"] for p in rows[-2:]} <= {new[pos] for pos in positions.FIELD}
        assert len(set(new.values())) == len(new)
