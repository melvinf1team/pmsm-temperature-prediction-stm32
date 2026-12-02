"""Build ``demo/resources`` from the ST brand files in ``demo/assets``.

``assets`` keeps the source files (full-size logos, ST Core, Full HD video). The
demo only needs light, screen-ready copies:

* ``fonts/STCore-*.ttf``: the weights used by the interface;
* ``st_wordmark_white.png``: trimmed, downscaled logo;
* ``payoff_white.png``: "Let's make it happen." recolored in Photon White;
* ``app.ico``: white ST symbol on Quantum Blue, for the window and the .exe;
* ``splash.png``: start-up image of the .exe while it unpacks;
* ``intro.zip``: the 8 s Bloom animation at 30 fps (JPEG frames, stored).

``cv.pdf`` (the easter egg) is not part of the brand kit: copy it by hand.

The intro needs PyAV (``pip install av``); without it, it is skipped and the
demo starts straight on the dashboard.

Usage (from the repository root)::

    python demo/tools/build_resources.py
"""

from __future__ import annotations

import io
import shutil
import sys
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

DEMO_DIRECTORY = Path(__file__).resolve().parents[1]
ASSETS = DEMO_DIRECTORY / "assets"
RESOURCES = DEMO_DIRECTORY / "resources"

WORDMARK = ASSETS / "logo" / "st_wordmark_horizontal_white.png"
SYMBOL = ASSETS / "logo" / "st_symbol_white.png"
PAYOFF = ASSETS / "logo" / "st_payoff_linear.png"
FONT_DIRECTORY = ASSETS / "fonts"
FONT_WEIGHTS = ("Light", "Regular", "Medium", "SemiBold")
INTRO_VIDEO = ASSETS / "video" / "st_bloom_8s.mp4"
INTRO_SIZE = (1280, 720)

QUANTUM_BLUE = (0, 30, 145)


def trimmed(image: Image.Image) -> Image.Image:
    box = image.getchannel("A").getbbox()
    return image.crop(box) if box else image


def save_scaled(source: Path, target: Path, height: int, *, recolor: tuple[int, int, int] | None = None) -> None:
    image = trimmed(Image.open(source).convert("RGBA"))
    if recolor is not None:
        alpha = image.getchannel("A")
        image = Image.new("RGBA", image.size, (*recolor, 255))
        image.putalpha(alpha)
    width = round(image.width * height / image.height)
    image.resize((width, height), Image.LANCZOS).save(target, optimize=True)
    print(f"  resources/{target.name}  {width}x{height}")


def build_icon(target: Path) -> None:
    size = 256
    icon = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=48, fill=255)
    icon.paste(Image.new("RGBA", (size, size), (*QUANTUM_BLUE, 255)), (0, 0), mask)
    symbol = trimmed(Image.open(SYMBOL).convert("RGBA"))
    symbol.thumbnail((int(size * 0.72), int(size * 0.72)), Image.LANCZOS)
    icon.alpha_composite(symbol, ((size - symbol.width) // 2, (size - symbol.height) // 2))
    icon.save(target, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print(f"  resources/{target.name}")


def build_splash(target: Path) -> None:
    """Flat Quantum Blue card: wordmark, title, Amber rule."""
    width, height = 720, 360
    splash = Image.new("RGB", (width, height), QUANTUM_BLUE)
    wordmark = trimmed(Image.open(WORDMARK).convert("RGBA"))
    wordmark.thumbnail((260, 44), Image.LANCZOS)
    splash.paste(wordmark, (56, 56), wordmark)
    draw = ImageDraw.Draw(splash)
    title = ImageFont.truetype(str(FONT_DIRECTORY / "STCore-Light.ttf"), 46)
    detail = ImageFont.truetype(str(FONT_DIRECTORY / "STCore-Regular.ttf"), 18)
    draw.text((52, 218), "Virtual Temperature Sensor", font=title, fill=(255, 255, 255), anchor="ls")
    draw.rectangle((56, 248, 116, 251), fill=(250, 210, 0))
    draw.text((56, 300), "Loading…", font=detail, fill=(219, 226, 233), anchor="ls")
    splash.save(target)
    print(f"  resources/{target.name}")


def build_intro(target: Path) -> None:
    try:
        import av
    except ImportError:
        print("  PyAV is not installed: intro skipped (pip install av).")
        return
    count = 0
    # One stored (uncompressed) archive: the .exe unpacks one file instead of 240.
    with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED) as archive, av.open(str(INTRO_VIDEO)) as container:
        for frame in container.decode(video=0):
            buffer = io.BytesIO()
            frame.to_image().resize(INTRO_SIZE, Image.LANCZOS).save(buffer, "JPEG", quality=80)
            archive.writestr(f"{count:04d}.jpg", buffer.getvalue())
            count += 1
    print(f"  resources/{target.name}  {count} frames at {INTRO_SIZE[0]}x{INTRO_SIZE[1]}, 30 fps")


def main() -> int:
    if not ASSETS.is_dir():
        print(f"Brand kit not found: {ASSETS}", file=sys.stderr)
        return 1
    fonts = RESOURCES / "fonts"
    shutil.rmtree(fonts, ignore_errors=True)
    fonts.mkdir(parents=True)
    for weight in FONT_WEIGHTS:
        shutil.copy2(FONT_DIRECTORY / f"STCore-{weight}.ttf", fonts / f"STCore-{weight}.ttf")
    print(f"  resources/fonts/  ST Core {', '.join(FONT_WEIGHTS)}")
    save_scaled(WORDMARK, RESOURCES / "st_wordmark_white.png", 120)
    save_scaled(PAYOFF, RESOURCES / "payoff_white.png", 96, recolor=(255, 255, 255))
    build_icon(RESOURCES / "app.ico")
    build_splash(RESOURCES / "splash.png")
    build_intro(RESOURCES / "intro.zip")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
