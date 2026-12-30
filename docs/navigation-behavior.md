# Super Innings navigation behavior

Use this specification with the [information architecture](information-architecture.md). It defines expected behavior for implementation and testing. [Research and source findings](reference/league-navigation-research.md) document the existing behavior. New links, history handling and bet record fields described here still need implementation.

This specification and the [information architecture](information-architecture.md) implement the [current research](reference/league-navigation-research.md). Follow them wherever an earlier brief gives different instructions.

## Navigation rules

1. **Opening a report preserves the source.** Back returns to the preceding report with its filters, selection, sort, scroll position and focus. Forward restores the report just left. The in-app Back control and browser Back follow the same history.
2. **Home opens the league overview.** It keeps the active save and competition. A labeled parent link opens that parent. Back follows the actual path, even if the reader came from a different section.
3. **Reading leaves the simulation clock alone.** A date chosen in Results affects the displayed records. An explicit simulation command advances the active save from its current simulation date.
4. **Every destination has a stable identity.** Use record IDs with their save, season and competition context. Names, team abbreviations, list positions and dates alone cannot identify a record.
5. **Return to the same subject with current data.** After a simulation or settlement, refresh affected figures. Restore the selected record by ID even if it changed rank. Never replay the action that changed the data.

## What to remember

| Scope | State | Lifetime and restoration |
| --- | --- | --- |
| Active simulation | Save identity, season, simulation date and completion status | Read from the application. Validate before interpreting a route and before a write. History cannot rewind a simulation. |
| Report address | Report, competition, supported league and season, record ID, date, active tab, filters, sort, page and comparison IDs | Use existing paths and supported query parameters first. Add URL support for missing report state as needed. A reload or copied link should reproduce a valid report in the same save. |
| History entry | Focused element, selected row ID, vertical scroll, horizontal table offset, expanded groups and originating report | Save before leaving. Restore after records render. Prefer the selected ID and its offset to a raw scroll position. |
| Reader preferences | Last batting and pitching categories and, if added, named report bookmarks | Scope to the save and competition. Explicit links take precedence over remembered defaults. |
| Temporary interaction | Open menu, definition, unsubmitted stake, pending request and draft selections | Keep private values out of URLs and bookmarks. An unsubmitted wager expires when dismissed or when the game or save changes. Preserve existing fantasy draft behavior. |

Validate the destination before restoring a saved selection. When a filter becomes invalid, keep all valid filters and say what changed. If a selected record disappeared, return focus to the nearest surviving row or the report heading. If the save changed, stop before resolving an old ID in a different database. Offer to open the correct save or return to the active overview.

### History entries

| Reader action | Expected result |
| --- | --- |
| Opens a report, game, club, player, explicit comparison or another section | Add a history entry. Capture the source state first. |
| Changes a local sort, page, search, filter, report tab or calendar month | Update the current entry. Back should not require undoing every keystroke or sort. Keep the final state available for the return trip. |
| Selects a specific day or uses Previous day or Next day | Record the selected day in the Results address. Each committed change of day is a history entry. Flipping the calendar month alone leaves the selected day unchanged. |
| Opens a modal bet slip | Make the open state dismissible by Back. Closing, canceling or accepting consumes that temporary entry once. Forward cannot resubmit or recreate a stale wager. |
| Opens a menu or explanation | Escape dismisses the current layer and restores focus to its trigger. Avoid filling history with incidental hover states. |
| Follows a direct link with no internal history | Provide a clearly named parent destination, such as Results for the game’s date. Do not send the reader to an unrelated hub. |
| Submits a command | Keep the resulting report readable on refresh. Back, Forward and reload retrieve reports without issuing a second write. |

Use normal links for report navigation and buttons for actions. Preserve browser behavior for opening reports in another tab. If a desktop webview hides browser controls, make Back available inside the application. Keep one history sequence across server-rendered pages and CapSpace’s React views.

## League and reporting paths

### Home, Standings and Leaders

- Home shows the active competition. Selecting a division opens Standings at that division and retains the league or tier selection. Selecting a club opens that club directly.
- The category selector updates only its own leaderboard. **All home run leaders** opens the home run ranking with the current population and qualification rule. A related player link opens the player’s season record. Back restores the same batting and pitching choices.
- Keep the current league when moving between reports that support it. If the destination only supports a different scope, label that scope and preserve the original selection for Back. Never apply a league filter to records from a different competition automatically.
- A player comparison receives two to four IDs in the reader’s chosen order. Preserve the originating list and selected IDs. Additional selections require replacing or deselecting an existing player. Do not silently drop the fifth player.
- Open short metric definitions on focus or activation. A glossary link opens the corresponding definition and preserves the originating table. Hover is optional.

### Results, schedule and games

