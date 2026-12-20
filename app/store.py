"""Local storage: settings (JSON) and history (SQLite)."""

import json
import shutil
import sqlite3
import threading
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Literal

from PIL import Image
from pydantic import BaseModel, Field, ValidationError

from . import lang
from .lang import tr

KEEP_SHOTS = 200  # older images are deleted so the disk doesn't fill up
DATA = Path(__file__).resolve().parent.parent / "data"

Hotkey = Literal["F6", "F7", "F8", "F9", "F10", "Ctrl+Shift+S", "Ctrl+Shift+T"]


class Settings(BaseModel):
    trigger: Literal["hotkey", "interval"] = "hotkey"
    hotkey: Hotkey = "F8"
    interval_seconds: int = Field(180, ge=15, le=3600)
    overlay_seconds: int = Field(12, ge=5, le=60)
    daily_limit: int = Field(100, ge=0, le=5000)
    paused: bool = False
    language: Literal["id", "en"] = "id"


Amount = Literal["unknown", "none", "normal", "rich"]


class Resources(BaseModel):
    berries: Amount = "unknown"
    animals: Amount = "unknown"
    fish: Amount = "unknown"
    stone: Amount = "unknown"
    iron: Amount = "unknown"
    clay: Amount = "unknown"
    salt: Amount = "unknown"


Building = Literal[
    "Logging Camp", "Woodcutter's Lodge", "Granary", "Storehouse", "Forager Hut", "Hunting Camp", "Fishing Hut",
    "Marketplace", "Well", "Church", "Hitching Post", "Sawpit", "Trading Post", "Farmhouse", "Tavern",
    "Mining Pit", "Bloomery", "Smithy", "Stonecutter Camp", "Clay Furnace", "Tannery", "Dyer's Workshop", "Charcoal Kiln",
]

Good = Literal[
    "Iron Ore", "Iron Slab", "Tools", "Clay", "Rooftiles", "Rubble Stone", "Berries", "Dye", "Meat", "Hides", "Leather",
    "Shoes", "Timber", "Planks", "Firewood", "Charcoal", "Vegetables", "Eggs", "Barley", "Wheat", "Ale", "Weapons",
]


class Region(BaseModel):
    resources: Resources = Resources()
    fertility: Literal["unknown", "good", "medium", "poor"] = "unknown"
    built: list[Building] = Field([], max_length=40)
    exports: list[Good] = Field([], max_length=40)  # what the player currently sells and buys
    imports: list[Good] = Field([], max_length=40)
    note: str = Field("", max_length=300)
    # Recorded by the assistant from the screen:
    building: list[Building] = []  # still under construction
    house_level: int = 0
    auto: list[str] = []  # resources recognised from the screen, not entered by the player
    pending: dict[str, Amount] = {}  # seen, but the player needs to confirm
    bandits_at: str = ""  # when bandits were last seen or mentioned on screen
    state: dict[str, int | str] = {}  # the last numbers from the top bar
    state_at: str = ""


