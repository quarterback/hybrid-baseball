"""Season completion depends on the competition format, not one trophy."""
import pytest

from o27v2 import db, league, playoffs, schedule, season_archive, sim, youth
from o27v2.web.app import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "_DB_PATH", str(tmp_path / "save.db"))
    db.init_db()
    league.seed_league(config_id="tu")
    db.execute("UPDATE teams SET wins=id%4, losses=4-id%4")
    schedule.seed_schedule(config_id="tu")
    season_archive.set_active_league_meta(42, "tu")
    db.execute("UPDATE games SET played=1, home_score=3, away_score=2, winner_id=home_team_id")
    # These side tournaments are independent of the league advancement rule.
    monkeypatch.setattr(youth, "run_youth_tournament", lambda **kwargs: None)
    monkeypatch.setattr(youth, "run_frontier_cup", lambda **kwargs: None)
    monkeypatch.setattr(youth, "advance_youth_year", lambda **kwargs: None)
    from o27v2 import pro_worldcup
    monkeypatch.setattr(pro_worldcup, "run_full_world_cup", lambda **kwargs: None)
    return app.test_client()


def _brackets(world_series=False):
    db.execute("INSERT OR REPLACE INTO sim_meta VALUES ('postseason_format','bracket')")
    playoffs.set_playoff_settings(teams_per_league=2, world_series=world_series)
    assert playoffs.initiate_playoffs()["ok"]
    db.execute("UPDATE games SET played=1, winner_id=home_team_id, home_score=5, away_score=1")
    db.execute("UPDATE playoff_series SET winner_team_id=high_seed_team_id")


def test_unfinished_and_empty(client):
    db.execute("UPDATE games SET played=0 WHERE id=1")
    assert client.post("/api/season/advance", json={}).status_code == 400
    assert b'advance-season-btn' not in client.get("/playoffs").data
    db.execute("DELETE FROM games")
    assert not playoffs.can_advance_season()


def test_every_final_required(client):
    _brackets()
    assert playoffs.can_advance_season()
    db.execute("DELETE FROM games WHERE is_playoff=1")
    db.execute("DELETE FROM playoff_series WHERE league='Alpha'")
    assert not playoffs.can_advance_season()


def test_world_series_required(client):
    _brackets(world_series=True)
    assert not playoffs.can_advance_season()
    assert client.post("/api/season/advance", json={}).status_code == 400
    db.execute("INSERT INTO playoff_series "
               "(season,round_idx,rounds_to_final,bracket_position,series_kind,high_seed,low_seed,"
               "high_seed_team_id,low_seed_team_id,best_of,winner_team_id) "
               "VALUES (1,2,0,1,'world_series',1,2,1,5,7,1)")
    assert playoffs.can_advance_season()


@pytest.mark.parametrize("bracket", [False, True])
def test_multiple_winners_can_advance(client, bracket):
    if bracket:
        _brackets()
    assert playoffs.champion() is None
    assert playoffs.can_advance_season()
    db.execute("INSERT INTO game_bunt_log (game_id,team_id,batter_id,outcome) "
               "VALUES (1,1,1,'sacrifice')")
    for url in ("/playoffs", "/standings"):
        page = client.get(url)
        assert page.status_code == 200
        assert page.data.count(b'id="advance-season-btn"') == 1
    response = client.post("/api/season/advance", json={})
    assert response.status_code == 200, response.json
    assert response.json["to_season"] == 2
    assert db.fetchone("SELECT COUNT(*) AS n FROM season_team_honors WHERE league_champion=1")["n"] == 2
    assert db.fetchone("SELECT champion_abbrev FROM seasons")["champion_abbrev"] is None
    assert b"League Champions" in client.get("/seasons/1").data
    assert db.fetchone("SELECT SUM(wins+losses) AS n FROM teams")["n"] == 0
    assert sim.get_current_sim_date().startswith("2027-")
    assert not db.fetchall("PRAGMA foreign_key_check")
    assert not db.fetchall("SELECT * FROM game_bunt_log")
    assert not playoffs.playoffs_initiated()
    assert client.post("/api/season/advance", json={}).status_code == 400


def test_failed_schedule_keeps_original_save(client, monkeypatch):
    def fail(**kwargs):
        db.execute("UPDATE teams SET wins=99")
        raise RuntimeError("schedule failed")
    monkeypatch.setattr(schedule, "seed_schedule", fail)
    response = client.post("/api/season/advance", json={})
    assert response.status_code == 500
    assert "schedule failed" in response.json["error"]
    assert not db.fetchall("SELECT * FROM teams WHERE wins=99")
    assert not db.fetchall("SELECT * FROM seasons")
    assert playoffs.can_advance_season()


def test_tier_moves_once_even_for_an_old_manual_draw(tmp_path, monkeypatch):
    from o27v2 import promotion
    monkeypatch.setattr(db, "_DB_PATH", str(tmp_path / "tiers.db"))
    db.init_db()
    cfg = league.get_config("56teams_tiered")
    db.executemany(
        "INSERT INTO teams (name,abbrev,city,division,league,wins,losses) VALUES (?,?,?,?,?,?,?)",
        [(f"Club {i}", f"T{i}", "Portland", tier, tier, i % 14, 80 - i % 14)
         for i, tier in enumerate(t for t in cfg["tier_order"] for _ in range(14))])
    schedule.seed_schedule(config=cfg)
    season_archive.set_active_league_meta(42, cfg["id"])
    db.execute("UPDATE games SET played=1, home_score=3, away_score=2, winner_id=home_team_id")
    db.execute("INSERT INTO sim_meta VALUES ('postseason_format','none')")
    assert promotion.previous_moves(cfg) is None
    client = app.test_client()
    url = "/api/season/promote-relegate"
    report = client.post(url, json={"rng_seed": 25}).json["report"]
    assert len(report["moves"]) == 12
    assert client.post(url, json={"rng_seed": 42}).json["report"] == report

    # Older builds moved the teams but never stored the draw.
    db.execute("DELETE FROM sim_meta WHERE key='season_promotions'")
    expected = {m["team_id"]: m["to"] for m in report["moves"]}
    assert {m["team_id"]: m["to"] for m in promotion.previous_moves(cfg)["moves"]} == expected
