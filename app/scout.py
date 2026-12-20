"""Recognises what a region contains from the screen: resource icons on the map, panel titles, and "construction finished" messages.

Only what is really visible is recorded. When in doubt, it is flagged for the player to confirm.
"""

import re
import threading
from dataclasses import dataclass, field
from datetime import datetime
from difflib import get_close_matches
from functools import lru_cache
from pathlib import Path
from typing import get_args

import numpy as np
from PIL import Image

from .store import Building, Region

ICONS = Path(__file__).parent / "knowledge" / "icons.png"
ICON_NAMES = ["berries", "stone", "pickaxe", "animals"]  # order in icons.png
SIZE = 34  # the square inside the icon circle, on a 1080-high screen
MATCH = 0.80
BUILDINGS = list(get_args(Building))
TOOLTIPS = {"berries": r"berr(?:y|ies)", "animals": r"(?:wild )?animals", "fish": r"fish\w*", "iron": r"iron(?: ore)?",
            "clay": r"clay", "stone": r"(?:rubble )?stone", "salt": r"salt"}
RING = 25  # half the width of the circle search box
RING_MATCH = 0.72
LEARNABLE = ("fish", "salt", "clay", "iron", "bandits", "ignore")  # the player's answers for unknown icons


@dataclass
class Sighting:
    icons: dict[str, str] = field(default_factory=dict)  # icon name -> "normal" or "rich"
    named: set[str] = field(default_factory=set)  # resources named in a cursor tooltip
    built: set[str] = field(default_factory=set)
    building: set[str] = field(default_factory=set)
    house_level: int = 0
    bandits: bool = False


@lru_cache(1)
def _templates() -> list[np.ndarray]:
    sheet = np.asarray(Image.open(ICONS).convert("L"), dtype=np.float32)
    return [sheet[:, i * SIZE:(i + 1) * SIZE] for i in range(len(ICON_NAMES))]


def _match(gray: np.ndarray, template: np.ndarray) -> np.ndarray:
    """Similarity -1..1 at each position. Not affected by how bright or dark the icon is."""
    h, w = gray.shape
    n = template.size
    t = template - template.mean()
    cross = np.fft.irfft2(np.fft.rfft2(gray) * np.conj(np.fft.rfft2(t, (h, w))), (h, w))[:h - SIZE + 1, :w - SIZE + 1]

    def window_sum(a: np.ndarray) -> np.ndarray:
        c = np.pad(a.astype(np.float64), ((1, 0), (1, 0))).cumsum(0).cumsum(1)
        return c[SIZE:, SIZE:] - c[:-SIZE, SIZE:] - c[SIZE:, :-SIZE] + c[:-SIZE, :-SIZE]

    variance = window_sum(gray ** 2) - window_sum(gray) ** 2 / n
    scale = np.sqrt(np.maximum(variance, n * 30.0)) * np.sqrt((t ** 2).sum())  # flat areas are ignored
    return cross / scale


def _normalized(img: Image.Image) -> Image.Image:
    img = img.convert("RGB")
    if img.height == 1080:
        return img
    return img.resize((round(img.width * 1080 / img.height), 1080), Image.Resampling.LANCZOS)


def _same_icon(a: np.ndarray, b: np.ndarray) -> bool:
    """Compare two icon crops, allowing a 2 pixel shift."""
    inner = b[2:-2, 2:-2].astype(np.float32)
    inner = inner - inner.mean()
    best = 0.0
    for dy in range(5):
        for dx in range(5):
            part = a[dy:dy + SIZE - 4, dx:dx + SIZE - 4].astype(np.float32)
            part = part - part.mean()
            best = max(best, float((part * inner).sum() / (np.sqrt((part ** 2).sum() * (inner ** 2).sum()) + 1e-6)))
    return best > MATCH


