from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ICONS_DIR = ROOT / "assets" / "icons"
LOGO_SRC = ICONS_DIR / "rvl_logo.jpg"


def _build_rvl_icon_master() -> Image.Image:
    if not LOGO_SRC.is_file():
        raise FileNotFoundError(f"Missing RVL logo source image: {LOGO_SRC}")
    im = Image.open(LOGO_SRC).convert("RGBA")
    # Trim 40px outer border to drop edge compression noise, isolate bright glyph, blend dark < 35 to pure black
    margin = 40
    inner = im.crop((margin, margin, im.width - margin, im.height - margin))
    px_inner = inner.load()
    mask = Image.new("L", inner.size, 0)
    m_px = mask.load()
    for yy in range(inner.height):
        for xx in range(inner.width):
            r, g, b, _a = px_inner[xx, yy]
            if max(r, g, b) > 70:
                m_px[xx, yy] = 255
            if max(r, g, b) < 35:
                px_inner[xx, yy] = (0, 0, 0, 255)
    bbox = mask.getbbox()
    if bbox:
        crop = inner.crop(bbox)
        span = max(crop.width, crop.height)
        pad_side = int(span * 1.48)
        bg = Image.new("RGBA", (pad_side, pad_side), (0, 0, 0, 255))
        px = (pad_side - crop.width) // 2
        py = (pad_side - crop.height) // 2
        bg.paste(crop, (px + int(pad_side * 0.025), py))
        im = bg

    master = im.resize((1024, 1024), Image.Resampling.LANCZOS)
    # Apply anti-aliased squircle mask for crisp taskbar / desktop appearance on both dark & light themes
    alpha_mask = Image.new("L", (1024, 1024), 0)
    draw = ImageDraw.Draw(alpha_mask)
    draw.rounded_rectangle([(8, 8), (1016, 1016)], radius=210, fill=255)
    master.putalpha(alpha_mask)
    return master


def main() -> None:
    master = _build_rvl_icon_master()
    sizes = [16, 24, 32, 48, 64, 128, 256]
    pil_images: list[Image.Image] = []
    for sz in sizes:
        im = master.resize((sz, sz), Image.Resampling.LANCZOS)
        pil_images.append(im)
        if sz == 256:
            im.save(ICONS_DIR / "rvl_256.png")

    pil_images[-1].save(
        ICONS_DIR / "rvl.ico",
        format="ICO",
        sizes=[(s, s) for s in sizes],
        append_images=pil_images[:-1],
    )
    print("Generated rvl_256.png and rvl.ico")


if __name__ == "__main__":
    main()
