# AAR: a start screen, and saves a player can find

## What was asked

The owner could not reset or delete a league in the desktop game, could only
find the league-setup list through History, and pointed out that the game had
no first screen at all: it opened straight into a league the launcher had
built without asking. The brief was a real start screen in the manner of
Baseball Mogul and older baseball games, with a list of setups to pick from,
baseball art behind it, and a way to delete a save and start again.

## What already existed

More than the report suggested, which shaped the work. `o27v2/saves.py`
already keeps one SQLite file per league with a registry and an active
pointer; `/saves` already activates, renames, deletes, exports and imports;
`/new-league` already builds from a preset or a custom form. All of it sat
under More → Settings, and nothing showed at launch. The gap was a front door
and one rule (the last save could not be deleted), not a save system.

## Research

Done before the design, from manuals and screenshots rather than memory:
Out of the Park's Help Wiki and Steam shots, Baseball Mogul's help files and
trailer frames, and a sweep of older titles (Earl Weaver, Tony La Russa,
Front Page Sports, MicroLeague, Diamond Mind, Action PC, High Heat,
Championship Manager). What recurs: one picture behind the menu; the name
large; a short list led by Continue, which names the save; presets as a list
with a line of description each; a load list with a detail side and the
destructive action set apart and confirmed.

## What changed

- **`/start`** (`templates/start.html`, styles at the end of `si.css`). A
  standalone page outside the league shell. Left: the name and a four-row
  menu (Continue, New game, Load game, Load from a file). Right: one dark
  glass panel for the open row, a list beside the picked row's facts and its
  main button. Pictures live in `static/si/start/`; `?art=<name>` previews
  one. A second picture shows while a league is being built.
- **`POST /start/new`** makes a new save from one setup in the list, a name
  and a seed. With seasons of history above zero it hands an empty new save
  to the existing history builder and lands on Seasons, which shows progress.
- **No game loaded is now a real state.** `_no_active_save()` is true on a
  first desktop launch and after the last save is deleted. A `before_request`
  guard sends every league page to `/start` (API calls get a 409) so nothing
  reads, or silently creates, a database inside the app's own folder. The two
  context processors that read the league go quiet in that state.
- **The last save can be deleted** (`saves.delete_save`), and the Saves page
  no longer disables its Delete button. `test_saves.py` was updated to the
  new rule.
- **`saves.save_summary`** reads a save's date, progress, best record and
  size straight from its own file, read-only, so listing saves never switches
  the active one.
- **Save actions return where they were started.** The existing activate,
  rename, delete and import routes honour `next=start`.
- **Top bar**: the loaded game's name sits beside the wordmark and leads to
  the start screen; More gains Main menu.
- **Desktop launcher**: no league is built at launch. The window opens on
  `/start`. The CI smoke test now starts a game through `/start/new` and then
  fetches league pages, which is the path a new player takes.
- **Brand faces**: `--si-brand-font` is PP Valve Extrabold Italic (the name,
  in the top bar too, and the start screen's headings); `--si-menu-font` is
  Raizent (the lines under them). Tables and pages keep `--si-font`. The
  owner chose the face from a sheet of seventeen candidates drawn from the
  three game repos and two uploads.
- **The mark is a fastball.** The owner supplied "Fastball" by Nur Achmadi
  Yusuf (Noun Project) to replace the S. It is `_APP_ICON_SVG` (tab icon,
  start screen, top bar) and the source of `desktop/icon.ico` and
  `icon.icns`. The artist is credited in a Credits panel on the start screen
  and on the Help page, not on the mark. Its lines are thin at 16 pixels.

## Decisions the owner made along the way

Recorded in `docs/ui-decisions.md`: dark glass over the art instead of the
app's white panel; panels that fill the window; the tagline "Baseball On
Another Level". A different component library was discussed and not adopted.

## Validation

From source, with an empty saves folder, in a real browser at 1440, 1280,
1024 and 390 wide: first launch shows the start screen and every other
address redirects to it; new games from four setups build in 8 to 14 seconds
and play; a game with one season of history builds and lands on Seasons;
rename, save to a file, load from a file, play, and deleting every save in
turn all work, the last delete returning to the first-launch state with no
stray database created. The desktop launcher was run the same way from an
empty data folder. `o27v2/tests/test_saves.py` passes.

**Not verified:** the Windows and Mac builds and the native window; the rest
of the o27v2 suite was not run. One traceback appears in the log during a
history build on a league with no auction (`no such table: auction_results`
in `_snapshot_auction_results`); it is caught, predates this work and was
left alone.

## Not done

- The Build League History form still sits on Seasons. New game's "Seasons
  of history" is the new way in; the old form replaces the loaded league and
  was left for that use.
- Custom leagues still use the `/new-league` form, linked from New game.
- The manifest's theme and background colours are still the old navy and
  cream.

## Addendum: pictures during a sim

The owner asked for the pictures to be used while the game sims, so more of
them are seen and a long sim is not a stare at a small progress label. A sim
still running after 1.2 seconds now takes the whole window (`#sim-stage` in
`base.html`, styles at the end of `si.css`): a ballpark picture, what is
being simmed, the date reached against the target, and a bar. A new picture
fades in when a chunk of work returns and six seconds have passed. Sim day
usually finishes before the stage would show. The start screen now shows one
of the eight ballpark pictures at random.

Checked in a real browser with a month sim on a 30 team league: the stage
appeared, the date and bar moved with each chunk, and the page reloaded at
the end. Not checked: an error mid-sim with the stage up, beyond reading the
code path that hides it.

