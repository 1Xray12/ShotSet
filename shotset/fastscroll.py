from __future__ import annotations

import sys
import time
import tkinter as tk
from typing import Any

WHEEL_STEP_PX = 60
RESTORE_WINDOW_S = 0.8


class FastScrollbar(tk.Canvas):
    """Минималистичная полоса прокрутки на tk.Canvas.

    CTkScrollbar на каждый вызов set() (то есть на каждое движение прокрутки)
    перерисовывает себя через DrawEngine и вызывает update_idletasks(), из-за
    чего прокрутка и перерисовки интерфейса заметно тормозят. Здесь ползунок —
    один canvas-элемент, у которого при прокрутке меняются только координаты.
    """

    WIDTH = 12
    THUMB_WIDTH = 6
    MIN_THUMB = 26
    PAD = 3

    def __init__(
        self,
        master,
        bg: str,
        button_color: str,
        button_hover_color: str,
        command=None,
    ):
        super().__init__(
            master,
            width=self.WIDTH,
            highlightthickness=0,
            bd=0,
            bg=bg,
            cursor="hand2",
        )
        self._button_color = button_color
        self._hover_color = button_hover_color
        self._command = command
        self._start = 0.0
        self._end = 1.0
        self._height = 0
        self._thumb_y1 = 0.0
        self._thumb_y2 = 0.0
        self._drag_offset = 0.0
        self._dragging = False
        self._visible = True
        self._thumb = self.create_line(
            0,
            0,
            0,
            0,
            width=self.THUMB_WIDTH,
            capstyle="round",
            fill=button_color,
        )
        self.bind("<Configure>", self._on_configure)
        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)

    # ---------- geometry ----------

    def _thumb_pixels(self) -> tuple[float, float]:
        h = self._height
        if h <= 1:
            return 0.0, 0.0
        start = max(0.0, min(1.0, self._start))
        end = max(start, min(1.0, self._end))
        y1 = start * h
        y2 = end * h
        if y2 - y1 < self.MIN_THUMB:
            center = (y1 + y2) / 2.0
            y1 = center - self.MIN_THUMB / 2.0
            y2 = center + self.MIN_THUMB / 2.0
            if y1 < self.PAD:
                y2 += self.PAD - y1
                y1 = self.PAD
            if y2 > h - self.PAD:
                y1 -= y2 - (h - self.PAD)
                y2 = h - self.PAD
            if y1 < 0.0:
                y1 = 0.0
            if y2 > h:
                y2 = float(h)
        return y1, y2

    def _redraw(self) -> None:
        h = self._height
        if h <= 1:
            return
        full = self._end - self._start >= 0.9999
        if full:
            if self._visible:
                self.itemconfigure(self._thumb, state="hidden")
                self._visible = False
            return
        if not self._visible:
            self.itemconfigure(self._thumb, state="normal")
            self._visible = True
        y1, y2 = self._thumb_pixels()
        self._thumb_y1, self._thumb_y2 = y1, y2
        x = self.WIDTH / 2.0
        self.coords(self._thumb, x, y1, x, y2)

    def _on_configure(self, event) -> None:
        self._height = int(event.height)
        self._redraw()

    # ---------- scrolling API (совместимо с yscrollcommand) ----------

    def set(self, start_value: float, end_value: float) -> None:
        self._start = float(start_value)
        self._end = float(end_value)
        self._redraw()

    def get(self) -> tuple[float, float]:
        return self._start, self._end

    # ---------- mouse ----------

    def _drag_to(self, y: float) -> None:
        h = self._height
        if h <= 1:
            return
        length = max(0.0, min(1.0, self._end - self._start))
        value = (y / h) - self._drag_offset
        value = max(0.0, min(1.0 - length, value))
        if self._command is not None:
            self._command("moveto", value)
        else:
            self._start = value
            self._end = value + length
            self._redraw()

    def _on_press(self, event) -> None:
        h = self._height
        if h <= 1 or self._end - self._start >= 0.9999:
            return
        if self._thumb_y1 <= event.y <= self._thumb_y2:
            self._drag_offset = (event.y - self._thumb_y1) / h
        else:
            self._drag_offset = (self._end - self._start) / 2.0
            self._drag_to(event.y)
        self._dragging = True

    def _on_drag(self, event) -> None:
        if self._dragging:
            self._drag_to(event.y)

    def _on_release(self, _event=None) -> None:
        self._dragging = False

    def _on_enter(self, _event=None) -> None:
        self.itemconfigure(self._thumb, fill=self._hover_color)

    def _on_leave(self, _event=None) -> None:
        self.itemconfigure(self._thumb, fill=self._button_color)


