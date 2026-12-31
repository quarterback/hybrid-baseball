"""A trade changes the player's club, never the club credited in a game."""
import pytest

from o27v2 import db, season_archive
from o27v2.web import app as web


@pytest.fixture
def traded_league(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "_DB_PATH", str(tmp_path / "trade.db"))
    monkeypatch.setattr(web, "_HTML_CACHE", {})
    monkeypatch.setattr(web.app, "testing", True)
    db.init_db()
    with db.get_conn() as con:
        con.executemany("""INSERT INTO teams (name,abbrev,city,league,division)
            VALUES (?,?,?,'AL','East')""", [
            ("Reds", "CIN", "Cincinnati"), ("Nationals", "WSN", "Washington")])
        con.executemany("""INSERT INTO players (team_id,name,position,is_pitcher)
            VALUES (2,?,?,?)""", [("Yuto Tanaka", "C", 0), ("Full Season", "SS", 0)]
            + [(f"Arm {i}", "P", 1) for i in range(1, 7)])
        con.executemany("""INSERT INTO games
            (game_date,home_team_id,away_team_id,home_score,away_score,winner_id,played)
            VALUES (?,1,2,1,5,2,1)""", [(f"2026-04-{day:02}",) for day in range(1, 11)])
        con.executemany("""INSERT INTO game_batter_stats
            (game_id,team_id,player_id,pa,ab,hits,hr,rbi,runs) VALUES (?,?,?,?,?,?,?,?,?)""",
            [(1,1,1,1,1,1,1,1,1), (2,2,1,2,2,2,2,2,2)]
            + [(i,2,2,4,4,1,0,0,0) for i in range(1,11)])
        # Six arms, two with enough outs for rates. The strikeout leader
        # moved teams and is below the rate threshold.
        con.executemany("""INSERT INTO game_pitcher_stats
            (game_id,team_id,player_id,batters_faced,outs_recorded,k)
            VALUES (?,?,?,?,?,?)""", [
            (1,1,3,4,4,4), (2,2,3,4,4,4), (1,2,4,14,13,7),
            (2,2,5,11,10,6), (3,2,6,6,5,5), (4,2,7,6,5,4), (5,2,8,4,3,3)])
        con.execute("INSERT INTO seasons(id, season_number, year) VALUES (1, 1, 2026)")
    return web.app.test_client()


def test_home_keeps_counting_leaders_and_filters_rates(traded_league):
    html = traded_league.get("/").get_data(as_text=True)

    def table(key):
        return html.split(f'data-list="{key}"')[1].split("</table>")[0]

    assert "Yuto Tanaka" in table("hr") and "WSN" in table("hr")
    assert "CIN" not in table("hr") and "Yuto Tanaka" not in table("avg")
    assert "Full Season" in table("avg")
    assert table("k").count("Arm ") == 5
    assert "Arm 1" in table("k") and "CIN" not in table("k")
    assert "Arm 1" not in table("werra") and table("werra").count("Arm ") == 2
    assert web._qualifying_thresholds(104) == (322, 104)


def test_live_and_archived_leaders_follow_trade(traded_league):
    md = traded_league.get("/leaders/export.md").get_data(as_text=True)
    assert "| 1 | Yuto Tanaka | WSN | 3 |" in md
    assert "| 1 | Arm 1 | WSN | 8 |" in md
    assert "Arm 1" not in md.split("### xRA (low)")[1].split("###")[0]
    assert "Yuto Tanaka" not in md.split("### PAVG")[1].split("###")[0]
    html = traded_league.get("/leaders").get_data(as_text=True)
    assert "Arm 1" in html and "Yuto Tanaka" in html
    # A single-club filter still reports the original stint.
    for query, team in [("q=Tanaka", "WSN"), ("q=Tanaka&team=1", "CIN")]:
        stats = traded_league.get("/stats?" + query).get_data(as_text=True)
        row = stats.split("Yuto Tanaka</a>", 1)[1].split("</tr>", 1)[0]
        assert f">{team}</a>" in row
    season_archive._snapshot_leaders(1)
    assert db.fetchone("""SELECT team_abbrev,hr FROM season_batting_leaders
        WHERE category='hr' AND rank=1""") == {"team_abbrev": "WSN", "hr": 3}
    assert db.fetchone("""SELECT team_abbrev,k FROM season_pitching_leaders
        WHERE category='k' AND rank=1""") == {"team_abbrev": "WSN", "k": 8}
    assert db.fetchone("SELECT team_id FROM game_batter_stats WHERE player_id=1 AND game_id=1")["team_id"] == 1
