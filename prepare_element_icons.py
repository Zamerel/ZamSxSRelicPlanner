"""Creates uniform, transparent active and inactive icons from provided cutouts."""

import argparse
from pathlib import Path

from PIL import Image, ImageFilter


DEFAULT_SOURCE_DIR = Path("C:/Users/Lenovo/AppData/Local/Temp")
DEFAULT_OUTPUT = Path("outputs/element-icons")
SOURCES = {
    "light-active": ("codex-clipboard-2e91b74a-e5dd-4abb-a316-f683ed5d63a8.png", (34, 24, 112, 110), "active"),
    "light-inactive": ("codex-clipboard-15849307-dde0-4166-99de-65c2ba03d458.png", (14, 20, 108, 110), "inactive"),
    "dark-active": ("codex-clipboard-b792a54b-84f8-49de-bdb1-3ca23540363e.png", (12, 8, 72, 70), "active"),
    "dark-inactive": ("codex-clipboard-2e91b74a-e5dd-4abb-a316-f683ed5d63a8.png", (156, 25, 250, 110), "inactive"),
    "wind-active": ("codex-clipboard-5d3637b3-4aad-4405-8a09-f16503dc9be6.png", (10, 7, 72, 68), "active"),
    "wind-inactive": ("codex-clipboard-2e91b74a-e5dd-4abb-a316-f683ed5d63a8.png", (280, 25, 374, 110), "inactive"),
    "water-active": ("codex-clipboard-2b347177-8bdb-4615-aa10-43fd897b71c7.png", (12, 8, 88, 80), "active"),
    "water-inactive": ("codex-clipboard-2e91b74a-e5dd-4abb-a316-f683ed5d63a8.png", (404, 25, 500, 110), "inactive"),
    "fire-active": ("codex-clipboard-b12b92dd-4bb4-4144-9f1b-d490e56f344e.png", (12, 7, 90, 71), "active"),
    "fire-inactive": ("codex-clipboard-2e91b74a-e5dd-4abb-a316-f683ed5d63a8.png", (528, 25, 636, 110), "inactive"),
}
SIZE = 256


def foreground_alpha(image: Image.Image, state: str) -> Image.Image:
    """Extracts the emblem by removing the screenshot background without altering its colors."""
    rgb = image.convert("RGB")
    pixels = rgb.load()
    alpha = Image.new("L", rgb.size)
    output = alpha.load()
    for y in range(rgb.height):
        for x in range(rgb.width):
            red, green, blue = pixels[x, y]
            maximum, minimum = max(red, green, blue), min(red, green, blue)
            saturation = maximum - minimum
            brightness = (red + green + blue) // 3
            if state == "active":
                keep = saturation > 34 and maximum > 65
            else:
                keep = brightness < 190 and saturation < 55
            output[x, y] = 255 if keep else 0
    return alpha.filter(ImageFilter.GaussianBlur(0.35))


def make_icon(source_dir: Path, filename: str, crop: tuple[int, int, int, int], state: str) -> Image.Image:
    source = Image.open(source_dir / filename).convert("RGBA").crop(crop)
    alpha = foreground_alpha(source, state)
    source.putalpha(alpha)
    bounds = alpha.getbbox()
    if not bounds:
        raise RuntimeError(f"Icon not found in {filename}")
    source = source.crop(bounds)
    scale = min(206 / source.width, 206 / source.height)
    rendered = source.resize((round(source.width * scale), round(source.height * scale)), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (SIZE, SIZE))
    canvas.alpha_composite(rendered, ((SIZE - rendered.width) // 2, (SIZE - rendered.height) // 2))
    return canvas


def main() -> None:
    parser = argparse.ArgumentParser(description="Creates uniform element icons from screenshot cutouts.")
    parser.add_argument("--source-dir", type=Path, default=DEFAULT_SOURCE_DIR, help="directory with the source cutouts")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="output directory for the icons")
    args = parser.parse_args()

    args.output.mkdir(parents=True, exist_ok=True)
    for name, (filename, crop, state) in SOURCES.items():
        make_icon(args.source_dir, filename, crop, state).save(args.output / f"{name}.png", optimize=True)
    print(f"Saved {len(SOURCES)} icons ({SIZE}x{SIZE} px) to: {args.output}")


if __name__ == "__main__":
    main()
