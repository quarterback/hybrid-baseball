# Super Innings information architecture

Home answers two questions. Where does each club stand? Who leads the league? Results owns the daily schedule and final scores. A game report covers one matchup. CapSpace owns wagers and fantasy entries.

This specification defines where information belongs. The [navigation specification](navigation-behavior.md) defines how readers move through it. Together with the new research, they supersede conflicting instructions in the [earlier design direction](design-direction.md) and [compact brief](reference/super-innings-compact-brief.md). The [research](reference/league-navigation-research.md) explains the decisions. These are requirements for future implementation. The paths below identify current handlers. New behavior is described separately.

## What the reader can do

The simulation determines the outcome of each game. Readers advance time, follow competitions, examine records and use CapSpace. Keep configuration and existing administrative controls available through Settings. Keep decisions about lineups, tactics and individual plays out of the reading flow.

Use the active save as the outer boundary. Within a save, identify the season, competition and league that produced a figure. A game, team or player can be reached through many links. Give each record one primary destination within its competition.

## Primary destinations

Keep Home, Standings, Results, Players, Teams and Stats directly accessible. Provide a consistent CapSpace entry and a menu for Competitions, League, History, Settings and Help. On smaller screens keep the same names and order. Let the available space determine which destinations move into the menu.

| Destination | The reader comes here to | First report | Further detail |
| --- | --- | --- | --- |
| Home | Check the league after time advances | Current standings and leading players | Select a club, player, division or ranking |
| Standings | Understand a race | Current records for the selected competition | Form, runs, playoff qualification, tier movement where supported |
| Results | Find a matchup by date or club | One date of games | Calendar, scheduled games, completed games and individual reports |
| Players | Find a person | Searchable directory | Season record, game log, available history, comparison |
| Teams | Follow a club | Club directory grouped by competition | Roster, schedule, team statistics, transactions and club history |
| Stats | Find leaders or answer a statistical question | Leaders | Player tables, team tables, comparisons and analysis |
| CapSpace | Review entries or act on an eligible game | CapSpace home on direct entry | Sportsbook, bets, wallet, contests and fantasy formats |

A destination can provide a shortcut to a report owned elsewhere. A club’s schedule uses the same game records as Results. A leader’s name opens the same profile as a directory search. Returning preserves the path the reader took.

## Home

### Standings

Show all clubs in the selected scope. Group by the competition’s actual leagues, divisions or tiers. Use the established order, record calculations, ties and qualification rules. Include team, wins, losses, winning percentage and games back where applicable. Include a tie column where the competition records ties. Keep the division name linked to its full standings.

For a 30-team league, a reader should be able to locate every club without expanding six separate lists. For a larger universe, use the existing league or tier selection. Make the selection visible. Never silently omit the lower part of a division to fit a viewport.

### Leading players

Show one batting list and one pitching list. Each has a category selector, up to five ranked entries and an explicit link to the complete ranking. Each row identifies rank, player, club and value. Use the full report’s treatment of ties. Show the qualifying rule for rate categories. Include the relevant opportunity count when a rate needs context.

Preserve the current homepage categories during migration. Batting includes AVG, HR and RBI. Pitching includes wins, xRA and strikeouts. Offer the sport’s own measures, including PAVG and pressure-adjusted impact, through the same ranking source when supported. Keep AVG and PAVG distinct. Use the existing metric definitions and sort directions.

Default to HR and strikeouts on a new save. Remember subsequent category choices per save and competition. These defaults are proposals to test. Do not create a composite player rating to select the leaders.

Selecting a player opens their profile. Selecting a club opens its page. Selecting the category’s full ranking opens that category with the same league, season, qualification rule and ordering. A reader should find the same names at the top when the simulation has not advanced.

### Different points in a season

| Situation | Home behavior |
| --- | --- |
| New installation without a league | Preserve the current create or open flow. |
| Schedule exists, no games played | Show the clubs and opening date. Link to the opening schedule. Omit empty leader lists until a result exists. |
| No qualified players for the selected rate | State the minimum once and leave the category selector available. Preserve the reader’s selection. |
| Day partly simulated | Count completed games only. Leave the remaining schedule in Results. |
| Off day | Keep standings and leaders available. Date browsing remains in Results. |
| Postseason | Preserve the regular-season record. Provide a direct link to the current bracket and separately labeled postseason statistics. |
| Season complete | Preserve final standings, leaders and a route to the season archive. Season advancement remains an explicit action. |

Keep daily scores, game logs, betting markets, ads, setup forms, simulation diagnostics, newspaper text and recap generation off Home. Gazette and Radio remain available to readers who choose them. Advancing time does not require a story, animation or acknowledgment.

## Report ownership and existing routes

Paths with `:id` represent an existing record identifier. Retain these routes and their current export and JSON variants. Section names describe navigation and do not require URL changes.

