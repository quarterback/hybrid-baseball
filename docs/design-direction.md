# Super Innings: design direction for the UI rebuild

This document tells the agent building the Super Innings interface what the app should look and feel like, which real games it learns from, and what each screen must do. It sits above the design system (tokens, type, grid, icons, the shadcn adaptation) and below nothing: where it conflicts with an existing template, the template is wrong.

Read in this order before writing any screen:

1. This document.
2. The Super Innings design system README and `tokens.json` (the Design System artifact titled "Super Innings"). Every color, size, font and span comes from there. Do not invent values.
3. `attached_assets/Pasted-The-current-Flask-Jinja-interface-is-wrong…` and `…Task-33…` in the repo: the original brief for an OOTP style operational shell with a persistent sim bar and a sidebar. This document extends it; it does not replace it.
4. `docs/user-guide.md` for what every screen holds today.
5. The screenshots in `docs/reference/`: Front Page Sports Baseball Pro '96 and '98 (in game screen, exhibition play, game in progress, lineup, team schedule, team statistics, association data, help contents) and Front Page Sports Football Pro (play calling, league play). They are the primary visual reference. Study them before the first screen and go back to them before each new one.

Install the shadcn skill in the sandbox (`pnpm dlx skills add shadcn/ui` where `components.json` lives) so every component is looked up and composed from the library.

## What this app is

A baseball variant simulator you watch and read. You create a league, advance time, and study what the engine produced. Nothing is managed. There is no field view, no 3D, no play animation, because O27 is not baseball and a picture of a diamond would lie about it.

So the game is made of two things only: time passing, and records of what happened. Every screen is one or the other. The interface has to make advancing time feel like a turn in a game, and make reading the records feel like reading a sport.

## The governing idea: a day is a turn

Hundred Days measures a year in twenty turns, five per season, and every action is a card placed on a board with its cost visible. Turn based RPGs end a turn with one button and then show you what happened before control returns. Super Innings works the same way:

- A day is a turn. The play control is the end turn button. It is always on screen, in the sim bar, and it is the only primary button in the app.
- Playing a day produces a results sequence. Finals arrive in the ledger one at a time, a few hundred milliseconds apart, newest at the top, with the sound the audio system already makes for a final if the player has sound on. Standings rows reorder in place. Then control returns. This sequence is the one piece of motion the app has to get right; everything else is secondary.
- Time stops at events that deserve a screen: Opening Day, the All-Star break, the trade deadline, the end of the regular season, each playoff round, awards, the new season. Football Manager holds time until an item in your inbox is actioned; Super Innings does not need action, but it does need a stop. Each stop is a full screen with a title in `display-lg`, what happened, and one button to continue. The play menu lists these stops as destinations: Play today, Play a week, Play to the All-Star break, Play to the end of the season.
- The calendar is a visible object. The schedule screen is the season as a strip of days, played days filled, today marked, stops marked. Hundred Days shows the whole year on a board; this is the baseball equivalent.

## Front Page Sports, screen by screen

The nine screenshots in `docs/reference/` set the structure. These are the rules drawn from them.

**Every screen names itself.** FPS puts a condensed caps title at the top left of every screen that says what it is and whose it is (TEAM SCHEDULE - ATLANTA), a menu bar of verbs under it, and a context line (Atlanta (0-0), NL Eastern, Season data). Here: every screen opens with its title in `display-md` and its subject (Standings; Twins 4-1; League office). The sidebar is the menu bar's replacement. The date lives in the sim bar and appears nowhere else on the screen, and a heading is the only text above its content: no small label above it, no caption beneath it.

**Everything fits one screen.** FPS ran at 640 by 480 and nothing scrolled but the panel. A screen is a fixed object; the data moves inside it. At desktop width every screen in this app fits the window without a page scroll. Tables and logs scroll inside their own panel with the first column and the header pinned. The phone is the one exception and it scrolls one column.

