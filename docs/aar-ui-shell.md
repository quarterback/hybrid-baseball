# After action record: new shell, tokens, type and grid

Date: December 30, 2026
Branch: `ui/shell`
Scope: `o27v2/web/` only. First of four slices that implement `docs/design-direction.md`, `docs/information-architecture.md` and `docs/navigation-behavior.md`.

## What was asked for
Implement the redesign in the live app in slices, with each slice pushed when it is done. Start with the shell so every page takes the new look before its own layout is rebuilt. Check each slice with smoke checks only.

## What changed
- `o27v2/web/static/si/si.css` (new): color tokens, the PP Neue Montreal type styles, the top bar, the section menu, the phone bar, the 12 column grid classes and the table classes from the mockups. It loads after the inline styles in `base.html`.
- `o27v2/web/static/vendor/fonts/pp/` (new): PP Neue Montreal Book, Medium, Semibold and Extrabold, and PP Formula Extended Bold, copied from `quarterback/tennis-team-manager`.
- `o27v2/web/templates/_shell.html` (new): the menu. Home, Standings, Results, Players, Teams and Stats are direct links. More holds Competitions, League, History, Settings and Help. Each section shows its own pages in a second row. Under 768px the main links move to a bar at the bottom.
- `o27v2/web/templates/base.html`: includes `_shell.html` in place of the old navigation bar. The page body uses the full window width with a 24px margin. The app always uses the light theme.
- `o27v2/web/app.py`: one template filter, `longdate`, which prints `2026-04-05` as April 5.

## How unconverted pages take the new look
- The old styles read their colors from CSS variables. `si.css` sets those variables to the new palette, so all pages change color without edits to their templates.
- The old styles name the Archivo and Oswald fonts in many rules. `si.css` declares both names again and points them at PP Neue Montreal files.
- Bootstrap stays loaded. Unconverted pages still use its grid, cards and dropdown script.

## Removed from every page
- The boot animation that played once per session. `_preloader.html` is still in the repo and is no longer included.
- The CapSpace advertisement banner. CapSpace keeps a button in the top bar.
- The light and dark theme switch and the help icon. Help is in the More menu.
- The row of footer links, which repeated the menu. The build line remains.
- Emoji in menu labels.

## Judgment calls
- Basecoat was not added. Its class names (`btn`, `card`, `table`, `badge`) collide with Bootstrap's, and unconverted pages need Bootstrap until they are rebuilt. The shell uses its own small set of classes.
- The sim command reads Sim day with no count of games left. `navigation-behavior.md` asks for Sim remaining with a count once some games are final.
- Home still opens the old scores page and Results opens the old schedule page. Splitting them is slice 2.
- Team pages have no section row yet, because its links need a team id from each page. That comes with the team pages in slice 3.

## Smoke checks
- 36 pages requested from the running app. The 31 that use `base.html` returned 200 with the new shell.
- Sim day pressed in a browser on a copy of a save: the date moved from April 5 to April 6 with no script errors. The save was restored afterward.
- The More menu opens and marks the current page.
- Pages rendered at 1440, 1024 and 390px do not scroll sideways, and the PP fonts load.
- The test suite was not run against this change.

## Not done
- `/almanac/` and `/fantasy/` (CapSpace) render their own pages and do not use `base.html`, so they keep their old look and have no shared menu.
- No page layout was rebuilt. Home, Standings, Results and the rest keep their old boxes, uppercase labels and long scrolling until their slice.
- The packaged Mac and Windows app was not built or opened.
- Back and Forward state from `navigation-behavior.md` is not implemented.
