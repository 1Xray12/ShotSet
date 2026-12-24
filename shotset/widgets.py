from __future__ import annotations

import ctypes
import sys
import tkinter as tk
from tkinter import BooleanVar

from .config import (
    MODIFIER_ORDER,
    format_hotkey_list,
    key_from_event,
    normalize_hotkey,
    normalize_hotkey_list,
)
from .theme import COLORS, font

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=False)
    _user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    _user32.GetAsyncKeyState.restype = ctypes.c_short
else:  # pragma: no cover - приложение только для Windows
    _user32 = None


class FlatButton(tk.Label):
    """Лёгкая кнопка-ссылка/плашка на tk.Label.

    Используется для повторяющихся элементов внутри карточек (открыть,
    удалить, меню и т.п.), где полноценный CTkButton с Canvas и перерисовкой
    заметно замедляет создание и прокрутку списков. Внешне — плоская кнопка
    в цветах текущей темы с подсветкой при наведении.
    """

    def __init__(
        self,
        master,
        text: str,
        command=None,
        *,
        bg: str,
        fg: str,
        hover_bg: str | None = None,
        hover_fg: str | None = None,
        font=None,
        padx: int = 8,
        pady: int = 3,
        cursor: str = "hand2",
        enabled: bool = True,
    ):
        self._command = command
        self._base_bg = bg
        self._base_fg = fg
        self._hover_bg = hover_bg or bg
        self._hover_fg = hover_fg or fg
        self._enabled = bool(enabled)
        self._hovered = False
        super().__init__(
            master,
            text=text,
            bg=bg,
            fg=fg,
            font=font,
            padx=padx,
            pady=pady,
            cursor=cursor if enabled else "arrow",
            bd=0,
            highlightthickness=0,
        )
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)

    def _on_enter(self, _event=None) -> None:
        self._hovered = True
        if self._enabled:
            try:
                self.configure(bg=self._hover_bg, fg=self._hover_fg)
            except Exception:
                pass

    def _on_leave(self, _event=None) -> None:
        self._hovered = False
        if self._enabled:
            try:
                self.configure(bg=self._base_bg, fg=self._base_fg)
            except Exception:
                pass

    def _on_click(self, _event=None) -> None:
        if self._enabled and self._command is not None:
            self._command()

    def set_text(self, text: str) -> None:
        try:
            self.configure(text=text)
        except Exception:
            pass

    def set_enabled(self, enabled: bool, *, fg: str | None = None) -> None:
        self._enabled = bool(enabled)
        if fg is not None:
            self._base_fg = fg
        try:
            self.configure(
                bg=self._hover_bg if (self._enabled and self._hovered) else self._base_bg,
                fg=self._base_fg,
                cursor="hand2" if self._enabled else "arrow",
            )
        except Exception:
            pass