**The status bar is an inspector.** FPS's bottom bar shows the date on the left and the day's event on the right (Sunday, March 31, 1996 · 1996 MLBPA Opening Day), and on the lineup screen the same bar shows the line of whatever player is under the cursor (CF Kenny Lofton 65 40 90). Here: a 28px bar at the bottom of the desktop shell, on `bg-100`, `stat-sm` type. Left: the next stop in the calendar (All-Star break in 3 days) and the trade deadline. Right: the inspector. Hover any player name anywhere in the app and his headline line appears there (CF Karl Robinette · MIN · .500 · 132 OPS+ · 1 HR). Hover a team and its record and streak appear. Hover a game and its line score appears. Nothing opens, nothing moves; you read the bar. On the phone there is no bar; a tap opens the thing.

**The scoreboard is an object.** FPS draws the line score as a green board with lit figures, balls, strikes and outs. O27 has no innings, so its board shows each side's runs, hits, errors, outs used of 27, and the chase figure (runs per 3 outs needed). On the game page the ScoreBoard component is a dark panel on `bg-100` with figures in `score` and the lit values in `accent`; it is the one place figures glow. In watch mode it updates live.

**The game log is the broadcast.** FPS's Game Updates window is a scrolling text log: who is batting, what happened, inning breaks marked with asterisks, who is due up. O27's play by play is the same thing and already exists as text. On the game page it is a panel beside the box score (GameLog component), `body-sm`, out boundaries marked (· · · Out 9 · · ·), stays, jokers, walk backs and declared seconds marked with their word. The field view FPS put next to it does not exist here; the arc stands where the field stood.

**Play or Watch.** FPS's game in progress dialog offers Play/Watch and Simulate. Those are the two verbs of this app. Play today runs the day and shows the results. Watch runs one game with the log streaming line by line at a reading pace, the scoreboard and the arc updating, the audio call playing if sound is on, and a speed control (1x, 2x, skip to end). Watch is reached from a scheduled game in the ledger and from the play menu (Watch a game today). It is the one screen where time passes visibly.

**The schedule is a calendar.** FPS's team schedule is a month grid: home games green, away games gray, open dates blue, the opponent's abbreviation in each cell, a box score icon on played days. Here: the Schedule screen is a month grid at desktop width, cells colored by home (`bg-300`), away (`bg-200`) and off (`bg-000`), today outlined in `accent`, stops marked with their icon, the opponent in `mark` and the result in `stat-sm` once played. Previous and next month in the title row. The team page's Schedule tab is the same grid for one team. On the phone the month is a strip of days.

**The league screen is one list with instructions on it.** FPS Football's League Play screen has a date box, the week as its unit, each game as visiting team at home team with both records, a per game choice of Play, Sim or Fast, and a sentence telling you what to do. Here the day is the unit and the ledger is the list. Per game controls are Watch and Box; a tooltip on each says what it does, and the screen carries no instruction sentence.

**Groups inside lists.** FPS's position player and pitcher lists carry group headers in the list itself (CURRENTLY PLAYING, STARTING PITCHERS, LONG RELIEVERS). Here a pitching staff lists by crew role with a small sentence case heading between groups (Helms, First change, Second change, Bosun, Skidder, Anchor, Pilot), and a roster lists by position group.

**Mirrored settings.** FPS's exhibition screen puts the two sides' options in two columns of checkboxes with the labels between them. League office settings that have a per side or per league value use that layout: labels in the middle, one column per side.

**The association on one screen.** FPS Baseball Pro '98's Association Data screen shows a whole league structure at once: the association's name and type at the top, one column per league with its name, abbreviation and division names as fields, the league wide rules as a single row of checkboxes (injuries, fatigue, base stealing, fielding errors), and the championship trophy named at the bottom. Here the League office's league screen does the same: name and config type at the top, a column per league with its divisions as named fields, the engine rules that are on or off as one row, the postseason format and the trophy's name at the bottom. The universe builder's sliders and style presets sit one level down, behind each league's column. One screen, no scroll.

**The sport's own words.** FPS calls its league an Association and names things its own way. O27 has its own words (Stay, Joker, Walk back, Declared seconds, Helms, Pilot, Outs used, Chase). The interface uses them everywhere, and where O27's word and baseball's differ, O27's wins. Every such word carries a glossary tooltip on first use per screen.