The existing `/schedule` handler supports `date`, `month`, `team`, `league` and `status`. Use `all`, `played` and `unplayed` for the status filter. Preserve these values in links. Keep old `/?date=YYYY-MM-DD` links working by taking the reader to the same date in Results.

| Event | Required behavior |
| --- | --- |
| First visit to Results | Use the current simulation day when it has matching games. Otherwise follow the schedule handler’s fallback to the latest matching past date or first available date. Show the date chosen. |
| Reader picks an off day | Keep the requested date. Explain that no games match and offer adjacent dates with games. When filters caused the empty list, let the reader clear them. |
| Reader browses another month | Keep the displayed games unchanged until the reader picks a date. Restore both the displayed date and browsed month on return. |
| Reader opens a game | Use its competition-specific game ID. A completed game opens its box score. An unplayed game exposes available matchup information and eligible CapSpace actions. Do not fabricate a result or a live feed. |
| Reader opens a local report | Keep the selected game and date while switching among batting, pitching, scoring, scorecard and available play log. Preserve export and audio access. |
| Reader returns from a game | Restore the originating Results day and filters, team calendar, player log, bet history or other actual source. Focus the originating game when present. |
| Two games share a date and teams | Distinguish them using game number or start time where available. Use the game ID for all links and actions. |

**Example.** The simulation is on August 18. The reader opens `/schedule?date=2026-04-03&team=4&status=played` in a save with those records. They choose a game, open Pitching and inspect a pitcher. Back restores Pitching for the same game. Back again restores the April 3 list filtered to team 4 and completed games. The simulation remains on August 18.

### Players, teams and historical seasons

Retain each report’s selected year when following a link that supports that year. A historical link must resolve against the correct archive. When a detail record exists only for the current season, identify the available season before the reader follows it. If an archive only contains totals, keep the totals visible and explain why individual games are unavailable.

A team’s roster, schedule, stats and history share the team identity. A player’s season, game log and history share the player identity. A move to another club must not change the club recorded for a past performance. A free agent’s profile remains accessible without a team link.

## Simulation commands

Keep the current simulation date and save identifiable when the user browses another date. Present the date being inspected beside its report. Show the simulation date as part of the action when the dates differ. Avoid repeating the same date in multiple headings.

1. On the current day offer **Sim day**. If some games are already final, show **Sim remaining** with the actual unplayed count in the simulation’s scope. Never derive that count from a filtered list of one club’s games.
2. On an older or future Results date offer **Go to current day** before running the day command. Selecting that link only changes the view. A user must explicitly choose to advance.
3. Recheck the active save, simulation date and running state. Prevent duplicate requests while a command is pending. Keep reports readable. Use the existing day and bulk simulation behavior. A schedule filter cannot narrow a league-wide simulation command.
4. On completion, refresh standings, leaders, results and CapSpace eligibility. Keep Home on Home. Keep Results on the day just simulated so the reader can inspect the completed games. Offer the new current day. Preserve a reader’s selected report elsewhere.
5. On timeout or partial failure, reload authoritative progress before offering a retry. Preserve completed results. Report the remaining count and allow the existing recovery path. A lost response alone is insufficient evidence that the command failed.
6. At a season boundary preserve the completed record. Require an explicit existing season action before advancing, resetting or replacing data. Preserve existing prompts for consequential choices. Avoid forced recaps, automatic redirects and timed reveals.

## CapSpace

### Two ways in

**Direct entry.** Selecting CapSpace opens its hub. Provide a clearly labeled return to Super Innings from every CapSpace view. Remember the league report that launched it. For a direct launch without a source, offer **League home**. Distinguish this control from **CapSpace home**.

**Entry from a game.** When a game is eligible, **Bet on this game** opens a contextual panel for that game. Retain the underlying report and its selected row. Show the matchup, date, market, selection, quoted odds, stake, available balance and explicit submission control. Treat the slip as a dialog. A narrow screen can use the full height. Preserve the same return behavior on desktop and phone.

The panel contains the game-specific slip. Account history, all markets, fantasy contests and wallet management stay in the full CapSpace section. If the reader requests the full sportsbook, record the originating report and game. Leaving the slip cancels the unsubmitted selection. Explain that before discarding entered data.

### Wager states

