"""Draws the advice box in the style of a Manor Lords panel: dark blue ribbon, bronze frame, parchment."""

import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONTS = Path(__file__).parent / "static" / "fonts"
WIDTH, HEADER, PAD, BAR = 380, 44, 18, 4
RIBBON_TOP, RIBBON_BOTTOM = (52, 68, 86), (32, 43, 56)
PAPER, PAPER_EDGE = (228, 214, 182), (190, 168, 126)
BRONZE, GOLD, OUTLINE = (150, 116, 66), (214, 176, 104), (24, 20, 16)
CREAM, INK, FADED = (247, 238, 218), (45, 33, 22), (98, 76, 50)


class Face:
    """Lettering similar to the game's. Digits come from Cardo, because the "1" in IM Fell looks like an I."""

    def __init__(self, size: int):
        self.letters = ImageFont.truetype(str(FONTS / "IMFePIrm28P.ttf"), size)
        self.digits = ImageFont.truetype(str(FONTS / "Cardo-Bold.ttf"), round(size * 0.9))

    def _runs(self, text: str):
        return [(run, self.digits if run[0].isdigit() else self.letters) for run in re.findall(r"[0-9]+|[^0-9]+", text)]

    def getlength(self, text: str) -> float:
        return sum(font.getlength(run) for run, font in self._runs(text))

    def draw(self, draw: ImageDraw.ImageDraw, x: float, baseline: float, text: str, fill: tuple) -> None:
        for run, font in self._runs(text):
            draw.text((x, baseline), run, font=font, fill=fill, anchor="ls")
            x += font.getlength(run)


def _wrap(text: str, font: Face, width: int) -> list[str]:
    lines = [""]
    for word in text.split():
        candidate = f"{lines[-1]} {word}".strip()
        if font.getlength(candidate) <= width or not lines[-1]:
            lines[-1] = candidate
        else:
            lines.append(word)
    return lines


def _paper(w: int, h: int) -> Image.Image:
    """Slightly fibrous paper that darkens at the edges."""
    center = Image.new("L", (w, h), 0)
    margin = max(4, min(w, h) // 14)
    ImageDraw.Draw(center).rectangle((margin, margin, w - margin, h - margin), fill=255)
    paper = Image.composite(
        Image.new("RGB", (w, h), PAPER), Image.new("RGB", (w, h), PAPER_EDGE),
        center.filter(ImageFilter.GaussianBlur(margin)),
    )
    grain = Image.effect_noise((w // 2 + 1, h // 2 + 1), 40).resize((w, h), Image.Resampling.BICUBIC)
    return Image.blend(paper, Image.merge("RGB", [grain] * 3), 0.045)


def render(entry: dict, scale: float) -> Image.Image:
    px = lambda n: max(1, round(n * scale))
    title_font = Face(px(23))
    body_font = Face(px(19.5))
    source_font = Face(px(15.5))
    w, pad = px(WIDTH), px(PAD)
    title = _wrap(entry["title"], title_font, w - 2 * pad)
    body = _wrap(entry["body"], body_font, w - 2 * pad)

    header = max(px(HEADER), len(title) * px(26) + px(18))
    body_top = header + px(14)
    source_top = body_top + len(body) * px(23) + px(10)
    h = source_top + px(18) + px(14) + px(BAR)

    img = Image.new("RGB", (w, h), OUTLINE)
    img.paste(_paper(w, h - header), (0, header))
    ribbon = Image.linear_gradient("L").resize((w, header))
    img.paste(Image.composite(Image.new("RGB", (w, header), RIBBON_BOTTOM),
                              Image.new("RGB", (w, header), RIBBON_TOP), ribbon), (0, 0))
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, header - px(2), w, header), fill=BRONZE)
    draw.rectangle((0, 0, w - 1, h - 1), outline=OUTLINE, width=px(1))
    draw.rectangle((px(1), px(1), w - 1 - px(1), h - 1 - px(1)), outline=BRONZE, width=px(2))
    img.paste(_diamond(px(13)), (w // 2 - px(13) // 2, header - px(1) - px(13) // 2), _diamond(px(13)).getchannel("A"))

    y = (header - len(title) * px(26)) // 2 + px(19)
    for line in title:
        title_font.draw(draw, pad, y, line, CREAM)
        y += px(26)
    for i, line in enumerate(body):
        body_font.draw(draw, pad, body_top + i * px(23) + px(17), line, INK)
    source_font.draw(draw, pad, source_top + px(13), entry["source"], FADED)
    return img


def _diamond(size: int) -> Image.Image:
    big = Image.new("RGBA", (size * 4, size * 4))
    m = size * 2
    ImageDraw.Draw(big).polygon([(m, 0), (m * 2, m), (m, m * 2), (0, m)], fill=GOLD, outline=OUTLINE, width=4)
    return big.resize((size, size), Image.Resampling.LANCZOS)
