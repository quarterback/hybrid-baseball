> Brief written by a separate agent in December 2026 after its own research pass on older baseball sims; supplied by the repo owner. It refers to a prototype, Super-Innings-Compact.html, with its own 30 team test league; that file is not in the repo. Its sources are linked inline. Where it differs from design-direction.md, see the reference index.

# Super Innings interface brief

Build the daily scores and box score as one screen. Keep every matchup in a stable position as the reader moves through the games. Give the selected game enough room to compare both clubs. Preserve the simulator, save format and current design system.

Open **Super-Innings-Compact.html** in a browser. It contains a 30-team test league with 46 completed games and 14 scheduled games. April 3 opens on New Jersey at Los Angeles. Advance one date to see a partial day. The file reads saved data. Its date arrows browse history. Use the app’s existing simulation command in production.

## What to change in the five mockups

| Screen | Direction |
|---|---|
| Today | Replace the three columns of two-line matchups with one table. Put the visitors and their records on the left, the home clubs and their records on the right and the runs or local start time in the middle. Give every game the same baseline. Show April 5 once. Move the six isolated leader figures to Leaders. Yesterday is one date step back. |
| Game | Keep the paired batting tables. Give them the width occupied by the permanent log. Put Batting, Pitching, Scoring and the existing saved game log in the same space, one at a time. Preserve the score and the selected game when switching reports. Move text export and audio into a menu for that game. |
| Team schedule | Keep the month grid and selected game detail. Use each cell for the day, opponent and result or start time. The @ symbol already means away. Reserve extra lines for doubleheaders. Give the league schedule one row per game because several clubs play on each date. |
| League office | Keep aligned fields for the two active leagues. Show the third set of fields after someone chooses Add league. Put the effective season beside Save. Separate settings for future seasons from actions that create or replace a save. |
| Phone | Use the entire width for the list. Open a game in place. Back returns to the selected row and restores the scroll position. Keep the date reachable and reserve one row for the simulation command. Never cover the last matchup with fixed controls. |

The desktop Today mockup gives about 240 of 1,440 pixels to the navigation rail. It then splits the center into three slices of roughly the same width. A start time breaks across several lines while much of the rail sits empty. Recover that width first. Keep frequent reports on the top strip and put the remaining destinations in a keyboard-accessible menu. Preserve direct links to every report.

## How the screen should behave

1. **Browse the day.** Keep the schedule order fixed. Show each game once. Selecting a scheduled game shows both records, runs scored and allowed, and recent opponents. Selecting a final opens its box score. Keep the current report when moving from one final to the next. Up and Down work inside the game list. Enter opens the selected row.
2. **Advance the league.** Label the main command Sim day. After a partial day, label it Sim remaining (14). Use the actual count. Keep date browsing separate from the command that changes the save. Use the existing sim response to refresh the same rows. Show progress only when the engine supplies it. If the user browses an older date, provide a return to the current day before advancing.
3. **Read the result.** Keep visitor and home batting tables in fixed positions. Identify which club batted first, including home-first games. The compact line score groups runs by outs recorded before each scoring event. Put runs scored at 0–8, 9–17 and 18–26 outs in separate columns. Account for Seconds and Super Innings explicitly. Show both if the rules allow both. An unused phase gets a dash. A played phase with no runs gets zero.
4. **Inspect a player.** Open the same player record from batting, pitching, scoring and leaders. Show full name and role, then dated game lines in aligned columns. Back or Escape restores the source report, sort, filters, scroll and keyboard focus. Support touch and keyboard wherever hover provides information.
5. **Compare the league.** Keep the active division near the selected matchup. The full standings show divisions in parallel. Leaders uses a single report with a stat family, league, qualifying minimum and sortable columns. Keep column widths stable during sorting. For longer seasons, add period selection and saved column choices.
6. **Handle exceptions.** On an off day show the next scheduled date. After a partial failure, reread the save and identify the remaining games before offering retry. Pause only when the sim needs input or the user has chosen a stop. Preserve the current selection during an update. Avoid timed reveals, forced recap screens and animated resorting.