| Owner | Existing routes | Contents and boundaries |
| --- | --- | --- |
| Home | `/` | League snapshot. Preserve old dated links through Results. |
| Standings | `/standings`, `/playoffs` | Division or tier standings, expanded records, qualification and bracket. Link to postseason player stats. |
| Results | `/schedule`, `/sp-chart` | A day of matchups, calendar, status filters and starting pitcher chart. The schedule includes future dates. |
| Game | `/game/:id`, `/game/:id/pbp`, `/game/:id/scorecard`, `/game/:id/export.md`, `/audio/game/:id` | One matchup, its recorded result, batting, pitching, scoring, analysis, play log, scorecard, exports and available broadcast. |
| Players | `/players`, `/player/:id`, `/player/:id/o27i`, `/compare`, `/free-agents` | Directory, individual record, index details, two to four player comparison and unsigned players. Preserve access to players without a club. |
| Teams | `/teams`, `/team/:id`, `/team/:id/rotation`, `/team/:id/hall-of-fame` | One club’s roster, schedule, pitching staff, performance and honors. Link to the same game and player records as other sections. |
| Stats | `/leaders`, `/stats`, `/teams/stats`, `/postseason/stats` | Rankings, sortable player tables, club comparisons and separate postseason populations. |
| Stats / Analysis | `/analytics`, `/distributions`, `/o27i`, `/o27i/leaders`, `/o27i/advanced`, `/league` | Advanced reports. Label `/league` **League performance** to distinguish its parity and aggregate reports from Home. |
| League | `/transactions`, `/auction`, `/auction/live`, `/economy`, `/financials` | Player movement, auction activity, economic conditions and financial records. |
| League / Coverage | `/gazette/`, `/audio/roundup` | Optional written and audio coverage. Link to relevant dates and games where available. |
| History | `/seasons`, `/seasons/:id`, `/almanac/`, `/streaks-and-records`, `/hall-of-fame`, `/hall-of-fame/candidates` | Archived seasons, historical reference, records, honors and candidates. Preserve archive-specific identifiers. |
| CapSpace | `/fantasy/` | Sportsbook, wallet, activity, fantasy lobby, lineup builder, entries, live contest results, streaks, sluggers, pilots, categories and best ball. |
| Start screen | `/start` | The first screen, and the only one that works with no game loaded. Continue the last game, start a new one from the list of league setups, load another save, bring one in from a file, rename, export or delete. Stands outside the league menu. See **Start screen** below. |
| Settings | `/saves`, `/new-league`, `/universe/new`, `/league/edit`, `/team/:id/edit`, `/engine/settings`, `/engine/benchmark`, `/hall-of-fame/settings` | Save management, setup, administrative edits, engine rules, diagnostics and multi-season tools. Retain existing administrative actions and safeguards. |
| Help | `/help`, `/glossary` | Instructions and definitions accessible from relevant terms. |

### Start screen

A person arrives here to get into a game: the one they were playing, a new one, or another save. It is a transaction screen drawn as a game's title screen, because that is the form players of baseball management games already know (Out of the Park, Baseball Mogul and Championship Manager all open on one picture, the name, and a short list led by Continue).

| State | What shows |
| --- | --- |
| First launch, no saves | The picture, the name, New game first, Load game dimmed, Load from a file. Every other address redirects here. |
| A game is loaded | Continue first, naming the game and its date. |
| New game open | League setups in a list grouped as Leagues, Regional leagues, Worlds and Other. The picked setup's facts, the name, seasons of history, seed and Start game sit beside the list. |
| Load game open | Saved games in a list with league and date. The picked save's facts and Play sit beside it, with Rename, Save to a file and Delete under Play. |
| League being built | A second picture and one line, until the league is ready. |
| Last save deleted | Back to the first-launch state. |

Movement: the top bar shows the loaded game's name, which leads here, and More has **Main menu**. Play and Continue go to Home. Rename, export, import and delete return here with the list still open. Starting a game with seasons of history goes to Seasons, which shows the build's progress. The Saves page under Settings keeps the same actions for someone already inside a league.

Seasons of history on New game is the route to the history builder. The **Build League History** form on Seasons replaces the loaded league and stays for that purpose.

### Competitions

Keep each competition’s records together. Offer a consistent order of overview, standings, results, teams, players and leaders wherever those reports exist. Expose the competition’s special reports locally.

| Competition | Existing routes and local destinations |
| --- | --- |
| Professional | The active league and tier controls scope the main reports. An interleague game appears under either participating league with the same game ID. |
| College | `/college`, `/college/program/:id`, `/college/player/:id`, `/college/game/:id`, `/college/leaders`, `/college/postseason`, `/college/prospects`, `/college/prospects/:id` and `/college/draft`. Keep `/college/import` with administrative tools. |
| Youth | `/youth`, `/youth/team/:id`, `/youth/player/:id`, `/youth/game/:id`, `/youth/tournament`, `/youth/graduates` and `/youth/frontier`. |
| Pro World Cup | `/pro-worldcup`, `/pro-worldcup/team/:id` and `/pro-worldcup/game/:id`. Retain tournament identity when following a team or game. |

### Individual reports

- **Game.** Retain the clubs, date, result and actual batting order across its local reports. Account for declarations, Seconds, Super Innings and unused outs from saved data. Keep the full play log available on request. If a fast simulation omitted the log, explain its absence in that section. Preserve the box score.
- **Team.** Keep the selected club while moving among its roster, schedule, stats and history. A team schedule may use a month calendar. A league day can contain many games. Keep doubleheaders separate.
- **Player.** Start with the selected season and role. Keep season lines, game logs, history and specialized measures together. Preserve batting and pitching records for players with both. A zero-appearance runner who scored remains part of the game record.
- **Stats.** Leaders answers who ranks highest. Tables support custom filters and sorting. Compare receives explicit player selections. Keep qualification, position, scale and competition visible where they influence conclusions.
- **CapSpace.** The full destination owns account-wide activity and fantasy formats. A contextual bet slip concerns one eligible game. The [navigation specification](navigation-behavior.md#capspace) defines its boundaries.

## Implementation review

Before changing a template, identify the report owner, existing handler, data source, inbound links, return behavior and empty state. Preserve the current calculation and save format. Check every route above against the revised menus and relevant records, including access from a narrow screen. Keep a direct route to every current report before retiring a duplicate entry point.

Use plain report names. Drop labels above headings, explanatory subtitles that repeat the heading, repeated dates, generic More links and instructions printed under every table. Use a specific label such as **All home run leaders**. A decision about fonts, colors or rendering libraries is outside this specification.
