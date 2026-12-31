# Save-relative scouting grades

## Why the old grades missed outliers

The card assigned 55% of a catcher's overall grade to defense, 40% to hitting and 5% to speed. A 95 bat, 20 glove and 30 speed produced 50.5 before rounding. Fixed star thresholds then placed that player in the same tier in every save. Changing the thresholds alone would have left the ordering intact.

The new card ranks projected contributions from tools. No box score, WAR, playing time, salary, team record or recent form enters the projection. The [position update](aar-positional-ai.md) also applies these projections to game-day lineups and offseason roles. Draft, auction and waiver rankings remain separate.

## Model

Each save supplies two reference groups, active rostered hitters and active rostered pitchers. Reserves and free agents can be compared to those groups without moving the cutoffs. Each group has three separate curves for Overall, Batting or Pitching, and Fielding. Ties share the midpoint of their ranks. The extremes are 0 and 100, a singleton is 50 and a missing group displays a dash.

| Percentile | Stars |
| --- | ---: |
| Below 15 | 1 |
| 15 to below 45 | 2 |
| 45 to below 75 | 3 |
| 75 to below 90 | 4 |
| 90 to below 98 | 5 |
| 98 and above | 6 |

Overall adds two estimates in full-season runs. These are initial scouting coefficients. They have not been fit to observed scoring.

- Batting uses 30% contact, 30% power, 25% eye and 15% at-bat skill. Pitching uses 40% stuff, 25% command, 25% movement and 10% stamina. Each point above the role mean adds 1.4 projected runs. For hitters, each point above the mean of speed and baserunning adds 0.2 runs.
- Fielding uses the engine's position, glove, range and arm rules. Game calling supplies 15% of the catcher grade. Pitchers use 80% general defense and 20% arm. Fielding stars describe the listed position.
- For Overall, each eligible position gets the glove difference from the role mean times the position's existing defensive run range divided by 45. Hitters also get four runs per unit of the engine's positional value. Overall takes the best eligible result for a fielder. A Joker or offense-only assignment contributes zero defensive runs. Scouting alone never changes the listed position.
- Potential uses expected growth for each developing tool through age 30, the last positive year in the development curve. It uses the same reference group as Current. From age 30 onward Potential equals Current, including any decline. It makes no random draws.

The app reads a roster snapshot on the first scouting lookup of a request. It caches the calculated curves and active cards by save path and the exact roster inputs. Age, tools, eligibility and active roster changes refresh them on the next view. An ordinary game or a change in salary leaves them intact. The cache is in memory. Existing saves need no migration.

## Verification

The seeded 30-team test used 750 active hitters and 510 active pitchers. Fifteen hitters and 11 pitchers earned six stars. Two synthetic catchers illustrate the effect.

| Tools | Overall | Batting | Fielding |
| --- | ---: | ---: | ---: |
| 95 hitting, 20 glove, 30 running | 6 | 6 | 1 |
| 47 hitting, 95 glove, 50 running | 3 | 2 | 6 |

Zeroing Joker defense moved the second example to the 74th percentile. The four-star cutoff remains 75.

Tests cover the six bands, ties, empty pools, position eligibility, decline, game independence, save switching, roster turnover and development. Chromium checks at 1440, 390 and 320 pixels covered the card and Ratings tab. The examples use generated players. A screenshot of season totals cannot establish a particular saved player's tool ratings.