What is not taken from these screens: the bevelled Windows chrome, the floating windows, the dark skyline backgrounds, the pixel type, the green felt. The design system's Night theme and `accent` do the work the night sky and the yellow title band did.

## The shell: a front office

Front Page Sports Baseball and Out of the Park built their games as a fixed frame with places to go, and OOTP's own redesign history says the home screens stopped being HTML pages and became screens that feel like part of the game. That is the frame here.

- Sim bar across the top on every screen: league name and save on the left, the date and game count in the middle with previous and next, find and the play control on the right. `simbar-h` tall, on `bg-100`.
- Sidebar on the left at desktop width: Today, Standings, Schedule, Leaders, Players, Teams, then under League: History, Almanac, League office. Football Manager moved from a sidebar to a top bar in its latest version and grouped the core jobs together; this app keeps the sidebar because its places are few and fixed, and the top bar is already spoken for by time.
- The content area is the grid. Nothing floats over it. No modals for reading; a box score text export or a glossary opens as a sheet from the right.
- Status bar across the bottom on desktop: date and next stop on the left, the inspector on the right (see Front Page Sports, screen by screen).
- Status at a glance belongs in the shell, the way OOTP's in game screen carries hot and cold streak icons and pitcher tiredness in its header: the sidebar's Today item shows how many games are unplayed, Standings shows the division leader's abbreviation, and a stop that is coming (All-Star break in 3 days) sits under the date.

## The signature: the arc

The one graphic O27 has that baseball does not is the 27 out arc: one continuous band per side, cut into pitcher spells, with marks where runs scored and the unused outs of a chase left empty. It replaces the field.

- Full size on the game page under the line score.
- As a sparkline beside every result in the ledger, two thin bands, so a 27 to 10 game and a 3 to 1 game look different before you read the score.
- As a season strip on a team page: each game a short vertical pair, so a hot streak reads as a run of lit marks.
- On a pitcher's page: his spells over the season as arc segments, so the Helms and the Pilot look like what they are.

Persona 5's lesson is that an interface can carry a game's identity when one color and one shape appear everywhere, and its failure is that readability was sacrificed to get there. The arc is this app's shape, `accent` is its color, and neither is ever allowed to make a figure harder to read.

## Reading screens: the document

Papers Please stages everything on one fixed screen with three areas, a booth, a desk with stamps, and the queue, and makes documents physical things you handle. Its creator wrote that the mobile port dropped the desk and the drag and drop for a carousel and a rack because readability beat arrangeability on a phone. Both halves apply here.

- Each record is one document with a fixed layout, the same every time. A box score, a standings table, a player card, a team page. No per screen invention; the agent builds the document type once and the data fills it.
- The game page is the box score as a designed document: line score, arc, scoring, pressure on the chase, batting tables, pitching tables with crew roles. The wire style text version is an export in a sheet, in the `wire` style on `mono-ground`. It is not the page.
- Tables are the dense StatTable variant from the design system and nothing else. Right aligned tabular figures. Leaders in `accent`. Sticky header. Pinned first column when it scrolls.
- Phone: the same documents, one column, nothing arrangeable, the play control pinned at the bottom. A phone screen is a rack of documents at phone size.

## Screens

Each screen below names its reference and what it must contain. Spans are from the design system grid.

**Today.** The turn screen. Date in `display-xl` with previous and next. Results ledger (8 columns): games played today at the top with arc sparklines, then yesterday's finals, each a LedgerRow. Right column (4): division leaders table, six league leaders as big figures, the daily recap with a Write the recap control. The welcome box, the sponsored banner and the boot overlay are removed. Reference: Hundred Days for the day as a turn, OOTP for the league home.

**Game.** The document, in three regions that fit one screen at desktop width. Top: the ScoreBoard object (runs, hits, errors, outs used, chase) with team names in `display-lg` and the arc under it, both sides. Left (7 columns): batting tables for both sides, then pitching tables with crew roles as `ink-200` words after the name and W, L, F as badges; scoring events and the pressure bars under them. Right (5 columns): the GameLog panel, scrolling inside itself. Toolbar: previous and next game, Watch (replays the log from the start at reading pace), Scorecard, Text export (sheet), Listen to the call. Spray charts and the luck ledger live under a Detail tab in the right panel. Reference: the FPS in game screen with the field removed.