## What the older games contribute

| Reference | Design decision |
|---|---|
| [Earl Weaver Baseball, statistics screen, printed page 40](https://device.report/m/18e0a602e836a41c353a6d3be6066b750152ca047c01bf27a2034bd4aa5d7739.pdf#page=42) | The report type, data source, sort order and minimums sit together. Put the controls that define the population beside the results. A first-week leader with one appearance should be easy to identify and filter. |
| [Tony La Russa Baseball II, DOS manual, keyboard reference](https://www.gamesdatabase.org/Media/SYSTEM/Microsoft_DOS/Manual/formated/Tony_La_Russa_Baseball_II.pdf) | F1 and F2 retrieve the highlighted player’s batting and pitching stats across screens. Carry the player identity into the next report. Use a visible name link and normal browser keys. |
| [Front Page Sports Baseball ’94, ’96 and ’98, statistics section and screenshots](https://www.tuatarasoftware.com/2021/07/18/retro-computer-baseball-game-review-front-page-sports-baseball-94-96-98/) | The series review documents a configurable report with up to eight columns, column sorting, 10 or 50 results and several time periods. Spend the screen on the comparison the reader selected. |
| [Microsoft Win32 interface principles](https://learn.microsoft.com/en-us/windows/win32/appuistart/-user-interface-principles) | Align related controls with the values they affect. Use a shared column label, consistent command placement and visible feedback when the sim is busy. |
| [Microsoft Windows design guidelines](https://learn.microsoft.com/en-us/windows/apps/design/guidelines-overview) and [list and detail layouts](https://learn.microsoft.com/en-us/windows/apps/design/controls/list-details) | Keep list and detail together while both are readable. At narrow widths show one at a time with a predictable return path. Use visible focus and selection cues that survive loss of color. |

## Implementation and acceptance

Use the current Flask routes and Jinja templates. Render semantic tables with scoped headings, native links for player records and buttons for commands. Use CSS Grid for the two panes. Apply tabular numerals. Keep both clubs’ numeric columns aligned. Use JavaScript to update selection and restore focus. Store the date, game ID, report and filters in navigation history so browser Back works. Use game IDs to distinguish doubleheaders.

Use one heading where the subject would otherwise be unclear. Omit labels above headings, explanatory lines below them, promotional copy, duplicate dates, persistent usage tips and repeated row commands. Keep the chosen typography and color tokens. The prototype’s colors, row heights and breakpoints are examples. Let large text wrap, and allow longer reports to scroll with headers in view.

For game totals, combine a player’s rows across phases by player and club. Preserve pinch runners with zero plate appearances. Use the scoring event sequence and changes in the visitor and home totals to identify who scored. The batter at the plate may differ from the runner. Keep substitutions and pitching spells in their recorded order wherever the source supplies that order. Aggregated pitching lines cannot establish a sequence of spells.

| Test in the saved example | Expected result |
|---|---|
| April 3, Canaries at Dodgers | The visitors score 0, 5 and 3 runs across the three out ranges. The Dodgers score 4, 0 and 5. Five runners score with zero plate appearances. All five appear in the batting report. |
| April 3, Angels at Mariners | Seattle bats first. The final reads 24–37 in visitor and home order. The Angels score three runs in Seconds. |
| April 4, Twins at Marlins | Minnesota and Miami finish regulation tied at 12. Minnesota scores two in the Super Inning. The list retains 14 scheduled matchups. Select the Yankees game to inspect a matchup before play. |
| April 3 at 1,280 × 720 and 1,440 × 900 | All 15 matchups and 42 batting lines in the opening game fit at default zoom in Chromium. The totals stay visible. |
| April 4 at 390 × 844 | All 15 matchups fit in the prototype. Allow scrolling for larger text, additional games or production controls. Open a game, inspect a player and return to that game. |

The prototype covers Scores, Standings, Leaders and player game logs. The month calendar, league settings, live save updates, full play log and simulation controls remain production work. Test the integrated version in both desktop webviews, with keyboard navigation, zoom, long names, late-season records and doubleheaders.
