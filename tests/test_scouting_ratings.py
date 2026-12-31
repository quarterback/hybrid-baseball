"""Scouting must not depend on what happened in games."""
import random
from collections import Counter

import pytest

from o27v2 import db, development, league, ratings
from o27v2.web import app as web


def hitter(pid, grade, **overrides):
    p = dict(id=pid, age=31, position="LF", contact=grade, skill=grade,
             power=grade, eye=grade, speed=50, baserunning=50)
    return {**p, **overrides}


def test_boundaries_and_ties():
    for threshold, band in zip([15, 45, 75, 90, 98], range(2, 7)):
        assert ratings.stars(threshold - .01) == band - 1
        assert ratings.stars(threshold) == band
    assert ratings.percentile([10, 20, 20, 30], 20) == 50
    assert ratings.percentile([10], 10) == 50
    assert ratings.percentile([], 10) is None
    assert ratings.percentile([10, 20], 30) == 100


def test_extreme_catcher_and_balanced_curve():
    rng = random.Random(100)
    active = [r for i in range(30) for r in league.generate_players(i, rng) if r["is_active"]]
    for i, player in enumerate(active):
        player["id"] = i
    for pitcher in (True, False):
        group = [p for p in active if bool(p["is_pitcher"]) == pitcher]
        pool = ratings.Pool(group, pitcher)
        counts = Counter(c["overall"]["current"] for c in pool.cards.values())
        assert set(counts) == set(range(1, 7))
        assert counts[6] / len(group) == pytest.approx(.02, abs=.005)
    bat = hitter(9999, 95, position="C", defense=20, defense_catcher=20,
                 arm=20, game_calling=20, speed=30, baserunning=30)
    grade = pool.grade(bat)
    assert [grade[k]["current"] for k in ("overall", "primary", "fielding")] == [6, 6, 1]
    v = grade["values"]
    assert v["defense"] < 0
    assert v["overall"] == pytest.approx(v["off"] + v["defense"])
    glove = pool.grade(hitter(10000, 47, position="C", defense=95, defense_catcher=95,
                              arm=95, game_calling=95))
    # Joker defense is worth zero. Midrank can move across a star boundary
    # as that reference population changes, so compare the same bat at C.
    average_glove = pool.grade(hitter(10001, 47, position="C"))
    assert glove["fielding"]["current"] == 6
    assert glove["overall"]["percentile"] > average_glove["overall"]["percentile"] + 15
    assert pool.grade(hitter(10002, 50, position="C", defense=95, defense_catcher=95,
                             arm=95, game_calling=95))["overall"]["current"] >= 4
    assert glove["primary"]["current"] < glove["overall"]["current"]


def test_tools_position_and_eligibility():
    pool = ratings.Pool([hitter(i, i) for i in range(30, 71)], False)
    neutral = pool.grade(hitter(1, 50))["values"]
    assert neutral["off"] == pytest.approx(0)
    runner = pool.grade(hitter(1, 50, baserunning=80))["values"]
    assert runner["off"] > neutral["off"]
    catcher = pool.grade(hitter(1, 50, position="C"))["values"]
    first = pool.grade(hitter(1, 50, position="1B"))["values"]
    assert catcher["defense"] > first["defense"]
    poor_catcher = hitter(2, 50, position="C", defense_catcher=20, arm=20, defense=20,
                          game_calling=20, defense_infield=95)
    assert pool.grade(poor_catcher)["values"]["best_position"] == "C"
    assert pool.grade(dict(poor_catcher, role_field_pos="1B"))["values"]["best_position"] == "1B"


def test_potential_follows_decline():
    pool = ratings.Pool([hitter(i, i) for i in range(30, 71)], False)
    young = pool.grade(hitter(100, 48, age=19))
    assert young["overall"]["potential"] > young["overall"]["current"]
    peak = pool.grade(hitter(100, 70, age=development.PEAK_AGE))
    veteran = pool.grade(hitter(100, 40, age=37))
    assert peak["overall"]["potential"] > veteran["overall"]["potential"]
    for card in (peak, veteran):
        for key in ("overall", "primary", "fielding"):
            assert card[key]["current"] == card[key]["potential"]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "_DB_PATH", str(tmp_path / "league.db"))
    monkeypatch.setattr(web.app, "testing", True)
    db.init_db()
    with db.get_conn() as c:
        c.executemany("INSERT INTO teams(name,abbrev,city,league,division) VALUES (?,?,?,'AL','East')",
                      [("Reds", "CIN", "Cincinnati"), ("Nationals", "WSN", "Washington")])
        c.executemany("""INSERT INTO players(team_id,name,position,is_pitcher,is_active,age,
                       contact,power,eye,pitcher_skill) VALUES (?,?,?,?,?,34,?,?,?,?)""", [
            (1, "Catcher", "C", 0, 1, 70, 70, 70, 50), (2, "Runner", "LF", 0, 1, 40, 40, 40, 50),
            (1, "Ace", "P", 1, 1, 50, 50, 50, 60), (2, "Other", "P", 1, 1, 50, 50, 50, 55),
            (1, "Reserve", "CF", 0, 0, 95, 95, 95, 50), (None, "Unsigned", "SS", 0, 1, 95, 95, 95, 50)])
    return web.app.test_client()


