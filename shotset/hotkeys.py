from __future__ import annotations

import ctypes
import logging
import queue
import threading
from ctypes import wintypes
from dataclasses import dataclass

log = logging.getLogger(__name__)

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
PM_NOREMOVE = 0x0000
MOD_NOREPEAT = 0x4000

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
_user32.RegisterHotKey.restype = wintypes.BOOL
_user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.UnregisterHotKey.restype = wintypes.BOOL
_user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.PostThreadMessageW.restype = wintypes.BOOL
_user32.PeekMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG),
    wintypes.HWND,
    wintypes.UINT,
    wintypes.UINT,
    wintypes.UINT,
]
_user32.PeekMessageW.restype = wintypes.BOOL
_user32.GetMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG),
    wintypes.HWND,
    wintypes.UINT,
    wintypes.UINT,
]
_user32.GetMessageW.restype = wintypes.BOOL
_kernel32.GetCurrentThreadId.argtypes = []
_kernel32.GetCurrentThreadId.restype = wintypes.DWORD


@dataclass
class HotkeyBinding:
    hotkey_id: int
    action: str
    modifiers: int
    vk: int


class GlobalHotkeyListener(threading.Thread):
    def __init__(self, bindings: list[HotkeyBinding], events: queue.Queue):
        super().__init__(name="ShotSetHotkeys", daemon=True)
        self.bindings = bindings
        self.events = events
        self._thread_id: int | None = None
        self._ready = threading.Event()
        self._stopping = threading.Event()

    def run(self) -> None:
        msg = wintypes.MSG()
        _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)
        self._thread_id = int(_kernel32.GetCurrentThreadId())
        registered: list[int] = []
        errors: dict[str, int] = {}
        id_to_action = {b.hotkey_id: b.action for b in self.bindings}
        for binding in self.bindings:
            if _user32.RegisterHotKey(
                None,
                binding.hotkey_id,
                binding.modifiers | MOD_NOREPEAT,
                binding.vk,
            ):
                registered.append(binding.hotkey_id)
            else:
                errors[binding.action] = ctypes.get_last_error()
        self.events.put(("hotkeys_ready", errors))
        self._ready.set()
        try:
            while not self._stopping.is_set():
                ret = _user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                if msg.message == WM_HOTKEY:
                    action = id_to_action.get(int(msg.wParam))
                    if action:
                        self.events.put(("hotkey_pressed", action))
        finally:
            for hotkey_id in registered:
                _user32.UnregisterHotKey(None, hotkey_id)
            self._ready.set()

    def stop(self, timeout: float = 1.5) -> None:
        self._stopping.set()
        self._ready.wait(1.5)
        tid = self._thread_id
        if tid:
            if not _user32.PostThreadMessageW(tid, WM_QUIT, 0, 0):
                err = ctypes.get_last_error()
                log.warning("PostThreadMessage(WM_QUIT) завершился с ошибкой %s", err)
        if self.is_alive():
            self.join(timeout)