**Watch.** The game page in live mode: the log streams a line at a time, the scoreboard and the arc update, batting lines fill in. A speed control (1x, 2x, skip) sits in the toolbar in place of Watch. Reached from a scheduled game's Watch control or from the play menu. Reference: FPS Play/Watch.

**Standings.** One StatTable per division, divisions in a two column grid at `bp-xl`, with team color stripe, W, L, PCT, GB, L10, STRK, RS, RA, DIFF, PYTH and a LastFive strip. Playoff picture below in the same tables. No payroll column here; that is League office.

**Schedule.** A month calendar grid (see Front Page Sports, screen by screen), previous and next month in the title row, the selected day's games as a ledger beneath or beside it depending on width. Clicking a cell selects the day. On the phone, a strip of days. Reference: the FPS team schedule and Hundred Days' year board.

**Leaders.** Tabs by family (Batting, Pitching, Fielding, Value, Stays), each a set of StatTables in a three column grid, ten rows each, with a More link to the sortable browser. The current four columns of identical boxes go.

**Player.** Header: name in `display-lg`, position, team mark, bats and throws, age, born. A row of six headline figures in `score` with `label` under each. Tabs: Batting, Fielding, Splits, Ratings, Game log, Transactions. Each tab is one or two StatTables. A pitcher's header carries his crew role and his season arc.

**Team.** Header with the mark, name in `display-lg`, record in `score-lg`, division standing, the manager and his tendencies as five dot scales, the park with its dimensions in one line. Tabs: Roster (batting and pitching StatTables), Crew (the rotation page), Schedule (the team's season strip), Stats, History.

**League office.** Everything that creates or changes a league: the association screen (see Front Page Sports, screen by screen), new league, universe builder, engine settings, saves, Hall of Fame settings, playoff format. Forms use shadcn Field groups. This is the only part of the app with inputs, and it is one place.

**Stops.** Opening Day, All-Star break, trade deadline, end of regular season, each playoff round, awards, new season. One screen each: title, the thing that happened (the All-Star rosters, the bracket, the award winners) in the document style, one Continue button. The playoff bracket is a grid of LedgerRows joined by lines, built from grid cells.

**Almanac, History, Seasons.** The archive. Same tables, same type, with the season selector in the toolbar. The Almanac's separate stylesheet is retired and it reads the tokens.

## What is removed

The Bootstrap stylesheet, the 2,000 lines of overrides, the three type systems, the boot terminal, the sponsored banner, the welcome box, the emoji buttons, the card wrappers with red left borders, the six dropdown nav, the duplicate text plus HTML box score on one page, and the almanac's own palette. CapSpace keeps its own React bundle for now but takes the tokens for color and type in its next pass.

## What is not built

No field, no diamond, no 3D, no animated plays, no mascots, no illustrations of players. No cards or tiles as a layout device. No gradients. No dashboard of KPI boxes. No modal dialogs for reading.

## Done looks like

- The shell renders on desktop at 1440 and 1024, on a tablet at 768 and on a phone at 390 with the same tokens and no horizontal scroll.
- Playing a day runs the results sequence and lands on Today with the ledger filled and the standings reordered.
- A stop interrupts a multi day sim with its screen and a Continue control.
- Every table in the app is the StatTable variant; every figure is tabular; every control is sentence case and named for its action.
- The arc appears on the game page, beside every result, on team and pitcher pages.
- Every desktop screen fits the window at 1440 by 900 without a page scroll; tables and the game log scroll inside their panels.
- The status bar inspector shows a player's line on hover from any screen.
- Watch mode plays one game with the log, scoreboard and arc updating, and can be skipped to the end.
- Night and Day themes both pass contrast on every screen.
- Lighthouse accessibility on Today, Game, Standings and Player at 95 or above.
