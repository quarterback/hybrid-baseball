# O27 scorekeeping and desktop saves

The July 12 examples came from one unpatched save. A 62–14 game can be
legal. Walk-Back allows the same player to score again, and a team can
use banked outs with a lead. An 8-for-7 line can include a credited
Second-Chance hit. Preserve these rules and the existing run environment.

## Corrections

- Bunts skipped the usual end of a plate appearance. They now count
  toward pitching workload, matchup history and hits allowed. The
  renderer also records dropped third strikes, interference, automatic
  ball four and outs by replacement runners. Keep a pitcher who gives
  up a walk-off before completing a plate appearance.
- Show Declared Seconds under SEC. Only true tiebreakers get SI numbers.
  Include all phases when combining pitching lines. Show who batted first.
- Use the same qualifying pool and current club in both leader views.
  Keep the team from the game in historical boxes. Replace duplicate
  wERA labels with xRA and xRA+. Rank batting Game Scores without
  clipping them at 100. Show pitcher outs and date-specific records.
- A batter's AB number cannot order a lineup. Read contact events in
  insertion order. Use the regulation total and pre-play margin to
  include runs scored between contacts. Average runs per half differs
  from expected runs given empty bases and zero outs.
- The packaged app reads its build ID from the bundled GitHub revision.

## Existing saves

The desktop launcher initializes the active database at startup and the
load route initializes other slots when opened. The one-time repair
includes sacrifices in PA. It credits missing pitching stats only when
the logged bunts match attempts, hits and both opposing discrepancies
for the entire team and phase, with an identifiable pitcher for each
event. Recovered matchup order remains unknown. No score is replayed.
Lite games without logs and other missing events cannot be reconstructed.

## Verification

- Checked both teams in each phase of 1,000 generated games for matching
  PA/BF, hits, runs, strikeouts, walks, HBP, outs and homers.
- Recreated missing bunts on a 100-game database copy. Two opens restored
  and preserved 8,250 BF and 3,288 hits, up from 8,070 BF and 3,240 hits.
  Tested a desktop save slot separately. The original save was unavailable.
- 36 focused tests passed, including the database invariants and pitcher
  page with missing leverage data. Ten local page and export checks passed.
- The broad run found seven failures reproduced on a36e813. The pitcher
  page now passes. Other failures concern manager fields, neutral contact
  probabilities, defensive substitution eligibility, archive categories,
  weather calibration and youth roster sizes. Run database invariants
  with O27V2_DB_PATH set to a populated, migrated test database.

## Why the errors escaped review

The engine and the renderer maintain separate records. A bunt advanced
the lineup directly, so the hitter received credit while the pitcher's
usual completion code never ran. The old database checks compared outs.
An out could match perfectly even when a batter faced or a hit was missing.
On reopening a save, an old PA cleanup still assumed sacrifices did not
exist. The tests encoded the same assumption. Check PA, hits and the other
opposing totals independently by team and phase, including on reopen.

A second set of errors came from grouping records at the wrong level.
The pitcher query kept the longest line per game to defend against old
duplicates. Once a player could pitch in several phases, that discarded
real work. The contact log's AB number starts over for each batter.
Sorting on it mixed early and late plays from different hitters. Likewise,
the export called every phase after regulation a super inning, including
returns that used banked outs. Each of these shortcuts looked plausible
in a game with only one phase or a single batter's history.

The old batting Game Score clamped results to 100. Once the score reached
that ceiling, the hits tiebreaker effectively determined the winner. The
wERA and xRA export tables matched because the old internal wERA key had
become a compatibility alias for xRA when the metric was retired.

## Follow-up after build b94db4b

Tanaka's player card showed Washington and the April 15 transaction
recorded Cincinnati as the sender. Home still showed CIN. The first
change fixed Leaders and its Markdown export but missed Home's separate
query. SQLite could take the ungrouped team from any game when adding
up a traded player's season. A test that merely rendered a page with
players who never changed teams couldn't detect this.

Home, Leaders, distributions and new season leader snapshots now use a
shared set of regular-season player totals. Show the current club on the
combined line. Keep each game and explicit team filter with the club
that earned the stats. Existing season archives are left intact.

The August 1 standings represent 1,573 games across 30 teams. Home
required 312 outs before ranking strikeouts, eliminating most of the
staffs before sorting. Counting categories now use all players. For
pitcher rates Home and Leaders use the player tables' one out per team
game, with a five-out early minimum. The batting rate minimum remains
3.1 PA per team game with a five-PA floor.

The trade fixture includes two pitchers who qualify for rates and four
who do not. The strikeout leader is in the latter group. It checks the
top five, rate exclusions, combined and filtered clubs and the snapshot.
The focused suite passed 70 tests. Eleven local page and export checks
also returned successfully. The stale archive test now checks the OPS+
board that the archive writer and season page use. This follow-up does
not change game outcomes, trades, roster strength or simulation settings.