@lru_cache(1)
def _ring_template() -> tuple[np.ndarray, np.ndarray]:
    yy, xx = np.mgrid[-RING:RING + 1, -RING:RING + 1]
    distance = np.hypot(yy, xx)
    mask = ((distance >= 13) & (distance <= 23)).astype(np.float64)
    ring = ((distance >= 16.5) & (distance <= 20.5)).astype(np.float64)
    return mask, (ring - ring[mask > 0].mean()) * mask


def find_rings(img: Image.Image) -> list[tuple[int, int]]:
    """Centres of all circular map icons, whatever is drawn inside them."""
    top, bottom = 100, 1000
    bright = np.asarray(_normalized(img), dtype=np.float64).max(axis=2)[top:bottom]
    mask, ring = _ring_template()
    h, w = bright.shape

    def correlate(image: np.ndarray, kernel: np.ndarray) -> np.ndarray:
        full = np.fft.irfft2(np.fft.rfft2(image) * np.conj(np.fft.rfft2(kernel, (h, w))), (h, w))
        return full[:h - 2 * RING, :w - 2 * RING]

    n = mask.sum()
    variance = np.maximum(correlate(bright ** 2, mask) - correlate(bright, mask) ** 2 / n, n * 60)
    score = correlate(bright, ring) / np.sqrt(variance * (ring ** 2).sum())
    centers = []
    for _ in range(12):
        y, x = np.unravel_index(score.argmax(), score.shape)
        if score[y, x] < RING_MATCH:
            break
        centers.append((int(x) + RING, int(y) + RING + top))
        score[max(0, y - 30):y + 30, max(0, x - 30):x + 30] = -1
    return centers


