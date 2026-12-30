# AAR — Section structure for the interface rebuild

## Context
The first direction put games, standings, leaders, results and a recap on one screen. That made each screen dense and gave the user no clear place to look for a given fact. The app is only simulated, so the screens serve reading and lookup.

## What was found
- The Leaders page is 13,169 pixels tall in a 1440 pixel wide window and stacks 21 groups of tables. Engine settings is 15,021 pixels tall and Transactions is 8,399.
- CapSpace opens as a separate page without the league menu.
- Saves, sim and league pages are spread across six menus.

## What changed
Documents only. No application code changed.
- `docs/design-direction.md` was rewritten around sections, with each menu page and its route assigned to one section.
- Fourteen screens were drawn from a real save and are linked from `docs/reference/README.md`.

## Decisions recorded
- Home holds standings and top players.
- Results live in Scores, one day at a time.
- One report shows at a time inside a section.
- CapSpace opens as a panel beside the current page.
- Watch mode, the sidebar, the status bar and the three column ledger are out.
- Flask and Jinja stay, with Basecoat in place of Bootstrap. This replaces the React client, because the desktop package then needs no second build.

## Validation
Names, scores, standings, player lines, injuries and betting prices in the mockups come from the save and the running app. The stake and balance in the bet slip are examples. The mockups were checked at 1440 by 900 and 390 by 844 for overflow.

## Not done
- No templates, routes or static files changed.
- Basecoat has not been tried in the desktop build.
- The design system artifact still lists the earlier palette and typefaces. The direction document holds the current ones: PP Neue Montreal, PP Formula Extended, and the light palette.
- History, CapSpace contests, the auction, youth, college and World Cup pages have a place in the menu and are not drawn.
- The design system's component previews still include the sidebar and ledger row from the first direction.

## Follow up: light look and typefaces
The mockups were restyled the same day to a light look with the PP typefaces already used in the owner's other tools. `design-direction.md` carries the typefaces, palette, radius and table treatment under Build. No application code changed. The font files are not yet in this repo.

## Follow up: type system
The first restyle used fourteen type sizes chosen screen by screen. They were replaced with ten named styles on seven sizes (12, 14, 16, 20, 24, 32, 48). Every font in the archive was measured for digit widths, the tabular figures feature, x height and available weights; PP Neue Montreal was the only family that met all four. The table is in `design-direction.md` under Type system.

## Follow up: density and the merged specifications
Row lines and menu borders were removed and tables were set to the width of their content, because full width tables put related figures far apart. The mockups were then redrawn to follow `information-architecture.md` and `navigation-behavior.md`: the menu is Home, Standings, Results, Players, Teams, Stats and More; Home shows one batting list and one pitching list with a category selector; betting opens as a slip for one game. One difference remains: the mockups label the command Sim day with no count of games left, where the navigation specification asks for a count.
