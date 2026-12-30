# Compact baseball sim interfaces, 1984 to 1998: what they did and what Super Innings takes from them

This is the research pass behind the Super Innings interface. It covers the text and menu based baseball simulations of the Apple II, Commodore 64, DOS and early Windows era, the ones that had to put a whole game or a whole league on an 80 by 25 character screen or a 640 by 480 window, and sets out the devices they used to stay compact while carrying a lot of information. Sources are period manuals, Computer Gaming World reviews, the SABR Baseball Gaming retro reviews by a single long running reviewer, the Diamond Mind programmer interview, and the ten Front Page Sports screenshots in `docs/reference/`.

## The constraint that made them good

Every one of these programs ran inside a hard box: 80 columns by 25 rows of text, or 320 by 200 pixels in four colors, or 640 by 480 in sixteen. Strat-O-Matic Computer Baseball shipped for CGA and plain text mode. Earl Weaver Baseball had a command line switch to load CGA graphics. Full Count Baseball's reviewer mentions swapping floppies between the team disk and the game disk. There was no scrolling page, no modal stack, no room for decoration, and most input was a single key. The designers had to decide what a screen was for and give every region one job. That discipline is the thing to recover. The pixels are not.

## The games, one at a time

### Full Count Baseball, Lance Haffner Games, 1984 and 1987

An all text simulation. Computer Gaming World's 1985 review describes the game screen in thirds: the upper third an inning by inning line score, the center third a diamond with the names of the pitcher, baserunners, batter and on deck hitter, and the bottom third the play choices, which then give way to a text description of the play as it unfolds, with a pause between sentences that the reviewer said created tension. The SABR reviewer describes version 1's middle section as the batter's last name, handedness, average and home runs, the pitcher's last name, throwing hand, won loss record and ERA, with the inning, outs and infield position under the pitcher and the baserunners under both. The box score ran five screens: line score, each team's batting, each team's pitching. Version 6 (1994) moved the scoreboard to the bottom center, the batter and pitcher lines to the lower right, the menus to the lower left, and put fielder names and ratings around a diamond, with the play by play in the middle of the screen.

What it did: a player is one line. Name, hand, two figures. The on deck hitter is always visible. Strategy and narrative share one region, so the screen never grows.

### MicroLeague Baseball, 1984, and II through IV

The 1984 manual describes a game driven by single keys at an OFFENSE or DEFENSE prompt, with B bringing up the box score at any point and P printing it. The box score was the product: a separate Box Score and Stats Compiler disk saved every game's results and compiled statistics. The SABR review of II through IV describes the scoreboard centered at the top of the display, play result text at the bottom while a play is in progress, and clicking the scoreboard to open options including the current box score. The box score is described as a concise newspaper style display that fits on screen with arrows to scroll for more, batting lines for both teams in the top half, and the line score, errors, double plays, left on base, extra base hits, baserunning and pitching in the bottom half, with umpires, time and attendance. Quick play ran a day, a week or a season with one click. The reviewer faulted the absence of league leaders: you had to tab through each team's statistics.

What it did: the scoreboard is a control, the way into the box score. The box score is a fixed newspaper document with a top half and a bottom half. A day, a week or a season is one click.

### Earl Weaver Baseball, Electronic Arts, 1987

The fan FAQ describes the main menu as three columns. Left and center are the visiting and home teams: control device, manager (You manage, Play and manage, Earl manages), level, pitches per at bat, league play. The right column holds Ground rules (park, DH, regulation or arcade, injuries) and Things to do (Play ball, Practice, General Manager, Look at park, Display stats, Continue game, Commissioner), each with a function key. In the game the screen is split, field on the left and batter versus pitcher on the right, and the space bar opens a two column menu of offense verbs (Bunt, Hit and run, Run and hit, Take, Leadoff, steals, Squeeze) and defense verbs (Guard, Hold, infield and outfield shift and depth, Pitch around, Pitch out, Charge first and third). The lineup screens run in sequence: visiting starter, home starter, visiting lineup, home lineup, then a lineup menu for positions, order and bullpen. Menu navigation was w, a, x, d and Enter.

What it did: the whole configuration of a game on one screen in three columns, every action a function key, and all in game decisions as two columns of verbs that appear on demand and hide.

### Pursue the Pennant and Diamond Mind Baseball, 1987 onward

