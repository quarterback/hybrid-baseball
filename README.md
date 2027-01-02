# O27

## Download Superinnings

**[Mac (Apple silicon) · ZIP](https://github.com/quarterback/hybrid-baseball/releases/download/desktop-latest/Superinnings-mac-apple-silicon.zip)** · **[Windows · ZIP](https://github.com/quarterback/hybrid-baseball/releases/download/desktop-latest/Superinnings-windows.zip)**

Unzip the download. On Mac, open `Superinnings.app`. On Windows, open the `Superinnings` folder and run `Superinnings.exe`. Keep the folder together so the game can find its files.

The game runs offline. [Desktop instructions and save locations](DESKTOP.md) · [Latest release](https://github.com/quarterback/hybrid-baseball/releases/tag/desktop-latest)

A baseball variant compressed into one continuous 27-out half-inning per side. Cricket's T20 ethos applied to baseball — the same total outs, restructured into a single arc that changes the strategic shape of the sport. Unlike my last attempt at a fake computer sport, [Viperball](https://github.com/quarterback/viperball), this one has been in my head for a long time. I've surely tweeted about it before, presupposing you could "Cricket Baseball" but shortening the game somehow. I debated between a 5-inning game and ending it there, but tests with that early on made it clear that would just be "short, more random, even more boring baseball." When I considered 27 outs / 1 innings, it felt like "ohhh... now this is a marathon and a sprint all at once."

It's not written in the rules anywhere, but assume every pitcher in this sport either throws sidearm or is a submariner.

One rule I borrowed from Finnish baseball lets you get a hit and keep batting. Say there's a runner on third and you have one strike. You hit a single that scores the runner. You can take first or [stay at the plate](o27/engine/stay.py) and face the next pitch with two strikes. You get credit for the hit either way.

That choice changes the scorekeeping. The [engine](o27/engine/pa.py) has to record the hit, the run and the new count while the same batter's turn is still open.

This repository contains the rules, the simulation engine, the stats methodology, and the web UI for browsing simulated O27 seasons. A live build runs at [hybrid-baseball.fly.dev](https://hybrid-baseball.fly.dev).

> **New here?** There's a lot. Start with the [**user guide**](docs/user-guide.md) — it gets you from "what is this" to "I know what I'm looking at" in a few minutes, then points you at everything else.

## What O27 Is

O27 is baseball with one structural change: each side bats until they record 27 outs. There are no innings. The starting pitcher takes the mound at out 0 and pitches until he's pulled. Hitters cycle through the lineup as many times as the half lasts. The home team can stop early if they're winning at out 27 of the bottom half.

That single change — eliminating innings — produces a sport that resembles baseball in many respects but plays very differently in others. Pitcher fatigue accumulates monotonically across one continuous arc instead of resetting between innings. Top-of-order hitters get 5–7 plate appearances per game instead of 4–5. Manager decisions matter more because there are no inning resets to mask a tiring pitcher — and because no single arm can cover a 27-out half, every game is a cascade of pitchers, so roster construction has to value staff depth and stamina (which buys length before the bullpen takes over) alongside short-burst dominance.

If you want the long version of the design argument, the post that goes through "why not just play five innings" and lands here is in [`docs/blog-o27-vs-five-inning-baseball.md`](docs/blog-o27-vs-five-inning-baseball.md).

## The Rules

**Lineup and roster**
- 12 batters per side: 8 fielders + the starting pitcher + 3 DHs. The SP must bat — no DH replacing him.
- 3 jokers per roster: tactical insertions the manager can drop into any spot in the rotation. Cooldown is per-turnover — each joker can be deployed once per time through the order, then resets when the lineup cycles. No overall cap on deployments, so in a long, high-scoring half a single joker can be brought back cycle after cycle. The other hard constraint is they can't be at the plate while still on base from a prior PA. Jokers don't take a roster slot or a field position; they add a PA to the rotation when used. A manager who never deploys his jokers leaves offense on the table. By convention most teams carry one joker of each archetype (power, speed, contact) for tactical flexibility, but the archetype mix is a roster-construction choice — a team with a specific style philosophy can load up on a single archetype.
- Pinch hitting still exists separately and works as in MLB — the pinch hitter replaces a regular permanently in the lineup and the field.
- Active roster is 34 players (12 fielders + 3 DH + 19 pitchers), with 13 reserves behind them. Reserves promote ephemerally to cover injuries — no DB-level "callup," just whoever fits the hole that day.

**Second-chance ABs (the "stay" mechanic, borrowed from pesäpallo)**
- When a batter makes contact in the field of play, he chooses whether to run or stay at the plate. If he stays, runners advance, the batter stays at the plate to await the next pitch, and the contact event counts as a strike — the count carries normally. A stay that drives a runner home is what produces most of O27's RBI.
- Maximum three contact events per AB. A foul ball counts as a strike. Three fouls is a foul-out (no infinite-foul protection like MLB).
- Walks at four balls regardless of how many second-chance events the batter has accumulated.
- The mechanic is fundamentally a *runner-advancement* tool, not a hit-creation tool. Big stays move runners around the bases without ending the AB; that's the lever skilled hitters pull.

**Pitching**
- All pitchers in O27 throw sidearm or submarine. This is a structural feature of the sport's history, not a rule that's enforced game-to-game.
- 17-pitch catalog including conventional pitches (four-seam, sinker, cutter, slider, curveball, changeup, splitter) and O27-specific pitches that the sport's structure makes viable (knuckleball, spitter, eephus, screwball, gyroball, palmball, Vulcan changeup, Sisko slider, walking slider, 10-to-2 curve).
- Each pitcher has a per-pitcher repertoire (typically 2–5 pitches) with individual quality ratings, count-aware usage patterns, and platoon effects.
- Pitching staffs carry a **nautical crew**, not a baseball rotation/bullpen. A game is one continuous 27-out voyage, and the crew conducts it through its moments: **Helms** (steers the voyage out — the primary daily arm), **First/Second Change** (the watch changes who relieve him), **Bosun** (durable bulk hand), **Skidder** (situational/deception arm for a rough patch), **Anchor** (late hold), **Pilot** (final-outs finisher). Roles are not titles anybody owns — they are skill-derived and **relative to the team** (the same arm is a Helms on a thin staff and a Skidder on a deep one), and they're re-derived whenever the staff changes (season rollover, trades, call-ups) or by hand on the team's rotation page. Player cards just read Starter/Reliever; the crew is shown on the rotation page. In-game the stored crew is only a default — the manager flexes it live by **fatigue, Stuff and matchup**, so who's actually throwing each moment still emerges from the situation.

**Defense, parks, weather**
- Each park has its own fence geometry (asymmetric where appropriate), shape archetype, and architectural quirks; spray charts and HR rates reflect the park, not a league-wide constant. Pre-modern park shapes are part of the catalog.
- Defensive shifts fire from a manager `shift_aggression` rating against batter spray, with adaptability ratings letting hitters bunt or go opposite-field against extreme shifts.
- A per-game weather draw mutates batted-ball physics on the margin.

**Two O27-native wrinkles**
- **Walk-Back.** A home run returns the hitter to third base as a live, persistent bonus runner — he stays there until he's driven in, put out, or the half ends, exactly like any other runner.
- **Declared Seconds.** A manager may end his side's regulation half early and *bank* the unused outs, buying a second trip through the lineup later in the game. A genuine risk/reward lever with no equivalent in real baseball. Declaring is regulation-only — a manager cannot declare in extras. Extra-inning frames must be played out as normal 3-out frames.

**Game length**
- Tied games go to extra innings: each side bats a normal 3-out frame, repeated until a winner. Declared Seconds is not available in extras — every extra frame is played to its third out. (An earlier 5-out "super-inning" format was dropped after it let offenses run up double-digit frames.)
- Regular season length is per league config (8/12/16/24/30/36 teams, plus a 56-team tiered config). The default 30-team config plays 162 games per team.

## How the Stats Are Different

Because plate appearances and at-bats diverge structurally in O27 (a single AB can contain multiple stays), traditional batting average breaks down. The stat suite is recalibrated to handle this. The full reference catalog with formulas and code pointers lives in [`docs/stats-reference.md`](docs/stats-reference.md); a high-level summary:

**Batting**
- **PAVG (Plate Average):** hits per plate appearance. Bounded 0–1. Reads the way batting average used to.
- **BAVG (Batting Average):** hits per at-bat. Same denominator as MLB BA but reflects the multi-hit-AB reality of O27, so it can exceed 1.000 for stay-heavy hitters.
- **Δ (BAVG − PAVG):** the second-chance productivity signal. High Δ = effective use of stays.
- **RAD:** graded total bases from per-base runner advancement (a pesäpallo-derived counting stat — moving a runner to 2nd is worth less than moving him to 3rd is worth less than scoring him).
- OBP, SLG, OPS, ISO, BABIP, and wOBA all use PA as the denominator and calibrate to a higher run environment than MLB. wOBA's linear weights separate 1B from STAY explicitly.

**Pitching**
- Innings pitched is gone. Replaced by **OUT** (the team's out count when the pitcher's last batter's PA ended) for game-level lines, and total outs recorded for season workload.
- **OS%:** outs share — percentage of the team's 27 outs the pitcher recorded.
- **wERA:** weighted ERA. Earned runs are weighted by where in the 27-out arc they occurred (outs 1–9 at 0.85, outs 10–18 at 1.00, outs 19–27 at 1.20). Runs given up late are more damaging because there's less arc remaining for the offense to respond.
- **xRA:** expected runs allowed. A linear-weights formula calibrated to league wERA. Replaces FIP/xFIP, which produce nonsense at the tails in O27 small samples.
- **Decay:** the rate at which a pitcher's K% drops between outs 1–9 and outs 19–27. Drift-corrected against the league baseline so 0 = league norm. Genuinely O27-specific — MLB doesn't measure this because pitchers don't pitch long enough in single appearances for arc-degradation to be a stable skill.
- **Game Score (GSc):** per-appearance summary, bounded 0–100, with an O27-specific bonus for foul-outs.
- **pWAR:** anchored to wERA. Runs-per-win is recalibrated per season against the live run environment.

**Analytics suite** (in `o27v2/analytics/`): linear weights, expected wOBA from contact quality, base runs, run expectancy by base-out state, Pythagorean projection. All re-derived from league data each render cycle rather than borrowed from MLB constants.

## What This Does to the Sport

The structural rules compound into a sport that produces different baseball outcomes:

**Higher run environment.** Lineups are deeper (12 useful hitters plus 3 jokers), pitchers don't get inning resets, and stays let offenses advance runners without spending outs. League R/G/team runs well above MLB's ~4.5.

**A 27-out half is a relay, not a solo.** Nobody goes the distance — the continuous arc that never resets is *too* punishing for one arm, so every half is carried by a procession of pitchers (typically around six a side). Stamina is still the most valuable pitching attribute, but its payoff is now *length*, not the complete game: a high-stamina starter buys more outs before the cascade begins and so needs fewer arms behind him, while a stamina-poor staff churns through openers and bulk relievers faster. How long any given pitcher lasts is emergent — his stamina sets the fatigue budget, grit and a low release slow the decline, and the manager pulls him once he tires or has turned the order — not a fixed pitch count. Career arcs are still longer than MLB's because sidearm/submarine deliveries are less stressful — the durable veteran who eats the most outs per appearance remains a prize.

**Contact specialists matter.** Every contact event in O27 costs a strike, so the patient hitter who can keep ABs alive across multiple PAs produces real offense in a way he doesn't in MLB. High-contact, high-eye hitters carve out a distinct archetype.

**Pitcher archetypes are deeper than MLB's.** Because the league is structurally sidearm/submarine, the value calculus shifts toward deception, movement, and arsenal depth over peak velocity. The 5-pitch starter who can keep showing the lineup something new is more valuable than in MLB. The pure-velocity reliever is less dominant. The knuckleball comes back hard.

**Intentional walks are rare.** With three jokers available per game who can be inserted at the most damaging moment, walking an elite hitter doesn't dodge the threat — it just sets up a different one. Pitchers don't pitch around sluggers.

**Manager decisions are weight-bearing.** Joker insertions are a real per-rotation decision. Pitching changes don't get masked by inning resets. Lineup construction has to think about which hitters get the most PAs across a 27-out arc. Named managers carry attributes (shift aggression, hook patience, pinch tendencies, RISP-pressure response) that materially change in-game outcomes.

## What Got Built on Top of the Rules

The sim has grown well past "rules engine + box score." It got there in about a month — from a genesis PRD in early May, through a fast Replit build of the engine and league, a move to Claude Code, and a variance-first tuning pivot on May 17 that made the mechanics (not a target band) decide the run environment, into a late-May sprint of new systems landing every few days. The full story — the phases, the pivots, and a dated changelog — is in [`docs/project-trajectory.md`](docs/project-trajectory.md). A non-exhaustive list of the systems that now wrap around the engine:

- **Player archetypes.** Position players classify into archetypes from their attribute grades (e.g. contact hitter, three-true-outcomes slugger, defense-first up-the-middle). Pitcher arsenal and shape work similarly.
- **Currency, valuation, auctions.** Every player has a salary in *guilders*, derived from current attributes. Live auction-style player markets sit on top.
- **Trade engine.** Motivation-driven, with front-office personalities (rebuilders, win-now buyers, value hunters). Deadline activity, in-season trades, and waivers all fire from team state, not random rolls.
- **Injuries and aging.** Tiered IL (DTD / short / long), age-curve modifiers, position-specific risk, year-over-year drift baked into the offseason.
- **Schedule, playoffs, awards.** Configurable team counts (8–36 + tiered), division-aware round-robin, playoff bracket, end-of-season awards and scouting.
- **Youth pipeline.** A separate development sim feeds prospects into the league, with a 48-team youth World Cup.
- **Hall of Fame & career records.** A gated league hall plus criteria-based team halls, and multi-season career leaderboards surfaced in the almanac.
- **Runtime tuning & world-building.** A web dashboard exposes every engine constant with era/stylistic presets, a guard-railed randomizer, and a saved-environment library (each auto-labelled by the run environment it produces). A peer-universe builder composes co-equal, independently-styled leagues whose play styles emerge from their field geometry, climate, and talent pipeline rather than national stereotype; configs support promotion/relegation tiers. For building your own styles, [`docs/tuning-guide-for-llms.md`](docs/tuning-guide-for-llms.md) is a self-contained guide you hand to an LLM to generate Engine-Tunables override blobs from a plain-English description ("a deadball pitcher's duel", "a launch-angle circus").
- **Realism layer.** Ballparks (with pre-modern shapes), weather, batted-ball physics (EV / LA / spray), handedness splits, defensive shifts, RISP-pressure modifier, leadership flare on the firing side of a leverage swing.
- **Stat invariants test suite.** `make test-invariants` runs nine assertions that catch every mathematically-impossible-stat bug the project has shipped before (phase-out caps, OR reconciliation, pitcher↔batter cross-check, OS% bounds, league FIP within 0.05 of league ERA, etc.). Required to pass before any release.
- **Newspaper-style box score and Markdown export** for LLM-friendly game writeups.

Every meaningful change is logged in [`docs/`](docs/) as an AAR with the reasoning, the tradeoffs, and the verification numbers — that's where the design history actually lives. [`docs/project-trajectory.md`](docs/project-trajectory.md) is the reading order through them: the month-long arc, narrated, with a dated changelog.

## Repository Structure

- `o27/` — the original O27 simulator, kept as the reference Flask implementation.
  - `engine/` — game loop, plate-appearance resolution, manager AI, baserunning, batted-ball physics, fielding, park effects, weather, pitch-by-pitch probabilities, stay mechanic, per-game state.
  - `stats/`, `render/` — batter/pitcher/team stat accumulators and Jinja2 play-by-play renderer.
  - `web/`, `stats_site/` — the operational Flask GUI and the stats-browsing blueprint mounted at `/stats`.
  - `almanac/` — standalone Fangraphs-style static stats site generator. Reads from the o27v2 SQLite DB or a season-bundle JSON; emits a self-contained HTML/CSS/JS archive with sortable heatmap leaderboards and a downloadable CSV/JSON/ZIP bundle for every dataset. `python -m o27.almanac build --source o27v2/o27v2.db --out site/`.
  - `tests/test_rules.py` — 100+ rule-verification tests.
  - `config.py` — every tunable constant in one file.
  - `tune.py` — batch tuner for calibration runs.
- `o27v2/` — the 30-team league fork. This is the active code path for the live deployment.
  - `web/` — Flask app, templates, box-score and text-export renderers (Baseball-Reference-style IA).
  - `sim.py`, `db.py`, `manage.py` — game runner, SQLite persistence, CLI.
  - `league.py`, `schedule.py` — league seeding (8–36 team configs), schedule generation.
  - `injuries.py`, `trades.py`, `waivers.py`, `transactions.py`, `front_office.py` — roster movement.
  - `auction.py`, `currency.py`, `valuation.py` — economy.
  - `archetypes.py`, `scout.py`, `managers.py`, `development.py`, `youth.py`, `youth_sim.py` — player modeling and pipeline.
  - `playoffs.py`, `awards.py`, `season_archive.py`, `promotion.py`, `hof.py` — season lifecycle and Hall of Fame.
  - `engine_config.py` — runtime engine-tunables (presets, randomizer, saved environments) layered over `o27/config.py`.
  - `analytics/` — linear weights, xwOBA, base runs, run expectancy, Pythagorean.
  - `data/league_configs/` — `8teams.json` through `36teams.json` plus `56teams_tiered.json`.
  - `tests/` — archetype, linear-weights, RISP-pressure, trade, migration tests.
- `tests/` — top-level invariant suite (`make test-invariants`) that runs against a populated DB.
- `docs/` — methodology references and ~85 AARs documenting every system shipped, plus the [`user-guide.md`](docs/user-guide.md) (start here if you're new), [`project-trajectory.md`](docs/project-trajectory.md) (the narrated month-long arc + changelog), the [tuning guide for LLMs](docs/tuning-guide-for-llms.md) (generate Engine-Tunables blobs from a plain-English style), and the [five-inning blog post](docs/blog-o27-vs-five-inning-baseball.md).
- `Dockerfile`, `fly.toml`, `DEPLOY.md` — Fly.io deployment for `hybrid-baseball.fly.dev`.
- `scripts/`, `pnpm-workspace.yaml` — peripheral TypeScript workspace (codegen, design mockups). Independent of the Python sim.

## Running It

Requires Python 3.11+ (Docker image uses 3.12). Dependencies are declared in `pyproject.toml`.

```
pip install -e .
python o27v2/manage.py resetdb               # default --config 30teams
python o27v2/manage.py sim 2430              # full 30-team, 162-game season
python o27v2/manage.py runserver             # web app on $PORT (default 5001)
```

Then browse to `http://localhost:5001` to explore the stats.

Useful one-offs:

```
python o27v2/manage.py configs               # list available league configs
python o27v2/manage.py initdb --config 16teams
python o27v2/manage.py tune 200 --config 12teams   # calibration run + targets report
python o27v2/manage.py backfill_arc          # replay played games via stored seeds
python o27v2/manage.py backfill_salaries     # recompute every player's guilder salary
python o27v2/manage.py smoke                 # 10-seed engine smoke test
make test-invariants                         # stat-invariant suite against o27v2.db

# Almanac (Fangraphs-style stats explorer):
# Live: served by the o27v2 web app at /almanac — linked from the topbar.
# Data is read from o27v2/o27v2.db with mtime-keyed caching, so it always
# reflects the latest sim without rebuilding anything.
#
# Standalone export (snapshots / offline preview):
make almanac-build                                                  # writes ./site/
make almanac-serve                                                  # build + preview on :8765
python -m o27.almanac build --source season-bundle.json --out site/ # build from a JSON bundle
python -m o27.almanac ingest --source <path>                        # validate / inspect a source
```

Deployment to Fly.io (`hybrid-baseball` app, `ams` region, `o27v2_data` volume mounted at `/data`) is documented in [`DEPLOY.md`](DEPLOY.md).

## Status

Active development, and moving fast — see [`docs/project-trajectory.md`](docs/project-trajectory.md) for the month-long arc and changelog, and [`docs/user-guide.md`](docs/user-guide.md) if you're arriving cold. Engine, stats methodology, web UI, economy, trades, playoffs, and the youth pipeline are functional and producing complete simulated seasons. New systems land continuously; the most recent run added a nautical pitching-crew model, a college tier (64 NCAA-inspired programs feeding the pros), the Gazette (an LLM-ready news desk), an LLM tuning guide with softball-derived scoring presets, randomized weather and location-based start times, and revived double/triple plays — on top of the late-May Power Play (the first optional, per-league rule), performance streaks, the Zaryanovia nation with its Zora currency and a Pro World Cup, career leaderboards, a WCAG-AA light/dark UI, and a runtime engine-tunables dashboard. The pitch repertoire system, ballpark geometry, and weather model all continue to evolve.

The sim is not a complete game product. There's no manager-mode play, no human-driven GM workflow. It's a data exploration tool for browsing what the rules produce, with views designed to surface stats and archetypes for human reading or LLM ingestion.

## Why O27 Exists

The original idea came from wondering what would happen if baseball borrowed cricket's T20 structure — not by shortening the game (5-inning baseball is just bad baseball — see the blog post under `docs/`), but by changing the structure of an inning to create the same kind of strategic compression T20 brought to cricket. The stay mechanic borrowed from pesäpallo handles the second question that opens up once you do: with one continuous half-inning, what tactical lever does the batter still have over the outcome of an at-bat?

The O27 simulation exists to test whether that combination produces a sport worth caring about. Months of iteration suggest it does. The rules produce baseball that resembles itself in many respects but plays differently in ways that feel native to the sport rather than imposed on it. Lineup cycling matters more. Pitcher fatigue matters more. Manager decisions matter more. The kind of player who's marginalized in modern MLB — the contact specialist, the workhorse, the junkballer, the knuckleballer — finds real value here.

Whether it ever becomes a real game played by real humans is a separate question. As a thought experiment with working math behind it, it's been instructive enough to be worth shipping.

## License

Parachute Commons License
