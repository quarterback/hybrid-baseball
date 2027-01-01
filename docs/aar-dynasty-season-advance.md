# Completing a dynasty season in Super Innings

## What failed

A completed four-tier save left the simulation controls disabled. The playoff page offered continuation only for a single champion or winners decided by standings. The API required a single playoff champion in every case. A four-tier competition ends with four winners, so a finished bracket hid the button and a standings-only season showed a button the API rejected.

Even after clearing that check, the old code could age players and then stop while deleting games. It omitted some dependent records, including bunt logs, from a fixed list of tables. The preset also supplied the same start year each time it loaded.

## What changed

The header and API use the same completion rule. The save must have a regular schedule and no pending games or series. With playoffs, every eligible league must finish its bracket and any required World Series must have a winner. Without playoffs, the standings decide the titles. The header replaces the disabled simulation controls with **Advance to Next Season**.

The game now archives the season, applies development and tier changes, and builds the next calendar on a temporary SQLite copy. It uses the schedule generator's existing cleanup for all dependent tables. A failed schedule leaves the original save usable. The copy requires temporary disk space for the save and SQLite working files.

A manual promotion draw now persists until the next season. For older 56-team saves, the regular schedule identifies former tier peers by their four meetings. A majority of those clubs stays in the original tier after one draw. This lets the game archive the old standings and honor moves already made. It cannot reliably undo repeated manual draws in an older build.

Season history lists the individual league winners when there is no overall champion. The new schedule starts in the following calendar year. Older custom leagues retain the game count and dates available in the save. Exact scheduling preferences that older versions discarded cannot be recovered.

## Verification

- Tested the 56-team preset with and without playoffs. Used generated schedules, one simulated game with full logs and fixed results for the remaining fixtures. Ran the offseason and simulated the next opener. These were disposable saves.
- Checked empty schedules, unfinished games, a missing league final, a required World Series, duplicate advancement, failed schedule generation and manual promotion in both new and legacy saves.
- Clicked the header control in Chromium and opened the archived winners from Season History. That UI check isolated the navigation by skipping the side tournaments and auction. The separate preset tests ran those steps.
