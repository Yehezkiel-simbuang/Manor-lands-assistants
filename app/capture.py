"""Capture the Manor Lords window, only while the game is in the foreground."""

import ctypes
import io
from ctypes import wintypes
from pathlib import PureWindowsPath

from PIL import Image, ImageGrab

from .lang import tr

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
]


class CaptureError(Exception):
    pass


def is_game_exe(path: str) -> bool:
    # Use the program name, not the window title: a wiki tab in a browser is also titled "Manor Lords".
    name = PureWindowsPath(path).name.lower().replace(" ", "").replace("_", "")
    return name.startswith("manorlords") and name.endswith(".exe")


def _exe_of(hwnd) -> str:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        return buf.value if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)) else ""
    finally:
        kernel32.CloseHandle(handle)


def game_rect() -> tuple[int, int, int, int] | None:
    """Position (left, top, right, bottom) of the game on screen, or None when the game is not active."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd or not is_game_exe(_exe_of(hwnd)):
        return None
    rect, origin = wintypes.RECT(), wintypes.POINT()
    if not user32.GetClientRect(hwnd, ctypes.byref(rect)) or rect.right < 320 or rect.bottom < 240:
        return None
    user32.ClientToScreen(hwnd, ctypes.byref(origin))
    return origin.x, origin.y, origin.x + rect.right, origin.y + rect.bottom


def grab_game() -> Image.Image:
    rect = game_rect()
    if not rect:
        raise CaptureError(tr("Manor Lords tidak sedang aktif di layar.", "Manor Lords is not active on screen."))
    try:
        img = ImageGrab.grab(bbox=rect, all_screens=True).convert("RGB")
    except OSError as e:
        raise CaptureError(tr(f"Gagal mengambil gambar layar: {e}", f"Could not capture the screen: {e}")) from None
    if game_rect() != rect:
        raise CaptureError(tr("Jendela berpindah saat layar diambil, jadi gambarnya dibuang.", "The window changed during capture, so the image was discarded."))
    check_visible(img)
    return img


def check_visible(img: Image.Image) -> None:
    if max(high for _, high in img.getextrema()) < 10:
        raise CaptureError(tr("Gambar layar hitam. Ganti mode tampilan game ke Borderless atau Windowed.", "The captured screen is black. Switch the game to Borderless or Windowed mode."))


def prepare(img: Image.Image) -> list[bytes]:
    """The full screen, plus the top bar cut in two and enlarged so the AI can read the numbers."""
    w, h = img.size
    bar = max(40, h // 12)
    parts = [img.crop((0, 0, w // 2, bar)), img.crop((w // 2, 0, w, bar))]
    parts = [p.resize((p.width * 2, p.height * 2), Image.Resampling.LANCZOS) for p in parts]
    img = img.copy()
    img.thumbnail((1920, 1920))
    return [_png(i) for i in (img, *parts)]


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()
