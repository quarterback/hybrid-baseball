# AAR: the About panel, the version and one credits file

## Why

The owner opened the desktop app's About panel and it read version 0.0.0.
Neither it nor the credits named them. Nobody had set a version, and
PyInstaller's default for a Mac app is 0.0.0.

## What changed

- **`about.json` at the repo root is the one place credits live**: name,
  company, copyright and the credit blocks. The start screen's Credits panel
  and the Credits block on Help read it (`app._about`, injected as `about`).
- **`desktop/about.py`** turns the same file into `Credits.rtf` (what the Mac
  About panel shows) and a Windows version resource (Properties, Details). The
  spec calls it.
- **The version is the build date plus the build number** (2026.12.31,
  build 57), always current with nothing to bump. `build-info.json` rides in
  the bundle and the Credits panel shows it. The page footer keeps its commit.
- The build's smoke test fails if the Credits panel shows no version.

## The owner's credit and the colophon

The owner gave the credit, "A Game by Ron Bronson", and asked for the colophon
on a better credits screen. `about.json` now carries `by` (the lead credit)
and sections of [what, who] rows: art, typefaces, built with. Only things
found in the repo are listed, and a foundry is named only where it is certain.
The Credits panel and the Help block share one set of styles in `si.css`
(`.cr-by`, `.cr-row`): the name large in the brand face, then
"what ..... who" rows.

## Not done

- Not seen on real hardware: the Mac About panel and the Windows details tab.
  The files they read are produced and checked by the build.

The owner then said the pictures may be noted as made with Midjourney, and the
Art section says so.