class _ScrollOuter(tk.Frame):
    """Внешний контейнер FastScrollFrame с защитой от повторного destroy().

    Внутренний FastScrollFrame создаётся как потомок canvas, который лежит
    внутри этого контейнера. При уничтожении окна tkinter обходит детей
    сверху вниз: _outer → canvas → FastScrollFrame.destroy(). Если оттуда
    снова вызвать _outer.destroy(), получается бесконечная рекурсия
    destroy() → destroy() → ... до RecursionError. Флаг фиксирует, что
    внешний контейнер уже разрушается, и внутренний destroy() его не трогает.
    """

    _fast_scroll_destroying = False

    def destroy(self):
        self._fast_scroll_destroying = True
        super().destroy()


class FastScrollFrame(tk.Frame):
    """Лёгкая замена CTkScrollableFrame.

    CTkScrollableFrame при каждом создании вешает глобальный обработчик колеса
    мыши через bind_all и не снимает его при destroy(). После каждой
    перерисовки интерфейса накапливались «мёртвые» обработчики, и прокрутка
    становилась тем медленнее, чем дольше открыта программа. Здесь глобальный
    обработчик регистрируется один раз на Tk-корень и сам находит нужную
    область прокрутки по виджету под курсором. Полоса прокрутки — FastScrollbar
    без тяжёлой перерисовки на каждое движение.
    """

    _wheel_root: Any = None

    def __init__(
        self,
        master,
        bg: str,
        button_color: str,
        button_hover_color: str,
    ):
        self._bg = bg
        self._pending_fraction: float | None = None
        self._pending_until = 0.0
        self._pending_job = None
        self._outer = _ScrollOuter(master, bg=bg)
        self._canvas = tk.Canvas(
            self._outer,
            bg=bg,
            highlightthickness=0,
            bd=0,
            yscrollincrement=1,
        )
        self._scrollbar = FastScrollbar(
            self._outer,
            bg=bg,
            button_color=button_color,
            button_hover_color=button_hover_color,
            command=self._on_scrollbar_command,
        )
        self._canvas.configure(yscrollcommand=self._scrollbar.set)
        self._outer.grid_rowconfigure(0, weight=1)
        self._outer.grid_columnconfigure(0, weight=1)
        self._canvas.grid(row=0, column=0, sticky="nsew")
        self._scrollbar.grid(row=0, column=1, sticky="ns")
        super().__init__(self._canvas, bg=bg, highlightthickness=0, bd=0)
        self._window = self._canvas.create_window(0, 0, window=self, anchor="nw")
        self.bind("<Configure>", self._sync_scrollregion)
        self._canvas.bind("<Configure>", self._fit_width)
        # По этой метке диспетчер колеса мыши находит владельца прокрутки,
        # даже если курсор над фоном области или над полосой прокрутки.
        self._outer._fast_scroll_owner = self  # type: ignore[attr-defined]
        self._canvas._fast_scroll_owner = self  # type: ignore[attr-defined]

        root = self._root()
        if FastScrollFrame._wheel_root is not root:
            FastScrollFrame._wheel_root = root
            if sys.platform == "linux":
                self.bind_all("<Button-4>", FastScrollFrame._dispatch_wheel, add="+")
                self.bind_all("<Button-5>", FastScrollFrame._dispatch_wheel, add="+")
            else:
                self.bind_all("<MouseWheel>", FastScrollFrame._dispatch_wheel, add="+")

    # ---------- прокрутка ----------

    def _sync_scrollregion(self, _event=None) -> None:
        try:
            self._canvas.configure(scrollregion=self._canvas.bbox("all"))
        except Exception:
            pass
        self._reapply_pending()

    def _fit_width(self, event) -> None:
        try:
            self._canvas.itemconfigure(self._window, width=event.width)
        except Exception:
            pass
        self._reapply_pending()

    def _cancel_pending(self) -> None:
        job = self._pending_job
        self._pending_job = None
        if job is not None:
            try:
                self.after_cancel(job)
            except Exception:
                pass

    def _clear_pending(self) -> None:
        self._pending_fraction = None
        self._cancel_pending()

    def _reapply_pending(self) -> None:
        fraction = self._pending_fraction
        if fraction is None or time.monotonic() > self._pending_until:
            return
        try:
            self._canvas.yview_moveto(fraction)
        except Exception:
            pass

    def scroll_to_top(self) -> None:
        self._clear_pending()
        try:
            self._canvas.yview_moveto(0)
        except Exception:
            pass

    def scroll_fraction(self) -> float:
        try:
            return float(self._canvas.yview()[0])
        except Exception:
            return 0.0

    def scroll_to_fraction(self, fraction: float) -> None:
        """Запоминает позицию и применяет её после пересчёта layout.

        Содержимое после перерисовки «доезжает» до финальных размеров
        несколько кадров, поэтому позиция удерживается небольшим окном
        времени (или до первой ручной прокрутки пользователем).
        """
        self._pending_fraction = max(0.0, min(1.0, float(fraction)))
        self._pending_until = time.monotonic() + RESTORE_WINDOW_S
        if self._pending_job is None:
            try:
                self._pending_job = self.after(15, self._apply_pending_fraction)
            except Exception:
                self._pending_job = None

    def _apply_pending_fraction(self) -> None:
        self._pending_job = None
        fraction = self._pending_fraction
        if fraction is None:
            return
        if time.monotonic() > self._pending_until:
            self._pending_fraction = None
            return
        self._reapply_pending()
        try:
            self._pending_job = self.after(40, self._apply_pending_fraction)
        except Exception:
            self._pending_fraction = None

    def _on_scrollbar_command(self, *args) -> None:
        self._clear_pending()
        try:
            self._canvas.yview(*args)
        except Exception:
            pass

    def _on_wheel(self, event) -> None:
        canvas = self._canvas
        if self._pending_fraction is not None:
            # Пользователь сам управляет прокруткой — отложенное
            # восстановление позиции больше не нужно.
            self._clear_pending()
        if sys.platform == "linux":
            steps = -3 if getattr(event, "num", 0) == 4 else 3
            canvas.yview_scroll(steps, "units")
            return
        delta = getattr(event, "delta", 0)
        if not delta:
            return
        try:
            top, bottom = canvas.yview()
        except Exception:
            return
        if top <= 0.0 and bottom >= 1.0:
            return
        pixels = int(delta / 120 * WHEEL_STEP_PX)
        if pixels == 0:
            pixels = 1 if delta > 0 else -1
        canvas.yview_scroll(-pixels, "units")

    @staticmethod
    def _dispatch_wheel(event):
        widget: Any = getattr(event, "widget", None)
        try:
            while widget is not None:
                owner = getattr(widget, "_fast_scroll_owner", None)
                if owner is not None:
                    owner._on_wheel(event)
                    return "break"
                widget = getattr(widget, "master", None)
        except Exception:
            pass
        return None

    # ---------- делегирование внешнему контейнеру ----------

    def pack(self, **kwargs):
        self._outer.pack(**kwargs)

    def pack_forget(self):
        self._outer.pack_forget()

    def grid(self, **kwargs):
        self._outer.grid(**kwargs)

    def grid_forget(self):
        self._outer.grid_forget()

    def place(self, **kwargs):
        self._outer.place(**kwargs)

    def place_forget(self):
        self._outer.place_forget()

    def destroy(self):
        self._clear_pending()
        outer = getattr(self, "_outer", None)
        if outer is not None and not getattr(outer, "_fast_scroll_destroying", False):
            try:
                outer.destroy()
                return
            except Exception:
                pass
        # Внешний контейнер уже разрушается родителем (или destroy() не
        # удался) — разрушаем только сам внутренний фрейм, без повторного
        # вызова _outer.destroy().
        try:
            super().destroy()
        except Exception:
            pass
