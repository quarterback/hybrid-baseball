# After action record: Home, Standings and Results on the grid

Date: December 30, 2026
Branch: `ui/home-standings-results`, built on `ui/shell`
Scope: `o27v2/web/`. Second of four slices.

## What was asked for
Rebuild Home, Standings and Results on the 12 column grid from `docs/design-direction.md`, with Home and Results separated as `docs/information-architecture.md` describes.

## What changed
- **Home** (`index.html`, `index()`): division standings by league, one batting list and one pitching list with a category selector, and three team lists (most runs a game, fewest runs allowed a game, longest streaks). The selector changes only its own list and its choice is kept for the next visit. Home follows the league chosen in the top bar.
- **Standings** (`standings.html`, `standings()`): one column per league with W, L, Pct, GB, RF, RA, Diff, Home, Away, Last 10, Streak and expected record. A Divisions and Wild card switch replaces the long page; the view is kept in the address (`?view=wildcard`). The tiered league view, its promotion and relegation controls and its script are unchanged apart from button labels.
- **Results** (`schedule.html`, `schedule()`): a title with the date, team and game filters, a date field, a seven day strip, games in columns at least 400px wide, and the day's best batting and pitching lines. A final shows the winning, losing and finishing pitchers and links its score to the box score. An unplayed game shows its start time, starters and Sim game.
- **Saves** (`saves.html`): Start a new season and Run a multi season test moved here from the old Home page, with their panels and script (`_season_tools.html`, `_season_tools_js.html`).
- `_si.html` (new): shared macros for a club link with its color square and for a division table.
- `app.py`: `_team_extras()` holds the per team figures that Home and Standings share (it replaces the same loop inside `standings()` and adds home and away records). New template filters `club_color` and `pct3`. `/?date=YYYY-MM-DD` now redirects to Results on that date.

## Judgment calls
- Teams have no stored colors. `club_color` derives a stable color from the abbreviation so a club has the same square on every page.
- Payroll and the last five dots left the standings table. Payroll is on Financials; Last 10 and Streak cover recent form.
- The welcome banner, the radio recap shortcut and the day's games left Home. Help is under More, Radio is under League and games are on Results.
- The league filter forms on Standings and Results were removed because the selector in the top bar does the same job.
- Percentages print 1.000 for a perfect record. The older helper printed .1000.

## Smoke checks
- Home, Standings, Standings wild card, Results for a played day, Results for the sim day and Saves render at 1440, 1024 and 390px without sideways scrolling.
- In a browser: the category selector swaps the list and its link text, the wild card switch updates the address, an old `/?date=` link lands on Results, both season panels open on Saves, and Sim game plays one game and reloads. The save was restored afterward.
- No test suite was run.
