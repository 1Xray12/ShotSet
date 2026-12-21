from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

# Только Windows: значок в области уведомлений через Shell_NotifyIcon.
# Реализовано на ctypes, без внешних зависимостей: отдельный поток создаёт
# скрытое окно, принимает сообщения значка и показывает всплывающее меню.

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_NULL = 0x0000
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
NIN_BALLOONUSERCLICK = 0x0405
WM_APP = 0x8000
WM_TRAYICON = WM_APP + 20

NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIF_MESSAGE = 0x01
NIF_ICON = 0x02
NIF_TIP = 0x04
NIF_INFO = 0x10
NIIF_INFO = 0x01

MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
TPM_RIGHTBUTTON = 0x0002
TPM_NONOTIFY = 0x0080
TPM_RETURNCMD = 0x0100

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
SM_CXSMICON = 49
SM_CYSMICON = 50
IDI_APPLICATION = 32512
WS_POPUP = 0x80000000

ERROR_CLASS_ALREADY_EXISTS = 1410


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HANDLE),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", GUID),
        ("hBalloonIcon", wintypes.HANDLE),
    ]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HANDLE),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HANDLE),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HANDLE),
    ]


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", wintypes.POINT),
    ]


WNDPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
    _kernel32.GetCurrentThreadId.argtypes = []
    _kernel32.GetCurrentThreadId.restype = wintypes.DWORD

    _user32.DefWindowProcW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    _user32.DefWindowProcW.restype = ctypes.c_ssize_t
    _user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    _user32.RegisterClassExW.restype = wintypes.ATOM
    _user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    _user32.UnregisterClassW.restype = wintypes.BOOL
    _user32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        wintypes.LPVOID,
    ]
    _user32.CreateWindowExW.restype = wintypes.HWND
    _user32.DestroyWindow.argtypes = [wintypes.HWND]
    _user32.DestroyWindow.restype = wintypes.BOOL
    _user32.GetMessageW.argtypes = [
        ctypes.POINTER(MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
    ]
    _user32.GetMessageW.restype = ctypes.c_int
    _user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
    _user32.TranslateMessage.restype = wintypes.BOOL
    _user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
    _user32.DispatchMessageW.restype = ctypes.c_ssize_t
    _user32.PostMessageW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    _user32.PostMessageW.restype = wintypes.BOOL
    _user32.PostThreadMessageW.argtypes = [
        wintypes.DWORD,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    _user32.PostThreadMessageW.restype = wintypes.BOOL
    _user32.PostQuitMessage.argtypes = [ctypes.c_int]
    _user32.PostQuitMessage.restype = None
    _user32.LoadImageW.argtypes = [
        wintypes.HINSTANCE,
        wintypes.LPCWSTR,
        wintypes.UINT,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    _user32.LoadImageW.restype = wintypes.HANDLE
    _user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
    _user32.LoadIconW.restype = wintypes.HANDLE
    _user32.DestroyIcon.argtypes = [wintypes.HANDLE]
    _user32.DestroyIcon.restype = wintypes.BOOL
    _user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    _user32.RegisterWindowMessageW.restype = wintypes.UINT
    _user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _user32.GetCursorPos.restype = wintypes.BOOL
    _user32.CreatePopupMenu.argtypes = []
    _user32.CreatePopupMenu.restype = wintypes.HMENU
    _user32.AppendMenuW.argtypes = [
        wintypes.HMENU,
        wintypes.UINT,
        ctypes.c_size_t,
        wintypes.LPCWSTR,
    ]
    _user32.AppendMenuW.restype = wintypes.BOOL
    _user32.SetMenuDefaultItem.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT]
    _user32.SetMenuDefaultItem.restype = wintypes.BOOL
    _user32.TrackPopupMenu.argtypes = [
        wintypes.HMENU,
        wintypes.UINT,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        ctypes.c_void_p,
    ]
    _user32.TrackPopupMenu.restype = wintypes.UINT
    _user32.DestroyMenu.argtypes = [wintypes.HMENU]
    _user32.DestroyMenu.restype = wintypes.BOOL
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL
    _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    _user32.GetSystemMetrics.restype = ctypes.c_int

    _shell32.Shell_NotifyIconW.argtypes = [
        wintypes.DWORD,
        ctypes.POINTER(NOTIFYICONDATAW),
    ]
    _shell32.Shell_NotifyIconW.restype = wintypes.BOOL
else:  # pragma: no cover - приложение только для Windows
    _user32 = None
    _shell32 = None
    _kernel32 = None


class TrayIcon:
    """Значок ShotSet в трее Windows и его контекстное меню."""

    UID = 1

    # Пункты меню: (идентификатор, подпись). id=0 — разделитель.
    MENU_ITEMS: tuple[tuple[int, str], ...] = (
        (1, "Открыть ShotSet"),
        (2, "Скрыть окно"),
        (0, ""),
        (3, "Снять экран"),
        (4, "Собрать набор"),
        (0, ""),
        (5, "Настройки"),
        (0, ""),
        (6, "Выход"),
    )
    MENU_ACTIONS = {
        1: "show",
        2: "hide",
        3: "capture",
        4: "group",
        5: "settings",
        6: "exit",
    }

    def __init__(
        self,
        tooltip: str,
        icon_path: Path | str | None,
        on_action: Callable[[str], None],
    ):
        self.tooltip = (tooltip or "ShotSet")[:127]
        self.icon_path = Path(icon_path) if icon_path else None
        self.on_action = on_action

        self._class_name = f"ShotSetTrayWindow_{os.getpid()}_{id(self)}"
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._thread_id: int | None = None
        self._hwnd: int | None = None
        self._hicon: int | None = None
        self._icon_owned = False
        self._icon_added = False
        self._started = False
        self._error: str | None = None
        self._lock = threading.Lock()
        self._wndproc_ref = None
        self._taskbar_created = 0

    # ------------------------------------------------------------------ public

    @property
    def hwnd(self) -> int | None:
        return self._hwnd

    @property
    def error(self) -> str | None:
        return self._error

    @property
    def running(self) -> bool:
        return bool(self._started and self._thread is not None and self._thread.is_alive())

    @property
    def icon_visible(self) -> bool:
        with self._lock:
            return self._icon_added

    def start(self, timeout: float = 4.0) -> bool:
        """Запустить поток значка. Возвращает True, если значок добавлен."""
        if self._thread is not None:
            return self.running and self.icon_visible
        if sys.platform != "win32":
            self._error = "Значок в трее поддерживается только в Windows."
            return False
        self._error = None
        self._thread = threading.Thread(
            target=self._thread_main, name="ShotSetTray", daemon=True
        )
        self._thread.start()
        self._ready.wait(timeout)
        if not self._ready.is_set():
            self._error = "Поток значка в трее не запустился вовремя."
        if self._error:
            log.warning("Значок в трее недоступен: %s", self._error)
            return False
        return self.running and self.icon_visible

    def stop(self, timeout: float = 3.0) -> None:
        """Убрать значок и остановить поток."""
        thread = self._thread
        if thread is None:
            return
        hwnd = self._hwnd
        if hwnd:
            try:
                _user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                log.debug("Не удалось отправить WM_CLOSE окну трея", exc_info=True)
        thread.join(timeout)
        if thread.is_alive() and self._thread_id:
            try:
                _user32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)  # WM_QUIT
            except Exception:
                pass
            thread.join(1.0)
        if thread.is_alive():
            log.warning("Поток значка в трее не завершился штатно")
        self._thread = None
        self._started = False

    def notify(self, title: str, text: str) -> bool:
        """Показать всплывающее уведомление Windows рядом со значком."""
        if not self.running or not self.icon_visible or not self._hwnd:
            return False
        data = self._make_nid()
        data.uFlags = NIF_INFO
        data.szInfoTitle = (title or "ShotSet")[:63]
        data.szInfo = (text or "")[:255]
        data.dwInfoFlags = NIIF_INFO
        try:
            return bool(_shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(data)))
        except Exception:
            log.debug("Не удалось показать уведомление трея", exc_info=True)
            return False

    # ------------------------------------------------------------------ thread

    def _thread_main(self) -> None:
        try:
            self._thread_id = int(_kernel32.GetCurrentThreadId())
            if not self._create_window():
                self._error = self._error or "Не удалось создать окно значка в трее."
                return
            if not self._add_icon_with_retry():
                self._error = "Windows не принял значок в трее (Shell_NotifyIcon)."
                return
            self._started = True
        except Exception as exc:
            self._error = f"{type(exc).__name__}: {exc}"
            log.exception("Ошибка запуска значка в трее")
        finally:
            self._ready.set()
        if not self._started:
            self._cleanup()
            return
        try:
            self._message_loop()
        except Exception:
            log.exception("Ошибка цикла сообщений значка в трее")
        finally:
            self._started = False
            self._cleanup()

    def _create_window(self) -> bool:
        hinstance = _kernel32.GetModuleHandleW(None)
        wndproc = WNDPROC(self._wndproc)
        self._wndproc_ref = wndproc
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.style = 0
        wc.lpfnWndProc = ctypes.cast(wndproc, ctypes.c_void_p).value
        wc.cbClsExtra = 0
        wc.cbWndExtra = 0
        wc.hInstance = hinstance
        wc.hIcon = 0
        wc.hCursor = 0
        wc.hbrBackground = 0
        wc.lpszMenuName = None
        wc.lpszClassName = self._class_name
        wc.hIconSm = 0
        atom = _user32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            err = ctypes.get_last_error()
            if err != ERROR_CLASS_ALREADY_EXISTS:
                self._error = f"RegisterClassExW: код {err}"
                return False
        self._taskbar_created = int(
            _user32.RegisterWindowMessageW("TaskbarCreated") or 0
        )
        hwnd = _user32.CreateWindowExW(
            0,
            self._class_name,
            "ShotSetTrayWindow",
            WS_POPUP,
            0,
            0,
            0,
            0,
            None,
            None,
            hinstance,
            None,
        )
        if not hwnd:
            self._error = f"CreateWindowExW: код {ctypes.get_last_error()}"
            return False
        self._hwnd = int(hwnd)
        self._hicon = self._load_icon()
        return True

    def _load_icon(self) -> int:
        if self.icon_path is not None:
            try:
                if self.icon_path.exists():
                    cx = int(_user32.GetSystemMetrics(SM_CXSMICON)) or 16
                    cy = int(_user32.GetSystemMetrics(SM_CYSMICON)) or 16
                    handle = _user32.LoadImageW(
                        None,
                        str(self.icon_path),
                        IMAGE_ICON,
                        cx,
                        cy,
                        LR_LOADFROMFILE,
                    )
                    if handle:
                        self._icon_owned = True
                        return int(handle)
            except Exception:
                log.debug("Не удалось загрузить иконку трея из файла", exc_info=True)
        handle = _user32.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))
        return int(handle or 0)

    def _message_loop(self) -> None:
        msg = MSG()
        while True:
            ret = _user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret == 0:
                break
            if ret == -1:
                log.warning("GetMessageW в потоке трея вернул ошибку")
                break
            _user32.TranslateMessage(ctypes.byref(msg))
            _user32.DispatchMessageW(ctypes.byref(msg))

    def _wndproc(self, hwnd, msg, wparam, lparam) -> int:
        try:
            if msg == WM_TRAYICON:
                event = int(lparam) & 0xFFFF
                if event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK, NIN_BALLOONUSERCLICK):
                    self._emit("show")
                elif event == WM_RBUTTONUP:
                    self._show_menu(int(hwnd))
                return 0
            if self._taskbar_created and msg == self._taskbar_created:
                # Проводник Windows перезапустился — возвращаем значок.
                with self._lock:
                    self._icon_added = False
                self._add_icon_with_retry()
                return 0
            if msg == WM_CLOSE:
                self._remove_icon()
                if hwnd:
                    _user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                self._remove_icon()
                _user32.PostQuitMessage(0)
                return 0
        except Exception:
            log.exception("Ошибка обработки сообщения трея")
        return int(_user32.DefWindowProcW(hwnd, msg, wparam, lparam))

    def _cleanup(self) -> None:
        self._remove_icon()
        if self._hwnd:
            try:
                _user32.DestroyWindow(self._hwnd)
            except Exception:
                pass
            self._hwnd = None
        if self._hicon and self._icon_owned:
            try:
                _user32.DestroyIcon(self._hicon)
            except Exception:
                pass
        self._hicon = None
        self._icon_owned = False
        if self._class_name:
            try:
                hinstance = _kernel32.GetModuleHandleW(None)
                _user32.UnregisterClassW(self._class_name, hinstance)
            except Exception:
                pass

    # ------------------------------------------------------------------ notify icon

    def _make_nid(self) -> NOTIFYICONDATAW:
        data = NOTIFYICONDATAW()
        data.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        data.hWnd = self._hwnd
        data.uID = self.UID
        return data

    def _add_icon_with_retry(self) -> bool:
        for attempt in range(5):
            data = self._make_nid()
            data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            data.uCallbackMessage = WM_TRAYICON
            data.hIcon = self._hicon
            data.szTip = self.tooltip
            if _shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(data)):
                with self._lock:
                    self._icon_added = True
                return True
            if attempt < 4:
                time.sleep(0.2)
        return False

    def _remove_icon(self) -> None:
        hwnd = self._hwnd
        with self._lock:
            added = self._icon_added
            self._icon_added = False
        if not added or not hwnd:
            return
        data = NOTIFYICONDATAW()
        data.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        data.hWnd = hwnd
        data.uID = self.UID
        try:
            _shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(data))
        except Exception:
            log.debug("Не удалось удалить значок трея", exc_info=True)

    def _emit(self, action: str) -> None:
        try:
            self.on_action(action)
        except Exception:
            log.exception("Ошибка обработчика действия трея: %s", action)

    def _show_menu(self, hwnd: int) -> None:
        menu = _user32.CreatePopupMenu()
        if not menu:
            return
        try:
            for item_id, label in self.MENU_ITEMS:
                if item_id == 0:
                    _user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
                else:
                    _user32.AppendMenuW(menu, MF_STRING, item_id, label)
            _user32.SetMenuDefaultItem(menu, 1, 0)
            point = wintypes.POINT()
            _user32.GetCursorPos(ctypes.byref(point))
            _user32.SetForegroundWindow(hwnd)
            command = int(
                _user32.TrackPopupMenu(
                    menu,
                    TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY,
                    point.x,
                    point.y,
                    0,
                    hwnd,
                    None,
                )
            )
            _user32.PostMessageW(hwnd, WM_NULL, 0, 0)
        finally:
            _user32.DestroyMenu(menu)
        action = self.MENU_ACTIONS.get(command)
        if action:
            self._emit(action)
