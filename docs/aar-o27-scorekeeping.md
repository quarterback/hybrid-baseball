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