| State | Action and return |
| --- | --- |
| Eligibility loading | Keep the source visible. Check the selected game against the active save and current sportsbook response. Keep submission unavailable until validated. |
| Game ineligible or already played | Suppress entry. Offer existing bets for that game or its result when available. A future schedule entry alone does not establish market availability. |
| Reviewing | Changing the selection or stake updates only the draft. Close, Escape, Cancel and Back dismiss without submitting. Restore focus to the initiating control. |
| Submitting | Accept one explicit submission. Block repeated activation. Keep its status identifiable if the reader navigates away. |
| Accepted | Show confirmation and the balance returned by the server. Retain a link to the accepted entry when available. Return to the originating report without opening the hub. |
| Rejected or terms changed | Show the reason beside the selection. Refresh changed terms and require another explicit review. Never switch to another game. |
| Outcome unknown | Reconcile against the server’s bet records. Disable automatic retries. When the outcome cannot be verified, show the unresolved state and provide a route to activity. |
| Game final, settlement pending | Link to the game when available. Keep the wager pending until the existing settlement process updates the record. |
| Settled | Open the corresponding result by game ID. Back restores the same bet, status filter, order and scroll position. |

### Required integration work

- The [React app](../o27v2/web/fantasy/static/capspace-app.jsx) currently uses local view state. Give CapSpace views stable addresses and restore their state on browser navigation. Preserve existing lobby, contest, lineup and account behavior.
- The [sportsbook screen](../o27v2/web/fantasy/static/capspace-screens.jsx#L868) currently sends Back to the hub. Resolve the actual previous view. Keep an explicit hub link separate.
- The [bet formatter](../o27v2/web/fantasy/sportsbook.py#L213) currently returns a bet ID and formatted matchup. Add the stored game ID to open and settled responses. Carry it through any activity links. Validate the save and season association before opening a result. If the association cannot be verified, retain the recorded description and suppress the link.
- Reuse the [existing endpoints](../o27v2/web/fantasy/blueprint.py) for status and placement. The current POST accepts game ID, market, side and stake. Before shipping the panel, verify server-side handling of stale prices, duplicate submissions and concurrent simulation. If the server cannot enforce a reviewed quote or reconcile an uncertain write, address that separately before enabling submission.
- Keep sportsbook settlement in the existing background process. Render from confirmed server records. Never award winnings from a displayed score or calculate wallet balance in the navigation layer.

## Keyboard, touch and recovery

Make every report and action reachable with a keyboard and touch. Use native link and button behavior. Scope arrow keys to controls that implement them. Preserve visible focus. A modal contains focus while open and restores it when closed. If the initiating action disappeared because the game ended, focus that game’s result link or its row. Preserve equivalent navigation during resizing and text enlargement.

## Acceptance tests for the implementation

Run these against disposable saves in a browser and both desktop webviews. Repeat core paths at phone width. Record the save, starting screen, filters and observed final state. These tests describe intended behavior and have not been run against a redesigned app.

| ID | Exercise | Pass condition |
| --- | --- | --- |
| N01 | Open a new 30-team season and simulate a day from Home. | All clubs remain discoverable. Home refreshes in place. Empty lists give way to real leaders. |
| N02 | Select an independent league and an xRA ranking. Open the full report and a player. Go back twice. | The same population, ordering, thresholds and selection return. |
| N03 | Visit an older day, apply a team filter and open the second game of a doubleheader. Follow a pitcher and go back twice. | The exact game report and filtered day return. The simulation clock is unchanged. |
| N04 | Sort a long list, select three players and compare. Return after changing the viewport. | Selection order, sort, row anchor and focus survive. |
| N05 | Open a bet slip from a team schedule. Cancel by keyboard, then repeat using touch and browser Back. | Each path dismisses one layer and preserves the schedule. No wager is submitted. |
| N06 | Submit once, refresh, then use Back and Forward. Simulate the result. Follow the settled bet and return. | One accepted wager, one settlement, the correct game and the original bet list. |
| N07 | Advance the sim from another window while a slip is open. Repeat after switching saves. | Stale submission is blocked. No record is resolved against the wrong save. |
| N08 | Interrupt a bulk sim or lose a placement response. | The app checks progress or activity before presenting a recovery action. No automatic duplicate write. |
| N09 | Follow a direct game link, a legacy dated link and a season archive link. | Each resolves within the correct scope. Missing data offers a safe parent destination. |
| N10 | Browse an off day, a fast-sim game without a log, a postseason game and the end of a season. | The available report stays accessible. No invented events or automatic season advance. |
| N11 | Visit college, youth and World Cup records with overlapping numeric IDs. | Each opens the correct competition and returns to its originating report. |
| N12 | Start at a league report, enter CapSpace, visit a fantasy contest and leave using the league return control. | The original league report returns with its prior filters and focus. Direct entry still offers League home. |

## Delivery order

1. Inventory existing URLs and preserve baseline smoke tests. Confirm the active save and season identifiers available to each report.
2. Separate Home and Results. Verify standings and leader values against the existing full reports.
3. Implement addressable report state, Back, Forward and focus restoration. Test the same journey from several entry points.
4. Add verified links between CapSpace records and games. Test read-only paths before wiring the contextual betting action.
5. Validate submission, settlement and failure recovery on disposable saves. Defer optional bookmarks and personalization until the core paths pass.
