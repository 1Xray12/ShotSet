from __future__ import annotations

import logging
import tkinter as tk
from tkinter import BooleanVar, StringVar, messagebox

import customtkinter as ctk

from .config import (
    hotkey_needs_modifier_warning,
    normalize_hotkey_list,
)
from .emoji import EMOJI_CATEGORIES, color_emoji_image, emoji_font
from .fastscroll import FastScrollFrame
from .templates import (
    AUTO_CAPTURE_DELAY_DEFAULT,
    AUTO_CAPTURE_DELAY_MAX,
    normalize_optional_hotkey,
)
from .theme import COLORS, font
from .widgets import FlatButton, HotkeyRecorder

log = logging.getLogger(__name__)

_GLOBAL_KEY_LABELS = {
    "next_hotkey": "Следующий шаблон",
    "prev_hotkey": "Предыдущий шаблон",
    "use_hotkey": "Использовать текущий",
    "category_hotkey": "Сменить категорию",
    "timer_stop_hotkey": "Убрать таймер",
}


class TemplatesView(ctk.CTkFrame):
    """Вкладка «Текстовые шаблоны и бинды».

    Содержит список шаблонов с группами и кнопками изменения порядка,
    редактор шаблона и блок глобальных настроек. Все изменения сразу
    записываются в data/templates.json.
    """

    def __init__(self, parent, app):
        super().__init__(parent, fg_color=COLORS["bg"], corner_radius=0)
        self.app = app
        self.store = app.templates_store
        self._loading = True
        self._editing_id: str | None = None
        self._cards: dict[str, tk.Frame] = {}
        self._markers: dict[str, tk.Label] = {}
        self._card_numbers: dict[str, int] = {}
        self._global_recorders: dict[str, HotkeyRecorder] = {}
        self._active_recorders: set[HotkeyRecorder] = set()
        self._timer_poll_job = None
        self._emoji_picker: tk.Toplevel | None = None
        self._emoji_tabs_frame: tk.Frame | None = None
        self._emoji_grid: tk.Frame | None = None
        self._emoji_photos: dict[str, object] = {}
        self._emoji_picker_category = EMOJI_CATEGORIES[0][0]
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        self._build()
        self._loading = False
        self.refresh_list()
        self.refresh_timer_status()
        self._schedule_timer_poll()

    # ------------------------------------------------------------------ build

    def _build(self) -> None:
        bg = COLORS["bg"]
        card_bg = COLORS["card"]
        settings = self.store.settings

        # Header
        header = tk.Frame(self, bg=bg)
        header.grid(row=0, column=0, sticky="ew", padx=26, pady=(14, 8))
        header.grid_columnconfigure(0, weight=1)
        left = tk.Frame(header, bg=bg)
        left.grid(row=0, column=0, sticky="w")
        tk.Label(
            left,
            text="ТЕКСТОВЫЕ ШАБЛОНЫ И БИНДЫ",
            bg=bg,
            fg=COLORS["accent"],
            font=font(9, "bold"),
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            left,
            text="Шаблоны для быстрой вставки",
            bg=bg,
            fg=COLORS["text"],
            font=font(22, "bold"),
            anchor="w",
        ).pack(anchor="w", pady=(1, 0))
        tk.Label(
            left,
            text="Личная клавиша (или несколько) для каждого шаблона и перебор глобальными клавишами с мини-оверлеем.",
            bg=bg,
            fg=COLORS["muted"],
            font=font(10),
            anchor="w",
        ).pack(anchor="w", pady=(1, 0))
        right = tk.Frame(header, bg=bg)
        right.grid(row=0, column=1, sticky="e")
        self.timer_label = tk.Label(
            right,
            text="Таймер не запущен",
            bg=bg,
            fg=COLORS["muted_dark"],
            font=font(10),
            anchor="e",
        )
        self.timer_label.pack(anchor="e")
        self.timer_stop_btn = FlatButton(
            right,
            text="Остановить таймер",
            command=self._cancel_timer,
            bg=bg,
            fg=COLORS["muted_dark"],
            hover_bg=COLORS["danger_bg"],
            hover_fg=COLORS["danger"],
            font=font(9),
            padx=6,
            pady=2,
            enabled=False,
        )
        self.timer_stop_btn.pack(anchor="e", pady=(2, 0))

        # Settings card
        settings_card = ctk.CTkFrame(
            self,
            fg_color=card_bg,
            corner_radius=14,
            border_width=1,
            border_color=COLORS["stroke"],
        )
        settings_card.grid(row=1, column=0, sticky="ew", padx=24, pady=(0, 10))
        settings_card.grid_columnconfigure(0, weight=1)
        tk.Label(
            settings_card,
            text="ГЛОБАЛЬНЫЕ КЛАВИШИ",
            bg=card_bg,
            fg=COLORS["accent"],
            font=font(9, "bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=16, pady=(10, 3))

        keys_row = tk.Frame(settings_card, bg=card_bg)
        keys_row.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 4))
        for col in range(5):
            keys_row.grid_columnconfigure(col, weight=1, uniform="tplkeys")
        self._build_global_key_cell(keys_row, 0, "next_hotkey", settings.next_hotkey)
        self._build_global_key_cell(keys_row, 1, "prev_hotkey", settings.prev_hotkey)
        self._build_global_key_cell(keys_row, 2, "use_hotkey", settings.use_hotkey)
        self._build_global_key_cell(
            keys_row, 3, "category_hotkey", settings.category_hotkey
        )
        self._build_global_key_cell(
            keys_row, 4, "timer_stop_hotkey", settings.timer_stop_hotkey
        )

        opts = tk.Frame(settings_card, bg=card_bg)
        opts.grid(row=2, column=0, sticky="ew", padx=16, pady=(2, 4))
        self.auto_advance_var = BooleanVar(value=settings.auto_advance)
        self._checkbox(opts, "Автопереход к следующему", self.auto_advance_var).pack(
            side="left", padx=(0, 14)
        )
        self.timer_enabled_var = BooleanVar(value=settings.timer_enabled)
        self._checkbox(
            opts, "Таймер после вставки:", self.timer_enabled_var, command=self._options_changed
        ).pack(side="left", padx=(0, 6))
        self.timer_minutes_var = StringVar(value=str(settings.timer_minutes))
        self.timer_entry = ctk.CTkEntry(
            opts,
            textvariable=self.timer_minutes_var,
            width=52,
            height=28,
            font=font(10),
            fg_color=COLORS["input"],
            border_color=COLORS["stroke"],
            text_color=COLORS["text"],
            placeholder_text_color=COLORS["placeholder"],
            justify="center",
        )
        self.timer_entry.pack(side="left")
        self.timer_entry.bind("<FocusOut>", lambda _e: self._options_changed())
        self.timer_entry.bind("<Return>", lambda _e: self._options_changed())
        tk.Label(opts, text="мин", bg=card_bg, fg=COLORS["muted"], font=font(10)).pack(
            side="left", padx=(5, 14)
        )
        self.switch_sound_var = BooleanVar(value=settings.switch_sound)
        self._checkbox(opts, "Тихий звук при переключении", self.switch_sound_var).pack(
            side="left"
        )

        mode_row = tk.Frame(settings_card, bg=card_bg)
        mode_row.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 2))
        self.paste_var = StringVar(value=settings.paste_mode)
        self._radio(mode_row, "Только копировать в буфер", "copy").pack(
            side="left", padx=(0, 14)
        )
        self._radio(mode_row, "Копировать и вставить (Ctrl+V)", "paste").pack(side="left")
        tk.Label(
            mode_row,
            text="Задержка старта:",
            bg=card_bg,
            fg=COLORS["muted"],
            font=font(9),
        ).pack(side="left", padx=(16, 0))
        self.timer_delay_var = StringVar(value=str(settings.timer_delay_seconds))
        self.timer_delay_entry = ctk.CTkEntry(
            mode_row,
            textvariable=self.timer_delay_var,
            placeholder_text="10",
            width=40,
            height=26,
            font=font(10),
            fg_color=COLORS["input"],
            border_color=COLORS["stroke"],
            text_color=COLORS["text"],
            placeholder_text_color=COLORS["placeholder"],
            justify="center",
        )
        self.timer_delay_entry.pack(side="left", padx=(6, 4))
        self.timer_delay_entry.bind("<FocusOut>", lambda _e: self._options_changed())
        self.timer_delay_entry.bind("<Return>", lambda _e: self._options_changed())
        tk.Label(mode_row, text="сек", bg=card_bg, fg=COLORS["muted"], font=font(9)).pack(
            side="left"
        )
        tk.Label(
            mode_row,
            text="(0 — сразу)",
            bg=card_bg,
            fg=COLORS["muted_dark"],
            font=font(8),
        ).pack(side="left", padx=(6, 0))

        tk.Label(
            settings_card,
            text="Нажмите на поле и введите нужные клавиши подряд (например, F3, затем Num6): "
            "пока идёт запись, поле подсвечено, первая клавиша начинает новый набор, "
            "следующие добавляются к нему. Enter или клик в другое место сохраняет набор, "
            "Backspace убирает последнюю клавишу, Esc отменяет запись и возвращает прежнее "
            "значение. Пустое поле — клавиша не назначена; × очищает все клавиши. "
            "«Сменить категорию» переключает категории по кругу (Все → … → Все); пока выбрана категория, "
            "«Следующий/Предыдущий» и автопереход не выходят за её пределы. "
            "«Убрать таймер» сбрасывает таймер или отложенный старт (по умолчанию не назначена); "
            "задержка старта после копирования — в секундах (по умолчанию 10, 0 — сразу). "
            "Пока идёт запись, глобальные хоткеи приостановлены. Без посимвольного набора и без Enter: "
            "только буфер обмена и, при выборе, обычный Ctrl+V.",
            bg=card_bg,
            fg=COLORS["muted_dark"],
            font=font(9),
            justify="left",
            anchor="w",
            wraplength=700,
        ).grid(row=4, column=0, sticky="w", padx=16, pady=(0, 9))

        # Body: list + editor
        body = tk.Frame(self, bg=bg)
        body.grid(row=2, column=0, sticky="nsew", padx=24, pady=(0, 12))
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1, uniform="tplcols")
        body.grid_columnconfigure(1, weight=1, uniform="tplcols")
        self._build_list(body)
        self._build_editor(body)

    def _build_global_key_cell(self, parent, col: int, field: str, value: str) -> None:
        card_bg = COLORS["card"]
        cell = tk.Frame(parent, bg=card_bg)
        cell.grid(row=0, column=col, sticky="ew", padx=6)
        tk.Label(
            cell,
            text=_GLOBAL_KEY_LABELS[field],
            bg=card_bg,
            fg=COLORS["muted"],
            font=font(9),
            anchor="w",
        ).pack(fill="x")
        row = tk.Frame(cell, bg=card_bg)
        row.pack(fill="x", pady=(2, 0))
        recorder = HotkeyRecorder(
            row,
            value,
            allow_empty=True,
            multiple=True,
            width=128,
            on_change=lambda val, f=field: self._global_hotkey_changed(f, val),
            on_recording_change=lambda active: self._on_recorder_recording(recorder, active),
        )
        recorder.pack(side="left")
        self._global_recorders[field] = recorder
        FlatButton(
            row,
            text="×",
            command=lambda f=field: self._clear_global_hotkey(f),
            bg=COLORS["button"],
            fg=COLORS["muted"],
            hover_bg=COLORS["danger_bg"],
            hover_fg=COLORS["danger"],
            font=font(11, "bold"),
            padx=7,
            pady=5,
        ).pack(side="left", padx=(5, 0))

    def _checkbox(self, parent, text: str, variable: BooleanVar, command=None) -> ctk.CTkCheckBox:
        return ctk.CTkCheckBox(
            parent,
            text=text,
            variable=variable,
            command=command or self._options_changed,
            onvalue=True,
            offvalue=False,
            font=font(10),
            text_color=COLORS["text"],
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            border_color=COLORS["stroke"],
            checkmark_color=COLORS["on_accent"],
            border_width=2,
            corner_radius=5,
            checkbox_width=18,
            checkbox_height=18,
        )

    def _update_auto_capture_entry_state(self) -> None:
        """Поле задержки автоскриншота активно только при включённой галочке."""
        try:
            enabled = bool(self.auto_capture_var.get())
            self.auto_capture_delay_entry.configure(
                state="normal" if enabled else "disabled",
                fg_color=COLORS["input"] if enabled else COLORS["card_hover"],
                border_color=COLORS["stroke"],
            )
        except Exception:
            log.debug("Не удалось обновить поле задержки автоскриншота", exc_info=True)

    def _radio(self, parent, text: str, value: str) -> ctk.CTkRadioButton:
        return ctk.CTkRadioButton(
            parent,
            text=text,
            variable=self.paste_var,
            value=value,
            command=self._options_changed,
            font=font(10),
            text_color=COLORS["text"],
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            border_color=COLORS["stroke"],
            radiobutton_width=18,
            radiobutton_height=18,
            border_width_unchecked=2,
            border_width_checked=5,
        )

    def _build_list(self, body) -> None:
        card_bg = COLORS["card"]
        list_card = ctk.CTkFrame(
            body,
            fg_color=card_bg,
            corner_radius=14,
            border_width=1,
            border_color=COLORS["stroke"],
        )
        list_card.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        list_card.grid_rowconfigure(2, weight=1)
        list_card.grid_columnconfigure(0, weight=1)
        head = tk.Frame(list_card, bg=card_bg)
        head.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 4))
        head.grid_columnconfigure(0, weight=1)
        self.list_title = tk.Label(
            head,
            text="ШАБЛОНЫ",
            bg=card_bg,
            fg=COLORS["accent"],
            font=font(9, "bold"),
            anchor="w",
        )
        self.list_title.grid(row=0, column=0, sticky="w")
        ctk.CTkButton(
            head,
            text="+ Новый шаблон",
            command=self._new_editor,
            width=118,
            height=28,
            corner_radius=8,
            fg_color=COLORS["accent_soft"],
            hover_color=COLORS["button_hover"],
            text_color=COLORS["accent"],
            font=font(10, "bold"),
        ).grid(row=0, column=1, sticky="e")
        # Строка выбора категории: кнопки-стрелки, название (клик = вперёд)
        # и подсказка о глобальной клавише смены категории.
        self.category_bar = tk.Frame(list_card, bg=card_bg)
        self.category_bar.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 5))
        self.category_bar.grid_columnconfigure(1, weight=1)
        self.category_prev_btn = FlatButton(
            self.category_bar,
            text="◀",
            command=lambda: self._step_category(-1),
            bg=COLORS["button"],
            fg=COLORS["muted"],
            hover_bg=COLORS["button_hover"],
            hover_fg=COLORS["text"],
            font=font(10, "bold"),
            padx=7,
            pady=3,
        )
        self.category_prev_btn.grid(row=0, column=0, sticky="w")
        self.category_label = tk.Label(
            self.category_bar,
            text="Все категории",
            bg=COLORS["card_hover"],
            fg=COLORS["text"],
            font=font(10, "bold"),
            cursor="hand2",
            padx=8,
            pady=4,
            anchor="center",
        )
        self.category_label.grid(row=0, column=1, sticky="ew", padx=5)
        self.category_label.bind("<Button-1>", lambda _e: self._step_category(1))
        self.category_next_btn = FlatButton(
            self.category_bar,
            text="▶",
            command=lambda: self._step_category(1),
            bg=COLORS["button"],
            fg=COLORS["muted"],
            hover_bg=COLORS["button_hover"],
            hover_fg=COLORS["text"],
            font=font(10, "bold"),
            padx=7,
            pady=3,
        )
        self.category_next_btn.grid(row=0, column=2, sticky="e")
        self.category_hint = tk.Label(
            self.category_bar,
            text="",
            bg=card_bg,
            fg=COLORS["muted_dark"],
            font=font(8),
            anchor="e",
        )
        self.category_hint.grid(row=0, column=3, sticky="e", padx=(6, 2))

        # Таймер выбранной категории: минуты хранятся в настройках шаблонов.
        self.category_timer_row = tk.Frame(self.category_bar, bg=card_bg)
        self.category_timer_row.grid(
            row=1, column=0, columnspan=4, sticky="ew", pady=(5, 0)
        )
        timer_controls = tk.Frame(self.category_timer_row, bg=card_bg)
        timer_controls.pack(fill="x")
        tk.Label(
            timer_controls,
            text="Таймер категории:",
            bg=card_bg,
            fg=COLORS["muted"],
            font=font(9),
        ).pack(side="left")
        self.category_timer_var = StringVar(value="")
        self.category_timer_entry = ctk.CTkEntry(
            timer_controls,
            textvariable=self.category_timer_var,
            placeholder_text="0",
            width=48,
            height=26,
            font=font(10),
            fg_color=COLORS["input"],
            border_color=COLORS["stroke"],
            text_color=COLORS["text"],
            placeholder_text_color=COLORS["placeholder"],
            justify="center",
        )
        self.category_timer_entry.pack(side="left", padx=(6, 4))
        self.category_timer_entry.bind(
            "<FocusOut>", lambda _e: self._save_category_timer()
        )
        self.category_timer_entry.bind(
            "<Return>", lambda _e: self._save_category_timer()
        )
        tk.Label(
            timer_controls,
            text="мин",
            bg=card_bg,
            fg=COLORS["muted"],
            font=font(9),
        ).pack(side="left")
        trigger_controls = tk.Frame(self.category_timer_row, bg=card_bg)
        trigger_controls.pack(fill="x", pady=(4, 0))
        tk.Label(
            trigger_controls,
            text="Старт с шаблона:",
            bg=card_bg,
            fg=COLORS["muted"],
            font=font(9),
        ).pack(side="left")
        self._CATEGORY_TRIGGER_PLACEHOLDER = "— выберите шаблон —"
        self._category_trigger_map: dict[str, str] = {
            self._CATEGORY_TRIGGER_PLACEHOLDER: ""
        }
        self._category_trigger_loading = False
        self.category_trigger_var = StringVar(
            value=self._CATEGORY_TRIGGER_PLACEHOLDER
        )
        self.category_trigger_menu = ctk.CTkOptionMenu(
            trigger_controls,
            values=[self._CATEGORY_TRIGGER_PLACEHOLDER],
            variable=self.category_trigger_var,
            command=self._on_category_trigger_selected,
            width=228,
            height=26,
            font=font(9),
            fg_color=COLORS["input"],
            button_color=COLORS["button"],
            button_hover_color=COLORS["button_hover"],
            text_color=COLORS["text"],
            dropdown_fg_color=COLORS["card"],
            dropdown_hover_color=COLORS["button_hover"],
            dropdown_text_color=COLORS["text"],
        )
        self.category_trigger_menu.pack(side="left", padx=(6, 0), fill="x", expand=True)
        self.category_timer_hint = tk.Label(
            self.category_timer_row,
            text="",
            bg=card_bg,
            fg=COLORS["muted_dark"],
            font=font(8),
            anchor="w",
            justify="left",
            wraplength=360,
        )
        self.category_timer_hint.pack(fill="x", anchor="w", pady=(2, 0))
        self._category_timer_bound = ""

        self.list_scroll = FastScrollFrame(
            list_card,
            bg=card_bg,
            button_color=COLORS["scrollbar"],
            button_hover_color=COLORS["scrollbar_hover"],
        )
        self.list_scroll.grid(row=2, column=0, sticky="nsew", padx=(8, 4), pady=(0, 8))
        self.list_scroll.grid_columnconfigure(0, weight=1)

    def _build_editor(self, body) -> None:
        card_bg = COLORS["card"]
        editor = ctk.CTkFrame(
            body,
            fg_color=card_bg,
            corner_radius=14,
            border_width=1,
            border_color=COLORS["stroke"],
        )
        editor.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        editor.grid_columnconfigure(0, weight=1)
        editor.grid_rowconfigure(1, weight=1)

        title_row = tk.Frame(editor, bg=card_bg)
        title_row.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 4))
        title_row.grid_columnconfigure(0, weight=1)
        self.editor_title = tk.Label(
            title_row,
            text="НОВЫЙ ШАБЛОН",
            bg=card_bg,
            fg=COLORS["accent"],
            font=font(9, "bold"),
            anchor="w",
        )
        self.editor_title.grid(row=0, column=0, sticky="w")
        tk.Label(
            title_row,
            text="автосохранение",
            bg=card_bg,
            fg=COLORS["muted_dark"],
            font=font(8),
        ).grid(row=0, column=1, sticky="e")

        form = tk.Frame(editor, bg=card_bg)
        form.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 10))
        form.grid_columnconfigure(0, weight=1)
        form.grid_columnconfigure(1, weight=0)
        form.grid_rowconfigure(5, weight=1)

        tk.Label(
            form,
            text="Название",
            bg=card_bg,
            fg=COLORS["muted"],
            font=font(9),
            anchor="w",
        ).grid(row=0, column=0, columnspan=2, sticky="w")
        self.title_entry = ctk.CTkEntry(
            form,
            placeholder_text="Например: Гум. помощь — начало",
            height=30,
            font=font(10),
            fg_color=COLORS["input"],
            border_color=COLORS["stroke"],
            text_color=COLORS["text"],
            placeholder_text_color=COLORS["placeholder"],
        )
        self.title_entry.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(2, 6))

        meta = tk.Frame(form, bg=card_bg)
        meta.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        meta.grid_columnconfigure(0, weight=1)
        meta.grid_columnconfigure(1, weight=0)
        group_col = tk.Frame(meta, bg=card_bg)
        group_col.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        group_col.grid_columnconfigure(0, weight=1)
        tk.Label(
            group_col,
            text="Категория (необязательно)",
            bg=card_bg,
            fg=COLORS["muted"],
            font=font(9),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self.group_entry = ctk.CTkEntry(
            group_col,
            placeholder_text="например, Гум. помощь",
            height=30,
            font=font(10),
            fg_color=COLORS["input"],
            border_color=COLORS["stroke"],
            text_color=COLORS["text"],
            placeholder_text_color=COLORS["placeholder"],
        )
        self.group_entry.grid(row=1, column=0, sticky="ew", pady=(2, 0))

        key_col = tk.Frame(meta, bg=card_bg)
        key_col.grid(row=0, column=1, sticky="ew")
        tk.Label(
            key_col,
            text="Личная клавиша",
            bg=card_bg,
            fg=COLORS["muted"],
            font=font(9),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        key_row = tk.Frame(key_col, bg=card_bg)
        key_row.grid(row=1, column=0, sticky="w", pady=(2, 0))
        self.item_hotkey = HotkeyRecorder(
            key_row,
            "",
            allow_empty=True,
            multiple=True,
            width=118,
            on_recording_change=lambda active: self._on_recorder_recording(
                self.item_hotkey, active
            ),
        )
        self.item_hotkey.pack(side="left")
        FlatButton(
            key_row,
            text="×",
            command=lambda: self.item_hotkey.set_value("", notify=False),
            bg=COLORS["button"],
            fg=COLORS["muted"],
            hover_bg=COLORS["danger_bg"],
            hover_fg=COLORS["danger"],
            font=font(11, "bold"),
            padx=7,
            pady=5,
        ).pack(side="left", padx=(5, 0))

        auto_box = tk.Frame(form, bg=card_bg)
        auto_box.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, 7))
        auto_box.grid_columnconfigure(0, weight=1)
        auto_capture_row = tk.Frame(auto_box, bg=card_bg)
        auto_capture_row.grid(row=0, column=0, sticky="ew")
        self.auto_capture_var = BooleanVar(value=False)
        self._checkbox(
            auto_capture_row,
            "Автоскриншот после применения",
            self.auto_capture_var,
            command=self._update_auto_capture_entry_state,
        ).pack(side="left")
        tk.Label(
            auto_capture_row,
            text="через",
            bg=card_bg,
            fg=COLORS["muted"],
            font=font(9),
        ).pack(side="left", padx=(8, 3))
        self.auto_capture_delay_var = StringVar(value="3")
        self.auto_capture_delay_entry = ctk.CTkEntry(
            auto_capture_row,
            textvariable=self.auto_capture_delay_var,
            placeholder_text="3",
            width=42,
            height=26,
            font=font(10),
            fg_color=COLORS["card_hover"],
            border_color=COLORS["stroke"],
            text_color=COLORS["text"],
            placeholder_text_color=COLORS["placeholder"],
            justify="center",
            state="disabled",
        )
        self.auto_capture_delay_entry.pack(side="left")
        tk.Label(
            auto_capture_row,
            text="сек",
            bg=card_bg,
            fg=COLORS["muted"],
            font=font(9),
        ).pack(side="left", padx=(3, 4))
        tk.Label(
            auto_capture_row,
            text="(0 — сразу)",
            bg=card_bg,
            fg=COLORS["muted_dark"],
            font=font(8),
        ).pack(side="left")
        auto_group_row = tk.Frame(auto_box, bg=card_bg)
        auto_group_row.grid(row=1, column=0, sticky="ew", pady=(3, 0))
        self.auto_group_var = BooleanVar(value=False)
        self._checkbox(
            auto_group_row,
            "Собрать набор после применения",
            self.auto_group_var,
            command=lambda: None,
        ).pack(side="left")
        tk.Label(
            auto_group_row,
            text="(после автоскриншота, если он включён)",
            bg=card_bg,
            fg=COLORS["muted_dark"],
            font=font(8),
        ).pack(side="left", padx=(6, 0))

        tk.Label(
            form,
            text="Текст шаблона (переносы строк сохраняются)",
            bg=card_bg,
            fg=COLORS["muted"],
            font=font(9),
            anchor="w",
        ).grid(row=4, column=0, sticky="w")
        self.emoji_btn = FlatButton(
            form,
            text="😀 Смайлики",
            command=self._toggle_emoji_picker,
            bg=COLORS["accent_soft"],
            fg=COLORS["accent"],
            hover_bg=COLORS["button_hover"],
            hover_fg=COLORS["accent_hover"],
            font=font(9, "bold"),
            padx=8,
            pady=2,
        )
        self.emoji_btn.grid(row=4, column=1, sticky="e", padx=(8, 0))
        # Текстовое поле с рамкой цвета темы.
        self.text_wrap = tk.Frame(
            form,
            bg=COLORS["input"],
            highlightthickness=1,
            highlightbackground=COLORS["stroke"],
            highlightcolor=COLORS["accent"],
        )
        self.text_wrap.grid(row=5, column=0, columnspan=2, sticky="nsew", pady=(2, 8))
        self.text_wrap.grid_rowconfigure(0, weight=1)
        self.text_wrap.grid_columnconfigure(0, weight=1)
        self.text_edit = tk.Text(
            self.text_wrap,
            height=5,
            wrap="word",
            bg=COLORS["input"],
            fg=COLORS["text"],
            insertbackground=COLORS["text"],
            selectbackground=COLORS["accent_soft"],
            selectforeground=COLORS["text"],
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=font(10),
            padx=8,
            pady=6,
            undo=True,
        )
        self.text_edit.grid(row=0, column=0, sticky="nsew")

        buttons = tk.Frame(form, bg=card_bg)
        buttons.grid(row=6, column=0, columnspan=2, sticky="ew")
        self.save_btn = ctk.CTkButton(
            buttons,
            text="Добавить шаблон",
            command=self._save_editor,
            height=32,
            width=150,
            corner_radius=9,
            fg_color=COLORS["primary"],
            hover_color=COLORS["primary_hover"],
            text_color=COLORS["on_primary"],
            font=font(10, "bold"),
        )
        self.save_btn.pack(side="left")
        ctk.CTkButton(
            buttons,
            text="Очистить форму",
            command=self._new_editor,
            height=32,
            width=118,
            corner_radius=9,
            fg_color="transparent",
            hover_color=COLORS["button"],
            border_width=1,
            border_color=COLORS["stroke"],
            text_color=COLORS["muted"],
            font=font(10),
        ).pack(side="left", padx=(8, 0))

    # ------------------------------------------------------------------ emoji picker

    def _toggle_emoji_picker(self) -> None:
        picker = self._emoji_picker
        if picker is not None:
            try:
                if picker.winfo_exists():
                    self._close_emoji_picker()
                    return
            except Exception:
                pass
            self._emoji_picker = None
        self._open_emoji_picker()

    def _close_emoji_picker(self, *, restore_focus: bool = True) -> None:
        picker = self._emoji_picker
        self._emoji_picker = None
        self._emoji_tabs_frame = None
        self._emoji_grid = None
        if picker is not None:
            try:
                if picker.winfo_exists():
                    picker.destroy()
            except Exception:
                pass
        if restore_focus:
            try:
                if self.text_edit.winfo_exists():
                    self.text_edit.focus_set()
            except Exception:
                pass

    def _open_emoji_picker(self) -> None:
        parent = self.winfo_toplevel()
        bg = COLORS["bg"]
        card_bg = COLORS["card"]
        try:
            picker = tk.Toplevel(parent)
        except Exception:
            log.debug("Не удалось открыть палитру смайликов", exc_info=True)
            return
        picker.withdraw()
        picker.title("Смайлики")
        picker.configure(bg=bg)
        picker.resizable(False, False)
        try:
            picker.transient(parent)
        except Exception:
            pass
        picker.protocol("WM_DELETE_WINDOW", self._close_emoji_picker)
        picker.bind("<Escape>", lambda _e: self._close_emoji_picker())
        self._emoji_picker = picker

        card = tk.Frame(
            picker,
            bg=card_bg,
            highlightthickness=1,
            highlightbackground=COLORS["stroke"],
            highlightcolor=COLORS["stroke"],
        )
        card.pack(fill="both", expand=True, padx=8, pady=8)
        header = tk.Frame(card, bg=card_bg)
        header.pack(fill="x", padx=10, pady=(8, 4))
        tk.Label(
            header,
            text="СМАЙЛИКИ",
            bg=card_bg,
            fg=COLORS["accent"],
            font=font(9, "bold"),
            anchor="w",
        ).pack(side="left")
        FlatButton(
            header,
            text="×",
            command=self._close_emoji_picker,
            bg=card_bg,
            fg=COLORS["muted"],
            hover_bg=COLORS["danger_bg"],
            hover_fg=COLORS["danger"],
            font=font(11, "bold"),
            padx=7,
            pady=1,
        ).pack(side="right")

        self._emoji_tabs_frame = tk.Frame(card, bg=card_bg)
        self._emoji_tabs_frame.pack(fill="x", padx=10, pady=(0, 6))
        self._emoji_grid = tk.Frame(card, bg=card_bg)
        self._emoji_grid.pack(fill="both", expand=True, padx=8, pady=(0, 4))
        tk.Label(
            card,
            text="Клик вставляет смайлик в текст на месте курсора. Смайлики можно также "
            "вводить и вставлять с клавиатуры — они сохраняются в шаблоне и попадают "
            "в буфер обмена вместе с текстом.",
            bg=card_bg,
            fg=COLORS["muted_dark"],
            font=font(8),
            justify="left",
            anchor="w",
            wraplength=330,
        ).pack(fill="x", padx=10, pady=(0, 8))

        self._show_emoji_category(self._emoji_picker_category)
        try:
            picker.update_idletasks()
            width = max(340, int(picker.winfo_reqwidth()))
            height = max(200, int(picker.winfo_reqheight()))
            bx = int(self.emoji_btn.winfo_rootx())
            by = int(self.emoji_btn.winfo_rooty())
            bw = max(1, int(self.emoji_btn.winfo_width()))
            bh = max(1, int(self.emoji_btn.winfo_height()))
            screen_w = max(1, int(picker.winfo_screenwidth()))
            screen_h = max(1, int(picker.winfo_screenheight()))
            x = max(10, min(screen_w - width - 10, bx + bw - width))
            y = by + bh + 6
            if y + height > screen_h - 40:
                y = max(10, by - height - 6)
            picker.geometry(f"+{x}+{y}")
        except Exception:
            log.debug("Не удалось позиционировать палитру смайликов", exc_info=True)
        picker.deiconify()
        picker.lift()
        try:
            picker.focus_set()
        except Exception:
            pass

    def _show_emoji_category(self, name: str) -> None:
        tabs = self._emoji_tabs_frame
        grid = self._emoji_grid
        if tabs is None or grid is None:
            return
        try:
            if not tabs.winfo_exists() or not grid.winfo_exists():
                return
        except Exception:
            return
        selected = name
        emojis: tuple[str, ...] = EMOJI_CATEGORIES[0][1]
        for cat_name, cat_emojis in EMOJI_CATEGORIES:
            if cat_name == name:
                emojis = cat_emojis
                break
        else:
            selected = EMOJI_CATEGORIES[0][0]
        self._emoji_picker_category = selected
        for child in list(tabs.winfo_children()):
            try:
                child.destroy()
            except Exception:
                pass
        for cat_name, _cat_emojis in EMOJI_CATEGORIES:
            active = cat_name == selected
            FlatButton(
                tabs,
                text=cat_name,
                command=lambda n=cat_name: self._show_emoji_category(n),
                bg=COLORS["accent_soft"] if active else COLORS["button"],
                fg=COLORS["accent"] if active else COLORS["muted"],
                hover_bg=COLORS["button_hover"],
                hover_fg=COLORS["text"],
                font=font(9, "bold" if active else "normal"),
                padx=7,
                pady=4,
            ).pack(side="left", padx=(0, 4))
        for child in list(grid.winfo_children()):
            try:
                child.destroy()
            except Exception:
                pass
        columns = 8
        for i, emoji in enumerate(emojis):
            photo = self._emoji_photo(emoji, grid)
            if photo is not None:
                btn = FlatButton(
                    grid,
                    text="",
                    command=lambda e=emoji: self._insert_emoji(e),
                    bg=COLORS["button"],
                    fg=COLORS["text"],
                    hover_bg=COLORS["accent_soft"],
                    hover_fg=COLORS["accent_hover"],
                    font=emoji_font(13),
                    padx=4,
                    pady=4,
                )
                btn.configure(image=photo, width=28, height=28)
            else:
                btn = FlatButton(
                    grid,
                    text=emoji,
                    command=lambda e=emoji: self._insert_emoji(e),
                    bg=COLORS["button"],
                    fg=COLORS["text"],
                    hover_bg=COLORS["accent_soft"],
                    hover_fg=COLORS["accent_hover"],
                    font=emoji_font(13),
                    padx=5,
                    pady=3,
                )
            btn.grid(row=i // columns, column=i % columns, padx=2, pady=2)

    def _emoji_photo(self, emoji: str, master) -> object | None:
        """PhotoImage цветного смайлика (кэшируется на время жизни вкладки)."""
        photo = self._emoji_photos.get(emoji)
        if photo is not None:
            return photo
        image = color_emoji_image(emoji, 28)
        if image is None:
            return None
        try:
            from PIL import ImageTk

            photo = ImageTk.PhotoImage(image, master=master)
        except Exception:
            log.debug("Не удалось подготовить картинку смайлика", exc_info=True)
            return None
        self._emoji_photos[emoji] = photo
        return photo

    def _insert_emoji(self, emoji: str) -> None:
        try:
            if not self.text_edit.winfo_exists():
                return
            self.text_edit.insert("insert", emoji)
            self.text_edit.see("insert")
            try:
                self.text_edit.edit_separator()
            except Exception:
                pass
        except Exception:
            log.debug("Не удалось вставить смайлик в текст", exc_info=True)

    # ------------------------------------------------------------------ list

    def refresh_list(self) -> None:
        try:
            if not self.list_scroll.winfo_exists():
                return
        except Exception:
            return
        for child in list(self.list_scroll.winfo_children()):
            try:
                child.destroy()
            except Exception:
                pass
        self._cards.clear()
        self._markers.clear()
        self._card_numbers.clear()
        self.store.normalize_category()
        templates = self.store.templates
        indices = self.store.filtered_indices()
        if self.store.active_category:
            self.list_title.configure(
                text=f"ШАБЛОНЫ • {len(indices)} из {len(templates)}  •  {self.store.active_category}"
            )
        else:
            self.list_title.configure(text=f"ШАБЛОНЫ • {len(templates)}")
        self._update_category_bar()
        card_bg = COLORS["card"]
        if not templates:
            empty = tk.Frame(self.list_scroll, bg=card_bg)
            empty.grid(row=0, column=0, sticky="ew", padx=10, pady=16)
            tk.Label(
                empty,
                text="Пока нет ни одного шаблона",
                bg=card_bg,
                fg=COLORS["text"],
                font=font(13, "bold"),
                anchor="w",
            ).pack(fill="x")
            tk.Label(
                empty,
                text="Нажмите «+ Новый шаблон», укажите название и текст.\n"
                "Личная клавиша необязательна — можно переключаться глобальными клавишами "
                "и вставлять текущий шаблон.",
                bg=card_bg,
                fg=COLORS["muted"],
                font=font(10),
                justify="left",
                anchor="w",
                wraplength=340,
            ).pack(fill="x", pady=(4, 0))
            self.highlight_active()
            return

        row = 0
        last_group: str | None = None
        total = len(indices)
        for pos, idx in enumerate(indices):
            tpl = templates[idx]
            group = (tpl.group or "").strip()
            if pos == 0 or group != last_group:
                label = group if group else "Без категории"
                tk.Label(
                    self.list_scroll,
                    text=f"▸ {label}",
                    bg=card_bg,
                    fg=COLORS["muted_dark"],
                    font=font(9, "bold"),
                    anchor="w",
                ).grid(row=row, column=0, sticky="ew", padx=8, pady=(6 if row else 2, 2))
                row += 1
                last_group = group
            card = self._build_card(self.list_scroll, idx, pos, tpl, total)
            card.grid(row=row, column=0, sticky="ew", padx=6, pady=3)
            self._cards[tpl.id] = card
            self._card_numbers[tpl.id] = pos + 1
            row += 1
        self.highlight_active()

    def _update_category_bar(self) -> None:
        try:
            store = self.store
            options = store.category_options()
            category = store.active_category
            count = len(store.filtered_indices())
            title = category if category else "Все категории"
            self.category_label.configure(
                text=f"▸ {title}  ({count})",
                fg=COLORS["accent"] if category else COLORS["text"],
            )
            hotkey = store.settings.category_hotkey
            self.category_hint.configure(text=f"смена: {hotkey}" if hotkey else "смена: —")
            can_switch = len(options) > 1
            self.category_prev_btn.set_enabled(can_switch)
            self.category_next_btn.set_enabled(can_switch)
            # Строка категорий нужна только когда категории вообще есть.
            if len(options) > 1:
                self.category_bar.grid()
            else:
                self.category_bar.grid_remove()
        except Exception:
            log.debug("Не удалось обновить строку категорий", exc_info=True)
        self._sync_category_timer_field()

    def _category_timer_hint_text(self, category: str) -> str:
        if not category:
            return "Выберите категорию, чтобы задать её таймер"
        minutes = self.store.category_timer_minutes(category)
        if minutes is None:
            return "0 или пусто — без таймера; старт только с выбранного шаблона"
        trigger = self.store.category_timer_trigger(category)
        if trigger is None:
            return "Выберите шаблон, с которого стартует таймер категории"
        title = trigger.title if len(trigger.title) <= 28 else trigger.title[:27] + "…"
        delay = self.store.settings.timer_delay_seconds
        when = (
            f" через {delay} сек после копирования"
            if delay > 0
            else " сразу после копирования"
        )
        return f"Таймер стартует только с шаблона «{title}»{when}"

    def _populate_category_trigger_menu(self, category: str) -> None:
        placeholder = self._CATEGORY_TRIGGER_PLACEHOLDER
        if not category:
            self._category_trigger_map = {placeholder: ""}
            self._category_trigger_loading = True
            try:
                self.category_trigger_menu.configure(
                    values=[placeholder],
                    state="disabled",
                    fg_color=COLORS["card_hover"],
                    button_color=COLORS["card_hover"],
                    text_color=COLORS["muted"],
                )
                self.category_trigger_menu.set(placeholder)
            finally:
                self._category_trigger_loading = False
            return
        trigger_id = self.store.category_timer_trigger_id(category)
        values = [placeholder]
        mapping = {placeholder: ""}
        selected = placeholder
        for pos, idx in enumerate(self.store.filtered_indices(category), 1):
            tpl = self.store.templates[idx]
            title = tpl.title if len(tpl.title) <= 28 else tpl.title[:27] + "…"
            label = f"{pos:02d}. {title}"
            values.append(label)
            mapping[label] = tpl.id
            if tpl.id == trigger_id:
                selected = label
        self._category_trigger_map = mapping
        self._category_trigger_loading = True
        try:
            self.category_trigger_menu.configure(
                values=values,
                state="normal",
                fg_color=COLORS["input"],
                button_color=COLORS["button"],
                text_color=COLORS["text"],
            )
            self.category_trigger_menu.set(selected)
        finally:
            self._category_trigger_loading = False

    def _sync_category_timer_field(self) -> None:
        """Показать минуты и шаблон-стартер выбранной категории."""
        try:
            category = self.store.active_category
            self._category_timer_bound = category
            if category:
                minutes = self.store.category_timer_minutes(category)
                self.category_timer_var.set(str(minutes) if minutes else "")
                self.category_timer_entry.configure(
                    state="normal",
                    fg_color=COLORS["input"],
                    border_color=COLORS["stroke"],
                )
            else:
                self.category_timer_var.set("")
                self.category_timer_entry.configure(
                    state="disabled",
                    fg_color=COLORS["card_hover"],
                    border_color=COLORS["stroke"],
                )
            self._populate_category_trigger_menu(category)
            self.category_timer_hint.configure(
                text=self._category_timer_hint_text(category)
            )
        except Exception:
            log.debug("Не удалось обновить поле таймера категории", exc_info=True)

    def _on_category_trigger_selected(self, choice: str) -> None:
        if getattr(self, "_category_trigger_loading", False):
            return
        try:
            category = self.store.active_category
            if not category or category != self._category_timer_bound:
                return
            if choice not in self._category_trigger_map:
                return
            tpl_id = self._category_trigger_map.get(choice, "")
            tpl = self.store.get(tpl_id) if tpl_id else None
            changed = self.store.set_category_timer_trigger(category, tpl_id)
            self.category_timer_hint.configure(
                text=self._category_timer_hint_text(category)
            )
            if tpl is not None:
                if changed:
                    delay = self.store.settings.timer_delay_seconds
                    when = f" через {delay} сек" if delay > 0 else ""
                    self.app.set_status(
                        f"Таймер категории «{category}» стартует с шаблона "
                        f"«{tpl.title}»{when}.",
                        "success",
                    )
            elif changed:
                self.app.set_status(
                    f"Шаблон-стартер для категории «{category}» не выбран — "
                    "таймер не запустится.",
                    "info",
                )
        except Exception:
            log.debug("Не удалось выбрать шаблон-стартер таймера", exc_info=True)

    def _save_category_timer(self) -> None:
        try:
            category = self.store.active_category
            if not category or category != self._category_timer_bound:
                return
            minutes: int | None
            raw = self.category_timer_var.get().strip()
            if not raw or raw == "0":
                minutes = None
            else:
                try:
                    minutes = int(raw)
                except ValueError:
                    self.app.set_status(
                        "Таймер категории: введите целое число минут от 1 до 1440 "
                        "или оставьте поле пустым.",
                        "warning",
                    )
                    self._sync_category_timer_field()
                    return
                if minutes <= 0:
                    minutes = None
                else:
                    clamped = max(1, min(1440, minutes))
                    if clamped != minutes:
                        self.app.set_status(
                            "Таймер категории: допустимо от 1 до 1440 минут.", "warning"
                        )
                    minutes = clamped
            previous = self.store.category_timer_minutes(category)
            changed = self.store.set_category_timer(category, minutes)
            self._sync_category_timer_field()
            if minutes is None:
                if changed or previous is not None:
                    self.app.set_status(
                        f"Таймер категории «{category}» выключен.", "info"
                    )
            else:
                if changed or previous != minutes:
                    trigger = self.store.category_timer_trigger(category)
                    delay = self.store.settings.timer_delay_seconds
                    if trigger is not None:
                        when = f" через {delay} сек" if delay > 0 else ""
                        extra = f" Стартует с шаблона «{trigger.title}»{when}."
                    else:
                        extra = " Выберите шаблон-стартер."
                    self.app.set_status(
                        f"Таймер категории «{category}»: {minutes} мин.{extra}",
                        "success",
                    )
        except Exception:
            log.debug("Не удалось сохранить таймер категории", exc_info=True)

    def _step_category(self, delta: int) -> None:
        self._save_category_timer()
        self.app._template_hotkey_category(1 if delta >= 0 else -1)

    def _build_card(self, parent, idx: int, pos: int, tpl, total: int) -> tk.Frame:
        card_bg = COLORS["card_hover"]
        card = tk.Frame(
            parent,
            bg=card_bg,
            highlightthickness=2,
            highlightbackground=card_bg,
            highlightcolor=card_bg,
            bd=0,
            cursor="hand2",
        )
        card.grid_columnconfigure(1, weight=1)
        marker = tk.Label(
            card,
            text=f"{pos + 1:02d}",
            bg=card_bg,
            fg=COLORS["muted"],
            font=font(11, "bold"),
            width=2,
            cursor="hand2",
        )
        marker.grid(row=0, column=0, rowspan=3, sticky="nw", padx=(8, 4), pady=(8, 4))
        self._markers[tpl.id] = marker

        title = tk.Label(
            card,
            text=tpl.title or "Без названия",
            bg=card_bg,
            fg=COLORS["text"],
            font=font(11, "bold"),
            anchor="w",
            cursor="hand2",
        )
        title.grid(row=0, column=1, sticky="ew", pady=(7, 0))

        meta = tk.Frame(card, bg=card_bg, cursor="hand2")
        meta.grid(row=1, column=1, sticky="ew", pady=(2, 0))
        clickable: list[tk.Widget] = [card, marker, title, meta]
        if (tpl.group or "").strip():
            badge = tk.Label(
                meta,
                text=tpl.group.strip(),
                bg=COLORS["accent_soft"],
                fg=COLORS["accent"],
                font=font(8, "bold"),
                padx=5,
                pady=1,
                cursor="hand2",
            )
            badge.pack(side="left", padx=(0, 5))
            clickable.append(badge)
        key_text = f"⌨ {tpl.hotkey}" if tpl.hotkey else "без клавиши"
        key_label = tk.Label(
            meta,
            text=key_text,
            bg=card_bg,
            fg=COLORS["accent"] if tpl.hotkey else COLORS["muted_dark"],
            font=font(9),
            cursor="hand2",
        )
        key_label.pack(side="left", padx=(0, 6))
        clickable.append(key_label)
        if bool(getattr(tpl, "auto_capture", False)):
            delay = int(getattr(tpl, "auto_capture_delay_seconds", 0) or 0)
            delay_text = f"через {delay} с" if delay > 0 else "сразу"
            auto_label = tk.Label(
                meta,
                text=f"📸 {delay_text}",
                bg=COLORS["accent_soft"],
                fg=COLORS["accent"],
                font=font(8, "bold"),
                padx=5,
                pady=1,
                cursor="hand2",
            )
            auto_label.pack(side="left", padx=(0, 5))
            clickable.append(auto_label)
        if bool(getattr(tpl, "auto_group", False)):
            group_label = tk.Label(
                meta,
                text="📦 набор",
                bg=COLORS["accent_soft"],
                fg=COLORS["accent"],
                font=font(8, "bold"),
                padx=5,
                pady=1,
                cursor="hand2",
            )
            group_label.pack(side="left", padx=(0, 5))
            clickable.append(group_label)
        # Превью — отдельной строкой под бейджами, чтобы не залезать под кнопки.
        preview_text = " ".join((tpl.text or "").split())
        if len(preview_text) > 34:
            preview_text = preview_text[:33] + "…"
        preview = tk.Label(
            card,
            text=preview_text or " ",
            bg=card_bg,
            fg=COLORS["muted_dark"],
            font=font(9),
            anchor="w",
            cursor="hand2",
        )
        preview.grid(row=2, column=1, sticky="ew", pady=(2, 7))
        clickable.append(preview)
        for widget in clickable:
            widget.bind("<Button-1>", lambda _e, tid=tpl.id: self._activate_template(tid))

        actions = tk.Frame(card, bg=card_bg)
        actions.grid(row=0, column=2, rowspan=3, sticky="e", padx=(4, 5), pady=5)
        FlatButton(
            actions,
            text="↑",
            command=lambda i=idx: self._move_template(i, -1),
            enabled=pos > 0,
            bg=card_bg,
            fg=COLORS["muted"],
            hover_bg=COLORS["button"],
            hover_fg=COLORS["text"],
            font=font(11, "bold"),
            padx=4,
            pady=2,
        ).pack(side="left")
        FlatButton(
            actions,
            text="↓",
            command=lambda i=idx: self._move_template(i, 1),
            enabled=pos < total - 1,
            bg=card_bg,
            fg=COLORS["muted"],
            hover_bg=COLORS["button"],
            hover_fg=COLORS["text"],
            font=font(11, "bold"),
            padx=4,
            pady=2,
        ).pack(side="left")
        FlatButton(
            actions,
            text="✎",
            command=lambda tid=tpl.id: self._edit_template(tid),
            bg=card_bg,
            fg=COLORS["muted"],
            hover_bg=COLORS["button"],
            hover_fg=COLORS["text"],
            font=font(11, "bold"),
            padx=4,
            pady=2,
        ).pack(side="left")
        FlatButton(
            actions,
            text="×",
            command=lambda tid=tpl.id: self._delete_template(tid),
            bg=card_bg,
            fg=COLORS["muted"],
            hover_bg=COLORS["danger_bg"],
            hover_fg=COLORS["danger"],
            font=font(12, "bold"),
            padx=5,
            pady=2,
        ).pack(side="left")
        return card

    def highlight_active(self) -> None:
        active = self.store.active_template()
        active_id = active.id if active is not None else None
        for tid, card in self._cards.items():
            is_active = tid == active_id
            border = COLORS["accent"] if is_active else COLORS["card_hover"]
            try:
                card.configure(highlightbackground=border, highlightcolor=border)
                marker = self._markers.get(tid)
                if marker is not None:
                    if is_active:
                        marker.configure(text="▶", fg=COLORS["accent"])
                    else:
                        marker.configure(
                            text=f"{self._card_numbers.get(tid, 0):02d}",
                            fg=COLORS["muted"],
                        )
            except Exception:
                pass

    # ------------------------------------------------------------------ global settings callbacks

    def _on_recorder_recording(self, recorder: HotkeyRecorder, active: bool) -> None:
        if active:
            self._active_recorders.add(recorder)
            if len(self._active_recorders) == 1:
                self.app._set_template_recording(True)
        else:
            self._active_recorders.discard(recorder)
            if not self._active_recorders:
                self.app._set_template_recording(False)

    def _find_hotkey_conflict(
        self,
        hotkey,
        exclude_template_id: str | None = None,
        exclude_field: str | None = None,
    ) -> str:
        try:
            keys = normalize_hotkey_list(hotkey)
        except (ValueError, TypeError):
            return ""
        if not keys:
            return ""

        def overlaps(value) -> bool:
            try:
                other = set(normalize_hotkey_list(value))
            except (ValueError, TypeError):
                return False
            return any(key in other for key in keys)

        cfg = self.app.config
        for label, value in (
            ("съёмка экрана", cfg.capture_hotkey),
            ("сборка набора", cfg.group_hotkey),
            ("показ/скрытие окна", cfg.toggle_hotkey),
        ):
            if overlaps(value):
                return label
        settings = self.store.settings
        for field, label in _GLOBAL_KEY_LABELS.items():
            if field == exclude_field:
                continue
            if overlaps(getattr(settings, field)):
                return f"глобальная клавиша «{label}»"
        for tpl in self.store.templates:
            if tpl.id == exclude_template_id:
                continue
            if overlaps(tpl.hotkey):
                return f"шаблон «{tpl.title}»"
        return ""

    def _revert_global_recorder(self, field: str) -> None:
        recorder = self._global_recorders.get(field)
        if recorder is None:
            return
        old = getattr(self.store.settings, field)
        self._loading = True
        try:
            recorder.set_value(old, notify=False)
        finally:
            self._loading = False

    def _global_hotkey_changed(self, field: str, value: str) -> None:
        if self._loading:
            return
        try:
            keys = normalize_hotkey_list(value)
            norm = ", ".join(keys)
        except ValueError as exc:
            messagebox.showerror("Ошибка хоткея", str(exc), parent=self.winfo_toplevel())
            self._revert_global_recorder(field)
            return
        conflict = self._find_hotkey_conflict(norm, exclude_field=field)
        if conflict:
            subject = f"Клавиши {norm}" if len(keys) > 1 else f"Клавиша {norm}"
            verb = "уже используются" if len(keys) > 1 else "уже используется"
            messagebox.showerror(
                "Хоткей уже занят",
                f"{subject} {verb}: {conflict}.\n"
                "Выберите другую или очистите поле.",
                parent=self.winfo_toplevel(),
            )
            self._revert_global_recorder(field)
            return
        old_keys = set(normalize_hotkey_list(getattr(self.store.settings, field)))
        risky = [
            key
            for key in keys
            if key not in old_keys and hotkey_needs_modifier_warning(key)
        ]
        if risky:
            subject = (
                f"Клавиши {', '.join(risky)}"
                if len(risky) > 1
                else f"Клавиша {risky[0]}"
            )
            verb = "назначены" if len(risky) > 1 else "назначена"
            proceed = messagebox.askyesno(
                "Хоткей без модификатора",
                f"{subject} {verb} без Ctrl / Shift / Alt / Win.\n\n"
                "Она будет перехватываться во всех программах, пока ShotSet запущен, "
                "и может мешать печатать или работать в играх.\n\nВсё равно сохранить?",
                parent=self.winfo_toplevel(),
            )
            if not proceed:
                self._revert_global_recorder(field)
                return
        setattr(self.store.settings, field, norm)
        self.store.save()
        self.app._start_hotkeys()
        if field == "category_hotkey":
            self._update_category_bar()
        label = _GLOBAL_KEY_LABELS[field]
        if norm:
            if len(keys) > 1:
                self.app.set_status(f"Клавиши «{label}» сохранены: {norm}.", "success")
            else:
                self.app.set_status(f"Клавиша «{label}» сохранена: {norm}.", "success")
        else:
            self.app.set_status(f"Клавиша «{label}» очищена.", "info")

    def _clear_global_hotkey(self, field: str) -> None:
        recorder = self._global_recorders.get(field)
        if recorder is None or (not recorder.get() and not recorder.recording):
            return
        self._loading = True
        try:
            recorder.set_value("", notify=False)
        finally:
            self._loading = False
        setattr(self.store.settings, field, "")
        self.store.save()
        self.app._start_hotkeys()
        if field == "category_hotkey":
            self._update_category_bar()
        self.app.set_status(f"Клавиша «{_GLOBAL_KEY_LABELS[field]}» очищена.", "info")

    def _options_changed(self) -> None:
        if self._loading:
            return
        settings = self.store.settings
        old = (
            settings.auto_advance,
            settings.timer_enabled,
            settings.timer_minutes,
            settings.timer_delay_seconds,
            settings.paste_mode,
            settings.switch_sound,
        )
        raw_minutes = self.timer_minutes_var.get().strip()
        try:
            minutes = int(raw_minutes)
        except (TypeError, ValueError):
            minutes = None
        if minutes is None:
            self.app.set_status(
                "Таймер: введите целое число минут от 1 до 1440.", "warning"
            )
            minutes = settings.timer_minutes
        minutes = max(1, min(1440, minutes))
        self.timer_minutes_var.set(str(minutes))
        raw_delay = self.timer_delay_var.get().strip()
        if not raw_delay:
            delay = 0
        else:
            try:
                delay = int(raw_delay)
            except (TypeError, ValueError):
                self.app.set_status(
                    "Задержка таймера: введите целое число секунд от 0 до 600.",
                    "warning",
                )
                delay = settings.timer_delay_seconds
            else:
                clamped_delay = max(0, min(600, delay))
                if clamped_delay != delay:
                    self.app.set_status(
                        "Задержка таймера: допустимо от 0 до 600 секунд.",
                        "warning",
                    )
                    delay = clamped_delay
        delay = max(0, min(600, delay))
        self.timer_delay_var.set(str(delay))
        auto_advance = bool(self.auto_advance_var.get())
        timer_enabled = bool(self.timer_enabled_var.get())
        switch_sound = bool(self.switch_sound_var.get())
        paste_mode = "paste" if self.paste_var.get() == "paste" else "copy"
        if (
            auto_advance,
            timer_enabled,
            minutes,
            delay,
            paste_mode,
            switch_sound,
        ) == old:
            return
        settings.auto_advance = auto_advance
        settings.timer_enabled = timer_enabled
        settings.timer_minutes = minutes
        settings.timer_delay_seconds = delay
        settings.paste_mode = paste_mode
        settings.switch_sound = switch_sound
        self.store.save()
        if (
            not timer_enabled
            and self.app._template_timer_scheduled()
            and not self.app._template_timer_current_category()
        ):
            self.app._cancel_template_timer()
        try:
            self.category_timer_hint.configure(
                text=self._category_timer_hint_text(self.store.active_category)
            )
        except Exception:
            pass
        self.refresh_timer_status()
        self.app.set_status("Настройки шаблонов сохранены.", "success")

    # ------------------------------------------------------------------ timer

    def _schedule_timer_poll(self) -> None:
        self._timer_poll_job = None
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        self.refresh_timer_status()
        try:
            self._timer_poll_job = self.after(500, self._schedule_timer_poll)
        except Exception:
            pass

    def refresh_timer_status(self) -> None:
        try:
            state = self.app._template_timer_state()
            pending = (
                self.app._template_timer_pending_state() if state is None else None
            )
        except Exception:
            state = None
            pending = None
        try:
            if state is None and pending is None:
                self.timer_label.configure(text="Таймер не запущен", fg=COLORS["muted_dark"])
                self.timer_stop_btn.set_enabled(False)
            elif pending is not None:
                remaining, title = pending
                total = int(remaining + 0.999)
                minutes, seconds = divmod(max(0, total), 60)
                category = getattr(self.app, "_template_timer_pending_category", "")
                if category:
                    if len(category) > 28:
                        category = category[:27] + "…"
                    text = (
                        f"Таймер категории «{category}»: "
                        f"старт через {minutes:02d}:{seconds:02d}"
                    )
                else:
                    if len(title) > 28:
                        title = title[:27] + "…"
                    text = (
                        f"Таймер: старт через {minutes:02d}:{seconds:02d} — {title}"
                    )
                self.timer_label.configure(text=text, fg=COLORS["warning"])
                self.timer_stop_btn.set_enabled(True)
            else:
                remaining, title = state
                total = int(remaining + 0.999)
                minutes, seconds = divmod(max(0, total), 60)
                category = getattr(self.app, "_template_timer_category", "")
                if category:
                    if len(category) > 28:
                        category = category[:27] + "…"
                    text = (
                        f"Таймер категории «{category}»: "
                        f"{minutes:02d}:{seconds:02d}"
                    )
                else:
                    if len(title) > 28:
                        title = title[:27] + "…"
                    text = f"Таймер: {minutes:02d}:{seconds:02d} — {title}"
                self.timer_label.configure(text=text, fg=COLORS["warning"])
                self.timer_stop_btn.set_enabled(True)
        except Exception:
            pass

    def _cancel_timer(self) -> None:
        pending = (
            self.app._template_timer_deadline is None
            and self.app._template_timer_pending_deadline is not None
        )
        category = self.app._template_timer_current_category()
        self.app._cancel_template_timer()
        self.refresh_timer_status()
        action = "отменён" if pending else "остановлен"
        if category:
            self.app.set_status(
                f"Таймер категории «{category}» {action}.", "info"
            )
        else:
            self.app.set_status(f"Таймер шаблона {action}.", "info")

    # ------------------------------------------------------------------ CRUD callbacks

    def _new_editor(self) -> None:
        self._editing_id = None
        self.title_entry.delete(0, "end")
        self.group_entry.delete(0, "end")
        try:
            self.item_hotkey.set_value("", notify=False)
        except Exception:
            pass
        try:
            self.auto_capture_var.set(False)
            self.auto_capture_delay_var.set("3")
            self.auto_group_var.set(False)
            self._update_auto_capture_entry_state()
        except Exception:
            pass
        try:
            self.text_edit.delete("1.0", "end")
            self.text_edit.mark_set("insert", "1.0")
        except Exception:
            pass
        try:
            self.editor_title.configure(text="НОВЫЙ ШАБЛОН")
            self.save_btn.configure(text="Добавить шаблон")
        except Exception:
            pass
        try:
            self.title_entry.focus_set()
        except Exception:
            pass

    def _edit_template(self, template_id: str) -> None:
        tpl = self.store.get(template_id)
        if tpl is None:
            self.app.set_status("Шаблон не найден.", "warning")
            return
        self._editing_id = tpl.id
        try:
            self.title_entry.delete(0, "end")
            self.title_entry.insert(0, tpl.title)
            self.group_entry.delete(0, "end")
            self.group_entry.insert(0, tpl.group)
            self.item_hotkey.set_value(tpl.hotkey, notify=False)
            self.auto_capture_var.set(bool(getattr(tpl, "auto_capture", False)))
            self.auto_capture_delay_var.set(
                str(
                    int(
                        getattr(
                            tpl,
                            "auto_capture_delay_seconds",
                            AUTO_CAPTURE_DELAY_DEFAULT,
                        )
                        or 0
                    )
                )
            )
            self.auto_group_var.set(bool(getattr(tpl, "auto_group", False)))
            self._update_auto_capture_entry_state()
            self.text_edit.delete("1.0", "end")
            self.text_edit.insert("1.0", tpl.text)
            self.text_edit.mark_set("insert", "end-1c")
            self.editor_title.configure(text=f"РЕДАКТИРОВАНИЕ • {tpl.title}")
            self.save_btn.configure(text="Сохранить изменения")
        except Exception:
            log.exception("Не удалось открыть шаблон для редактирования")
            return
        try:
            self.title_entry.focus_set()
        except Exception:
            pass

    def _save_editor(self) -> None:
        parent = self.winfo_toplevel()
        title = self.title_entry.get().strip()
        group = self.group_entry.get().strip()
        try:
            text = self.text_edit.get("1.0", "end-1c")
        except Exception:
            text = ""
        hotkey_raw = self.item_hotkey.get().strip()
        if not title:
            self.app.set_status("Укажите название шаблона.", "warning")
            messagebox.showwarning("Шаблон", "Укажите название шаблона.", parent=parent)
            self.title_entry.focus_set()
            return
        if not text.strip():
            self.app.set_status("Введите текст шаблона.", "warning")
            messagebox.showwarning("Шаблон", "Введите текст шаблона.", parent=parent)
            try:
                self.text_edit.focus_set()
            except Exception:
                pass
            return
        try:
            hotkey_keys = normalize_hotkey_list(hotkey_raw)
            hotkey = ", ".join(hotkey_keys)
        except ValueError as exc:
            messagebox.showerror("Ошибка хоткея", str(exc), parent=parent)
            return
        if hotkey:
            conflict = self._find_hotkey_conflict(hotkey, exclude_template_id=self._editing_id)
            if conflict:
                subject = f"Клавиши {hotkey}" if len(hotkey_keys) > 1 else f"Клавиша {hotkey}"
                verb = "уже используются" if len(hotkey_keys) > 1 else "уже используется"
                messagebox.showerror(
                    "Хоткей уже занят",
                    f"{subject} {verb}: {conflict}.\n"
                    "Выберите другую или очистите поле.",
                    parent=parent,
                )
                return
            risky = [
                key for key in hotkey_keys if hotkey_needs_modifier_warning(key)
            ]
            if risky:
                subject = (
                    f"Клавиши {', '.join(risky)}"
                    if len(risky) > 1
                    else f"Клавиша {risky[0]}"
                )
                verb = "назначены" if len(risky) > 1 else "назначена"
                proceed = messagebox.askyesno(
                    "Хоткей без модификатора",
                    f"{subject} {verb} без Ctrl / Shift / Alt / Win.\n\n"
                    "Такая клавиша будет перехватываться во всех программах, пока ShotSet "
                    "запущен, и может мешать печатать или работать в играх.\n\nВсё равно сохранить?",
                    parent=parent,
                )
                if not proceed:
                    return
        auto_capture = bool(self.auto_capture_var.get())
        auto_group = bool(self.auto_group_var.get())
        raw_delay = self.auto_capture_delay_var.get().strip()
        if not raw_delay:
            auto_delay = AUTO_CAPTURE_DELAY_DEFAULT
        else:
            try:
                auto_delay = int(raw_delay)
            except ValueError:
                auto_delay = None  # type: ignore[assignment]
            if auto_delay is None or auto_delay < 0 or auto_delay > AUTO_CAPTURE_DELAY_MAX:
                if auto_capture:
                    messagebox.showwarning(
                        "Задержка автоскриншота",
                        f"Укажите целое число секунд от 0 до {AUTO_CAPTURE_DELAY_MAX}.",
                        parent=parent,
                    )
                    return
                auto_delay = AUTO_CAPTURE_DELAY_DEFAULT
        saved_new = False
        tpl = None
        if self._editing_id and self.store.get(self._editing_id):
            tpl = self.store.update(
                self._editing_id,
                title=title,
                text=text,
                hotkey=hotkey,
                group=group,
                auto_capture=auto_capture,
                auto_capture_delay_seconds=auto_delay,
                auto_group=auto_group,
            )
        else:
            tpl = self.store.add(
                title=title,
                text=text,
                hotkey=hotkey,
                group=group,
                auto_capture=auto_capture,
                auto_capture_delay_seconds=auto_delay,
                auto_group=auto_group,
            )
            self._editing_id = None
            saved_new = True
        if tpl is None:
            self.app.set_status("Не удалось сохранить шаблон.", "error")
            return
        if saved_new and self.store.active_category:
            # Новый шаблон из другой категории не должен «пропасть» из фильтра.
            new_group = (tpl.group or "").strip()
            if new_group != self.store.active_category:
                self.store.set_category(new_group)
        else:
            self.store.normalize_category()
        self.refresh_list()
        self.app._start_hotkeys()
        self.app.set_status(f"Шаблон «{tpl.title}» сохранён.", "success")
        if saved_new:
            self._new_editor()
        else:
            try:
                self.editor_title.configure(text=f"РЕДАКТИРОВАНИЕ • {tpl.title}")
            except Exception:
                pass

    def _delete_template(self, template_id: str) -> None:
        tpl = self.store.get(template_id)
        if tpl is None:
            return
        if not messagebox.askyesno(
            "Удалить шаблон?",
            f"Удалить шаблон «{tpl.title}»?\nЭто действие нельзя отменить.",
            parent=self.winfo_toplevel(),
        ):
            return
        if not self.store.delete(template_id):
            return
        if self._editing_id == template_id:
            self._new_editor()
        self.refresh_list()
        self.app._start_hotkeys()
        self.app.set_status(f"Шаблон «{tpl.title}» удалён.", "info")

    def _move_template(self, index: int, delta: int) -> None:
        indices = self.store.filtered_indices()
        if not self.store.move(index, delta, indices=indices):
            return
        self.refresh_list()
        self.app._update_tab_info()
        self.app.set_status("Порядок шаблонов сохранён.", "success")

    def _activate_template(self, template_id: str) -> None:
        idx = self.store.index_of(template_id)
        if idx < 0:
            return
        if idx != self.store.active_index:
            self.store.set_active(idx)
        self.highlight_active()
        self.app._update_tab_info()
        tpl = self.store.templates[idx]
        indices = self.store.filtered_indices()
        if idx in indices:
            pos, total = indices.index(idx) + 1, len(indices)
        else:
            pos, total = idx + 1, len(self.store.templates)
        self.app.set_status(
            f"Активный шаблон [{pos}/{total}]: {tpl.title}", "info"
        )

    def on_shown(self) -> None:
        self.highlight_active()
        self.refresh_timer_status()

    def destroy(self) -> None:
        self._close_emoji_picker(restore_focus=False)
        job = self._timer_poll_job
        self._timer_poll_job = None
        if job is not None:
            try:
                self.after_cancel(job)
            except Exception:
                pass
        super().destroy()