class MiniCheck(tk.Canvas):
    """Маленький чекбокс на tk.Canvas в цветах темы (быстрее CTkCheckBox)."""

    SIZE = 17

    def __init__(
        self,
        master,
        variable: BooleanVar,
        command=None,
        *,
        bg: str,
        border_color: str,
        accent: str,
        accent_hover: str,
        on_accent: str,
    ):
        super().__init__(
            master,
            width=self.SIZE,
            height=self.SIZE,
            bg=bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._var = variable
        self._command = command
        self._border = border_color
        self._accent = accent
        self._accent_hover = accent_hover
        self._on_accent = on_accent
        self._hover = False
        try:
            self._selected = bool(variable.get())
        except Exception:
            self._selected = False
        points = (3, 1, 14, 1, 16, 3, 16, 14, 14, 16, 3, 16, 1, 14, 1, 3)
        self._box = self.create_polygon(
            points,
            smooth=True,
            splinesteps=6,
            outline=self._border,
            fill="",
            width=1.4,
        )
        self._check = self.create_line(
            4.5,
            8.6,
            7.4,
            11.4,
            12.6,
            5.8,
            fill=self._on_accent,
            width=2.0,
            capstyle="round",
            joinstyle="round",
        )
        self.bind("<Button-1>", lambda _e: self.toggle())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self._draw()

    def _draw(self) -> None:
        try:
            if self._selected:
                self.itemconfigure(self._box, fill=self._accent, outline=self._accent)
                self.itemconfigure(self._check, state="normal")
            else:
                outline = self._accent_hover if self._hover else self._border
                self.itemconfigure(self._box, fill="", outline=outline)
                self.itemconfigure(self._check, state="hidden")
        except Exception:
            pass

    def _on_enter(self, _event=None) -> None:
        self._hover = True
        self._draw()

    def _on_leave(self, _event=None) -> None:
        self._hover = False
        self._draw()

    def toggle(self) -> None:
        self._selected = not self._selected
        try:
            self._var.set(self._selected)
        except Exception:
            pass
        self._draw()
        if self._command is not None:
            self._command()

    def set_selected(self, selected: bool) -> None:
        selected = bool(selected)
        if selected == self._selected:
            return
        self._selected = selected
        try:
            if bool(self._var.get()) != selected:
                self._var.set(selected)
        except Exception:
            pass
        self._draw()


# ------------------------------------------------------------------ hotkey recorder

_MODIFIER_KEYSYMS = {
    "Control_L": "Ctrl",
    "Control_R": "Ctrl",
    "Shift_L": "Shift",
    "Shift_R": "Shift",
    "Alt_L": "Alt",
    "Alt_R": "Alt",
    "Win_L": "Win",
    "Win_R": "Win",
    "Super_L": "Win",
    "Super_R": "Win",
    "Meta_L": "Win",
    "Meta_R": "Win",
}


def _physical_modifiers() -> set[str]:
    """Реально зажатые модификаторы (надёжнее state для Alt/Win на Windows)."""
    if _user32 is None:
        return set()
    mods: set[str] = set()
    try:
        def down(vk: int) -> bool:
            return bool(_user32.GetAsyncKeyState(vk) & 0x8000)

        if down(0x11) or down(0xA2) or down(0xA3):
            mods.add("Ctrl")
        if down(0x10) or down(0xA0) or down(0xA1):
            mods.add("Shift")
        if down(0x12) or down(0xA4) or down(0xA5):
            mods.add("Alt")
        if down(0x5B) or down(0x5C):
            mods.add("Win")
    except Exception:
        pass
    return mods


class HotkeyRecorder(tk.Frame):
    """Поле записи горячей клавиши: клик — и введите нужные клавиши подряд.

    Принимает любые клавиши (буквы, цифры, F1–F24, цифровой блок,
    стрелки, знаки препинания, медиа-клавиши и т.д.) вместе с
    модификаторами Ctrl / Shift / Alt / Win.

    Один сеанс записи заменяет прежний набор новым: первая нажатая клавиша
    начинает набор, каждая следующая добавляется к нему (например, F3,
    затем Num6). Enter или клик в другое место сохраняет набранный набор,
    Backspace убирает последнюю клавишу, Esc отменяет запись и возвращает
    прежнее значение. Повтор уже введённой в этом сеансе клавиши
    игнорируется. При multiple=False новая клавиша заменяет набор.
    """

    IDLE_TEXT = "Нажмите клавиши…"
    ERROR_TEXT = "Клавиша не поддерживается"
    EMPTY_TEXT = "Не назначена"

    def __init__(
        self,
        master,
        value,
        *,
        on_change=None,
        on_recording_change=None,
        width: int = 210,
        allow_empty: bool = False,
        multiple: bool = True,
    ):
        self._allow_empty = bool(allow_empty)
        self._multiple = bool(multiple)
        self._on_recording_change = on_recording_change
        text = str(value or "").strip() if not isinstance(value, (list, tuple)) else ""
        initial_values: list[str] = []
        try:
            initial_values = normalize_hotkey_list(value)
            initial = format_hotkey_list(initial_values)
        except ValueError:
            initial = text or (", ".join(str(v) for v in value) if isinstance(value, (list, tuple)) else "")
        self._value = initial
        self._values = initial_values
        if initial and not self._values:
            # Некорректное значение из старого/рукописного файла показываем как есть.
            self._values = []
        self._on_change = on_change
        self._recording = False
        self._pressed_mods: set[str] = set()
        self._error_job = None
        self._start_values: list[str] = list(self._values)
        self._start_value = initial
        self._session_touched = False
        self._global_click_widget = None
        self._global_click_id = None
        super().__init__(
            master,
            bg=COLORS["input"],
            width=width,
            height=31,
            highlightthickness=1,
            highlightbackground=COLORS["stroke"],
            highlightcolor=COLORS["accent"],
            takefocus=1,
            cursor="hand2",
            bd=0,
        )
        self.pack_propagate(False)
        self.grid_propagate(False)
        self._label = tk.Label(
            self,
            text=initial or (self.EMPTY_TEXT if self._allow_empty else initial),
            bg=COLORS["input"],
            fg=COLORS["text"] if initial else COLORS["muted_dark"],
            font=font(10),
            anchor="w",
            padx=9,
            cursor="hand2",
        )
        self._label.pack(fill="both", expand=True, padx=1, pady=1)
        for widget in (self, self._label):
            widget.bind("<Button-1>", self._on_click)
        self.bind("<KeyPress>", self._on_key_press)
        self.bind("<KeyRelease>", self._on_key_release)
        self.bind("<FocusOut>", self._on_focus_out)
        self.bind("<Destroy>", self._on_destroy, add="+")

    # -- public API --

    def get(self) -> str:
        return self._value

    def get_values(self) -> list[str]:
        return list(self._values)

    def set_value(self, value, *, notify: bool = True) -> None:
        raw = value if isinstance(value, (list, tuple)) else str(value or "").strip()
        values = normalize_hotkey_list(raw)
        if not values and not self._allow_empty:
            raise ValueError("Хоткей не задан")
        normalized = format_hotkey_list(values)
        changed = normalized != self._value
        self._values = values
        self._value = normalized
        self._start_values = list(values)
        self._start_value = normalized
        was_recording = self._end_session()
        self._show_value()
        if was_recording:
            self._notify_recording(False)
        if notify and changed and self._on_change is not None:
            self._on_change(normalized)

    def cancel(self) -> None:
        self._cancel_recording()

    def commit(self) -> None:
        self._commit_recording()

    @property
    def recording(self) -> bool:
        return self._recording

    # -- internals --

    def _set_border(self, color: str) -> None:
        try:
            self.configure(highlightbackground=color, highlightcolor=color)
        except Exception:
            pass

    def _apply_label(self, text: str, fg: str) -> None:
        size = 10
        if len(text) > 18:
            size = 8
        elif len(text) > 15:
            size = 9
        self._label.configure(text=text, fg=fg, font=font(size))

    def _show_value(self) -> None:
        try:
            if self._value:
                self._apply_label(self._value, COLORS["text"])
            else:
                self._label.configure(
                    text=self.EMPTY_TEXT if self._allow_empty else "",
                    fg=COLORS["muted_dark"],
                    font=font(10),
                )
            self._set_border(COLORS["stroke"])
        except Exception:
            pass

    def _show_draft(self) -> None:
        if self._error_job is not None:
            return
        ordered = [m for m in MODIFIER_ORDER if m in self._pressed_mods]
        if self._value:
            text = self._value
            if ordered:
                text = f"{text}, {'+'.join(ordered)}+…"
        else:
            text = "+".join(ordered + ["…"]) if ordered else self.IDLE_TEXT
        try:
            self._apply_label(text, COLORS["accent"])
            self._set_border(COLORS["accent"])
        except Exception:
            pass

    def _show_preview(self, mods: set[str]) -> None:
        self._show_draft()

    def _cancel_error(self) -> None:
        job = self._error_job
        self._error_job = None
        if job is not None:
            try:
                self.after_cancel(job)
            except Exception:
                pass

    def _flash_error(self, text: str | None = None) -> None:
        self._cancel_error()
        try:
            self._label.configure(text=text or self.ERROR_TEXT, fg=COLORS["danger"])
            self._set_border(COLORS["danger"])
        except Exception:
            pass
        self._error_job = self.after(1000, self._clear_error)

    def _clear_error(self) -> None:
        self._error_job = None
        if self._recording:
            self._show_draft()
        else:
            self._show_value()

    def _notify_recording(self, active: bool) -> None:
        callback = self._on_recording_change
        if callback is not None:
            try:
                callback(active)
            except Exception:
                pass

    def _bind_global_click(self) -> None:
        self._unbind_global_click()
        try:
            top = self.winfo_toplevel()
            self._global_click_widget = top
            self._global_click_id = top.bind("<Button-1>", self._on_global_click, add="+")
        except Exception:
            self._global_click_widget = None
            self._global_click_id = None

    def _unbind_global_click(self) -> None:
        widget = self._global_click_widget
        funcid = self._global_click_id
        self._global_click_widget = None
        self._global_click_id = None
        if widget is not None and funcid:
            try:
                widget.unbind("<Button-1>", funcid)
            except Exception:
                pass

    def _restore_start(self) -> None:
        self._values = list(self._start_values)
        self._value = self._start_value

    def _end_session(self) -> bool:
        was_recording = self._recording
        self._recording = False
        self._pressed_mods.clear()
        self._cancel_error()
        self._unbind_global_click()
        self._session_touched = False
        return was_recording

    def _start_recording(self) -> None:
        if self._recording:
            return
        self._start_values = list(self._values)
        self._start_value = self._value
        self._values = []
        self._value = ""
        self._session_touched = False
        self._recording = True
        self._pressed_mods.clear()
        self._cancel_error()
        self._bind_global_click()
        self._show_draft()
        self._notify_recording(True)

    def _commit_recording(self) -> None:
        if not self._recording:
            return
        touched = self._session_touched
        start_text = self._start_value
        if not touched:
            self._restore_start()
        value_text = self._value
        was_recording = self._end_session()
        self._show_value()
        if was_recording:
            self._notify_recording(False)
        if touched and value_text != start_text and self._on_change is not None:
            try:
                self._on_change(value_text)
            except Exception:
                pass

    def _cancel_recording(self) -> None:
        if self._recording:
            self._restore_start()
            was_recording = self._end_session()
            self._show_value()
            if was_recording:
                self._notify_recording(False)
        else:
            self._show_value()

    def _on_global_click(self, event=None):
        if not self._recording:
            return None
        widget = getattr(event, "widget", None)
        if widget is self or widget is self._label:
            return None
        self._commit_recording()
        return None

    def _on_click(self, _event=None):
        try:
            self.focus_set()
        except Exception:
            pass
        self._start_recording()
        return "break"

    def _on_focus_out(self, _event=None) -> None:
        if self._recording:
            self._commit_recording()

    def _on_destroy(self, event) -> None:
        if event.widget is self:
            was_recording = self._end_session()
            if was_recording:
                self._notify_recording(False)

    def _modifier_set(self, event) -> set[str]:
        mods = set(self._pressed_mods)
        mods |= _physical_modifiers()
        state = int(getattr(event, "state", 0) or 0)
        if state & 0x0001:
            mods.add("Shift")
        if state & 0x0004:
            mods.add("Ctrl")
        # Alt и Win на Windows определяем по физическому состоянию
        # (GetAsyncKeyState) и по событиям нажатия модификаторов: биты
        # state в Tk для них различаются между платформами.
        return mods

    def _on_key_press(self, event):
        keysym = getattr(event, "keysym", "") or ""
        if not self._recording:
            if keysym in ("Return", "KP_Enter", "space"):
                self._start_recording()
                return "break"
            return None
        mod = _MODIFIER_KEYSYMS.get(keysym)
        if mod is not None:
            self._pressed_mods.add(mod)
            self._show_draft()
            return "break"
        if keysym in ("Escape", "Cancel"):
            self._cancel_recording()
            return "break"
        mods = self._modifier_set(event)
        if keysym in ("Return", "KP_Enter") and not mods:
            self._commit_recording()
            return "break"
        if keysym == "BackSpace" and not mods:
            if self._values:
                self._values = self._values[:-1]
                self._value = format_hotkey_list(self._values)
                self._session_touched = True
                self._show_draft()
            return "break"
        key = key_from_event(event)
        if key is None:
            self._flash_error()
            return "break"
        combo = "+".join([m for m in MODIFIER_ORDER if m in mods] + [key])
        try:
            normalized = normalize_hotkey(combo)
        except ValueError:
            self._flash_error()
            return "break"
        if normalized in self._values:
            self._show_draft()
            return "break"
        if self._multiple:
            new_values = list(self._values) + [normalized]
        else:
            new_values = [normalized]
        self._values = new_values
        self._value = format_hotkey_list(new_values)
        self._session_touched = True
        self._show_draft()
        return "break"

    def _on_key_release(self, event):
        if not self._recording:
            return None
        keysym = getattr(event, "keysym", "") or ""
        mod = _MODIFIER_KEYSYMS.get(keysym)
        if mod is not None:
            self._pressed_mods.discard(mod)
            if self._error_job is None:
                self._show_draft()
            return "break"
        return "break"
