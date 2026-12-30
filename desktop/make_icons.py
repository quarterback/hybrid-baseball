"""Build the desktop app icons from desktop/icon-source.png.

Run from the repo root:  python3 desktop/make_icons.py
Needs Pillow. Writes desktop/icon.ico (Windows) and desktop/icon.icns (Mac).
The source is a 1024 square of the same mark the website uses as its icon.
"""
import os
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "icon-source.png")
ROUND = 0.2  # corner radius as a share of the tile's side


def tile(size):
    """The mark as a rounded square filling the whole canvas."""
    big = Image.open(SRC).convert("RGBA").resize((1024, 1024), Image.LANCZOS)
    mask = Image.new("L", (1024, 1024), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, 1023, 1023), radius=int(1024 * ROUND), fill=255)
    out = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
    out.paste(big, (0, 0), mask)
    return out.resize((size, size), Image.LANCZOS)


def main():
    # Windows: the tile fills the square, one image per size Explorer asks for.
    tile(256).save(os.path.join(HERE, "icon.ico"),
                   sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    # Mac: the tile sits inside a clear margin, as Mac app icons do.
    canvas = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
    canvas.paste(tile(824), (100, 100))
    canvas.save(os.path.join(HERE, "icon.icns"))


if __name__ == "__main__":
    main()