MobyGames classes the 1987 game as text based with a spreadsheet perspective, flip screen, turn based, menu structures. The SABR review describes the DOS screen as eight regions: upper left, two boxes with the batting team's lineup and the current batter's stats; mid left, the play selection area for offense and defense, which then shows the play by play; upper right, a small rectangle for bullpen activity; middle right, a large box with the defensive alignment and each fielder's ratings; and a bottom strip with the strategy choices during play, the scoreboard, and balls, strikes and outs. White on blue by default, changeable in setup. The Windows version kept the theme: scoreboard, play results and a field diagram in the center, a left column toggling between the two lineups and reserves, batter and pitcher stat cards on the right, and under the menu bar a switch between Main, Boxscore, Scoresheet and Game Log. Font size and section colors were customizable. Tom Tippett says in the interview that the DOS versions had no graphics, animation or sound because the team prioritized realism and statistical accuracy, and that text commentary was faster for avid fans than listening to audio. Pitch by pitch mode reports every pitch and lets the manager change tactics; batter by batter mode simulates silently until the plate appearance ends or the situation changes. Version 12 has twenty report types and nearly a hundred standard reports, customizable and savable, with tabs for primary, secondary, analytical, versus handedness and start or relief, and can generate a league website.

What it did: eight fixed regions, each with a permanent job. Two speeds of watching. Reports as a system with scope and tabs rather than a page of boxes.

### Strat-O-Matic Computer Baseball, 1986 and the 1990s versions

CGA or text mode, keyboard only, printer supported. Computer Gaming World said those with no interest in graphics who simply want a satisfying statistical simulation might find version 3.0 the best baseball program of all. Later players describe an interface only a programmer could love, and one that still looks like Windows 95, while they keep using it for the accuracy and the admin functions.

What it did: proved the audience will accept a plain interface for accurate output, and showed where plain becomes a cost, in setup and navigation.

### APBA Baseball for Windows, Miller Associates, 1993

Built around continuous audio play by play from Ernie Harwell, with a text box that can show the same commentary slightly ahead of the audio. The SABR review describes the scoreboard near the top, movable along with the defensive player names, a lineup display that toggles on and off, fielders listed by last name with a fielding rating and arm rating, runners with a speed rating, the batter with a platoon rating, the current batter's and pitcher's accumulated stats along the bottom, the play by play text box in the lower center, and the offense and defense buttons in the lower right, where a dynamic panel appears during a play to choose a base. Two box score formats, newspaper and extended, both showing fatigue, starters' Game Scores, batters faced and inherited runners, with substitutions as indented entries. Statmaster produces standings, leader boards and team and individual stats as standard or custom reports at organization, league, division or team level, printable or exported to HTML.

What it did: ratings sit on the names. The box score comes in two depths. The report system has scope. The commentary is the broadcast, with the text a beat ahead of the voice.

### HardBall III, Accolade, 1992

VGA, action first, with a league mode. The SABR reviewer found no option to view box scores or league leaders after games; only standings, with individual stats reachable by editing rosters and clicking players. HardBall 4 added leaders.

What it did: a warning. Accurate accumulation with no way to read it is a sim with no reading screen.

### Tony La Russa Baseball 3, Stormfront, 1995

GameSpot praised piles of statistics and options; a period reviewer called the interface menu hell, rivaling FPS Baseball. The end of a game led to several screens in sequence to review the results. Head to head pitcher versus batter stats were a first.

What it did: a warning about depth. Information held in menu chains and sequential screens costs more than it gives.

### Front Page Sports Baseball Pro '96 and '98, Dynamix, 1996 and 1997

From the screenshots in `docs/reference/`: every screen names itself in a condensed caps title at top left with its subject; a menu bar of verbs (Main, Association, Team, Do, Show, Help); a context line; a panel; and a status bar with the date on the left and the day's event on the right, which on the lineup screen doubles as an inspector showing the line of the player under the cursor. The in game screen is five windows: a green scoreboard with lit figures and balls, strikes and outs; the field; a pitch selection window; a scrolling Game Updates text log with inning breaks marked and due up lists; and an info panel with pitcher and batter ratings as numbers. The team schedule is a month grid with home, away and off days colored and a box score icon on played days. The team statistics screen is a dense table with a sub tab for opponents. The association screen holds a whole league structure at once: name and type, a column per league with abbreviation and division names, league wide checkboxes for injuries, fatigue, base stealing and fielding errors, and a named championship trophy. Everything fits 640 by 480 without a page scroll.

What it did: a self naming screen, a persistent status bar, a scoreboard object, a text log beside the action, a calendar for the schedule, and a league on one screen.

### Baseball Mogul, Infinite Monkey Systems, 1997

MobyGames describes an interface of typical Windows menus to reach the screens, with the simulation length chosen (a day, the season, or to a date). GameSpot praised it for using the Windows library of controls instead of an interface full of glitz and short on functionality, and noted that nearly anywhere you see a player's name you can bring up his stats page. A 2014 review still rated the gameplay 4.5 stars and the interface lower, citing a 1990s look and color scheme.

What it did: standard controls, a name is always a link, the simulation length is a choice on the play control. And a warning that standard controls with no type or color system date fast.

## The devices, and their modern form

Each device below is drawn from the games above. The right column is how it lands in Super Innings, on the design system and the Front Page Sports structure already in the direction document.

1. **Fixed regions with permanent jobs.** Full Count's thirds, Diamond Mind's eight regions, FPS's five windows. A region's content changes; its position and purpose never do. In Super Innings: every screen is a CSS grid with named areas at a fixed viewport, panels scroll inside themselves, and a region keeps its place from screen to screen. The game log is always right, the scoreboard always top.

