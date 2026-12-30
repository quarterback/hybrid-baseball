# After action record: Stats, Settings and the bet slip

Date: December 30, 2026
Branch: `ui/stats-league-betting`, built on `ui/game-players-teams`
Scope: `o27v2/web/`. Fourth of four slices.

## What changed
- **Leaders** (`leaders.html`, `static/si/groups.js`): the 21 stacked groups are now one group on screen with a list of groups at the left, split under Batting, Pitching and the other headings already in the page. The page went from 13,875px tall to 992px at 1440px wide. The open group is kept in the address as `?group=`.
- **Engine settings** (`engine_settings.html`): the same list for its setting groups. Every group stays in the form, so Save still submits all fields. While the filter box has text, all groups show.
- **Long tables** (`si.css`): a table inside the old `table-responsive`, `dense` or `panel` wrappers scrolls inside the page with its header row in view. Player tables went from 22,521px to 1,239px and Transactions from 10,003px to 1,145px.
- **Bet slip** (`schedule.html`): an unplayed game that CapSpace offers prices for shows Bet on this game. It opens a slip over Results with Winner and Total runs, the two selections with prices, a stake, the payout and the balance. Place bet posts to `/fantasy/api/sportsbook/bet`. Cancel, Escape and Back close the slip and leave the reader on the same day. When the wallet is empty the button says to set up a wallet in CapSpace.
- **Settings menu** (`_shell.html`): Names and rules (`/league/edit`) joined Saves, New league and Engine.

## Judgment calls
- The grouping is done in the browser from the headings each page already has, so the Leaders and Engine templates and handlers are unchanged apart from one script include.
- The slip uses the browser `dialog` element. A pending stake is not stored anywhere and is gone when the slip closes.

## Smoke checks
- 40 addresses covering every menu destination returned 200 with no server errors in the log.
- Leaders, Engine settings, Player tables, Transactions, League, Names and rules and a Player page render at 1440px; Leaders, Game, Team, Results, Engine settings and Player render at 390px.
- In a browser on Results: 14 unplayed games showed the bet link, the slip opened with the right teams and prices, Total runs swapped the selections, and Back closed it on the same address. The test save has no CapSpace wallet, so no bet was placed.
- No test suite was run.
