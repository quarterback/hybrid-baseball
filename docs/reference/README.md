# Reference material for the interface rebuild

Start with the [current research](league-navigation-research.md), [information architecture](../information-architecture.md) and [navigation behavior](../navigation-behavior.md). They supersede conflicting instructions in earlier briefs. Keep compatible design and build guidance.

## Documents

| File | What it is | Source |
| --- | --- | --- |
| [Earlier design direction](../design-direction.md) | Prior decisions covering rules, the menu with every existing page placed in it, each screen, CapSpace, build choices, order of work, done criteria. | Written December 2026 from an inventory of the app's routes, sports league sites, information heavy games, and the research below. |
| [Information architecture](../information-architecture.md) | Report ownership, scope, existing paths and coverage checks. | Design direction and repository review, December 2026. |
| [Navigation behavior](../navigation-behavior.md) | History, date handling, simulation, CapSpace and acceptance tests. | Design direction and repository review, December 2026. |
| [League navigation research](league-navigation-research.md) | Professional sports sites, consumer dashboards, simulation games and sportsbook return paths. | Linked sources and repository findings, December 2026. |
| `sim-ui-research.md` | Research pass on compact baseball sim interfaces from 1984 to 1998: Full Count Baseball, MicroLeague Baseball, Earl Weaver Baseball, Pursue the Pennant and Diamond Mind, Strat-O-Matic Computer Baseball, APBA Baseball for Windows, HardBall III, Tony La Russa Baseball 3, Front Page Sports Baseball Pro, Baseball Mogul. Twelve devices with their modern form, the failures to avoid, and the changes they force. | Period manuals (MicroLeague 1984 DOS manual), Computer Gaming World reviews (1985 Full Count, 1993 Strat-O-Matic), the SABR Baseball Gaming and Tuatara Software retro review series including the Tom Tippett interview, GameSpot's 1997 Baseball Mogul review, MobyGames, and the screenshots in this folder. |
| `super-innings-compact-brief.md` | A second brief from a separate agent that ran its own research pass: one screen for daily scores and box score, a one table Today, a three phase line score by out ranges, keyboard and focus behavior, acceptance tests against its own prototype league. | Written by another agent in December 2026 and supplied by the repo owner. Cites the Earl Weaver Baseball manual, the Tony La Russa Baseball II manual, the Tuatara Software Front Page Sports review, and Microsoft's interface principles and list and detail guidance. Its prototype HTML is not in the repo. |

The earlier briefs remain available for context. See the [conflict decisions](../design-direction.md#which-instructions-apply) before using their examples.

## Earlier material already in the repo

| Path | What it is |
| --- | --- |
| `../../attached_assets/Pasted-The-current-Flask-Jinja-interface-is-wrong-Replace-it-w_1777770414487.txt` | The May 2026 brief for an OOTP style operational shell (persistent top bar with a Sim button, sidebar, dense tables) and a separate stats site cloned from Viperball. Still the structural brief. |
| `../../attached_assets/Pasted-This-screen-is-a-real-step-forward-OOTP-style-top-bar-s_1777778687453.txt` | Task 33, the season simulation brief: league landing page, the Sim button and its menu. |
| `../aar-ui-retheme-nav-and-web-modularization.md` | The May 25 retheme (light and dark tokens, grouped nav, mobile fixes). The tokens were later changed to the current black, white and red set without updating the comments. |
| `../../o27/stats_site/` | The Viperball derived stats site with the Bloomberg theme and keyboard shortcuts. Served by nothing in `o27v2`. |
| `../../artifacts/mockup-sandbox/` | Replit design artifact scaffold: React, Vite, Tailwind v4, shadcn/ui new-york, Lucide. `components.json` is what the shadcn skill keys on. No mockups were made in it. |

## Design artifacts outside the repo

| Artifact | What it holds |
| --- | --- |
| Super Innings design system, https://claude.ai/artifact/22tPSGyq4WJDjhmZiyeDPV | Tokens (two themes, type scale, spacing, radius, grid, icon sizes, control sizes), the brand book, previews for SimBar, LedgerRow, Arc, StatTable, SideNav, LastFive. Font files for Clash Display and Satoshi still need to be added to its `fonts/` from Fontshare. |
| Super Innings screens, https://claude.ai/artifact/3BeaQdpQUHWqy6cXPQpMsq | Fourteen screens: Home, Scores, Scores with CapSpace open, Game, Standings, Stats, Players, Player, Teams, Team overview, Team schedule, League transactions, Settings, and Home on a phone. Built from a league simmed from this repo. |

## Screenshots

Front Page Sports Baseball Pro '96 and '98 (Dynamix, Sierra, 1996 and 1997) and Front Page Sports Football Pro (Dynamix, Sierra). Supplied by the repo owner for study. Copyright their publishers; here as reference, not for reuse in the product.

| File | Screen | What to look at |
| --- | --- | --- |
| `fps-baseball-in-game.png` | Baseball Pro in game | Five windows: scoreboard with lit figures and B S O, field, pitch selection, scrolling Game Updates text log with inning breaks and due up, info panel with pitcher and batter ratings as numbers. |
| `fps-baseball-exhibition.png` | Exhibition Play | Mirrored option columns for visitors and home; weather radio; menu bar of verbs (Main, Association, Team, Do, Show, Help). |
| `fps-baseball-game-in-progress.png` | Game in progress dialog | The two verbs: Play/Watch and Simulate; Save for later and Delete. |
| `fps-baseball-lineup.png` | Lineup | Ratings and stats group radios; grouped lists (currently playing, starting pitchers, long relievers); the bottom status bar used as a hover inspector. |
| `fps-baseball-team-schedule.png` | Team schedule | Month calendar: home, away and open dates colored; opponent in each cell; box score icon on played days; status bar with date and the day's event. |
| `fps-baseball-team-statistics.png` | Team statistics | Dense table, sub tab for opponents, title band naming the screen and its subject. |
| `fps-baseball-association-data.png` | Association Data (Baseball Pro '98) | The whole league on one screen: name and type, a column per league with divisions as fields, league wide rule checkboxes, the championship trophy named. |
| `fps-baseball-help.png` | Help contents | The product's own vocabulary (Association, Exhibition). |
| `fps-football-play-calling.png` | Football Pro play calling | Central status strip (score, quarter, wind, timeouts, down, ball on, play clock); symmetric opponent panels; team banners. |
| `fps-football-league-play.png` | Football Pro League Play | Date box, week as the unit, one list of games with records, per game Play, Sim or Fast, a sentence of instruction, right rail of places. |