2. **The scoreboard is an object and a control.** MicroLeague's scoreboard opened the box score when clicked; APBA's was movable; FPS lit its figures. In Super Innings: the ScoreBoard component is the way into the box score from any ledger row, and on the game page it is the header.

3. **Narrative in a strip, paced.** Full Count printed each play as text with a pause that created tension; Diamond Mind had pitch by pitch and batter by batter speeds; APBA's text ran a beat ahead of the voice. In Super Innings: the game log is a text strip in the game page's right region; Watch mode plays it at a reading pace with 1x, 2x and skip; the audio call, where generated, runs with the text slightly ahead.

4. **A player is one line.** Full Count's batter line: name, hand, average, home runs. The pitcher: name, hand, record, ERA. APBA put ratings on the fielders' names. In Super Innings: the inspector line in the status bar (position, name, team, three or four figures), the roster rows, and the crew list with role and fatigue all follow this. Nothing about a player needs a card to be read.

5. **Verbs in two columns, one key each.** Earl Weaver's offense and defense menus and function keys; MicroLeague's single key prompts. Super Innings has no in game decisions, so the verbs are navigation and time: Play today, Play a week, Watch, Box, previous and next day. Each gets a key (Space to play today, W to watch, B for box, bracket keys for days, slash to find, ? for the key list), shown in tooltips, the way the Viperball stats site already does.

6. **The whole league on one screen.** Earl Weaver's three column main menu; FPS's association screen. In Super Innings: the League office association tab, already drawn on the canvas.

7. **The box score in two depths.** MicroLeague's newspaper box with a top half and a bottom half; APBA's newspaper and extended formats; Diamond Mind's box, scoresheet and game log as three views under one switch. In Super Innings: the game page is the newspaper depth; the Detail tab in the log region is the extended depth (spray, luck ledger, defensive log); the text export in a sheet is the scoresheet.

8. **Reports are a system.** Diamond Mind's twenty report types with tabs by scope; APBA's Statmaster at organization, league, division and team level with custom reports and HTML export; MicroLeague faulted for having none; HardBall III faulted for no leaders. In Super Innings: Leaders is one report screen with a scope control (league, division, team), a family control (batting, pitching, fielding, value, stays), saved views, and export, with the Almanac as the HTML output. It replaces the current four pages of identical boxes.

9. **Time is a choice on the play control.** MicroLeague's day, week or season; Baseball Mogul's day, season or to a date; Earl Weaver's game speed key. In Super Innings: the play menu's stops (today, a week, the All-Star break, the end of the season) and Watch's speeds.

10. **A status strip that never leaves.** Diamond Mind's bottom strip with the scoreboard, balls, strikes and outs; FPS's status bar with the date and the day's event, doubling as an inspector. In Super Innings: the 28px status bar with the next stop on the left and the inspector on the right.

11. **Settings for density and color belong to the reader.** Diamond Mind let you set font size and the color of each section; APBA let you move the scoreboard. In Super Innings: Night and Day themes, and a density choice (comfortable, dense) in League office that changes row height and type size through the tokens.

12. **Text first, standard controls, nothing decorative.** Tippett's no graphics, no animation, no sound; Baseball Mogul's Windows controls over glitz; Computer Gaming World on Strat. In Super Innings: shadcn controls as installed, the design system's two type families, one accent, and no element that exists for looks.

## Where they went wrong, so the rebuild does not

- Menu chains. Tony La Russa 3 and FPS were called menu hell; the La Russa post game ran several screens in sequence. Rule: any record is at most two steps from Today. Reading never happens in a sequence of screens.
- Missing reading screens. MicroLeague had no leaders; HardBall III had no box scores or leaders after the fact. Rule: everything the engine records has a screen, and Leaders is a first class report.
- Setup walls. Strat's copy protection and configuration; Full Count's disk swapping. Rule: a fresh league is one screen and one button, as it already is on first launch.
- Plain that dates. Baseball Mogul's standard controls were right in 1997 and read as 1990s by 2014 because nothing governed type and color. Rule: the design system governs both, so standard controls stay current.
- Narrow strategy menus, which is a gameplay note rather than an interface one, and does not apply, since Super Innings has no in game decisions.

## What changes in the current canvas and direction document

- The game page's log region gets the three view switch from Diamond Mind: Log, Scoresheet (the text export, inline rather than in a sheet), Detail.
- Keyboard accelerators are added to the direction document and shown in tooltips on the sim bar and the ledger.
- Leaders is redrawn as one report screen with scope, family and saved views, in place of a tabbed set of boxes.
- A density setting joins the theme setting in League office.
- Watch mode's speed control gets Diamond Mind's two modes by name: pitch by pitch and batter by batter, plus skip.
- The scoreboard on every ledger row opens the box score, so the Box link is the row itself.
