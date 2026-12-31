# PyInstaller spec for the Superinnings desktop build.
#
# Build from the repo root:
#   pyinstaller desktop/superinnings.spec
#
# Produces a one folder build in dist/Superinnings (and dist/Superinnings.app
# on Mac). The entry point is desktop/launcher.py, which serves the same
# Flask app the website runs (o27v2), on 127.0.0.1, with save slots in the
# player's app data folder. Game data ships inside the bundle: o27v2/data
# plus the web templates and static files, and the shared o27 core's own
# template assets. Everything resolves off __file__, so no game code changes
# are needed.

import os
import sys
from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
# collect_submodules imports the package to walk it. Without the repo root on
# the path it finds nothing and says nothing, and the build silently ships
# only what static analysis can see, which misses modules that are only ever
# started by name (o27v2.bench, run as a subprocess by the benchmark page).
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# Ship EVERY non-Python file under the game's packages, at the same relative
# path, rather than a hand-kept list of folders. A hand-kept list is how the
# almanac and fantasy templates went missing from the first frozen build while
# everything worked from source: a new template folder must ship without
# anyone remembering to name it here. Left out: bytecode, databases and save
# slots (a player's saves live in their own user folder), tests, and the dead
# o27/web app.
_SKIP_DIRS = {"__pycache__", "tests", "saves"}
_SKIP_EXT = {".py", ".pyc", ".pyo", ".db", ".db-wal", ".db-shm", ".db-journal"}


def _package_assets(pkg):
    out = []
    base = os.path.join(ROOT, pkg)
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        rel = os.path.relpath(dirpath, ROOT).replace(os.sep, "/")
        if rel == "o27/web" or rel.startswith("o27/web/"):
            dirnames[:] = []
            continue
        for name in filenames:
            if os.path.splitext(name)[1].lower() in _SKIP_EXT:
                continue
            out.append((os.path.join(dirpath, name), rel))
    return out


# The app icon: the same mark the website uses as its own icon. Windows
# reads the .ico, Mac the .icns. Both are built by desktop/make_icons.py.
if sys.platform == "darwin":
    ICON = os.path.join(SPECPATH, "icon.icns")
elif sys.platform == "win32":
    ICON = os.path.join(SPECPATH, "icon.ico")
else:
    ICON = None

datas = []
# A frozen app has no .git directory. Carry the release commit with it.
revision = os.environ.get("GITHUB_SHA", "")[:7]
if revision:
    version_file = os.path.join(ROOT, "build", "build-revision.txt")
    os.makedirs(os.path.dirname(version_file), exist_ok=True)
    with open(version_file, "w", encoding="ascii") as fp:
        fp.write(revision)
    datas.append((version_file, "."))
for pkg in ("o27", "o27v2", "o27audio"):
    datas += _package_assets(pkg)
hiddenimports = []

# The game's own packages; o27v2/web/app.py also imports o27audio.
for pkg in ("o27", "o27v2", "o27audio"):
    hiddenimports += collect_submodules(pkg)


# Version, credits and copyright come from about.json (see desktop/about.py).
# The same file feeds the in-game credits page, so the About panel on a Mac
# and the file details on Windows cannot drift from it. Without this a Mac
# app reads "0.0.0" in its About panel.
import importlib.util as _ilu
_spec = _ilu.spec_from_file_location("about_tool", os.path.join(SPECPATH, "about.py"))
_about_tool = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_about_tool)
_made = _about_tool.write(os.path.join(ROOT, "build"))
ABOUT, BUILD_INFO, ABOUT_PATHS = _made["about"], _made["info"], _made["paths"]
ABOUT_PLIST = _about_tool.plist_values(ABOUT, BUILD_INFO)
ABOUT_DATAS = [(os.path.join(ROOT, "about.json"), "."), (ABOUT_PATHS["info"], ".")]
if sys.platform == "darwin":
    ABOUT_DATAS.append((ABOUT_PATHS["credits"], "."))   # the About panel shows Credits.rtf

a = Analysis(
    [os.path.join(SPECPATH, "launcher.py")],
    pathex=[ROOT],
    binaries=[],
    datas=datas + ABOUT_DATAS,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "gunicorn"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Superinnings",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    icon=ICON,
    version=ABOUT_PATHS["winver"] if sys.platform == "win32" else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Superinnings",
)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Superinnings.app",
        icon=ICON,
        bundle_identifier="com.superinnings.game",
        version=BUILD_INFO["version"],
        info_plist={
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "12.0",
            **{k: v for k, v in ABOUT_PLIST.items() if k != "CFBundleShortVersionString"},
        },
    )
