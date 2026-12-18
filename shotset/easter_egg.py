from __future__ import annotations

import ctypes
import logging
import sys
import time
import tkinter as tk
from ctypes import wintypes
from pathlib import Path

from PIL import Image, ImageTk

log = logging.getLogger(__name__)

POLL_INTERVAL_MS = 100
FALLBACK_SHOW_MS = 6200

if sys.platform == "win32":
    _winmm = ctypes.WinDLL("winmm")
    _winmm.mciSendStringW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        wintypes.UINT,
        wintypes.HWND,
    ]
    _winmm.mciSendStringW.restype = wintypes.UINT
    _winmm.mciGetErrorStringW.argtypes = [wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
    _winmm.mciGetErrorStringW.restype = wintypes.BOOL
else:  # pragma: no cover - приложение только для Windows
    _winmm = None  # type: ignore[assignment]


def _mci(command: str) -> tuple[int, str]:
    if _winmm is None:
        return 1, ""
    buffer = ctypes.create_unicode_buffer(512)
    error = int(_winmm.mciSendStringW(command, buffer, 511, 0))
    return error, buffer.value


def _mci_error_text(code: int) -> str:
    if _winmm is None:
        return str(code)
    buffer = ctypes.create_unicode_buffer(256)
    try:
        _winmm.mciGetErrorStringW(code, buffer, 255)
    except Exception:
        return str(code)
    return buffer.value or str(code)


class EasterEgg:
    """Секретная пасхалка: картинка + звук, окно закрывается после проигрывания."""

    def __init__(self, app):
        self._app = app
        self._window: tk.Toplevel | None = None
        self._photo: ImageTk.PhotoImage | None = None
        self._poll_job = None
        self._audio_open = False
        self._alias = f"shotset_egg_{id(self):x}"
        self._length_ms = 0
        self._started_at = 0.0

    @property
    def is_open(self) -> bool:
        window = self._window
        if window is None:
            return False
        try:
            return bool(window.winfo_exists())
        except Exception:
            return False

    def show(self) -> None:
        if self.is_open:
            return
        assets = self._app.paths.assets_dir
        image_path = assets / "egg.png"
        audio_path = assets / "egg.mp3"
        if not image_path.is_file():
            log.debug("Пасхалка: нет файла %s", image_path)
            return

        try:
            window = tk.Toplevel(self._app)
            window.withdraw()
            window.overrideredirect(True)
            window.configure(bg="#000000")
            try:
                window.attributes("-topmost", True)
            except Exception:
                pass

            with Image.open(image_path) as source:
                image = source.convert("RGBA")
            screen_w = max(1, int(self._app.winfo_screenwidth()))
            screen_h = max(1, int(self._app.winfo_screenheight()))
            max_w = max(320, int(screen_w * 0.78))
            max_h = max(240, int(screen_h * 0.82))
            scale = min(1.0, max_w / image.width, max_h / image.height)
            if scale < 1.0:
                image = image.resize(
                    (
                        max(1, int(image.width * scale)),
                        max(1, int(image.height * scale)),
                    ),
                    Image.Resampling.LANCZOS,
                )
            photo = ImageTk.PhotoImage(image, master=window)
            width, height = image.width, image.height
            x = max(0, (screen_w - width) // 2)
            y = max(0, (screen_h - height) // 2)

            label = tk.Label(
                window,
                image=photo,
                bg="#000000",
                bd=0,
                highlightthickness=0,
                cursor="hand2",
            )
            label.pack(fill="both", expand=True)
            label.bind("<Button-1>", self._on_dismiss)
            window.bind("<Button-1>", self._on_dismiss)
            window.bind("<Escape>", self._on_dismiss)
            window.bind("<Destroy>", self._on_destroy, add="+")
            window.geometry(f"{width}x{height}+{x}+{y}")

            self._window = window
            self._photo = photo
            self._started_at = time.monotonic()
            self._start_audio(audio_path)

            window.deiconify()
            window.lift()
            try:
                window.focus_force()
            except Exception:
                pass
            self._poll_job = self._app.after(POLL_INTERVAL_MS, self._poll)
        except Exception:
            log.debug("Не удалось показать пасхалку", exc_info=True)
            self.close()

    def _start_audio(self, path: Path) -> None:
        self._audio_open = False
        self._length_ms = 0
        if not path.is_file() or _winmm is None:
            return
        try:
            # Сначала убираем возможный хвост прошлого запуска с тем же alias.
            _mci(f"close {self._alias}")
            error, _ = _mci(
                f'open "{str(path.resolve())}" type mpegvideo alias {self._alias}'
            )
            if error != 0:
                log.debug(
                    "Пасхалка: MCI open не удался (%s): %s",
                    error,
                    _mci_error_text(error),
                )
                return
            self._audio_open = True
            _mci(f"set {self._alias} time format milliseconds")
            length_error, length_text = _mci(f"status {self._alias} length")
            if length_error == 0:
                try:
                    self._length_ms = max(0, int(length_text.strip()))
                except ValueError:
                    self._length_ms = 0
            play_error, _ = _mci(f"play {self._alias} from 0")
            if play_error != 0:
                log.debug(
                    "Пасхалка: MCI play не удался (%s): %s",
                    play_error,
                    _mci_error_text(play_error),
                )
                self._close_audio()
        except Exception:
            log.debug("Не удалось запустить звук пасхалки", exc_info=True)
            self._close_audio()

    def _close_audio(self) -> None:
        if not self._audio_open:
            return
        self._audio_open = False
        try:
            _mci(f"stop {self._alias}")
            _mci(f"close {self._alias}")
        except Exception:
            pass

    def _cancel_poll(self) -> None:
        job = self._poll_job
        self._poll_job = None
        if job is not None:
            try:
                self._app.after_cancel(job)
            except Exception:
                pass

    def _poll(self) -> None:
        self._poll_job = None
        window = self._window
        if window is None:
            self._close_audio()
            return
        try:
            exists = bool(window.winfo_exists())
        except Exception:
            exists = False
        if not exists:
            self._window = None
            self._photo = None
            self._close_audio()
            return

        elapsed_ms = (time.monotonic() - self._started_at) * 1000.0
        finished = False
        if self._audio_open:
            error, mode = _mci(f"status {self._alias} mode")
            mode = mode.strip().lower()
            if error == 0 and mode == "stopped" and elapsed_ms >= 150.0:
                finished = True
            elif self._length_ms > 0 and elapsed_ms >= self._length_ms + 400.0:
                finished = True
            elif error != 0 and elapsed_ms >= FALLBACK_SHOW_MS:
                finished = True
        elif elapsed_ms >= FALLBACK_SHOW_MS:
            finished = True

        if finished:
            self.close()
            return
        try:
            self._poll_job = self._app.after(POLL_INTERVAL_MS, self._poll)
        except Exception:
            self.close()

    def _on_dismiss(self, _event=None):
        self.close()
        return "break"

    def _on_destroy(self, event) -> None:
        window = self._window
        if window is None or event.widget is not window:
            return
        # Окно закрыли извне (например, при закрытии приложения).
        self._cancel_poll()
        self._close_audio()
        self._window = None
        self._photo = None

    def close(self) -> None:
        window = self._window
        self._cancel_poll()
        self._close_audio()
        self._window = None
        self._photo = None
        if window is not None:
            try:
                if window.winfo_exists():
                    window.destroy()
            except Exception:
                pass
