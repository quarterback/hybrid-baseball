# AAR — UI research pass and design direction for the interface rebuild

> The decisions on the shell, front page, rendering stack and Watch mode below were replaced the same day. See `aar-ui-section-structure.md`.

## Context
The interface has not been redesigned since the May 2026 retheme. The retheme changed tokens and grouped the nav; the templates, Bootstrap base, card wrappers, three type systems, boot overlay and sponsored banner stayed. The live site at fly.dev is retired; the product now ships as the desktop build (`desktop/launcher.py`, pywebview, PyInstaller) with a phone build planned. The decision for the rebuild is a simulation that is watched and read, with no field view, no 3D and no in game management.

## What this run produced
Documents only. No application code changed.

- `docs/design-direction.md` — the directive for the rebuild. A day is a turn; the shell is a front office with a sim bar, a sidebar and a status bar inspector; the 27 out arc is the signature graphic in place of a field; reading screens are fixed documents; every desktop screen fits the window; a screen by screen specification; what is removed; done criteria.
- `docs/reference/sim-ui-research.md` — research on compact baseball sim interfaces from 1984 to 1998 and the twelve devices they share, each with its modern form.
- `docs/reference/README.md` — index of the reference material and where each item came from, including the two design artifacts kept outside the repo (the Super Innings design system and the screen mockups).
- `docs/reference/fps-*.png` — ten Front Page Sports screenshots, the primary visual reference.

## Decisions recorded
- The May 2026 brief in `attached_assets/` (OOTP style shell, sidebar, persistent Sim button, dense tables, a stats surface cloned from Viperball) stands as the structural brief. The direction document extends it.
- The client is to be rebuilt as an application rendering from JSON, with the Python engine behind a local API, so the same client runs in pywebview on desktop and in a Briefcase packaged build on phones. Jinja templates stay only until screens are replaced.
- The UI library is shadcn/ui as installed in `artifacts/mockup-sandbox/components.json`, with the shadcn skill loaded in Claude Code. Icons are Lucide.
- The type system is Clash Display and Satoshi from Fontshare, Satoshi with tabular figures for every number. Two themes, Night default.
- Text is sentence case throughout: no uppercase labels, no label above a heading, no caption under one, no instruction sentences on screens, no fact shown twice on a screen.

## Validation
The screen mockups were built from a league seeded and simmed from this repo on December 30, 2026 (30 teams, 61 games played through April 5), including game 61's actual play by play from `game_pbp`, the Twins' April schedule from `games`, and the leaders and standings from the home page. The research document's claims about each game come from the sources listed in `docs/reference/README.md`.

## Not done
- No templates, routes or static assets changed. The current app is unchanged.
- The font files are not in the design system yet; fontshare.com was unreachable from the environment that built it.
- The remaining screens (Standings, Leaders as a report system, Player, Team roster and crew, the stop screens, Watch mode) are specified in the direction document and not yet mocked.
