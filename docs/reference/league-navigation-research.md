# How people follow a simulated league

The most common return visit starts with a quick check of the standings and leading players. A reader might then investigate one club, one performance or one stretch of the schedule. Each investigation needs a dependable way back to the original comparison.

This research supersedes earlier interface briefs wherever they conflict. The implementation requirements are in the [information architecture](../information-architecture.md) and [navigation behavior](../navigation-behavior.md) specifications. It covers published product documentation, public reports and a source review of [Super Innings at ccad43b](https://github.com/quarterback/hybrid-baseball/tree/ccad43bbe338052d6757609c0b4b2c5aea80aa3f). The recommendations are design judgments. No user study or usability test was conducted.

## Professional sports leagues

### Nippon Professional Baseball

[NPB’s 2025 regular season page](https://npb.jp/bis/eng/2025/stats/) puts the Central and Pacific League tables side by side. Both use the same columns. The calendar links cover individual months. The statistics links distinguish title qualifiers from all players on each club. Links to adjacent years and the farm leagues preserve access to other competitions.

**Apply to Super Innings.** Start with complete division tables. A reader following a fourth-place team should be able to find it immediately. Keep the current season and competition identifiable when the reader opens a team. Use the same vocabulary for a college or youth report wherever the underlying data supports it.

### Major League Baseball

[MLB Standings](https://www.mlb.com/standings) provides different ways to examine a race, including division, wild card and expanded records. [Scores for July 6, 2025](https://www.mlb.com/scores/2025-07-06) gives a specific day its own address. [Statistics](https://www.mlb.com/stats/) separates player and team questions, then hitting and pitching.

**Apply to Super Innings.** Give Results a date the reader can move independently of the simulation clock. Carry the selected day into a game and back. Keep short and expanded records in Standings. Only offer historical standings if an authoritative record for that date exists.

### National Hockey League

[NHL Statistics](https://www.nhl.com/stats/) lets a reader switch a scoring list between points, goals and assists. It links to broader leader reports and gives goaltenders their own qualification context.

**Apply to Super Innings.** Use separate batting and pitching lists on Home. Keep each list stable when its category changes. Link the category to that exact ranking, a player to their record and a team to its roster. Give ties and qualification thresholds the same treatment in the preview and the full report.

### NBA and Minor League Baseball

[NBA Stats](https://www.nba.com/stats) distinguishes player and team data, leaders, lineups and specialized tools. [MiLB statistics](https://www.milb.com/milb/stats) keeps the competition identifiable while readers compare a full set of player columns.

**Apply to Super Innings.** A name lookup, a ranking and a custom query have different starting points. Preserve Players, Leaders and the statistical tables. Show the selected league anywhere changing the population could change a ranking. Compare players across competitions only when the comparison explicitly identifies each population.

## Consumer dashboards

[Apple Health](https://support.apple.com/en-euro/guide/iphone/iphe3d379c32/ios) lets people choose and reorder measurements on Summary while retaining detailed records by category. [Garmin Connect](https://support.garmin.com/en-AU/?faq=35qboQSvKC2WpKkTaDaRP7) limits how many saved measurements appear at once.

The useful distinction is between a report someone checks repeatedly and the full catalog available to them. Start with standings and two category choices. Remember the reader’s last batting and pitching categories within a save. Treat a customizable homepage as a later research question. A first-time visitor should have a useful default without setting preferences.

## Text simulations and strategy games

### Out of the Park Baseball

The [OOTP 17 league home manual](https://manuals.ootpdevelopments.com/index.php?man=ootp17&page=the_league_home_page) describes division selection and abbreviated batting and pitching lists. The [OOTP 21 controls manual](https://manuals.ootpdevelopments.com/index.php?man=ootp21&page=general-controls) documents Back, Forward, a recent screen list and named bookmarks. The [box score manual](https://manuals.ootpdevelopments.com/index.php?man=ootp12&page=box_score) documents several paths into the same report.

**Apply to Super Innings.** Make the route back through a sequence of reports dependable. A person might find a pitcher in Leaders, inspect a start, open a game, then investigate the opposing hitter. Back should retrace that actual path. Saved reports can follow once each report has a stable address.

### ZenGM and Basketball GM

[ZenGM’s comparison feature](https://zengm.com/blog/2024/03/compare-players/) accepts players from several contexts, including award races and draft lists. [Its player history treatment](https://zengm.com/blog/2023/03/bold-league-leaders/) highlights a league-leading value in its original season row.

**Apply to Super Innings.** The existing comparison route accepts two to four IDs. Carry selected players into that route from a ranked list. When a reliable historical rank exists, mark the value in its season row and expose its meaning to assistive technology. Never infer last season’s rank from this season’s leaders.

### Civilization VI

The [Civilization VI manual, Game Info Screens](https://downloads.2kgames.com/civilization/vi/manuals/eu/CIV_VI_25TH_ONLINE_MANUAL_AUS.pdf#page=34) describes a persistent information bar and specialized reports available through controls and shortcuts.

**Apply to Super Innings.** Keep the save, simulation date and simulation controls accessible across reports. Let each report own its local measures. A season’s payroll belongs in Financials even when payroll explains something interesting about a division race.

### Crusader Kings III

[Paradox’s interface diary](https://www.paradoxinteractive.com/games/crusader-kings-iii/news/console-dev-diary-3-ui-ux-and-controls) explains how players switch focus between open elements and how primary navigation differs from local navigation. [Philip Ardeljan’s study of nested tooltips](https://philip.design/blog/tooltips-in-tooltips/) shows how a connected definition can lead to supporting information.

**Apply to Super Innings.** Let a reader check what PAI measures while keeping the selected player and sorted table in view. Give the term a keyboard- and touch-accessible definition with a link to the full glossary. Avoid a chain of hover-only controls.

### Age of Empires II

[Postgame screenshots in the Age of Empires forum](https://forums.ageofempires.com/t/ui-post-game-statistics-most-valuable-player-icon-overlaps-info-in-first-column/64028) show Score, Military, Economy and Technology reports. They also document a failure where award icons obscure a measurement.

**Apply to Super Innings.** Keep the selected game stable as the reader switches from batting to pitching, scoring or the full log. Reserve space for markers. Test long names, tied leaders and large values together.

## Sportsbook and return navigation

[DraftKings’ team and player guide](https://support.draftkings.com/dk/en-us/draftkings-sports-betting-team-and-player-pages?id=kb_article_view&sysparm_article=KB0010808) describes reaching the same team from an event, search or favorites. [Its bet tracking guide](https://support.draftkings.com/dk/en-us/what-is-leg-tracking-in-my-bets?id=kb_article_view&sysparm_article=KB0010760) separates checking open wagers from entering one.

Super Innings can reuse a game’s identity in three places. A scheduled matchup offers the available markets. A CapSpace record shows the accepted wager. The completed game holds the result. The link between them must survive a doubleheader and a change in the simulation date.

[Microsoft’s navigation history guidance](https://learn.microsoft.com/en-us/windows/apps/develop/ui/navigation/navigation-history-and-backwards-navigation) describes how Back follows the user’s path. [W3C’s dialog guidance](https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/) describes how a modal contains focus and restores it on close. The [Win32 principles](https://learn.microsoft.com/en-us/windows/win32/appuistart/-user-interface-principles) and [Windows design guidance](https://learn.microsoft.com/en-us/windows/apps/design/guidelines-overview) inform grouping, labeling and consistency.

## Findings in this repository

| Evidence | Consequence |
| --- | --- |
| [Home template](../../o27v2/web/templates/index.html) and [home handler](../../o27v2/web/app.py#L3213) | Today and yesterday compete with division leaders and six top-five lists. The generic More links open the same destination regardless of the selected statistic. |
| [Schedule handler](../../o27v2/web/app.py#L3487) | The existing calendar and game list already accept date, month, team, league and played status. Reuse them for Results. |
| [Stats](../../o27v2/web/app.py#L5304), [Leaders](../../o27v2/web/app.py#L5793) and [Compare](../../o27v2/web/app.py#L6757) | Filtering, league-specific rankings and player comparisons have separate handlers. Navigation can connect them without merging their calculations. |
| [League overview handler](../../o27v2/web/app.py#L8289) | This report includes aggregate performance, parity and team comparisons. Give it a distinct name so readers can distinguish it from Home. |
| [CapSpace app](../../o27v2/web/fantasy/static/capspace-app.jsx#L59) and [Sportsbook screen](../../o27v2/web/fantasy/static/capspace-screens.jsx#L868) | Internal navigation resets scroll. Sportsbook Back points to the CapSpace hub regardless of the entry path. |
| [Bet record formatter](../../o27v2/web/fantasy/sportsbook.py#L213) and [CapSpace endpoints](../../o27v2/web/fantasy/blueprint.py) | The formatter uses the game ID to look up the score and omits that ID from the returned record. Include it in the response and validate its save and season before offering a link. |