class IconBook:
    """Icons learned from the player's answers, and new icons waiting for an answer."""

    def __init__(self, folder: Path):
        self.folder = folder
        self._lock = threading.Lock()
        self._seen_once: list[np.ndarray] = []

    def _load(self, path: Path) -> np.ndarray:
        with Image.open(path) as img:
            width, height = img.size
            box = ((width - SIZE) // 2, (height - SIZE) // 2)
            return np.asarray(img.convert("L").crop((*box, box[0] + SIZE, box[1] + SIZE)), dtype=np.float32)

    def learned(self) -> list[tuple[str, np.ndarray]]:
        return [(p.stem.split("-")[0], self._load(p)) for p in sorted(self.folder.glob("*-*.png")) if p.stem.split("-")[0] in LEARNABLE]

    def waiting(self) -> list[dict]:
        """File names: baru-<number>-<normal|rich|luar>.png (baru = new, luar = outside the region)."""
        return [{"id": int(p.stem.split("-")[1]), "amount": p.stem.split("-")[2]} for p in sorted(self.folder.glob("baru-*-*.png"))]

    def path(self, icon_id: int) -> Path | None:
        return next(self.folder.glob(f"baru-{int(icon_id)}-*.png"), None)

    def observe(self, img: Image.Image, known: list[tuple[str, int, int, bool, float]]) -> None:
        """Save an unknown circle. It must be seen twice, so chance matches are left out."""
        img = _normalized(img)
        rgb = np.asarray(img, dtype=np.float32)
        gray = img.convert("L")
        border = _border(img)
        with self._lock:
            for x, y in find_rings(img):
                if any(abs(x - k[1]) < 25 and abs(y - k[2]) < 25 for k in known):
                    continue
                half = SIZE // 2
                patch = np.asarray(gray.crop((x - half, y - half, x + half, y + half)), dtype=np.float32)
                saved = [t for _, t in self.learned()] + [self._load(p) for p in self.folder.glob("baru-*-*.png")] + _templates()
                if any(_same_icon(patch, other) for other in saved):
                    continue
                if not any(_same_icon(patch, other) for other in self._seen_once):
                    self._seen_once = [*self._seen_once[-20:], patch]
                    continue
                self.folder.mkdir(parents=True, exist_ok=True)
                number = 1 + max([int(p.stem.split("-")[1]) for p in self.folder.glob("*-*.png")], default=0)
                amount = "luar" if _outside(border, x, y) else "rich" if _has_crown(rgb, x, y) else "normal"
                img.crop((x - 36, y - 36, x + 36, y + 36)).save(self.folder / f"baru-{number}-{amount}.png")

    def answer(self, icon_id: int, name: str) -> str | None:
        """Name an icon. Returns its amount (normal, rich, or luar when it lies in a neighbouring region), or None when the icon is gone."""
        with self._lock:
            path = self.path(icon_id)
            if not path or name not in LEARNABLE:
                return None
            amount = path.stem.split("-")[2]
            path.replace(self.folder / f"{name}-{icon_id}.png")
            return amount


def find_icons(img: Image.Image, learned: list[tuple[str, np.ndarray]] = ()) -> list[tuple[str, int, int, bool, float]]:
    """(name, x, y, has a crown, similarity) at 1080 screen size."""
    img = _normalized(img)
    rgb = np.asarray(img, dtype=np.float32)
    top, bottom = 100, 1000
    gray = np.asarray(img.convert("L"), dtype=np.float32)[top:bottom]
    found = []
    for name, template in [*zip(ICON_NAMES, _templates()), *learned]:
        score = _match(gray, template)
        for _ in range(6):
            y, x = np.unravel_index(score.argmax(), score.shape)
            if score[y, x] < MATCH:
                break
            cx, cy = int(x) + SIZE // 2, int(y) + SIZE // 2 + top
            found.append((name, cx, cy, _has_crown(rgb, cx, cy), round(float(score[y, x]), 2)))
            score[max(0, y - 30):y + 30, max(0, x - 30):x + 30] = -1
    return found


def _has_crown(rgb: np.ndarray, x: int, y: int) -> bool:
    """A gold crown sits on top of the circle."""
    patch = rgb[max(0, y - 33):y - 24, max(0, x - 8):x + 9]
    if patch.size == 0:
        return False
    r, g, b = (patch[..., i] for i in range(3))
    return float(((r > b * 1.5) & (r > g * 1.08) & (r > 30)).mean()) > 0.5


def _border(img: Image.Image) -> np.ndarray:
    """Pixel map of the red region border, at half of the 1080 screen size."""
    img = _normalized(img)
    small = np.asarray(img.resize((img.width // 2, 540)), dtype=np.int16)
    r, g, b = (small[..., i] for i in range(3))
    red = (r > 85) & (r > g * 1.5) & (r > b * 1.45) & (b > g * 0.8)  # dark red, not the orange of soil or leaves
    red[:50] = red[490:] = False  # top bar and bottom menu
    middle = small.shape[1] // 2
    red[:80, middle - 40:middle + 40] = False  # warning badges
    red[:110, -150:] = False  # portrait
    thick = red.copy()  # widened a little, because the line is thin in the distance
    for shift, axis in ((1, 0), (-1, 0), (1, 1), (-1, 1)):
        thick |= np.roll(red, shift, axis)
    return thick


def _outside(border: np.ndarray, x: int, y: int) -> bool:
    """The straight line from the screen centre to the icon crosses the border, so the icon is in another region."""
    middle_x, middle_y = border.shape[1] / 2, border.shape[0] / 2
    dx, dy = x / 2 - middle_x, y / 2 - middle_y
    length = float(np.hypot(dx, dy))
    if length < 40:
        return False
    t = np.linspace(0, 1 - 16 / length, int(length * 2))  # stop before the icon's own circle
    xs = np.clip((middle_x + dx * t).astype(int), 0, border.shape[1] - 1)
    ys = np.clip((middle_y + dy * t).astype(int), 0, border.shape[0] - 1)
    return int(border[ys, xs].sum()) >= 2


def _building(text: str) -> str | None:
    text = re.sub(r"\(.*", "", text).strip()
    match = get_close_matches(text, BUILDINGS, 1, 0.88)
    return match[0] if match else None


def read_events(lines: list[str], region: str) -> Sighting:
    """lines: text on screen, top to bottom."""
    seen = Sighting()
    joined = " | ".join(lines)
    for name in re.findall(r"Construction finished\W*\(((?:[^()]|\([^()]*\))*)\)", joined):
        if house := re.search(r"Plot \(?\s*Leve[l1I]\s*(\d)", name):
            seen.house_level = max(seen.house_level, int(house[1]))
        elif building := _building(name):
            seen.built.add(building)
    for name in re.findall(r"([A-Za-z' ]+) \(under construction", joined):
        if building := _building(name):
            seen.building.add(building)
    for resource, pattern in TOOLTIPS.items():
        if found := re.search(rf"\b(rich )?(?:{pattern})(?: deposit\b|\s*\(\d+\s*/\s*\d+\))", joined, re.I):
            seen.named.add(resource)
            if found[1]:
                seen.icons[resource] = "rich"
    seen.bandits = bool(re.search(r"\bbandits?\b", joined, re.I))

    # An open panel shows the building title next to the region name. The name alone is not enough,
    # because cards in the build menu also show names of buildings that don't exist yet.
    for i, line in enumerate(lines[:6]):
        title = line
        if region and line.endswith(region):
            title = line[: -len(region)].strip()
        elif not (region and i + 1 < len(lines) and lines[i + 1].strip() == region):
            continue
        if building := _building(title):
            waiting = "Construction Priority" in joined
            (seen.building if waiting else seen.built).add(building)
    return seen


def merge(region: Region, seen: Sighting) -> Region:
    """Merge what was seen into the region notes. The player's own input is never overwritten."""
    region = region.model_copy(deep=True)
    for name in seen.named & {"iron", "clay", "salt"}:  # a cursor tooltip settles which mine the pickaxe icon means
        if getattr(region.resources, name) == "unknown" and "pickaxe" in region.pending:
            setattr(region.resources, name, region.pending.pop("pickaxe"))
            region.auto = sorted({*region.auto, name})
    for name, amount in seen.icons.items():
        if name in ("ignore", "bandits"):
            continue
        if name == "pickaxe":  # mine icon: the picture alone doesn't tell which kind it is
            if not any(getattr(region.resources, k) in ("normal", "rich") for k in ("iron", "clay", "salt")):
                region.pending["pickaxe"] = _higher(region.pending.get("pickaxe"), amount)
            continue
        known = getattr(region.resources, name)
        if known == "none":
            region.pending[name] = _higher(region.pending.get(name), amount)
        elif known == "unknown" or (known == "normal" and amount == "rich" and name in region.auto):
            setattr(region.resources, name, amount)
            region.pending.pop(name, None)
            region.auto = sorted({*region.auto, name})
    for name in seen.named:
        if getattr(region.resources, name) == "unknown":
            setattr(region.resources, name, "normal")
            region.auto = sorted({*region.auto, name})
    region.built = sorted({*region.built, *seen.built}, key=BUILDINGS.index)
    region.building = sorted({*region.building, *seen.building} - {*region.built}, key=BUILDINGS.index)
    if seen.bandits or "bandits" in seen.icons:
        region.bandits_at = datetime.now().isoformat(timespec="seconds")
    region.house_level = max(region.house_level, seen.house_level)
    return region


def _higher(old: str | None, new: str) -> str:
    return "rich" if "rich" in (old, new) else new


def look(img: Image.Image, lines: list[str], region: str, book: IconBook | None = None) -> Sighting:
    seen = read_events(lines, region)
    icons = find_icons(img, book.learned() if book else [])
    if book:
        book.observe(img, icons)
    border = _border(img)
    for name, x, y, crown, _ in icons:
        if name != "bandits" and _outside(border, x, y):
            continue  # belongs to a neighbour. Bandits still count because they can come from outside.
        if seen.icons.get(name) != "rich":
            seen.icons[name] = "rich" if crown else "normal"
    return seen
