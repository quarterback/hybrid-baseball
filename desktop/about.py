"""About details for the desktop game: version, credits and copyright.

`about.json` at the repo root is the ONE place the credits live. The in-game
credits page reads it, and the build turns it into the Mac About panel's
credits and the Windows file details. To change who is credited, edit
`about.json`; nothing here needs to change. Its shape: `by` (the lead credit,
a label and a name), `credits` (sections, each a title and rows of
[what, who]), and `company` / `copyright` for the operating system's fields.

The version is the date the copy was built (2026.12.31) plus the build
number, so it is always current without anyone bumping a number. A Mac app
with no version set shows 0.0.0 in its About panel, which is what it did.

Run from the repo root:
    python desktop/about.py                  write build/ files, print the version
    python desktop/about.py --plist PATH     also stamp a Mac Info.plist
"""
from __future__ import annotations

import datetime
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load() -> dict:
    with open(os.path.join(ROOT, "about.json"), encoding="utf-8") as fp:
        return json.load(fp)


def build_info() -> dict:
    now = datetime.datetime.now(datetime.timezone.utc)
    try:
        build = int(os.environ.get("GITHUB_RUN_NUMBER") or 0)
    except ValueError:
        build = 0
    return {"version": f"{now.year}.{now.month}.{now.day}", "build": build,
            "commit": (os.environ.get("GITHUB_SHA") or "")[:7],
            "date": now.strftime("%Y-%m-%d")}


def _rtf(text: str) -> str:
    out = []
    for ch in text:
        if ch in "\\{}":
            out.append("\\" + ch)
        elif ord(ch) < 128:
            out.append(ch)
        else:                       # RTF wants a signed 16-bit code, then a fallback
            code = ord(ch)
            out.append(f"\\u{code - 65536 if code > 32767 else code}?")
    return "".join(out)


def credits_rtf(about: dict) -> str:
    """The Mac About panel shows Credits.rtf from the app's Resources. No
    colour is set on purpose: text with no colour follows light and dark."""
    parts = [r"{\rtf1\ansi\deff0{\fonttbl{\f0\fnil Helvetica;}}\f0\fs22\qc "]
    by = about.get("by") or {}
    if by.get("name"):
        parts.append(_rtf(by.get("label", "")) + r"\par {\b\fs30 " + _rtf(by["name"]) + r"}\par \par ")
    for block in about.get("credits", []):
        parts.append(r"{\b " + _rtf(block.get("title", "")) + r"}\par ")
        for label, value in block.get("rows", []):
            parts.append(_rtf(f"{label}: {value}") + r"\par ")
        for line in block.get("lines", []):
            parts.append(_rtf(line) + r"\par ")
        parts.append(r"\par ")
    parts.append("}")
    return "".join(parts)


def windows_version_file(about: dict, info: dict) -> str:
    """What Windows shows under Properties, Details for the .exe."""
    y, m, d = (int(x) for x in info["version"].split("."))
    nums = (y, m, d, min(info["build"], 65535))
    label = info["version"] + (f" (build {info['build']})" if info["build"] else "")
    name = about["name"]
    fields = [("CompanyName", about.get("company", "")), ("FileDescription", name),
              ("FileVersion", label), ("InternalName", name),
              ("LegalCopyright", about.get("copyright", "")),
              ("OriginalFilename", name + ".exe"), ("ProductName", name),
              ("ProductVersion", label)]
    body = ",\n        ".join(f"StringStruct({k!r}, {v!r})" for k, v in fields)
    return f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(filevers={nums!r}, prodvers={nums!r}, mask=0x3f, flags=0x0,
                    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
        {body}])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def plist_values(about: dict, info: dict) -> dict:
    out = {"CFBundleShortVersionString": info["version"],
           "CFBundleVersion": str(info["build"] or info["version"])}
    if about.get("copyright"):
        out["NSHumanReadableCopyright"] = about["copyright"]
    return out


def write(outdir: str | None = None) -> dict:
    """Write the build's about files and return {info, paths}."""
    outdir = outdir or os.path.join(ROOT, "build")
    os.makedirs(outdir, exist_ok=True)
    about, info = load(), build_info()
    paths = {"info": os.path.join(outdir, "build-info.json"),
             "credits": os.path.join(outdir, "Credits.rtf"),
             "winver": os.path.join(outdir, "version-info.txt")}
    with open(paths["info"], "w", encoding="utf-8") as fp:
        json.dump(info, fp)
    with open(paths["credits"], "w", encoding="ascii") as fp:
        fp.write(credits_rtf(about))
    with open(paths["winver"], "w", encoding="utf-8") as fp:
        fp.write(windows_version_file(about, info))
    return {"about": about, "info": info, "paths": paths}


def stamp_plist(path: str, about: dict, info: dict) -> None:
    import plistlib
    with open(path, "rb") as fp:
        data = plistlib.load(fp)
    data.update(plist_values(about, info))
    with open(path, "wb") as fp:
        plistlib.dump(data, fp)


def running() -> dict:
    """For the game itself: the credits, plus the version when this is a
    built copy (a copy run from source has no build-info.json)."""
    out = dict(load())
    try:
        with open(os.path.join(ROOT, "build-info.json"), encoding="utf-8") as fp:
            out["build_info"] = json.load(fp)
    except (OSError, ValueError):
        out["build_info"] = None
    return out


if __name__ == "__main__":
    made = write()
    if "--plist" in sys.argv:
        stamp_plist(sys.argv[sys.argv.index("--plist") + 1], made["about"], made["info"])
    print(made["info"]["version"], "build", made["info"]["build"])
