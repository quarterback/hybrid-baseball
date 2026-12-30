# After action record: Basecoat in place of Bootstrap, every template rewritten

Date: December 30, 2026
Branch: `ui/basecoat`, built on `ui/stats-league-betting`
Scope: `o27v2/web/` and `o27/gazette/templates/gazette.html`.

## What was asked for
Add Basecoat as the original direction called for, rewrite the class names on every page that needed it in place of the override layer used in slices 1 to 4, and rebuild the Player page to the same rules as Team and Game.

## What changed
- **Bootstrap removed.** Its stylesheet and script are deleted, along with the Archivo and Oswald fonts and the 1,100 line inline stylesheet in `base.html`.
- **Basecoat added.** `o27v2/web/ui/` holds a small build (Tailwind 4 and Basecoat 1.5.2) that writes `static/si/app.css`. Basecoat's script is vendored at `static/vendor/basecoat/all.min.js`. Basecoat's variables are set to the app's palette, radius and PP Neue Montreal.
- **67 templates rewritten.** Buttons, fields, selects, labels, badges, tables and alerts use Basecoat classes with `data-variant` and `data-size`. Bootstrap's grid and spacing classes became Tailwind utilities on a 12 column grid. The old `panel`, `dense`, `panel-title`, `dense-table`, `num`, `filter-bar`, `stat-tile` and related classes became the app's own `si-` classes.
- **Menus and tabs.** The More menu and the sim menu are Basecoat dropdown menus. The tab sets on Player, College postseason and Postseason stats are Basecoat tabs.
- **Override layer removed.** The block in `si.css` that restyled old markup is gone, because the markup no longer uses those classes.
- **Player page.** A title row with the player's facts as labeled fields, a row of links to his other pages, and the reports as tabs.
- **Page titles.** The first heading on 54 pages is now an `h1` at the page title size.
- **Long pages.** Analysis, Distributions, Streaks and records and the Glossary show one group at a time with a list at the left, as Leaders and Engine settings do.
- **New universe page.** It loaded Tailwind from a CDN at run time. It now uses the compiled stylesheet, so the desktop app needs no network for it.

## How the rewrite was done
A script mapped each class inside every `class` attribute and added the Basecoat attributes to buttons and badges. Six template expressions that used a variable named `col` were changed by mistake and were restored by hand. Conditional button classes on Leaders, Player tables and Youth were converted by hand to conditional `data-variant` values.

## Judgment calls
- Bootstrap's `card` became a plain block, because Basecoat's card draws a box around its content.
- Primary buttons are mauve. Buttons that were yellow, grey or outlined in the old look are outline buttons. Delete buttons use the destructive variant.
- `app.css` is committed in compiled form so the app runs with no build step. It needs a rebuild only when a template starts using a utility class that none used before. `CLAUDE.md` gives the command.
- Four Bootstrap icon glyphs are still served from `bootstrap-icons.css`.

## Smoke checks
- 53 addresses requested from the running app returned 200 with no server errors.
- 45 pages measured at 1440px: none scrolls sideways and none reports a script error.
- Rendered at 1440, 1024 and 390px: Home, Standings, Results, Game, Team, Player, Players and Leaders. No sideways scrolling.
- In a browser: the More menu and sim menu open at desktop, tablet and phone widths, Player tabs switch, a table sorts, the bet slip opens, and Sim day moves the date from April 5 to April 6. The save was restored afterward.
- No test suite was run.

## Known gaps
- New league and New universe keep their own page specific styles, including boxed option cards.
- The play log and scorecard pages are long by nature and were left as they are.

## Follow up: play log and scorecard
- **Play log** (`pbp.html`, `_parse_pbp()` in `app.py`): the stored text is parsed into one table per half, with a row for each plate appearance: outs and runners when it began, the batter, the pitch sequence as letters, and what happened. A switch moves between the halves and the stored text. The table scrolls inside the page under its header row. The page went from 10,016px tall to 934px at 1440px wide. The box score the engine appends to the text is left out, because the Game page shows it. If the text does not parse, the page shows it as stored.
- **Scorecard** (`game_scorecard.html`): one team's card at a time, sized to fit the window, with a switch between the two. The page went from 2,360px tall to 954px.
- The scorecard drawing itself comes from `o27/render/svg_scorecard.py` and was not changed, so it keeps its cream background.
- The parser replaces the "Known gaps" line above about these two pages.