def test_game_does_not_rebuild_but_roster_and_development_do(client):
    initial = ratings.active_curves()
    assert set(initial[False].cards) == {1, 2}
    assert set(initial[True].cards) == {3, 4}
    assert initial[False].cards[1]["overall"]["current"] == initial[True].cards[3]["overall"]["current"] == 6
    with db.get_conn() as c:
        c.execute("""INSERT INTO games(game_date,home_team_id,away_team_id,played,home_score,away_score,winner_id)
                     VALUES ('2026-08-01',1,2,1,0,55,2)""")
        c.execute("INSERT INTO game_batter_stats(game_id,team_id,player_id,pa,ab,hits,hr) VALUES(1,2,2,55,55,55,55)")
        c.execute("UPDATE players SET habit_cup=1, salary=5000000")
    assert ratings.active_curves() is initial
    db.execute("UPDATE players SET is_active=1 WHERE id=5")
    promoted = ratings.active_curves()
    assert promoted[False].cards[5]["overall"]["current"] == 6
    assert promoted[False].cards[1]["overall"]["current"] < 6
    db.execute("UPDATE players SET team_id=2 WHERE id=5")
    traded = ratings.active_curves()
    assert traded is not promoted
    assert traded[False].cards == promoted[False].cards
    development.develop_players_for_team(2, 50, random.Random(1))
    assert ratings.active_curves() is not traded


def test_switch_save_and_correct_tools(client, tmp_path, monkeypatch):
    first = ratings.active_curves()
    copy = tmp_path / "second.db"
    import sqlite3
    with db.get_conn() as source:
        target = sqlite3.connect(copy)
        source.backup(target)
        target.close()
    with monkeypatch.context() as m:
        m.setattr(db, "_DB_PATH", str(copy))
        assert ratings.active_curves() is not first
        db.execute("UPDATE players SET power=20, eye=20, contact=20 WHERE id=1")
        assert ratings.active_curves()[False].cards[1]["overall"]["current"] == 1
    assert ratings.active_curves() is first


def test_card_directory_comparison_and_exports(client):
    for pid, role in [(1, "Batting"), (3, "Pitching")]:
        html = client.get(f"/player/{pid}").get_data(as_text=True)
        panel = html.split('aria-label="Scouting ratings"')[1].split("</table>")[0]
        assert all(s in panel for s in ("Overall", role, "Fielding", "Current", "Potential"))
        assert panel.count('class="ovr-chip"') == 6
        assert "Overall · Current · 6 of 6 stars" in panel
        card = client.get(f"/player/{pid}?format=json").json["data"]["scouting"]
        assert card["role"] == role and card["overall"]["current"] == 6
        md = client.get(f"/player/{pid}/export.md").get_data(as_text=True)
        assert "| Overall | 6 | 6 |" in md
    for url in ("/players?kind=ratings&q=Catcher", "/compare?ids=1,3", "/free-agents"):
        assert "Overall · Current · 6 of 6 stars" in client.get(url).get_data(as_text=True)


def test_card_names_both_positions_when_they_differ(client):
    db.execute("""UPDATE players SET defense=20, defense_catcher=20, game_calling=20,
                  arm=20, defense_infield=95, role_field_pos='SS' WHERE id=1""")
    page = client.get("/player/1").get_data(as_text=True)
    assert "Overall <small>at SS" in page and "Fielding <small>at C" in page
    db.execute("UPDATE players SET is_joker=1 WHERE id=1")
    page = client.get("/player/1").get_data(as_text=True)
    assert "Overall <small>as Joker" in page and "Fielding <small>at C" in page
