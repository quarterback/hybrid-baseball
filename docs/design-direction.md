# Super Innings: design direction for the UI rebuild

Mockups: https://claude.ai/artifact/3BeaQdpQUHWqy6cXPQpMsq
Tokens and components: https://claude.ai/artifact/22tPSGyq4WJDjhmZiyeDPV

## Which instructions apply

The [league navigation research](reference/league-navigation-research.md), [information architecture](information-architecture.md) and [navigation behavior specification](navigation-behavior.md) supersede earlier briefs wherever they conflict, including the original proposal below. Use the information architecture for content and routes and the navigation specification for interaction and testing. Keep compatible visual and build decisions.

| Topic | Current instruction |
| --- | --- |
| Home | Show all clubs in the selected scope, plus one selectable batting list and one selectable pitching list with up to five entries each. Respect the save’s league structure. |
| Results | Use **Results** for the daily scores and schedule section. Keep daily matchups off Home. Browse dates independently of the simulation clock. |
| Game | Return to the actual source, which may be Results, a player log, a team schedule or a bet. |
| CapSpace | Use the full section for account and fantasy activity. Offer a contextual slip for an eligible game. Closing the slip cancels an unsubmitted selection and restores the underlying report. Keep the bet history linked to the exact game. |
| Delivery | Follow the checks and delivery order in the navigation specification. Retain routes, records and existing save behavior. |

## Earlier proposal

### What this app is

A baseball simulator that is only simulated. Games are simmed one at a time or together, and the user reads what happened. CapSpace, the play money betting and fantasy section, is the one place where the user acts on the games. The product ships as a desktop app. A phone version comes later.

### Rules

1. Each section answers one kind of question. A page shows only what belongs to its section.
2. Home shows standings and top players. It carries no game list, recap, banner or settings.
3. One report is visible at a time. Related reports share a switch in the same position.
4. Every existing page keeps a place in the menu. The map below is the checklist.
5. CapSpace opens beside the current page and closes back to it.
6. No generated stories on Home or Scores. Gazette and Radio keep their own pages.
7. No field view, 3D, animation of plays or Watch mode.
8. Each desktop screen fits 1440 by 900. Long tables scroll inside the page with the header row in view.

### Menu

The top row holds the sections, find, settings, CapSpace, the league date and Sim day. The menu beside Sim day holds the longer sims. The second row holds the pages in the current section.

| Section | Pages | Current routes |
| --- | --- | --- |
| Home | Standings, top players | `/` |
| Scores | Results by day, Schedule, Starting pitchers, Radio, Gazette, and each game | `/`, `/schedule`, `/sp-chart`, `/audio`, `/gazette`, `/game/<id>` and its pages |
| Standings | Division, Playoffs | `/standings`, `/playoffs` |
| Stats | Leaders, Team stats, Browse all, Records, O27 Index, Analytics, Distributions, Glossary | `/leaders`, `/postseason/stats`, `/teams/stats`, `/stats`, `/streaks-and-records`, `/o27i`, `/o27i/advanced`, `/analytics`, `/distributions`, `/glossary` |
| Players | All players, Free agents, Compare, Prospects, and each player | `/players`, `/free-agents`, `/compare`, `/college/prospects`, `/player/<id>` |
| Teams | All teams; then for one team: Overview, Roster, Schedule, Stats, Rotation, Manager and park, Hall of fame | `/teams`, `/team/<id>` and its pages |
| League | Overview, Transactions, Auction, Economy, Financials, Youth, College, World Cup | `/league`, `/transactions`, `/auction`, `/economy`, `/financials`, `/youth`, `/college`, `/pro-worldcup` |
| History | Seasons, Hall of Fame, Almanac | `/seasons`, `/hall-of-fame`, `/almanac` |
| Settings | Names and rules, Engine, Saves, New league, Help | `/league/edit`, `/engine/settings`, `/saves`, `/new-league`, `/universe/new`, `/help` |
| CapSpace | Bet slip, Open bets, Contests | `/fantasy` |

Postseason stats is a season filter on Leaders. Export links stay on the page they export, inside a menu. Existing addresses keep working.

### Screens