class Store:
    def __init__(self, folder: Path = DATA):
        folder.mkdir(parents=True, exist_ok=True)
        self.folder = folder
        self._settings_file = folder / "settings.json"
        self._games_file = folder / "games.json"
        self._db = folder / "history.db"
        self.shots = folder / "shots"
        self.shots.mkdir(exist_ok=True)
        self._lock = threading.RLock()
        self._broken_copy = ""  # name of the copy of a damaged games.json, if any
        if self._games_file.exists():
            self._drop_old_notes()
        self.settings = self._load_settings()
        lang.use(self.settings.language)
        with closing(self._connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS history (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "created_at TEXT NOT NULL, kind TEXT NOT NULL, question TEXT NOT NULL, "
                "title TEXT NOT NULL, body TEXT NOT NULL, source TEXT NOT NULL, tip_id TEXT NOT NULL)"
            )
            existing = {r["name"] for r in db.execute("PRAGMA table_info(history)")}
            for column in ("state", "region", "shot", "rating", "comment"):  # histories from older versions lack these
                if column not in existing:
                    db.execute(f"ALTER TABLE history ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
            if "game" not in existing:
                # Before this column existed, all history came from the first game.
                db.execute("ALTER TABLE history ADD COLUMN game INTEGER NOT NULL DEFAULT 0")
                db.execute("UPDATE history SET game = ?", (self._games()["games"][0]["id"],))
            db.execute("CREATE TABLE IF NOT EXISTS ai_calls (day TEXT PRIMARY KEY, count INTEGER NOT NULL)")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._db, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def _load_settings(self) -> Settings:
        try:
            return Settings.model_validate_json(self._settings_file.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValidationError):
            return Settings()

    def save_settings(self, settings: Settings) -> None:
        with self._lock:
            tmp = self._settings_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(settings.model_dump(), indent=2), encoding="utf-8")
            tmp.replace(self._settings_file)
            self.settings = settings
            lang.use(settings.language)

    # Region notes are kept per game, because a new game can reuse the same region names.

    def _games(self) -> dict:
        """{"active": id, "games": [{"id", "name", "regions"}]}"""
        try:
            return self._read_games()
        except FileNotFoundError:
            pass
        except ValueError:
            return self._recover_games()
        try:  # notes from before games were kept apart
            regions = json.loads((self.folder / "regions.json").read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            regions = {}
        return {"active": 1, "games": [{"id": 1, "name": tr("Permainan 1", "Game 1"), "regions": regions}]}

    def _read_games(self) -> dict:
        """Raises ValueError when the content is damaged, even if only one region is."""
        data = json.loads(self._games_file.read_text(encoding="utf-8"))
        try:
            if data["active"] not in [g["id"] for g in data["games"]]:
                raise ValueError("the active game is not in the list")
            for game in data["games"]:
                if not isinstance(game["id"], int) or not isinstance(game["name"], str):
                    raise ValueError("a game has no id or name")
                for region in game["regions"].values():
                    Region.model_validate(region)
        except (KeyError, TypeError, AttributeError) as e:
            raise ValueError(f"games.json has the wrong structure: {e!r}") from None
        return data

    def _recover_games(self) -> dict:
        """Keep a copy of the damaged file, then continue with the part that is still readable."""
        with self._lock:
            try:
                return self._read_games()  # another thread may have recovered it already
            except ValueError:
                pass
            copy = self.folder / f"games.broken-{datetime.now():%Y%m%d-%H%M%S-%f}.json"
            shutil.copy2(self._games_file, copy)  # if this fails, stop here and overwrite nothing
            data = self._readable_part()
            self._write_games(data)
            self._broken_copy = copy.name
            return data

    def _readable_part(self) -> dict:
        games = []
        try:
            data = json.loads(self._games_file.read_text(encoding="utf-8"))
            found, active = list(data["games"]), data.get("active")
        except (ValueError, KeyError, TypeError, AttributeError):
            found, active = [], None
        for game in found:
            try:
                if not isinstance(game["id"], int) or not isinstance(game["name"], str):
                    continue
                games.append({"id": game["id"], "name": game["name"],
                              "regions": {name: r for name, r in game["regions"].items() if self._valid_region(r)}})
            except (KeyError, TypeError, AttributeError):
                continue
        games = games or [{"id": 1, "name": tr("Permainan 1", "Game 1"), "regions": {}}]
        return {"active": active if active in [g["id"] for g in games] else games[-1]["id"], "games": games}

    @staticmethod
    def _valid_region(region) -> bool:
        try:
            Region.model_validate(region)
            return True
        except ValidationError:
            return False

    @property
    def warning(self) -> str:
        """Message for the web page, for as long as this program runs."""
        if not self._broken_copy:
            return ""
        return tr(f"Catatan wilayah rusak dan sebagian mungkin tidak terbaca. Berkas aslinya disimpan sebagai data/{self._broken_copy}.",
                  f"The region notes were damaged and some may be missing. The original file was kept as data/{self._broken_copy}.")

    def _write_games(self, data: dict) -> None:
        tmp = self._games_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self._games_file)
        self._drop_old_notes()

    def _drop_old_notes(self) -> None:
        """The old version's regions.json has moved into games.json. Nothing the player deleted may linger there."""
        (self.folder / "regions.json").unlink(missing_ok=True)

    def games(self) -> dict:
        data = self._games()
        return {"active": data["active"],
                "games": [{"id": g["id"], "name": g["name"], "regions": list(g["regions"])} for g in data["games"]]}

    def new_game(self) -> None:
        """Start empty notes. The old ones are kept and can be chosen again."""
        with self._lock:
            data = self._games()
            number = max(g["id"] for g in data["games"]) + 1
            name = tr(f"Permainan {number} (mulai {datetime.now():%d/%m %H.%M})", f"Game {number} (started {datetime.now():%d/%m %H:%M})")
            data["games"].append({"id": number, "name": name, "regions": {}})
            data["active"] = number
            self._write_games(data)

    def use_game(self, game_id: int) -> bool:
        with self._lock:
            data = self._games()
            if game_id not in [g["id"] for g in data["games"]]:
                return False
            data["active"] = game_id
            self._write_games(data)
            return True

    def rename_game(self, game_id: int, name: str) -> bool:
        with self._lock:
            data = self._games()
            game = next((g for g in data["games"] if g["id"] == game_id), None)
            if not game:
                return False
            game["name"] = name
            self._write_games(data)
            return True

    def delete_game(self, game_id: int) -> bool:
        """Delete a game with its region notes, history, and images."""
        with self._lock:
            data = self._games()
            left = [g for g in data["games"] if g["id"] != game_id]
            if len(left) == len(data["games"]):
                return False
            # There must always be one set of notes to write to.
            data["games"] = left or [{"id": game_id + 1, "name": tr("Permainan 1", "Game 1"), "regions": {}}]
            if data["active"] == game_id:
                data["active"] = data["games"][-1]["id"]
            self._write_games(data)
        self._delete_history("game = ?", game_id)
        return True

    def _regions(self) -> dict:
        return self._active_game(self._games())["regions"]

    def region_names(self) -> list[str]:
        return list(self._regions())

    def region(self, name: str, game_id: int | None = None) -> Region | None:
        """None when the region has no notes yet. Without game_id, the game in use."""
        data = self._games()
        wanted = data["active"] if game_id is None else game_id
        try:
            return Region.model_validate(next(g["regions"][name] for g in data["games"] if g["id"] == wanted))
        except (KeyError, StopIteration, ValidationError):
            return None

    def save_region(self, name: str, region: Region) -> None:
        self.update_region(name, lambda _: region)

    def update_region(self, name: str, change: Callable[[Region], Region]) -> Region:
        """Read, change, and save in one go, so automatic notes and player input don't overwrite each other."""
        with self._lock:
            old = self.region(name)
            region = change(old or Region())
            if region != old:
                self._write_region(name, region)
            return region

    def _active_game(self, data: dict) -> dict:
        return next(g for g in data["games"] if g["id"] == data["active"])

    def rename_region(self, old: str, new: str) -> bool:
        """False when the region doesn't exist or the new name is taken."""
        with self._lock:
            data = self._games()
            game = self._active_game(data)
            if old not in game["regions"] or new in game["regions"]:
                return False
            game["regions"] = {new if name == old else name: r for name, r in game["regions"].items()}
            self._write_games(data)
            with closing(self._connect()) as db, db:
                db.execute("UPDATE history SET region = ? WHERE region = ? AND game = ?", (new, old, game["id"]))
            return True

    def delete_region(self, name: str) -> bool:
        """Delete a region with its advice and images."""
        with self._lock:
            data = self._games()
            game = self._active_game(data)
            if game["regions"].pop(name, None) is None:
                return False
            self._write_games(data)
        self._delete_history("region = ? AND game = ?", name, game["id"])
        return True

    def _write_region(self, name: str, region: Region) -> None:
        data = self._games()
        self._active_game(data)["regions"][name] = region.model_dump()
        self._write_games(data)

    def add(self, kind: str, body: str, source: str, title="", question="", tip_id="",
            state: dict | None = None, region: str = "", img: Image.Image | None = None) -> dict:
        """state, region, img: what the assistant saw when it made the advice, for later review."""
        row = {
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "kind": kind, "question": question, "title": title,
            "body": body, "source": source, "tip_id": tip_id,
            "game": self._games()["active"],
            "state": json.dumps(state) if state else "", "region": region, "shot": "", "rating": "", "comment": "",
        }
        with closing(self._connect()) as db, db:
            cur = db.execute(
                "INSERT INTO history (created_at, kind, question, title, body, source, tip_id, state, region, game) "
                "VALUES (:created_at, :kind, :question, :title, :body, :source, :tip_id, :state, :region, :game)",
                row,
            )
            # Still the same transaction, so the web page never sees advice whose image is not saved yet.
            if img and self._save_shot(cur.lastrowid, img):
                row["shot"] = "1"
                db.execute("UPDATE history SET shot = '1' WHERE id = ?", (cur.lastrowid,))
                self._drop_old_shots(db)
        return {"id": cur.lastrowid, **row}

    def shot_path(self, tip_id: int, small: bool = False) -> Path:
        return self.shots / f"{tip_id}{'-kecil' if small else ''}.jpg"

    def _save_shot(self, tip_id: int, img: Image.Image) -> bool:
        try:
            for small, size in ((False, 1920), (True, 480)):
                copy = img.copy()
                copy.thumbnail((size, size))
                copy.save(self.shot_path(tip_id, small), "JPEG", quality=82)
            return True
        except OSError:  # disk full etc.: the advice must still appear
            self._delete_shot(tip_id)
            return False

    def _delete_shot(self, tip_id: int) -> None:
        for small in (False, True):
            try:
                self.shot_path(tip_id, small).unlink(missing_ok=True)
            except OSError:
                pass

    def _drop_old_shots(self, db: sqlite3.Connection) -> None:
        old = db.execute("SELECT id FROM history WHERE shot = '1' ORDER BY id DESC LIMIT -1 OFFSET ?", (KEEP_SHOTS,))
        for row in old.fetchall():
            self._delete_shot(row["id"])
            db.execute("UPDATE history SET shot = '' WHERE id = ?", (row["id"],))

    def rate(self, tip_id: int, rating: str, comment: str) -> bool:
        with closing(self._connect()) as db, db:
            cur = db.execute("UPDATE history SET rating = ?, comment = ? WHERE id = ? AND kind = 'tip'",
                             (rating, comment, tip_id))
            return cur.rowcount == 1

    def history(self, kind: str, limit: int = 200, this_game: bool = False) -> list[dict]:
        """Newest first. this_game: only from the game in use."""
        only = "AND game = ?" if this_game else ""
        values = (kind, self._games()["active"], limit) if this_game else (kind, limit)
        with closing(self._connect()) as db:
            rows = db.execute(f"SELECT * FROM history WHERE kind = ? {only} ORDER BY id DESC LIMIT ?", values)
            return [dict(r) for r in rows]

    def delete(self, kind: str, row_id: int) -> bool:
        return self._delete_history("kind = ? AND id = ?", kind, row_id) == 1

    def clear(self, kind: str) -> None:
        self._delete_history("kind = ?", kind)

    def _delete_history(self, where: str, *values) -> int:
        """Delete history with its images."""
        with closing(self._connect()) as db, db:
            ids = [r["id"] for r in db.execute(f"SELECT id FROM history WHERE {where}", values)]
            db.execute(f"DELETE FROM history WHERE {where}", values)
        for row_id in ids:
            self._delete_shot(row_id)
        return len(ids)

    def last_shown(self) -> dict[str, int]:
        """tip_id -> last history id, to avoid repeating tips."""
        with closing(self._connect()) as db:
            rows = db.execute("SELECT tip_id, MAX(id) AS last FROM history WHERE tip_id != '' GROUP BY tip_id")
            return {r["tip_id"]: r["last"] for r in rows}

    def shown_within(self, minutes: int) -> set[str]:
        since = (datetime.now() - timedelta(minutes=minutes)).isoformat(timespec="seconds")
        with closing(self._connect()) as db:
            rows = db.execute("SELECT DISTINCT tip_id FROM history WHERE tip_id != '' AND created_at >= ?", (since,))
            return {r["tip_id"] for r in rows}

    def ai_calls_today(self) -> int:
        with closing(self._connect()) as db:
            row = db.execute("SELECT count FROM ai_calls WHERE day = ?", (date.today().isoformat(),)).fetchone()
            return row["count"] if row else 0

    def reserve_ai_call(self) -> bool:
        """Count one AI call. False when the daily limit is used up."""
        day = date.today().isoformat()
        with closing(self._connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO ai_calls VALUES (?, 0)", (day,))
            cur = db.execute(
                "UPDATE ai_calls SET count = count + 1 WHERE day = ? AND count < ?",
                (day, self.settings.daily_limit),
            )
            return cur.rowcount == 1
