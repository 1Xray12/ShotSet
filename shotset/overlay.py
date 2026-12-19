from __future__ import annotations

import ctypes
import logging
import sys
import tkinter as tk
from ctypes import wintypes

from .theme import COLORS, font

log = logging.getLogger(__name__)

GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
GA_ROOT = 2
SW_SHOWNOACTIVATE = 4
HWND_TOPMOST = -1
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    try:
        _GetWindowLongPtrW = _user32.GetWindowLongPtrW
        _SetWindowLongPtrW = _user32.SetWindowLongPtrW
        _GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        _GetWindowLongPtrW.restype = ctypes.c_ssize_t
        _SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        _SetWindowLongPtrW.restype = ctypes.c_ssize_t
    except AttributeError:  # pragma: no cover - только 32-битная Windows
        _GetWindowLongPtrW = None
        _SetWindowLongPtrW = None
    try:
        _user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
        _user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
    except Exception:  # pragma: no cover - старые версии Windows
        pass
else:  # pragma: no cover - приложение только для Windows
    _user32 = None
    _GetWindowLongPtrW = None
    _SetWindowLongPtrW = None

WDA_EXCLUDEFROMCAPTURE = 0x00000011


def _root_hwnd(window) -> int:
    try:
        hwnd = int(window.winfo_id())
        if _user32 is not None:
            root = int(_user32.GetAncestor(hwnd, GA_ROOT))
            if root:
                return root
        return hwnd
    except Exception:
        return 0


def _exclude_from_capture(hwnd: int) -> None:
    """Не показывать окно на скриншотах (Windows 10 2004+); тихо пропустить ошибку."""
    if not hwnd or _user32 is None:
        return
    try:
        _user32.SetWindowDisplayAffinity(wintypes.HWND(hwnd), WDA_EXCLUDEFROMCAPTURE)
    except Exception:
        pass


def _make_non_activating(window) -> int:
    """Запретить окну перехватывать фокус (WS_EX_NOACTIVATE | TOOLWINDOW | TRANSPARENT)."""
    hwnd = _root_hwnd(window)
    if not hwnd or _user32 is None or _GetWindowLongPtrW is None or _SetWindowLongPtrW is None:
        return hwnd
    try:
        ex_style = int(_GetWindowLongPtrW(hwnd, GWL_EXSTYLE))
        ex_style = int(ex_style) | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | 0x00000020
        _SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex_style)
    except Exception:
        log.debug("Не удалось выставить WS_EX_NOACTIVATE для оверлея", exc_info=True)
    return hwnd