- **Home.** Six division tables with W, L and GB. Top three players in home runs, runs batted in, hits and pitching strikeouts.
- **Scores.** One day at a time, with seven dates in a row and arrows. Each game is two lines: team, record, runs. The winner is bold. A finished game opens its box score.
- **Game.** Runs by three out groups from 1–3 to 25–27, then R, H, E. Declared seconds and Super Innings add their own columns when played. Below: Batting, Pitching, Play by play, Scorecard. The back link returns to the same day.
- **Standings.** Six divisions with W, L, Pct, GB, RF, RA.
- **Leaders.** Batting, Pitching or Fielding, then one stat group from the list at the left, then one sortable table.
- **Players.** Name, team and position filters over one sortable table. The rating filters on the current page move behind a More filters control.
- **Player.** Name, team, position and age, five season figures, then Game log, Batting, Fielding, Splits, Ratings, Transactions.
- **Teams.** Thirty clubs by division.
- **Team overview.** Record, last five games, next five games, top three players in four stats.
- **Team schedule.** A month calendar. Home and away use different fills. Results are green for a win and red for a loss, always with W or L.
- **Transactions.** One type at a time.
- **Names and rules.** League names, division names, team form, power play and cricket batting order for each league.
- **Phone.** Home, Scores, Stats, Teams and More along the bottom. Standings show one league at a time.

### CapSpace

The CapSpace button opens a panel at the right of whatever page is showing. On Scores, prices appear beside the unplayed games, with Winner or Total runs selected above the list. Choosing a price fills the bet slip. The slip keeps its contents when the panel closes and when the user moves to another page. The panel shows the balance. A game link inside CapSpace opens that game in the main area and leaves the panel open. The fantasy contests need the full width; they open in the main area under the normal menu.

### Build

- Keep Flask and Jinja. The desktop build stays a single Python package.
- Use Basecoat for components. It provides shadcn styled components without React and has a prebuilt stylesheet and Jinja templates. Vendor its files as Bootstrap is vendored now. Replace Bootstrap screen by screen.
- Map the Super Innings tokens onto the Basecoat theme variables once. No inline colors in templates.
- Type follows the type system below. No other sizes or weights.
- The look is light: white ground, `#f3f6f0` for raised areas and hover, ash `#b6c8a9` for the current menu item and home games, mauve `#b0413e` for the sim command and selected prices, ink `#141a12`. Controls have a 10px radius. Table rows are separated by a faint line and spacing. Each club shows as a small square in its color.
- Icons are Lucide.
- Grid: 12 columns, 24px gutters, 40px margins.
- Density: tables take the width of their content and sit at the left of their area; they never stretch to fill a row. Numeric columns are 36 to 56px wide. Rows are 30px tall on desktop and 40px on touch screens. No lines between rows, under headers or under the menu rows; spacing and a hover tint separate them. The top row is 52px tall and the second row 36px. Page titles sit 20px below the menu.
- Large headings use -0.02em tracking. Buttons scale to 0.97 while pressed.
- Sentence case everywhere. No label above a heading and no caption under one.

### Type system

PP Neue Montreal carries all text and figures. It is the only family in the font archive with four weights and equal width digits (the `tnum` feature), which tables need. PP Formula Extended Bold is the wordmark only; its digits are 0.93 em wide, about twice a text digit. Sizes are fixed in product screens and do not scale with the window. Set `font-variant-numeric: tabular-nums` on the app root.

| Style | Size / line | Weight | Used for |
| --- | --- | --- | --- |
| Display | 32 / 40 | 600 | Page titles |
| Title | 20 / 28 | 600 | Section and table titles |
| Body | 16 / 24 | 400 | Team names in score lists, fields, sentences |
| Body strong | 16 / 24 | 600 | The winning side, links to a team |
| Table | 14 / 20 | 400 | Table cells, menus, buttons (buttons at 600) |
| Label | 12 / 16 | 500 | Column heads, records, dates |
| Score | 24 / 32 | 800 | Runs in a list of games |
| Score large | 32 / 40 | 800 | Game totals |
| Figure | 48 / 52 | 800 | Season figures on a player page |
| Wordmark | 16 | PP Formula Extended Bold | The app name |

Font files are in the tennis-team-manager repo under `app/web/static/fonts`; copy the four PP Neue Montreal weights (Book, Medium, Semibold, Extrabold) and PP Formula Extended Bold into `o27v2/web/static/fonts`. Nothing is set below 12px. Desktop table rows are 32 to 38px tall; on touch screens 40px.

## Order of work

1. The two row menu around the existing pages, with every page in the map reachable.
2. Home and Scores.
3. Game, Standings, Leaders.
4. Players, Player, Teams, Team.
5. CapSpace panel.
6. League, History, Settings.

Each step ships with the app working. Remove the boot overlay and the CapSpace banner in step 1.

### Done

- Every route in the map opens from the menu in two choices or fewer, apart from single games, players and teams.
- CapSpace opens and closes from any page without changing the page, date, filters or scroll position.
- Each figure matches the figure on the page it replaces, checked on the same save.
- Every control works from the keyboard and shows focus.
- Text meets 4.5:1 contrast.
