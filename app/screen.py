"""Reads the village state from the Manor Lords top bar, without AI and without internet.

Digits are matched against the shapes of the game font. Doubtful ones become None, because advice
based on a wrong number is worse than no advice.
"""

import asyncio
import json
import re
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

DIGITS_FILE = Path(__file__).parent / "knowledge" / "digits.json"
GLYPH = (16, 24)
ZOOM = 4

# Cell edges (left, right) on a 1080-high screen, measured from the screen centre.
TOP, SECOND = (20, 42), (68, 95)
CELLS = {
    "unassigned": (-531, -447, TOP),
    "assigned": (-442, -358, TOP),
    "living_space": (-353, -270, TOP),
    "livestock": (-265, -192, TOP),
    "supplies_months": (175, 245, TOP),
    "approval": (250, 334, TOP),
    "public_order": (339, 422, TOP),
    "wealth": (427, 500, TOP),
}
# The second bar has two layouts, told apart by the position of the divider lines.
STOCK_LINES, BUILD_LINES = (-172, -67, 39, 145), (-212, -146, -80, -14, 52, 118, 184)
STOCK_CELLS = {
    "construction": (-272, -174, SECOND),
    "food": (-169, -69, SECOND),
    "fuel": (-64, 37, SECOND),
    "goods": (42, 143, SECOND),
}
BUILD_CELLS = {  # while the build menu is open
    "timber": (-277, -215, SECOND),
    "planks": (-209, -149, SECOND),
    "stone": (-143, -83, SECOND),
    "tools": (55, 115, SECOND),
}
LABELS = {
    "date": ("Tanggal", "Date"),
    "unassigned": ("Keluarga bebas", "Free families"),
    "assigned": ("Keluarga bekerja", "Working families"),
    "living_space": ("Sisa tempat tinggal", "Spare living space"),
    "planned_space": ("Tempat sedang dibangun", "Homes under construction"),
    "livestock": ("Ternak", "Livestock"),
    "supplies_months": ("Persediaan (bulan)", "Supplies (months)"),
    "approval": ("Approval (%)", "Approval (%)"),
    "public_order": ("Public order (%)", "Public order (%)"),
    "wealth": ("Kekayaan wilayah", "Regional wealth"),
    "construction": ("Bahan bangunan", "Building materials"),
    "food": ("Makanan", "Food"),
    "fuel": ("Bahan bakar", "Fuel"),
    "goods": ("Barang lain", "Other goods"),
    "timber": ("Kayu gelondongan", "Timber"),
    "planks": ("Papan", "Planks"),
    "stone": ("Batu", "Stone"),
    "tools": ("Alat", "Tools"),
}
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def ink(cell: Image.Image, dark_text: bool) -> Image.Image:
    """Ink becomes white on black. The green channel makes red text read as dark too."""
    channel = cell.convert("RGB").split()[1]
    channel = channel.resize((channel.width * ZOOM, channel.height * ZOOM), Image.Resampling.BICUBIC)
    return channel.point(lambda v: 255 if (v < 105 if dark_text else v > 150) else 0)


def glyphs(mask: Image.Image) -> list[tuple[int, int, int, int]]:
    """The box of each shape, separated by empty columns, left to right."""
    columns = mask.resize((mask.width, 1), Image.Resampling.BOX).tobytes()
    boxes, start = [], None
    for x, value in enumerate([*columns, 0]):
        if value and start is None:
            start = x
        elif not value and start is not None:
            box = mask.crop((start, 0, x, mask.height)).getbbox()
            if box and (x - start) * (box[3] - box[1]) > 6 * ZOOM:
                boxes.append((start, box[1], x, box[3]))
            start = None
    return boxes


def normalize(mask: Image.Image, box: tuple) -> Image.Image:
    return mask.crop(box).resize(GLYPH, Image.Resampling.BOX)


def load_templates() -> list[tuple[str, float, Image.Image, bool]]:
    return [
        (t["digit"], t["aspect"], Image.frombytes("L", GLYPH, bytes.fromhex(t["pixels"])), t["real"])
        for t in json.loads(DIGITS_FILE.read_text())
    ]


def classify(glyph: Image.Image, aspect: float, templates: list) -> str | None:
    best: dict[str, float] = {}
    limits = {}  # real samples from the game must match closely, samples from the substitute font are looser
    for digit, t_aspect, template, real in templates:
        limits[digit] = 0.16 if real else 0.26
        diff = ImageStat.Stat(ImageChops.difference(glyph, template)).mean[0] / 255
        score = diff + 0.5 * abs(aspect - t_aspect)
        best[digit] = min(score, best.get(digit, 9))
    ranked = sorted(best.items(), key=lambda kv: kv[1])
    if ranked[0][1] > limits[ranked[0][0]] or ranked[1][1] - ranked[0][1] < 0.05:
        return None
    return ranked[0][0]


