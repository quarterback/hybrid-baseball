# AAR: the waiting screen, the players' gender, and the auction message

Date: 2027-01-01

## What the owner reported

He built a new league from scratch and ran the pre-season auction.

1. Nothing on screen said the game was working. The old page just sat
   there, for the league build and for everything after it.
2. The home page said "Pre-season auction complete: 0 players sold across
   0 lots."
3. He had asked for a women's league. Every first name was a man's.

## What was wrong

**The waiting screen existed for the Sim buttons only.** Building a league
is a form. Running the auction, the off-season, roster cuts and the rest
are buttons that ask the server and wait. None of them showed anything.

**The auction had run fine. The message was reading the wrong field.** The
auction's report carries `n_sold` and `log`. The message read `results`,
which was never there, so it said 0 and 0 after every auction ever run at
league creation.

**The Female choice was dropped for every ready-made setup.** The custom
league form puts the gender into the config it builds. A ready-made setup
is loaded by its id, and the form's choice was never passed along, though
the form says it applies to both. The start screen had no such choice at
all. Youth players were named male outright, whatever the league.

## What changed

- **A waiting screen for all of it** (`base.html`). When a form is sent, or
  a button asks the server for something, and no answer has come in a
  moment, the window shows a ballpark picture, says what is happening
  (Building the league, Running the auction, Moving the season on), and
  keeps changing pictures until the answer is on screen. It covers the
  window, so nothing can be clicked under it. The Sim buttons keep their
  own screen with the date and the bar.
- **The auction message** reads the right fields.
- **The save remembers its players' gender** (`league_gender` in
  `sim_meta`). A new game form records it before the league is seeded, the
  seeder uses it over the setup's own, youth players and renamed players
  follow it, and a league that is wiped and rebuilt keeps it.
- **The start screen asks**: Men, Women, or Men and women.

## How it was checked

In a scratch copy of the game, in a browser:

- A 30 team league with Female and the auction on took 41 seconds to build.
  The server's log shows the waiting screen asking for a new picture every
  seven seconds the whole way through.
- It opened on "Pre-season auction complete: 481 players sold across 1350
  lots."
- The first fourteen players by name: A-ra, Abby, Abigail, Abigail,
  Adeline, Adria, Adrian, Adriana (six of them), Adèle.
- Re-run Auction put up the waiting screen reading "Running the auction",
  it covered the window, and it was gone when the auction finished 36
  seconds later.

## Not checked

- No test suite was run, as the owner asked earlier in this session.
- A picture of the waiting screen during the league build could not be
  taken: the test browser will not take one while a form is being sent.
  The log and the auction picture stand in for it.
- The start screen's new Players choice was not played through, and
  neither was a game with seasons of history.
- Youth players in a women's league were not generated and looked at.
- The desktop window itself.

## Left

- A league already built with the wrong names keeps them. It needs a new
  game, or a tool to rename its players, which was not asked for.
- A form that answers with a file would leave the waiting screen up.
  Escape takes it down. No such form was found.
