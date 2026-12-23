from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes
from typing import Callable

log = logging.getLogger(__name__)

WM_DROPFILES = 0x0233
WM_COPYDATA = 0x004A
WM_COPYGLOBALDATA = 0x0049
MSGFLT_ALLOW = 1

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    try:
        _comctl32 = ctypes.WinDLL("comctl32", use_last_error=True)
    except OSError:
        _comctl32 = None

    SUBCLASSPROC = ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t,
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
        ctypes.c_size_t,
        ctypes.c_size_t,
    )

    _shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
    _shell32.DragAcceptFiles.restype = None
    _shell32.DragQueryFileW.argtypes = [
        wintypes.HANDLE,
        wintypes.UINT,
        wintypes.LPWSTR,
        wintypes.UINT,
    ]
    _shell32.DragQueryFileW.restype = wintypes.UINT
    _shell32.DragFinish.argtypes = [wintypes.HANDLE]
    _shell32.DragFinish.restype = None

    if _comctl32 is not None:
        _comctl32.SetWindowSubclass.argtypes = [
            wintypes.HWND,
            SUBCLASSPROC,
            ctypes.c_size_t,
            ctypes.c_size_t,
        ]
        _comctl32.SetWindowSubclass.restype = wintypes.BOOL
        _comctl32.DefSubclassProc.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        _comctl32.DefSubclassProc.restype = ctypes.c_ssize_t
        _comctl32.RemoveWindowSubclass.argtypes = [
            wintypes.HWND,
            SUBCLASSPROC,
            ctypes.c_size_t,
        ]
        _comctl32.RemoveWindowSubclass.restype = wintypes.BOOL

    try:
        _user32.ChangeWindowMessageFilterEx.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.DWORD,
            ctypes.c_void_p,
        ]
        _user32.ChangeWindowMessageFilterEx.restype = wintypes.BOOL
    except AttributeError:
        _user32.ChangeWindowMessageFilterEx = None
else:  # pragma: no cover - приложение работает только в Windows
    _user32 = None
    _shell32 = None
    _comctl32 = None
    SUBCLASSPROC = None


def query_drop_paths(hdrop: int) -> list[str]:
    """Прочитать пути из Win32 HDROP (WM_DROPFILES)."""
    if sys.platform != "win32":
        return []
    count = int(_shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0))
    paths: list[str] = []
    for index in range(count):
        length = int(_shell32.DragQueryFileW(hdrop, index, None, 0))
        if length <= 0:
            continue
        buffer = ctypes.create_unicode_buffer(length + 1)
        copied = int(_shell32.DragQueryFileW(hdrop, index, buffer, length + 1))
        if copied:
            paths.append(buffer.value)
    return paths


class FileDropTarget:
    """Приём файлов, перетащенных из Проводника Windows (WM_DROPFILES).

    Реализовано без сторонних библиотек: DragAcceptFiles + подкласс окна
    через SetWindowSubclass из comctl32. Callback вызывается в UI-потоке.
    """

    _next_subclass_id = 0x5D00

    def __init__(self, hwnd: int, callback: Callable[[list[str]], None]):
        self.hwnd = int(hwnd or 0)
        self.callback = callback
        self.error = ""
        self._proc = None
        self._subclass_id = 0
        self._installed = False

    @property
    def installed(self) -> bool:
        return self._installed

    def install(self) -> bool:
        if _user32 is None or _shell32 is None or _comctl32 is None:
            self.error = "перетаскивание файлов поддерживается только в Windows"
            return False
        if not self.hwnd:
            self.error = "не удалось получить дескриптор окна"
            return False
        if self._installed:
            return True

        # Если ShotSet запущен от имени администратора, обычный Проводник
        # работает с меньшими правами. Разрешаем Windows доставлять сообщения
        # перетаскивания через UIPI (если функция доступна в системе).
        filter_ex = getattr(_user32, "ChangeWindowMessageFilterEx", None)
        if filter_ex is not None:
            for message in (WM_DROPFILES, WM_COPYDATA, WM_COPYGLOBALDATA):
                try:
                    filter_ex(self.hwnd, message, MSGFLT_ALLOW, None)
                except Exception:
                    log.debug(
                        "ChangeWindowMessageFilterEx не сработал для 0x%04X",
                        message,
                        exc_info=True,
                    )

        _shell32.DragAcceptFiles(self.hwnd, True)
        FileDropTarget._next_subclass_id = (FileDropTarget._next_subclass_id + 1) & 0xFFFF
        if FileDropTarget._next_subclass_id < 0x1000:
            FileDropTarget._next_subclass_id = 0x5D01
        self._subclass_id = FileDropTarget._next_subclass_id
        self._proc = SUBCLASSPROC(self._subclass_proc)
        ok = bool(
            _comctl32.SetWindowSubclass(
                self.hwnd, self._proc, self._subclass_id, 0
            )
        )
        if not ok:
            error_code = ctypes.get_last_error()
            self.error = f"SetWindowSubclass завершился с ошибкой (код {error_code})"
            self._proc = None
            try:
                _shell32.DragAcceptFiles(self.hwnd, False)
            except Exception:
                pass
            return False
        self._installed = True
        self.error = ""
        log.info("Приём файлов перетаскиванием включён (hwnd=%s)", self.hwnd)
        return True

    def uninstall(self) -> None:
        if not self._installed:
            return
        self._installed = False
        try:
            if _comctl32 is None or _shell32 is None or _user32 is None:
                return
            if _user32.IsWindow(self.hwnd):
                _shell32.DragAcceptFiles(self.hwnd, False)
                if self._proc is not None:
                    _comctl32.RemoveWindowSubclass(
                        self.hwnd, self._proc, self._subclass_id
                    )
        except Exception:
            log.exception("Не удалось отключить приём файлов перетаскиванием")
        finally:
            self._proc = None

    def _subclass_proc(
        self,
        hwnd,
        msg: int,
        wparam: int,
        lparam: int,
        subclass_id: int,
        ref_data: int,
    ):
        if msg == WM_DROPFILES:
            paths: list[str] = []
            try:
                paths = query_drop_paths(int(wparam))
            except Exception:
                log.exception("Не удалось прочитать список перетащенных файлов")
            finally:
                try:
                    _shell32.DragFinish(wparam)
                except Exception:
                    log.exception("Не удалось завершить DragFinish")
            if paths:
                try:
                    self.callback(paths)
                except Exception:
                    log.exception("Ошибка обработчика перетаскивания файлов")
            return 0
        return _comctl32.DefSubclassProc(hwnd, msg, wparam, lparam)
