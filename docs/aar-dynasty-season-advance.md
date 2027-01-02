# Completing a dynasty season in Super Innings

## What failed

A completed four-tier save left the simulation controls disabled. The playoff page offered continuation only for a single champion or winners decided by standings. The API required a single playoff champion in every case. A four-tier competition ends with four winners, so a finished bracket hid the button and a standings-only season showed a button the API rejected.

Even after clearing that check, the old code could age players and then stop while deleting games. It omitted some dependent records, including bunt logs, from a fixed list of tables. The preset also supplied the same start year each time it loaded.

## What changed

The header and API use the same completion rule. The save must have a regular schedule and no pending games or series. With playoffs, every eligible league must finish its bracket and any required World Series must have a winner. Without playoffs, the standings decide the titles. The header replaces the disabled simulation controls with **Advance to Next Season**.

The game now archives the season, applies development and tier changes, and builds the next calendar on a temporary SQLite copy. It uses the schedule generator's existing cleanup for all dependent tables. A failed schedule leaves the original save usable. The copy requires temporary disk space for the save and SQLite working files.

A manual promotion draw now persists until the next season. For older 56-team saves, the regular schedule identifies former tier peers by their four meetings. A majority of those clubs stays in the original tier after one draw. This lets the game archive the old standings and honor moves already made. It cannot reliably undo repeated manual draws in an older build.

Season history lists the individual league winners when there is no overall champion. The new schedule starts in the following calendar year. Older custom leagues retain the game count and dates available in the save. Exact scheduling preferences that older versions discarded cannot be recovered.

## Verification and release

[PR #312](https://github.com/quarterback/hybrid-baseball/pull/312) merged on Dec. 31, 2026. All 30 focused tests passed. The [season advancement tests](../o27v2/tests/test_dynasty_advance.py) cover empty and unfinished schedules, missing finals, a required World Series, duplicate advancement and manual promotion. When schedule generation failed on purpose, the original save remained available for another attempt.

### Four-tier saves

Both 56-team test saves advanced from 2026 to 2027 and played the next opener. One used playoffs. The other awarded titles by standings and included a manual promotion draw from the older format. Each save recorded four winners, kept 14 clubs per tier, moved 12 clubs, completed 468 auction sales and scheduled 2,240 games. Both passed SQLite’s foreign key checks and rejected an immediate second advance.

These tests used generated schedules, one simulated game with full logs and fixed scores for the remaining games before the offseason. They ran the side tournaments and auction. A separate Chromium check skipped those steps, clicked **Advance to Next Season** from Standings and opened the four winners in Season History.

### Three consecutive seasons

An eight-team save simulated every game and entered season four with three separate history entries. This test skipped youth and international competitions.

| Season | How the game decided the titles | Games archived |
| --- | --- | ---: |
| 2026 | Regular-season standings | 16 |
| 2027 | Separate league finals | 25 |
| 2028 | World Series | 30 |

### Desktop release

The [Mac and Windows build](https://github.com/quarterback/hybrid-baseball/actions/runs/53068642427) passed startup and new-league checks on both platforms. GitHub published both ZIP files from [commit 4c2223f](https://github.com/quarterback/hybrid-baseball/commit/4c2223f1ee699fc3ba361e073ecf44d66ed195ad).

| Package | Size in bytes |
| --- | ---: |
| Superinnings-mac-apple-silicon.zip | 20,524,778 |
| Superinnings-windows.zip | 23,768,996 |

## Recovery and remaining risks

Open the completed save in the updated app and choose **Advance to Next Season**. The game handles promotion automatically. A season archived before the fix may retain its original summary.

The original reported save was unavailable. The season tests ran locally from source. The packaged apps opened new games during release testing. A future release check should also open a completed save, advance it and verify the next opener and archived winners on both platforms.
