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
One family carries all text and figures: PP Neue Montreal in Book, Medium, Semibold and Extrabold. PP Formula Extended Bold is used for the app name only. Figures use equal width digits everywhere. Sizes are fixed at every window width.

| Style | Size / line | Weight | Used for |
| --- | --- | --- | --- |
| Page title | 24 / 32 | Semibold | Page titles |
| Section title | 16 / 24 | Semibold | Table and section titles |
| Text | 14 / 20 | Book | Table cells, menus, fields |
| Text strong | 14 / 20 | Semibold | Winners, player links, buttons |
| Label | 12 / 16 | Medium | Column heads, records, field labels |
| Score | 20 / 28 | Extrabold | Runs in a list of games |
| Figure | 24 / 28 | Extrabold | Game totals and records |
| Wordmark | 15 | PP Formula Extended Bold | The app name |

The font files are in `quarterback/tennis-team-manager` under `app/web/static/fonts/`.

## Grid
Every page sits on one grid of 12 equal columns with a 24px gutter and a 24px page margin. The grid fills the window at every width. Each module on a page is given a number of columns, and a table fills its module.

| Window width | Columns | Margin | What changes |
| --- | --- | --- | --- |
| 1024px and wider | 12 | 24px | Modules sit side by side in spans of 2, 4, 6, 8, 10 or 12 |
| 768 to 1023px | 12 | 24px | Thirds become halves, wider modules take the full row, secondary table columns are hidden |
| Under 768px | 1 | 16px | Modules stack, the menu moves to a bar at the bottom, table rows grow to 40px, the bet slip opens from the bottom |

Page layouts on the grid:

| Page | Modules and spans |
| --- | --- |
| Home | American League standings 4, National League standings 4, batting and pitching lists 4. Second row: most runs a game 4, fewest runs allowed a game 4, longest streaks 4 |
| Standings | One league per half, 6 and 6, with home, away, last five and streak |
| Results | Games in columns at least 400px wide: three across at 1440px, two at 1024px, one on a phone. Below them: best batting lines of the day 6, best pitching lines 6 |
| Game | Line score 8, game facts 4, then one half per team with its batting table above its pitching table |
| Stats leaders | Group menu 2, table 10 |
| Players, Transactions, Settings | One table across 12 |
| Player | Season line and game log 8, ratings 4. Second row: league rank 4, hitters on the same team 8 |
| Teams | One league per half, 6 and 6 |
| Team overview | Recent and coming games 4, batting 4, pitching 4. Second row: division standings 4, league rank 4, injuries and moves 4 |
| Team schedule | Two months, 6 and 6 |

Rules that keep the pages full without stretching them:
- When a page ends well above the bottom of the window, it gains a second row of modules. Each added module draws on the same section as the page it sits on: team tables on Home, the day's best lines on Results, rank and teammates on Player, division and rank on Team overview.
- When a table has room to spare, it gains columns a reader would look for next (run difference, home and away records, the best hitter in a game). Three short columns are never spread across a wide module.
- Columns that are dropped at narrower widths are marked in the template, least important first.
- Table rows are 28px on desktop, with a tint on alternate rows of tables longer than about eight rows.
- The top bar is 48px and the section menu 32px. The first row of data starts within 110px of the top of the window.
- Nothing scrolls sideways at 1440, 1280, 1024, 768 or 390px.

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