def read_number(cell: Image.Image, dark_text: bool, scale: float, templates: list) -> tuple[int, int] | None:
    """(number, extra in brackets). Example: "-5(+2)" becomes (-5, 2)."""
    mask = ink(cell, dark_text)
    height = 10.75 * scale * ZOOM  # digit height in the bar
    text, previous = "", None
    for box in glyphs(mask):
        if previous is not None and box[0] - previous > 3.5 * scale * ZOOM:
            text += " "  # the gap between icon and number is much wider than between digits
        previous = box[2]
        w, h = box[2] - box[0], box[3] - box[1]
        if h < 0.35 * height and w > 1.5 * h:
            text += "-"
        elif h < 0.55 * height and 0.7 < w / h < 1.4:
            text += "+"
        elif w < 0.33 * h and 0.95 * height < h < 1.3 * height:
            text += "|"  # bracket
        elif w > 0.8 * h or not 0.6 * height < h < 1.22 * height:
            text += "#"  # an icon or a % sign
        else:
            text += classify(normalize(mask, box), w / h, templates) or "?"
    matches = [re.fullmatch(r"(-?\d{1,5})#?(?:\|[+-]?(\d{1,3}|\?+)\|)?", part) for part in text.split()]
    match = next((m for m in reversed(matches) if m), None)
    if not match:
        return None
    extra = match[2] or ""
    return int(match[1]), int(extra) if extra.isdigit() else 0


def ocr(img: Image.Image) -> list[str]:
    """Read plain text with the OCR built into Windows. Empty when OCR is not available."""
    try:
        from winrt.windows.globalization import Language
        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import DataWriter

        async def recognize():
            rgba = img.convert("RGBA")
            writer = DataWriter()
            writer.write_bytes(rgba.tobytes())
            bitmap = SoftwareBitmap.create_copy_from_buffer(
                writer.detach_buffer(), BitmapPixelFormat.RGBA8, rgba.width, rgba.height
            )
            engine = OcrEngine.try_create_from_language(Language("en-US"))
            return [line.text for line in (await engine.recognize_async(bitmap)).lines] if engine else []

        return asyncio.run(recognize())
    except (ImportError, OSError):
        return []


def read_date(img: Image.Image, scale: float) -> str | None:
    w, h = img.size
    crop = img.crop((round(w - 170 * scale), round(h - 64 * scale), round(w - 30 * scale), round(h - 36 * scale)))
    crop = crop.resize((crop.width * 3, crop.height * 3), Image.Resampling.LANCZOS)
    # OCR sometimes skips short text, so give it an empty margin.
    framed = Image.new("RGB", (crop.width + 160, crop.height + 120), crop.getpixel((2, 2)))
    framed.paste(crop, (80, 60))
    match = re.search(r"\b(" + "|".join(MONTHS) + r")[a-z]*\.?\s*(\d{1,2})?\b", " ".join(ocr(framed)))
    if not match:
        return None
    return f"{match[1]} {match[2]}" if match[2] else match[1]


def second_bar_cells(img: Image.Image, scale: float) -> dict:
    """The second bar's layout: normal stock, build menu stock, or empty when not recognised."""
    gray = img.convert("L")

    def has_line(offset: int) -> bool:
        def brightness(dx: float) -> float:
            x = img.width / 2 + (offset + dx) * scale
            box = (round(x), round(73 * scale), round(x) + max(1, round(scale)), round(88 * scale))
            return ImageStat.Stat(gray.crop(box)).mean[0]

        return max(brightness(dx) for dx in (-2, -1, 0, 1, 2)) - max(brightness(-6), brightness(6)) > 12

    if all(has_line(x) for x in STOCK_LINES):
        return STOCK_CELLS
    if all(has_line(x) for x in BUILD_LINES):
        return BUILD_CELLS
    return {}


def read_state(img: Image.Image) -> dict:
    """The state that could be read. Anything unreadable is left out."""
    scale = img.height / 1080
    templates = load_templates()
    state = {}
    for name, (left, right, (top, bottom)) in {**CELLS, **second_bar_cells(img, scale)}.items():
        box = (img.width / 2 + left * scale, top * scale, img.width / 2 + right * scale, bottom * scale)
        number = read_number(img.crop(tuple(round(v) for v in box)), top == TOP[0], scale, templates)
        if number and _plausible(name, number[0]):
            state[name] = number[0]
            if name == "living_space" and number[1]:
                state["planned_space"] = number[1]
    if len(state) < 4:  # the bar is covered by a menu, or this is not the game screen
        return {}
    if date := read_date(img, scale):
        state["date"] = date
    return state


def _plausible(name: str, value: int) -> bool:
    if name in ("approval", "public_order"):
        return 0 <= value <= 100
    return value >= 0 or name == "living_space"


def read_region_name(img: Image.Image) -> str:
    """The region name at the top centre, for example Nusslohe. Empty when it can't be read."""
    scale, middle = img.height / 1080, img.width / 2
    crop = img.crop((round(middle - 110 * scale), round(20 * scale), round(middle + 130 * scale), round(54 * scale)))
    crop = crop.resize((crop.width * 2, crop.height * 2), Image.Resampling.LANCZOS)
    framed = Image.new("RGB", (crop.width + 120, crop.height + 80), crop.getpixel((2, 2)))
    framed.paste(crop, (60, 40))
    words = re.findall(r"[^\W\d_]{4,}", " ".join(ocr(framed)))
    return " ".join(words[:2])


def read_texts(img: Image.Image) -> list[str]:
    """Text on screen apart from the top bar: building names, panels, descriptions."""
    scale = img.height / 1080
    lines = ocr(img.crop((0, round(100 * scale), img.width, round(img.height - 70 * scale))))
    return [t for t in lines if len(re.sub(r"[^A-Za-z]", "", t)) >= 4 and "EARLY ACCESS" not in t]