class OverlayNotifier:
    """Мини-оверлей поверх всех окон.

    Полупрозрачная плашка показывается на 1.5–2 секунды, не перехватывает
    фокус (WS_EX_NOACTIVATE + SW_SHOWNOACTIVATE) и не мешает кликам
    (WS_EX_TRANSPARENT). Оверлей переиспользуется и скрывается по After-
    таймеру, поэтому интерфейс не блокируется.
    """

    def __init__(self, app):
        self._app = app
        self._window: tk.Toplevel | None = None
        self._frame: tk.Frame | None = None
        self._label: tk.Label | None = None
        self._hwnd = 0
        self._hide_job = None

    def _ensure(self) -> None:
        window = self._window
        if window is not None:
            try:
                if window.winfo_exists():
                    return
            except Exception:
                pass
        window = tk.Toplevel(self._app)
        window.withdraw()
        window.overrideredirect(True)
        try:
            window.attributes("-topmost", True)
        except Exception:
            pass
        try:
            window.attributes("-alpha", 0.9)
        except Exception:
            pass
        window.configure(bg=COLORS["accent"])
        frame = tk.Frame(
            window,
            bg=COLORS["card"],
            highlightthickness=1,
            highlightbackground=COLORS["accent"],
            highlightcolor=COLORS["accent"],
            bd=0,
        )
        frame.pack(fill="both", expand=True)
        label = tk.Label(
            frame,
            text="",
            bg=COLORS["card"],
            fg=COLORS["text"],
            font=font(13, "bold"),
            padx=24,
            pady=12,
            justify="center",
        )
        label.pack(fill="both", expand=True)
        self._window = window
        self._frame = frame
        self._label = label
        window.update_idletasks()
        self._hwnd = _make_non_activating(window)
        window.bind("<Destroy>", self._on_destroy, add="+")

    def _on_destroy(self, event) -> None:
        if self._window is not None and event.widget is self._window:
            self._cancel_hide()
            self._window = None
            self._frame = None
            self._label = None
            self._hwnd = 0

    def _cancel_hide(self) -> None:
        job = self._hide_job
        self._hide_job = None
        if job is not None:
            try:
                self._app.after_cancel(job)
            except Exception:
                pass

    def show(self, text: str, duration_ms: int = 1700, kind: str = "info") -> None:
        try:
            self._ensure()
            window = self._window
            frame = self._frame
            label = self._label
            if window is None or frame is None or label is None:
                return
            accent_map = {
                "info": COLORS["accent"],
                "success": COLORS["success"],
                "warning": COLORS["warning"],
                "error": COLORS["danger"],
            }
            accent = accent_map.get(kind, COLORS["accent"])
            bg = COLORS["card"]
            screen_w = max(1, int(window.winfo_screenwidth()))
            screen_h = max(1, int(window.winfo_screenheight()))
            window.configure(bg=accent)
            frame.configure(bg=bg, highlightbackground=accent, highlightcolor=accent)
            label.configure(
                text=text,
                bg=bg,
                fg=COLORS["text"],
                wraplength=max(200, screen_w - 80 - 64),
            )
            window.update_idletasks()
            try:
                width = max(240, int(window.winfo_reqwidth()))
                height = max(46, int(window.winfo_reqheight()))
            except Exception:
                width, height = 360, 48
            width = min(width, max(240, screen_w - 80))
            x = max(0, (screen_w - width) // 2)
            y = max(24, int(screen_h * 0.14))
            window.geometry(f"{width}x{height}+{x}+{y}")
            window.deiconify()
            try:
                window.lift()
            except Exception:
                pass
            try:
                window.attributes("-topmost", True)
            except Exception:
                pass
            if self._hwnd and _user32 is not None:
                try:
                    _user32.ShowWindow(self._hwnd, SW_SHOWNOACTIVATE)
                    _user32.SetWindowPos(
                        self._hwnd,
                        HWND_TOPMOST,
                        x,
                        y,
                        width,
                        height,
                        SWP_NOACTIVATE | SWP_SHOWWINDOW,
                    )
                except Exception:
                    pass
            self._cancel_hide()
            self._hide_job = self._app.after(
                max(300, int(duration_ms)), self._on_hide_timeout
            )
        except Exception:
            log.debug("Не удалось показать оверлей", exc_info=True)

    def _on_hide_timeout(self) -> None:
        self._hide_job = None
        self.hide()

    def hide(self) -> None:
        try:
            window = self._window
            if window is not None and window.winfo_exists():
                window.withdraw()
        except Exception:
            pass

    def destroy(self) -> None:
        self._cancel_hide()
        window = self._window
        self._window = None
        self._frame = None
        self._label = None
        self._hwnd = 0
        if window is not None:
            try:
                if window.winfo_exists():
                    window.destroy()
            except Exception:
                pass


class CountdownOverlay:
    """Постоянная плашка обратного отсчёта поверх всех окон.

    Висит сверху по центру экрана, пока идёт таймер категории. Не забирает
    фокус (WS_EX_NOACTIVATE + SW_SHOWNOACTIVATE), не перехватывает клики
    (WS_EX_TRANSPARENT) и исключена из захвата экрана, поэтому не попадает
    на скриншоты ShotSet.
    """

    TOP_MARGIN = 14

    def __init__(self, app):
        self._app = app
        self._window: tk.Toplevel | None = None
        self._frame: tk.Frame | None = None
        self._label: tk.Label | None = None
        self._hwnd = 0
        self._visible = False
        self._width = 0
        self._height = 0
        self._x = 0
        self._y = self.TOP_MARGIN

    def _ensure(self) -> None:
        window = self._window
        if window is not None:
            try:
                if window.winfo_exists():
                    return
            except Exception:
                pass
        window = tk.Toplevel(self._app)
        window.withdraw()
        window.overrideredirect(True)
        try:
            window.attributes("-topmost", True)
        except Exception:
            pass
        try:
            window.attributes("-alpha", 0.92)
        except Exception:
            pass
        window.configure(bg=COLORS["accent"])
        frame = tk.Frame(
            window,
            bg=COLORS["card"],
            highlightthickness=1,
            highlightbackground=COLORS["accent"],
            highlightcolor=COLORS["accent"],
            bd=0,
        )
        frame.pack(fill="both", expand=True)
        label = tk.Label(
            frame,
            text="",
            bg=COLORS["card"],
            fg=COLORS["text"],
            font=font(12, "bold"),
            padx=16,
            pady=8,
            justify="center",
        )
        label.pack(fill="both", expand=True)
        self._window = window
        self._frame = frame
        self._label = label
        window.update_idletasks()
        self._hwnd = _make_non_activating(window)
        _exclude_from_capture(self._hwnd)
        window.bind("<Destroy>", self._on_destroy, add="+")

    def _on_destroy(self, event) -> None:
        if self._window is not None and event.widget is self._window:
            self._window = None
            self._frame = None
            self._label = None
            self._hwnd = 0
            self._visible = False

    def _accent(self, kind: str) -> str:
        if kind == "error":
            return COLORS["danger"]
        if kind == "warning":
            return COLORS["warning"]
        if kind == "success":
            return COLORS["success"]
        return COLORS["accent"]

    def _style(self, kind: str) -> None:
        accent = self._accent(kind)
        if self._window is not None:
            self._window.configure(bg=accent)
        if self._frame is not None:
            self._frame.configure(
                bg=COLORS["card"], highlightbackground=accent, highlightcolor=accent
            )
        if self._label is not None:
            self._label.configure(bg=COLORS["card"], fg=COLORS["text"])

    def _fit_text(self, text: str) -> str:
        window = self._window
        if window is None:
            return text
        try:
            screen_w = max(1, int(window.winfo_screenwidth()))
            max_chars = max(18, screen_w // 11)
            if len(text) > max_chars:
                return text[: max_chars - 1] + "…"
        except Exception:
            pass
        return text

    def show(self, text: str, kind: str = "info") -> None:
        try:
            self._ensure()
            window = self._window
            frame = self._frame
            label = self._label
            if window is None or frame is None or label is None:
                return
            self._style(kind)
            label.configure(text=self._fit_text(text))
            window.update_idletasks()
            screen_w = max(1, int(window.winfo_screenwidth()))
            width = min(max(220, int(window.winfo_reqwidth())), max(220, screen_w - 32))
            height = max(36, int(window.winfo_reqheight()))
            x = max(12, (screen_w - width) // 2)
            y = self._y
            self._width, self._height, self._x = width, height, x
            window.geometry(f"{width}x{height}+{x}+{y}")
            window.deiconify()
            try:
                window.lift()
            except Exception:
                pass
            try:
                window.attributes("-topmost", True)
            except Exception:
                pass
            if self._hwnd and _user32 is not None:
                try:
                    _user32.ShowWindow(self._hwnd, SW_SHOWNOACTIVATE)
                    _user32.SetWindowPos(
                        self._hwnd,
                        HWND_TOPMOST,
                        x,
                        y,
                        width,
                        height,
                        SWP_NOACTIVATE | SWP_SHOWWINDOW,
                    )
                except Exception:
                    pass
            self._visible = True
        except Exception:
            log.debug("Не удалось показать таймер-оверлей", exc_info=True)

    def update(self, text: str, kind: str = "info") -> None:
        if not self._visible:
            self.show(text, kind)
            return
        try:
            window = self._window
            label = self._label
            if window is None or label is None:
                self.show(text, kind)
                return
            if not window.winfo_exists():
                self._window = None
                self.show(text, kind)
                return
            self._style(kind)
            label.configure(text=self._fit_text(text))
            window.update_idletasks()
            screen_w = max(1, int(window.winfo_screenwidth()))
            width = min(max(220, int(window.winfo_reqwidth())), max(220, screen_w - 32))
            if width != self._width:
                self._width = width
                self._x = max(12, (screen_w - width) // 2)
                window.geometry(
                    f"{width}x{self._height}+{self._x}+{self._y}"
                )
                if self._hwnd and _user32 is not None:
                    try:
                        _user32.SetWindowPos(
                            self._hwnd,
                            HWND_TOPMOST,
                            self._x,
                            self._y,
                            width,
                            self._height,
                            SWP_NOACTIVATE | SWP_SHOWWINDOW,
                        )
                    except Exception:
                        pass
        except Exception:
            log.debug("Не удалось обновить таймер-оверлей", exc_info=True)

    def hide(self) -> None:
        self._visible = False
        try:
            window = self._window
            if window is not None and window.winfo_exists():
                window.withdraw()
        except Exception:
            pass

    def destroy(self) -> None:
        window = self._window
        self._window = None
        self._frame = None
        self._label = None
        self._hwnd = 0
        self._visible = False
        if window is not None:
            try:
                if window.winfo_exists():
                    window.destroy()
            except Exception:
                pass
