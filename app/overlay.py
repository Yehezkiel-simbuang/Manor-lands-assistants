"""The advice box at the top right. It can't be clicked and never takes focus from the game."""

import ctypes
import queue
import time
import tkinter as tk
from ctypes import wintypes

from PIL import ImageTk

from . import card

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetParent.restype = wintypes.HWND
user32.GetParent.argtypes = [wintypes.HWND]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_ubyte, wintypes.DWORD]

GWL_EXSTYLE = -20
# LAYERED | TRANSPARENT (click-through) | NOACTIVATE | TOOLWINDOW (hidden from Alt+Tab) | TOPMOST
EX_STYLE = 0x80000 | 0x20 | 0x8000000 | 0x80 | 0x8
PORTRAIT_BOTTOM = 0.205  # the box sits below the character portrait, measured from the game height


class Overlay:
    def __init__(self):
        self._queue: queue.Queue = queue.Queue()
        self._job = None
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.geometry("10x10+-3000+-3000")
        self.canvas = tk.Canvas(self.root, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.root.update()
        self.hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        style = user32.GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE)
        user32.SetWindowLongPtrW(self.hwnd, GWL_EXSTYLE, style | EX_STYLE)
        user32.SetWindowDisplayAffinity(self.hwnd, 0x11)  # left out of screenshots
        self._fade_to(0)
        user32.ShowWindow(self.hwnd, 0)
        self.root.after(100, self._poll)

    def show(self, entry: dict, rect: tuple | None, seconds: int) -> None:
        """Safe to call from any thread. rect: game position, None = primary screen."""
        self._queue.put((entry, rect, seconds))

    def _poll(self) -> None:
        try:
            while True:
                self._display(*self._queue.get_nowait())
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    def _display(self, entry: dict, rect: tuple | None, seconds: int) -> None:
        left, top, right, bottom = rect or (0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        scale = max(1.0, (bottom - top) / 1080)  # same size as the game's text, which grows with the screen height
        img = card.render(entry, scale)
        self._photo = ImageTk.PhotoImage(img)  # kept so Python doesn't garbage-collect it
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, image=self._photo, anchor="nw")
        edge, bar = round(3 * scale), round(card.BAR * scale)
        self._bar = (edge, img.height - edge - bar, img.width - edge, img.height - edge)
        self._bar_id = self.canvas.create_rectangle(*self._bar, fill="#8c3b2a", width=0)

        x = max(right - img.width - round(16 * scale), left)
        y = top + round((bottom - top) * PORTRAIT_BOTTOM)
        self.root.geometry(f"{img.width}x{img.height}+{x}+{y}")
        self.root.update_idletasks()
        user32.ShowWindow(self.hwnd, 4)  # SW_SHOWNOACTIVATE
        user32.SetWindowPos(self.hwnd, -1, 0, 0, 0, 0, 0x13)  # topmost, without focus
        if self._job:
            self.root.after_cancel(self._job)
        self._started, self._seconds = time.monotonic(), seconds
        self._tick()

    def _tick(self) -> None:
        """Fade in, shrink the timer line, then fade out."""
        elapsed = time.monotonic() - self._started
        remaining = self._seconds - elapsed
        if remaining <= 0:
            self._job = None
            self._fade_to(0)
            user32.ShowWindow(self.hwnd, 0)
            return
        self._fade_to(min(1.0, elapsed / 0.2, remaining / 0.3))
        x1, y1, x2, y2 = self._bar
        self.canvas.coords(self._bar_id, x1, y1, x1 + (x2 - x1) * remaining / self._seconds, y2)
        fading = elapsed < 0.2 or remaining < 0.5
        self._job = self.root.after(25 if fading else 100, self._tick)

    def _fade_to(self, opacity: float) -> None:
        user32.SetLayeredWindowAttributes(self.hwnd, 0, round(250 * opacity), 2)  # LWA_ALPHA

    def run(self) -> None:
        self.root.mainloop()
