from __future__ import annotations

import ctypes
import logging
import sys
import time
from ctypes import wintypes
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from PIL import Image

log = logging.getLogger(__name__)

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_user32.OpenClipboard.argtypes = [wintypes.HWND]
_user32.OpenClipboard.restype = wintypes.BOOL
_user32.EmptyClipboard.restype = wintypes.BOOL
_user32.CloseClipboard.restype = wintypes.BOOL
_user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
_user32.SetClipboardData.restype = wintypes.HANDLE
_kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
_kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
_kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalLock.restype = wintypes.LPVOID
_kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalUnlock.restype = wintypes.BOOL
_kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
_kernel32.GlobalFree.restype = wintypes.HGLOBAL


def copy_text_windows(text: str) -> bool:
    if not text:
        return False
    opened = False
    for _ in range(8):
        if _user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.02)
    if not opened:
        return False
    handle = None
    try:
        if not _user32.EmptyClipboard():
            return False
        data = text.encode("utf-16-le") + b"\x00\x00"
        handle = _kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not handle:
            return False
        ptr = _kernel32.GlobalLock(handle)
        if not ptr:
            return False
        try:
            ctypes.memmove(ptr, data, len(data))
        finally:
            _kernel32.GlobalUnlock(handle)
        if not _user32.SetClipboardData(CF_UNICODETEXT, handle):
            return False
        handle = None
        return True
    finally:
        if handle:
            _kernel32.GlobalFree(handle)
        _user32.CloseClipboard()


def read_clipboard_photos() -> tuple[list[str], list["Image.Image"]]:
    """Прочитать из буфера обмена фото для набора.

    Поддерживаются:
    * список скопированных в Проводнике файлов (CF_HDROP) — возвращаются пути;
    * растровая картинка/снимок экрана (PNG или DIB) — возвращается PIL.Image.

    Текст и пустой буфер дают ([], []). Если буфер занят другим приложением,
    несколько раз пробуем открыть его повторно.
    """
    if sys.platform != "win32":
        return [], []
    from PIL import Image, ImageGrab

    result = None
    last_error: Exception | None = None
    for attempt in range(6):
        try:
            result = ImageGrab.grabclipboard()
            last_error = None
            break
        except OSError as exc:
            last_error = exc
            time.sleep(0.03 * (attempt + 1))
        except Exception as exc:  # noqa: BLE001 - буфер обмена может быть любым
            last_error = exc
            break
    if last_error is not None:
        log.warning("Не удалось прочитать буфер обмена: %s", last_error)
        return [], []
    if isinstance(result, Image.Image):
        return [], [result]
    if isinstance(result, (list, tuple)):
        files = [str(item) for item in result if isinstance(item, str) and item.strip()]
        return files, []
    return [], []


# ------------------------------------------------------------------ Ctrl+V

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
VK_CONTROL = 0x11
VK_V = 0x56
_ULONG_PTR = ctypes.c_size_t


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


_user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
_user32.SendInput.restype = wintypes.UINT


def send_ctrl_v() -> bool:
    """Сымитировать обычное нажатие Ctrl+V в активном окне.

    Никакого посимвольного набора и никакого Enter: только буфер обмена
    плюс одно синтетическое нажатие Ctrl+V через SendInput.
    """
    def key_event(vk: int, flags: int = 0) -> _INPUT:
        event = _INPUT()
        event.type = INPUT_KEYBOARD
        event.u.ki = _KEYBDINPUT(
            wVk=vk,
            wScan=0,
            dwFlags=flags,
            time=0,
            dwExtraInfo=0,
        )
        return event

    events = (_INPUT * 4)(
        key_event(VK_CONTROL),
        key_event(VK_V),
        key_event(VK_V, KEYEVENTF_KEYUP),
        key_event(VK_CONTROL, KEYEVENTF_KEYUP),
    )
    sent = int(_user32.SendInput(4, events, ctypes.sizeof(_INPUT)))
    if sent != 4:
        error = ctypes.get_last_error()
        log.warning("SendInput отправил %s из 4 событий Ctrl+V (код %s)", sent, error)
        return False
    return True
