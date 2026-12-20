"""Connects the trigger (hotkey/interval), the advice sources, the history, and the advice box."""

import ctypes
import threading
import time
from datetime import datetime
from difflib import get_close_matches
from ctypes import wintypes
from typing import Callable

from . import advisor, capture, coach, providers, scout, screen
from .lang import tr
from .store import Region, Store

MODIFIERS = {"Ctrl": 0x2, "Shift": 0x4}
WM_HOTKEY = 0x0312
REPEAT_MINUTES = 15  # the same advice is not shown again within this time
AI_REST_SECONDS = 600
KEEP_STOCK_SECONDS = 120
HOLD_SECONDS = 300  # advice finished while the player is in another window is held for at most this long
SCAN_SECONDS = 15  # time between recordings of the region


def parse_hotkey(name: str) -> tuple[int, int]:
    *mods, key = name.split("+")
    code = 0x6F + int(key[1:]) if len(key) > 1 else ord(key)  # F1 = 0x70
    return sum(MODIFIERS[m] for m in mods) | 0x4000, code  # 0x4000 = don't repeat while held down


class Engine:
    def __init__(self, store: Store, show: Callable[[dict, tuple | None], None]):
        self.store = store
        self.show = show
        self.notice = ""  # the last problem, shown on the web page
        self.game_active = False
        self.state: dict = {}  # the last village state that was read
        self.state_at = 0.0
        self._new_name = ""
        self.new_game_noticed = False
        self._game_chosen = False
        self.icons = scout.IconBook(store.folder / "icons")
        self._seen: dict = {}  # what the current advice is based on, saved to the history with it
        self._stock: dict[str, tuple[int, float]] = {}  # stock numbers and when they were read
        self.region_name = (store.region_names() or [""])[-1]
        self._ai_rest_until = 0.0
        self.last_images: list[bytes] = []
        self.last_capture_at = 0.0
        self._busy = threading.Lock()
        self._held: tuple[dict, float] | None = None  # advice that has not been shown yet
        self._stop = threading.Event()

    @property
    def busy(self) -> bool:
        return self._busy.locked()

    @property
    def region(self) -> Region | None:
        return self.store.region(self.region_name)

    def start(self) -> None:
        threading.Thread(target=self._watch, daemon=True).start()
        threading.Thread(target=self._scan_loop, daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    # --- Advice ---

    def active_model(self) -> tuple[providers.Provider, str, bool] | None:
        """(provider, model, can read images). None when nothing is chosen or the model is not proven to work."""
        try:
            provider, model = providers.get_active()
        except providers.ProviderError:
            return None
        result = providers.load_results().get(provider.name, {}).get(model)
        if not result or (result.get("error") and not result.get("vision")):
            return None
        return provider, model, bool(result.get("vision"))

    def make_tip(self, requested: bool) -> dict | None:
        """requested: the player pressed the hotkey, so always give them something."""
        if not self._busy.acquire(blocking=False):
            if requested:
                self._show_waiting()
            return None
        self._held = None
        try:
            if not capture.game_rect():
                return None
            try:
                img = capture.grab_game()
                state = screen.read_state(img)
                self.notice = ""
            except capture.CaptureError as e:
                img, state = None, {}
                self.notice = str(e)
            if state:
                state = self._remember(img, state)
            self._seen = {"state": state, "region": self.region_name, "img": img}
            entry = self._choose(img, state, requested)
            if entry:
                self._held = entry, time.monotonic()
                self._show_held()
            return entry
        finally:
            self._busy.release()

    def _show_held(self) -> None:
        """The player may have switched windows while the AI was thinking. The advice appears when they return to the game."""
        held = self._held
        if held and (rect := capture.game_rect()):
            self._held = None
            if time.monotonic() - held[1] < HOLD_SECONDS:
                self.show(held[0], rect)

    def _show_waiting(self) -> None:
        """The AI can take almost a minute. Without this, the key feels broken."""
        if rect := capture.game_rect():
            self.show({
                "title": tr("Sedang menyiapkan saran", "Preparing your advice"),
                "body": tr("AI sedang membaca layarmu. Ini bisa memakan waktu sampai satu menit. Silakan lanjut bermain, sarannya akan muncul di sini.",
                           "The AI is reading your screen. This can take up to a minute. Keep playing, the advice will appear here."),
                "source": "",
            }, rect)

    # --- Remembering the region ---

    def _scan_loop(self) -> None:
        while not self._stop.wait(SCAN_SECONDS):
            if self.store.settings.paused or not capture.game_rect() or self.busy:
                continue
            try:
                self.scan()
            except capture.CaptureError:
                pass  # the player just switched windows
            except Exception as e:
                self.notice = tr(f"Gagal mencatat isi wilayah: {e}", f"Could not record the region: {e}")

    def scan(self) -> None:
        """Record what is visible on screen without showing the player anything."""
        img = capture.grab_game()
        state = screen.read_state(img)
        if not state:
            return  # main menu or another screen
        state = self._remember(img, state)
        if not self.region_name or self._new_name:
            return  # the name on screen is not certain yet, so don't record it under another region
        seen = scout.look(img, screen.read_texts(img), self.region_name, self.icons)

        def change(region: Region) -> Region:
            region = scout.merge(region, seen)
            if state != region.state:
                region.state, region.state_at = state, datetime.now().isoformat(timespec="seconds")
            return region

        self.store.update_region(self.region_name, change)

    def _remember(self, img, state: dict) -> dict:
        # The build menu hides part of the stock, so use the previous reading while it is still fresh.
        name = self._same_region(screen.read_region_name(img))
        if not self._new_name and self._looks_like_new_game(name or self.region_name, state):
            self.store.new_game()
            self.forget()
            self.new_game_noticed = True
            self.region_name = name
        if name and name != self.region_name:
            self.region_name = name
            self._stock.clear()
        self.state, self.state_at = self._fill_hidden_stock(state, time.time()), time.time()
        return self.state

    def _looks_like_new_game(self, name: str, state: dict) -> bool:
        """A developed village suddenly returns to the starting state: 5 families, none of them working."""
        old = self.store.region(name) if name else None
        if not old or self._game_chosen:
            return False
        fresh = (state.get("unassigned"), state.get("assigned")) == (5, 0) and state.get("living_space", 0) <= -5
        progressed = bool(old.built or old.house_level or old.state.get("assigned"))
        return fresh and progressed

    def forget(self) -> None:
        """Clear the short-term memory when switching games."""
        self.state, self.state_at = {}, 0.0
        self._stock.clear()
        self._new_name = ""
        self.region_name = (self.store.region_names() or [""])[-1]
        self.new_game_noticed = False

    def region_changed(self, old: str, new: str = "") -> None:
        """The player renamed or deleted a region (new is empty when deleted)."""
        if self.region_name == old:
            self.region_name = new or (self.store.region_names() or [""])[-1]

    def choose_game(self, game_id: int | None) -> bool:
        """The player's choice. None = a new game."""
        if game_id is None:
            self.store.new_game()
        elif not self.store.use_game(game_id):
            return False
        self.forget()
        self._game_chosen = True  # so automatic detection doesn't undo it
        return True

    def _same_region(self, name: str) -> str:
        """A slightly misread name counts as the same region. A new name must be read twice in a row."""
        known = self.store.region_names()
        if match := get_close_matches(name, known, 1, 0.85):
            self._new_name = ""
            return match[0]
        confirmed = not known or name == self._new_name
        self._new_name = "" if confirmed else name
        return name if confirmed else ""

    def known_state(self) -> tuple[dict, str]:
        """The latest numbers, or the ones saved the last time the game was played."""
        region = self.region
        if self.state:
            return self.state, datetime.fromtimestamp(self.state_at).isoformat(timespec="seconds")
        return (region.state, region.state_at) if region else ({}, "")

    def _fill_hidden_stock(self, state: dict, now: float) -> dict:
        """Each number keeps its own age, so old stock is not carried along forever."""
        stock_keys = screen.STOCK_CELLS.keys() | screen.BUILD_CELLS.keys()
        self._stock.update({k: (state[k], now) for k in stock_keys & state.keys()})
        kept = {k: value for k, (value, at) in self._stock.items() if now - at < KEEP_STOCK_SECONDS}
        return {**kept, **state}

    def _choose(self, img, state: dict, requested: bool) -> dict | None:
        """Order: urgent matters from the numbers on screen, AI, other advice from the screen, then built-in tips."""
        recent = self.store.shown_within(REPEAT_MINUTES)
        fresh = [a for a in coach.advise(state, self.region) if a.id not in recent]
        if fresh and fresh[0].priority >= coach.URGENT:
            return self._save_advice(fresh[0])
        if img:
            tip, judged = self._try_ai(img, state, requested)
            if tip:
                return tip
            if judged and not requested:
                return None  # the AI looked and found nothing important
        if fresh:
            return self._save_advice(fresh[0])
        if self.region:  # the region is known: repeat personal advice instead of giving generic tips
            if not requested:
                return None
            personal = coach.advise(state or self.region.state, self.region)
            last = self.store.last_shown()
            if personal:
                return self._save_advice(min(personal, key=lambda a: last.get(a.id, 0)))
        if not state and not requested:
            return None  # a menu or another screen, don't interrupt
        tip = advisor.book_tip(self.store.last_shown(), state, allow_repeat=requested)
        if not tip:
            return None
        return self.store.add("tip", tip["body"], tip["source"], title=tip["title"], tip_id=tip["id"], **self._seen)

    def _save_advice(self, advice: coach.Advice) -> dict:
        return self.store.add("tip", advice.body, tr("Dari angka di layarmu", "From the numbers on your screen"), title=advice.title, tip_id=advice.id,
                              **self._seen)

    def _try_ai(self, img, state: dict, requested: bool) -> tuple[dict | None, bool]:
        """(advice, whether the AI managed to judge)."""
        active = self.active_model()
        if not active or time.monotonic() < self._ai_rest_until:
            return None, False
        provider, model, sees = active
        images = capture.prepare(img) if sees else []
        texts = screen.read_texts(img)
        if not images and not state:
            return None, False
        if images:
            self.last_images, self.last_capture_at = images, time.time()
        if not self.store.reserve_ai_call():
            self.notice = tr("Batas panggilan AI hari ini sudah habis. Saran tetap berjalan dari angka di layar.", "Today's AI call limit is used up. Advice still works from the numbers on screen.")
            return None, False
        if requested:
            self._show_waiting()
        recent = [h["title"] for h in self.store.history("tip", 10, this_game=True)]
        try:
            tip = advisor.ai_tip(provider, model, images, state, texts, recent, self.region_name, self.region)
        except providers.ProviderError as e:
            self._ai_rest_until = time.monotonic() + AI_REST_SECONDS  # don't make the player wait for the same error again
            self.notice = tr(f"AI gagal, jadi diistirahatkan 10 menit. Saran tetap berjalan dari angka di layar. {e}",
                             f"The AI failed, so it is paused for 10 minutes. Advice still works from the numbers on screen. {e}")
            return None, False
        if not tip:
            return None, True
        return self.store.add("tip", tip["body"], f"AI: {model}", title=tip["title"], **self._seen), True

    def model_changed(self) -> None:
        self._ai_rest_until = 0.0
        self.notice = ""

    def ask(self, question: str, with_screenshot: bool) -> dict:
        provider, model = providers.get_active()
        active = self.active_model()
        images = self.last_images if with_screenshot and active and active[2] else []
        past = self.store.history("question", 4, this_game=True)[::-1]
        if not self.store.reserve_ai_call():
            raise providers.ProviderError(tr("Batas panggilan AI hari ini sudah habis. Batasnya bisa dinaikkan di Pengaturan.", "Today's AI call limit is used up. You can raise it in Settings."))
        text = advisor.answer(provider, model, question, past, images, self.known_state()[0], self.region_name, self.region)
        return self.store.add("question", text, f"AI: {model}", question=question)

    # --- Triggers ---

    def _watch(self) -> None:
        """The hotkey is only registered while the game is active, so it is not taken from other programs."""
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        msg = wintypes.MSG()
        registered = failed = None
        active_seconds, last = 0.0, time.monotonic()
        while not self._stop.wait(0.1):
            now = time.monotonic()
            elapsed, last = now - last, now
            settings = self.store.settings
            self.game_active = capture.game_rect() is not None
            running = self.game_active and not settings.paused
            if running and self._held:
                self._show_held()

            wanted = settings.hotkey if running and settings.trigger == "hotkey" else None
            if wanted != failed:
                failed = None
            if wanted != registered and (wanted is None or wanted != failed):
                if registered:
                    user32.UnregisterHotKey(None, 1)
                    registered = None
                if wanted:
                    if user32.RegisterHotKey(None, 1, *parse_hotkey(wanted)):
                        registered = wanted
                    else:
                        failed = wanted
                        self.notice = tr(f"Tombol {wanted} sudah dipakai program lain. Pilih tombol lain di Pengaturan.",
                                         f"{wanted} is already used by another program. Choose another key in Settings.")

            while user32.PeekMessageW(ctypes.byref(msg), None, WM_HOTKEY, WM_HOTKEY, 1):
                self._spawn(requested=True)

            if settings.trigger != "interval" or settings.paused:
                active_seconds = 0.0
            elif running:  # the timer only runs while the game is being played
                active_seconds += min(elapsed, 1.0)
                if active_seconds >= settings.interval_seconds:
                    active_seconds = 0.0
                    self._spawn(requested=False)
        if registered:
            user32.UnregisterHotKey(None, 1)

    def _spawn(self, requested: bool) -> None:
        threading.Thread(target=self._safe_tip, args=(requested,), daemon=True).start()

    def _safe_tip(self, requested: bool) -> None:
        try:
            self.make_tip(requested)
        except Exception as e:  # never fail silently
            self.notice = tr(f"Saran gagal dibuat: {e}", f"Could not create advice: {e}")
