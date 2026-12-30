# After action record: Game, Teams, Team and the shared look for remaining pages

Date: December 30, 2026
Branch: `ui/game-players-teams`, built on `ui/home-standings-results`
Scope: `o27v2/web/`. Third of four slices.

## What changed
- **Teams** (`teams.html`): one table per league with division, record, percentage, manager, park and roster size.
- **Team** (`team.html`, `team_detail()`): a title row with record and place in the division, links to the club's other pages, and four views. Overview holds recent games, next games, batting and pitching leaders, the division standings, league rank and recent moves. Batting and Pitching hold the full roster tables that were on the page before. Club holds payroll, roster strength, staff xRA, honors, the manager and the park.
- **Game** (`game.html`, `game_detail()`): a line score by three out group, game facts, and for each team a batting table above a pitching table. Scoring, Batted balls, Luck and Text are views of the same page; Text is the typeset box score and cricket card that were the whole page before. The handler builds the three out groups from `game_scoring_events`; runs it cannot place in outs 1 to 27 go in an Extra column.
- **Players** (`players.html`): the rating filters are folded under one line until opened or in use.
- **All remaining pages** (`si.css`): the old shared components (`panel`, `dense`, `panel-title`, `dense-table`, `filter-bar`, `stat-tile`, `hero`, `nav-tabs`, `btn`, `badge`, `team-abbrev`) now take the new look: no boxes or colored bars, sentence case labels, 28px rows with alternate tint, one button style. This covers Player, Stats, League, History, Competitions and Settings pages without edits to their templates.
- `_si.html`: `view_switch` macro for pages with several views (the choice is kept in the address as `?view=`) and a `field` macro for labeled facts.

## Judgment calls
- The roster tables on Team and the detail blocks on Game were moved into views with their markup intact, so no figure was dropped.
- The Player page keeps its existing tabs and sections. It took the shared look and was not restructured.

## Smoke checks
- Teams, Team (all four views), Game (played, unplayed and each view), Players, Player, Leaders, Player tables, Transactions and League render at 1440px with the new shell and no server errors.
- No test suite was run.
