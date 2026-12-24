from __future__ import annotations

import os
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import BooleanVar, StringVar, filedialog, messagebox

import customtkinter as ctk
from PIL import Image, ImageOps

from . import autostart
from .config import (
    AppConfig,
    hotkey_needs_modifier_warning,
    normalize_hotkey_list,
)
from .fastscroll import FastScrollFrame
from .paths import resolve_photos_root
from .sounds import play_sound, sounds_cache_dir
from .storage import Frame, format_ts, plural_frames
from .theme import COLORS, THEME_NAMES, THEME_ORDER, font
from .upload import provider_label
from .widgets import FlatButton, HotkeyRecorder, MiniCheck

IMGUR_REGISTER_URL = "https://api.imgur.com/oauth2/addclient"
PIXHOST_URL = "https://pixhost.to/"
FASTPIC_URL = "https://fastpic.org/"
IMGBOX_URL = "https://imgbox.com/"
CATBOX_URL = "https://catbox.moe/"


class ModalBase(ctk.CTkToplevel):
    def __init__(self, app, title: str, size: tuple[int, int]):
        super().__init__(app, fg_color=COLORS["bg"])
        self.app = app
        self.title(title)
        width, height = size
        parent_x = app.winfo_rootx()
        parent_y = app.winfo_rooty()
        parent_w = app.winfo_width()
        parent_h = app.winfo_height()
        x = max(0, parent_x + (parent_w - width) // 2)
        y = max(0, parent_y + (parent_h - height) // 2)
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.transient(app)
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(120, self._activate)

    def _activate(self) -> None:
        try:
            self.lift()
            self.grab_set()
            self.focus_force()
        except Exception:
            pass

    def on_close(self) -> None:
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()


class SettingsWindow(ModalBase):
    def __init__(self, app, cfg: AppConfig):
        screen_h = app.winfo_screenheight()
        screen_w = app.winfo_screenwidth()
        width = min(610, max(540, screen_w - 100))
        height = min(790, max(560, screen_h - 110))
        super().__init__(app, "Настройки ShotSet", (width, height))
        self.cfg = cfg
        self._pending_photos = cfg.photos_dir
        self._build()

    def _build(self) -> None:
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        scroll = FastScrollFrame(
            self,
            bg=COLORS["bg"],
            button_color=COLORS["scrollbar"],
            button_hover_color=COLORS["scrollbar_hover"],
        )
        scroll.grid(row=0, column=0, sticky="nsew", padx=6, pady=(6, 0))
        scroll.grid_columnconfigure(0, weight=1)
        row = 0

        ctk.CTkLabel(
            scroll,
            text="Настройки",
            font=font(24, "bold"),
            text_color=COLORS["text"],
            anchor="w",
        ).grid(row=row, column=0, sticky="w", padx=18, pady=(10, 0))
        row += 1
        ctk.CTkLabel(
            scroll,
            text="Оформление, хоткеи, формат кадров и хостинг для ссылок.",
            font=font(11),
            text_color=COLORS["muted"],
            anchor="w",
        ).grid(row=row, column=0, sticky="w", padx=18, pady=(2, 12))
        row += 1

        # General
        general = self._section(scroll, "ОБЩИЕ НАСТРОЙКИ")
        general.grid(row=row, column=0, sticky="ew", padx=12, pady=(0, 10))
        row += 1
        self.autostart_var = BooleanVar(value=autostart.is_enabled())
        ctk.CTkCheckBox(
            general,
            text="Запускать ShotSet вместе с Windows",
            variable=self.autostart_var,
            onvalue=True,
            offvalue=False,
            font=font(11),
            text_color=COLORS["text"],
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            border_color=COLORS["stroke"],
            checkmark_color=COLORS["on_accent"],
            border_width=2,
            corner_radius=5,
            checkbox_width=20,
            checkbox_height=20,
        ).grid(row=1, column=0, columnspan=2, sticky="w", padx=16, pady=(6, 4))
        ctk.CTkLabel(
            general,
            text="При входе в Windows ShotSet будет запускаться автоматически. "
            "Запись добавляется в автозагрузку текущего пользователя Windows и "
            "применяется после нажатия «Сохранить»; права администратора не нужны. "
            "Снимите галочку, чтобы убрать ShotSet из автозагрузки.",
            font=font(9),
            text_color=COLORS["muted_dark"],
            justify="left",
            anchor="w",
            wraplength=505,
        ).grid(row=2, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 12))

        # Appearance
        look = self._section(scroll, "ОФОРМЛЕНИЕ ИНТЕРФЕЙСА")
        look.grid(row=row, column=0, sticky="ew", padx=12, pady=(0, 10))
        row += 1
        self._label(look, "Тема").grid(row=1, column=0, sticky="w", padx=16, pady=(2, 6))
        self.theme_var = StringVar(
            value=THEME_NAMES.get(self.cfg.theme, THEME_NAMES[THEME_ORDER[0]])
        )
        # Восемь тем не помещаются в одну строку segmented-кнопки, поэтому
        # рисуем сетку 4×2: выбранная тема выделяется цветом акцента.
        theme_grid = ctk.CTkFrame(look, fg_color="transparent")
        theme_grid.grid(row=2, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 6))
        for col in range(4):
            theme_grid.grid_columnconfigure(col, weight=1, uniform="themes")
        self._theme_chips: dict[str, ctk.CTkButton] = {}
        for idx, key in enumerate(THEME_ORDER):
            label = THEME_NAMES[key]
            chip = ctk.CTkButton(
                theme_grid,
                text=label,
                command=lambda k=key: self._select_theme(k),
                height=32,
                corner_radius=8,
                font=font(10),
                border_width=1,
                border_color=COLORS["stroke"],
            )
            chip.grid(
                row=idx // 4,
                column=idx % 4,
                sticky="ew",
                padx=(0 if idx % 4 == 0 else 4, 0),
                pady=(0 if idx < 4 else 4, 0),
            )
            self._theme_chips[key] = chip
        self._sync_theme_chips()
        ctk.CTkLabel(
            look,
            text="Синяя — классическая тёмно-синяя, Графит — нейтральный серый с голубым "
            "акцентом, Аметист — тёмно-фиолетовая, Изумруд — тёмно-зелёная, Закат — тёплая "
            "тёмная с оранжевым акцентом, Новогодняя — хвойно-зелёная с золотым акцентом, "
            "Красно-чёрная — чёрный фон с красными кнопками, Чёрно-белая — стильная "
            "монохромная тема с белыми кнопками на чёрном фоне. Тема применится после "
            "нажатия «Сохранить».",
            font=font(9),
            text_color=COLORS["muted_dark"],
            justify="left",
            anchor="w",
            wraplength=505,
        ).grid(row=3, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 12))

        # Hotkeys
        hot = self._section(scroll, "ГЛОБАЛЬНЫЕ ХОТКЕИ")
        hot.grid(row=row, column=0, sticky="ew", padx=12, pady=(0, 10))
        row += 1
        self.cap_recorder = self._hotkey_row(
            hot, "Снять экран", self.cfg.capture_hotkey, "F8", row=1
        )
        self.grp_recorder = self._hotkey_row(
            hot, "Собрать набор", self.cfg.group_hotkey, "F9", row=2
        )
        self.tgl_recorder = self._hotkey_row(
            hot, "Показать / скрыть окно", self.cfg.toggle_hotkey, "F10", row=3
        )
        ctk.CTkLabel(
            hot,
            text="Нажмите на поле и введите нужные клавиши подряд — например, F8, затем Num0. "
            "Пока идёт запись, поле подсвечено: первая клавиша начинает новый набор, "
            "следующие добавляются к нему, а прежнее значение заменяется новым. "
            "Enter или клик в другое место сохраняет набор, Backspace убирает последнюю "
            "клавишу, Esc отменяет запись и возвращает прежнее значение. Подходят любые "
            "клавиши (буквы, цифры, F1–F24, цифровой блок, стрелки, знаки препинания, "
            "медиа-клавиши) и модификаторы Ctrl, Shift, Alt, Win; «Сброс» возвращает "
            "стандартную клавишу. Клавиши трёх действий не должны повторяться. Буквы и "
            "цифры без модификатора лучше не назначать — они перехватываются во всех "
            "программах. RegisterHotKey работает поверх полноэкранных и borderless-игр; "
            "если клавиша занята или игра запущена от администратора, запустите ShotSet "
            "от имени администратора.",
            font=font(9),
            text_color=COLORS["muted_dark"],
            justify="left",
            anchor="w",
            wraplength=505,
        ).grid(row=4, column=0, columnspan=2, sticky="w", padx=16, pady=(4, 14))

        # Screenshot
        shot = self._section(scroll, "СКРИНШОТЫ")
        shot.grid(row=row, column=0, sticky="ew", padx=12, pady=(0, 10))
        row += 1
        self._label(shot, "Формат").grid(row=1, column=0, sticky="w", padx=16, pady=(2, 6))
        self.format_map = {"PNG": "png", "JPEG": "jpeg", "WEBP": "webp"}
        reverse = {v: k for k, v in self.format_map.items()}
        self.format_var = StringVar(value=reverse.get(self.cfg.image_format, "PNG"))
        fmt = ctk.CTkSegmentedButton(
            shot,
            values=list(self.format_map.keys()),
            variable=self.format_var,
            command=self._on_format_change,
            font=font(10),
            height=30,
            width=176,
            selected_color=COLORS["seg_selected"],
            selected_hover_color=COLORS["seg_selected_hover"],
            unselected_color=COLORS["seg_unselected"],
            unselected_hover_color=COLORS["seg_unselected_hover"],
            text_color=COLORS["seg_text"],
        )
        fmt.grid(row=1, column=1, sticky="e", padx=16, pady=(2, 6))

        self._label(shot, "Качество JPEG / WEBP").grid(
            row=2, column=0, sticky="w", padx=16, pady=(4, 2)
        )
        self.quality_label = ctk.CTkLabel(
            shot,
            text=str(self.cfg.image_quality),
            font=font(11, "bold"),
            text_color=COLORS["accent"],
            width=34,
            anchor="e",
        )
        self.quality_label.grid(row=2, column=1, sticky="e", padx=16, pady=(4, 2))
        self.quality_slider = ctk.CTkSlider(
            shot,
            from_=1,
            to=100,
            number_of_steps=99,
            command=self._on_quality,
            height=16,
            progress_color=COLORS["accent"],
            button_color=COLORS["accent"],
            button_hover_color=COLORS["accent_hover"],
            fg_color=COLORS["button"],
        )
        self.quality_slider.set(self.cfg.image_quality)
        self.quality_slider.grid(row=3, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 4))
        ctk.CTkLabel(
            shot,
            text="Для PNG качество не используется — сохраняется без потерь.",
            font=font(9),
            text_color=COLORS["muted_dark"],
            anchor="w",
        ).grid(row=4, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 10))

        self._label(shot, "Захват").grid(row=5, column=0, sticky="w", padx=16, pady=(4, 12))
        self.monitor_var = StringVar(
            value="Все мониторы" if self.cfg.capture_monitor == "all" else "Основной монитор"
        )
        ctk.CTkSegmentedButton(
            shot,
            values=["Основной монитор", "Все мониторы"],
            variable=self.monitor_var,
            font=font(10),
            height=30,
            width=268,
            selected_color=COLORS["seg_selected"],
            selected_hover_color=COLORS["seg_selected_hover"],
            unselected_color=COLORS["seg_unselected"],
            unselected_hover_color=COLORS["seg_unselected_hover"],
            text_color=COLORS["seg_text"],
        ).grid(row=5, column=1, sticky="e", padx=16, pady=(4, 12))

        self._label(shot, "Звук снимка и архивации").grid(
            row=6, column=0, sticky="w", padx=16, pady=(0, 6)
        )
        self.sounds_var = BooleanVar(value=self.cfg.sounds_enabled)
        ctk.CTkSwitch(
            shot,
            text="Включить",
            variable=self.sounds_var,
            onvalue=True,
            offvalue=False,
            font=font(10),
            text_color=COLORS["muted"],
            fg_color=COLORS["switch_track"],
            progress_color=COLORS["accent"],
            button_color=COLORS["switch_knob"],
            button_hover_color=COLORS["switch_knob"],
        ).grid(row=6, column=1, sticky="e", padx=16, pady=(0, 6))

        self._label(shot, "Громкость щелчка").grid(
            row=7, column=0, sticky="w", padx=16, pady=(4, 2)
        )
        self.capture_volume_label = ctk.CTkLabel(
            shot,
            text=f"{self.cfg.capture_sound_volume}%",
            font=font(11, "bold"),
            text_color=COLORS["accent"],
            width=42,
            anchor="e",
        )
        self.capture_volume_label.grid(row=7, column=1, sticky="e", padx=16, pady=(4, 2))
        self.capture_volume_slider = ctk.CTkSlider(
            shot,
            from_=0,
            to=100,
            number_of_steps=100,
            command=self._on_capture_volume,
            height=16,
            progress_color=COLORS["accent"],
            button_color=COLORS["accent"],
            button_hover_color=COLORS["accent_hover"],
            fg_color=COLORS["button"],
        )
        self.capture_volume_slider.set(self.cfg.capture_sound_volume)
        self.capture_volume_slider.grid(
            row=8, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 6)
        )

        self._label(shot, "Громкость сигнала").grid(
            row=9, column=0, sticky="w", padx=16, pady=(4, 2)
        )
        self.archive_volume_label = ctk.CTkLabel(
            shot,
            text=f"{self.cfg.archive_sound_volume}%",
            font=font(11, "bold"),
            text_color=COLORS["accent"],
            width=42,
            anchor="e",
        )
        self.archive_volume_label.grid(row=9, column=1, sticky="e", padx=16, pady=(4, 2))
        self.archive_volume_slider = ctk.CTkSlider(
            shot,
            from_=0,
            to=100,
            number_of_steps=100,
            command=self._on_archive_volume,
            height=16,
            progress_color=COLORS["accent"],
            button_color=COLORS["accent"],
            button_hover_color=COLORS["accent_hover"],
            fg_color=COLORS["button"],
        )
        self.archive_volume_slider.set(self.cfg.archive_sound_volume)
        self.archive_volume_slider.grid(
            row=10, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 6)
        )

        preview_row = ctk.CTkFrame(shot, fg_color="transparent")
        preview_row.grid(row=11, column=0, columnspan=2, sticky="e", padx=16, pady=(0, 4))
        ctk.CTkButton(
            preview_row,
            text="Щелчок",
            command=lambda: self._preview_sound("capture"),
            width=86,
            height=26,
            corner_radius=8,
            fg_color=COLORS["button"],
            hover_color=COLORS["button_hover"],
            text_color=COLORS["muted"],
            font=font(9),
        ).pack(side="left", padx=(0, 6))
        ctk.CTkButton(
            preview_row,
            text="Сигнал архива",
            command=lambda: self._preview_sound("archive"),
            width=118,
            height=26,
            corner_radius=8,
            fg_color=COLORS["button"],
            hover_color=COLORS["button_hover"],
            text_color=COLORS["muted"],
            font=font(9),
        ).pack(side="left")
        ctk.CTkLabel(
            shot,
            text="Щелчок звучит при снимке, сигнал — при сборке набора "
            "(хоткей или кнопки «Собрать набор», «Собрать все» и «Собрать выбранные») "
            "и после «Сохранить набор отдельно». "
            "Кнопки проверяют громкость даже при выключенном переключателе.",
            font=font(9),
            text_color=COLORS["muted_dark"],
            justify="left",
            anchor="w",
            wraplength=505,
        ).grid(row=12, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 10))

        # Upload
        upload = self._section(scroll, "ССЫЛКА НА НАБОР")
        upload.grid(row=row, column=0, sticky="ew", padx=12, pady=(0, 10))
        row += 1
        self._label(upload, "Сервис").grid(
            row=1, column=0, columnspan=2, sticky="w", padx=16, pady=(2, 6)
        )
        self.provider_map = {
            "Pixhost": "pixhost",
            "Fastpic": "fastpic",
            "Imgbox": "imgbox",
            "Catbox": "catbox",
            "Imgur": "imgur",
        }
        reverse = {v: k for k, v in self.provider_map.items()}
        self.provider_var = StringVar(value=reverse.get(self.cfg.upload_provider, "Pixhost"))
        ctk.CTkSegmentedButton(
            upload,
            values=list(self.provider_map.keys()),
            variable=self.provider_var,
            command=self._on_provider_change,
            font=font(10),
            height=30,
            selected_color=COLORS["seg_selected"],
            selected_hover_color=COLORS["seg_selected_hover"],
            unselected_color=COLORS["seg_unselected"],
            unselected_hover_color=COLORS["seg_unselected_hover"],
            text_color=COLORS["seg_text"],
        ).grid(row=2, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 8))

        self._label(upload, "Imgur Client-ID").grid(
            row=3, column=0, sticky="w", padx=16, pady=(4, 6)
        )
        self.client_entry = ctk.CTkEntry(
            upload,
            placeholder_text="Client-ID",
            height=32,
            font=font(10),
            fg_color=COLORS["input"],
            border_color=COLORS["stroke"],
            text_color=COLORS["text"],
            placeholder_text_color=COLORS["placeholder"],
        )
        self.client_entry.grid(row=3, column=1, sticky="e", padx=16, pady=(4, 6), ipadx=8)
        if self.cfg.imgur_client_id:
            self.client_entry.insert(0, self.cfg.imgur_client_id)
        self.provider_hint = ctk.CTkLabel(
            upload,
            text="",
            font=font(9),
            text_color=COLORS["muted_dark"],
            justify="left",
            anchor="w",
            wraplength=505,
        )
        self.provider_hint.grid(row=4, column=0, columnspan=2, sticky="w", padx=16, pady=(2, 4))
        self.help_link = ctk.CTkLabel(
            upload,
            text="",
            font=font(9, underline=True),
            text_color=COLORS["accent"],
            cursor="hand2",
            anchor="w",
        )
        self.help_link.grid(row=5, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 10))
        self.help_link.bind("<Button-1>", self._open_provider_help)
        self._help_url = IMGUR_REGISTER_URL
        self._on_provider_change(self.provider_var.get())

        self._label(upload, "Сразу получать ссылку при сборке набора").grid(
            row=6, column=0, sticky="w", padx=16, pady=(6, 2)
        )
        self.auto_link_var = BooleanVar(value=self.cfg.auto_link_on_group)
        ctk.CTkSwitch(
            upload,
            text="Включить",
            variable=self.auto_link_var,
            onvalue=True,
            offvalue=False,
            font=font(10),
            text_color=COLORS["muted"],
            fg_color=COLORS["switch_track"],
            progress_color=COLORS["accent"],
            button_color=COLORS["switch_knob"],
            button_hover_color=COLORS["switch_knob"],
        ).grid(row=6, column=1, sticky="e", padx=16, pady=(6, 2))
        ctk.CTkLabel(
            upload,
            text="После сборки набора (хоткей или кнопки «Собрать набор», «Собрать все» и "
            "«Собрать выбранные») набор сразу загружается на выбранный сервис в фоне, "
            "а ссылка копируется в буфер обмена. Открывать окно ShotSet не нужно.",
            font=font(9),
            text_color=COLORS["muted_dark"],
            justify="left",
            anchor="w",
            wraplength=505,
        ).grid(row=7, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 12))

        # Photo storage
        storage = self._section(scroll, "ГДЕ ХРАНИТЬ ФОТО")
        storage.grid(row=row, column=0, sticky="ew", padx=12, pady=(0, 10))
        row += 1
        self._label(storage, "Папка").grid(
            row=1, column=0, columnspan=2, sticky="w", padx=16, pady=(2, 2)
        )
        self.photos_path_label = ctk.CTkLabel(
            storage,
            text="",
            font=font(10, "bold"),
            text_color=COLORS["text"],
            justify="left",
            anchor="w",
            wraplength=505,
        )
        self.photos_path_label.grid(
            row=2, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 6)
        )
        path_buttons = ctk.CTkFrame(storage, fg_color="transparent")
        path_buttons.grid(
            row=3, column=0, columnspan=2, sticky="e", padx=16, pady=(2, 6)
        )
        ctk.CTkButton(
            path_buttons,
            text="Выбрать папку…",
            command=self._choose_photos_dir,
            width=138,
            height=28,
            corner_radius=8,
            fg_color=COLORS["button"],
            hover_color=COLORS["button_hover"],
            text_color=COLORS["text"],
            font=font(9),
        ).pack(side="left", padx=(0, 6))
        ctk.CTkButton(
            path_buttons,
            text="Рядом с программой",
            command=self._reset_photos_dir,
            width=152,
            height=28,
            corner_radius=8,
            fg_color="transparent",
            hover_color=COLORS["button"],
            border_width=1,
            border_color=COLORS["stroke"],
            text_color=COLORS["muted"],
            font=font(9),
        ).pack(side="left", padx=(0, 6))
        ctk.CTkButton(
            path_buttons,
            text="Открыть",
            command=self._open_photos_dir,
            width=82,
            height=28,
            corner_radius=8,
            fg_color="transparent",
            hover_color=COLORS["button"],
            border_width=1,
            border_color=COLORS["stroke"],
            text_color=COLORS["muted"],
            font=font(9),
        ).pack(side="left")
        self.photos_effective_label = ctk.CTkLabel(
            storage,
            text="",
            font=font(9),
            text_color=COLORS["muted_dark"],
            justify="left",
            anchor="w",
            wraplength=505,
        )
        self.photos_effective_label.grid(
            row=4, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 4)
        )
        ctk.CTkLabel(
            storage,
            text="Внутри выбранной папки создаются captures и saved_sets. "
            "Уже сделанные снимки не переносятся — они остаются на прежнем месте.",
            font=font(9),
            text_color=COLORS["muted_dark"],
            justify="left",
            anchor="w",
            wraplength=505,
        ).grid(row=5, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 12))
        self._refresh_photo_labels()

        # Cleanup
        other = self._section(scroll, "ЛОКАЛЬНЫЕ ФАЙЛЫ")
        other.grid(row=row, column=0, sticky="ew", padx=12, pady=(0, 12))
        row += 1
        self._label(other, "Хранить кадры в буфере").grid(
            row=1, column=0, sticky="w", padx=16, pady=(2, 12)
        )
        self.keep_var = StringVar(value=str(self.cfg.keep_temp_days))
        ctk.CTkOptionMenu(
            other,
            values=["3", "7", "14", "30"],
            variable=self.keep_var,
            width=100,
            height=30,
            font=font(10),
            fg_color=COLORS["button"],
            button_color=COLORS["button_hover"],
            button_hover_color=COLORS["stroke"],
            text_color=COLORS["text"],
            dropdown_fg_color=COLORS["card"],
            dropdown_hover_color=COLORS["button_hover"],
            dropdown_text_color=COLORS["text"],
        ).grid(row=1, column=1, sticky="e", padx=16, pady=(2, 12))
        ctk.CTkLabel(
            other,
            text="Очистка удаляет только старые кадры из буфера и мусорные файлы. "
            "Наборы и их сохранённые папки не трогаются.",
            font=font(9),
            text_color=COLORS["muted_dark"],
            justify="left",
            anchor="w",
            wraplength=505,
        ).grid(row=2, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 12))

        # Footer
        footer = ctk.CTkFrame(self, corner_radius=0, fg_color=COLORS["footer"], height=60)
        footer.grid(row=1, column=0, sticky="ew")
        footer.grid_columnconfigure(0, weight=1)
        ctk.CTkButton(
            footer,
            text="Отмена",
            command=self.on_close,
            width=110,
            height=34,
            corner_radius=9,
            fg_color="transparent",
            hover_color=COLORS["button"],
            border_width=1,
            border_color=COLORS["stroke"],
            text_color=COLORS["muted"],
            font=font(11),
        ).grid(row=0, column=1, padx=(8, 8), pady=12)
        ctk.CTkButton(
            footer,
            text="Сохранить",
            command=self.save,
            width=128,
            height=34,
            corner_radius=9,
            fg_color=COLORS["primary"],
            hover_color=COLORS["primary_hover"],
            text_color=COLORS["on_primary"],
            font=font(11, "bold"),
        ).grid(row=0, column=2, padx=(0, 16), pady=12)
        self._on_format_change(self.format_var.get())

    # -- widgets --

    def _select_theme(self, key: str) -> None:
        self.theme_var.set(THEME_NAMES.get(key, THEME_NAMES[THEME_ORDER[0]]))
        self._sync_theme_chips()

    def _sync_theme_chips(self) -> None:
        current = self.theme_var.get()
        for key, chip in getattr(self, "_theme_chips", {}).items():
            selected = THEME_NAMES.get(key) == current
            try:
                chip.configure(
                    fg_color=COLORS["accent"] if selected else COLORS["button"],
                    hover_color=COLORS["accent_hover"] if selected else COLORS["button_hover"],
                    text_color=COLORS["on_accent"] if selected else COLORS["text"],
                    border_color=COLORS["accent"] if selected else COLORS["stroke"],
                )
            except Exception:
                pass

    def _section(self, parent, title: str) -> ctk.CTkFrame:
        section = ctk.CTkFrame(
            parent,
            fg_color=COLORS["card"],
            corner_radius=14,
            border_width=1,
            border_color=COLORS["stroke"],
        )
        section.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            section,
            text=title,
            font=font(9, "bold"),
            text_color=COLORS["accent"],
            anchor="w",
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=16, pady=(12, 4))
        return section

    def _label(self, parent, text: str) -> ctk.CTkLabel:
        return ctk.CTkLabel(
            parent,
            text=text,
            font=font(11),
            text_color=COLORS["text"],
            anchor="w",
        )

    def _hotkey_row(
        self, parent, title: str, value: str, default: str, row: int = 1
    ) -> HotkeyRecorder:
        frame = tk.Frame(parent, bg=COLORS["card"])
        frame.grid(row=row, column=0, columnspan=2, sticky="ew", padx=16, pady=(4, 8))
        frame.grid_columnconfigure(0, weight=1)
        tk.Label(
            frame,
            text=title,
            font=font(11, "bold"),
            fg=COLORS["text"],
            bg=COLORS["card"],
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        controls = tk.Frame(frame, bg=COLORS["card"])
        controls.grid(row=0, column=1, sticky="e")
        recorder = HotkeyRecorder(controls, value, width=210)
        recorder.pack(side="left")
        FlatButton(
            controls,
            text="Сброс",
            command=lambda r=recorder, d=default: r.set_value(d),
            bg=COLORS["card"],
            fg=COLORS["muted"],
            hover_bg=COLORS["button"],
            hover_fg=COLORS["text"],
            font=font(9),
            padx=9,
            pady=5,
        ).pack(side="left", padx=(6, 0))
        return recorder

    def _on_format_change(self, value: str) -> None:
        is_png = value == "PNG"
        try:
            self.quality_slider.configure(
                state="disabled" if is_png else "normal",
                progress_color=COLORS["muted_dark"] if is_png else COLORS["accent"],
                button_color=COLORS["muted_dark"] if is_png else COLORS["accent"],
                button_hover_color=COLORS["muted_dark"] if is_png else COLORS["accent_hover"],
            )
            self.quality_label.configure(
                text_color=COLORS["muted_dark"] if is_png else COLORS["accent"]
            )
        except Exception:
            pass

    def _on_quality(self, value: float) -> None:
        try:
            self.quality_label.configure(text=str(int(round(value))))
        except Exception:
            pass

    def _on_capture_volume(self, value: float) -> None:
        try:
            self.capture_volume_label.configure(text=f"{int(round(value))}%")
        except Exception:
            pass

    def _on_archive_volume(self, value: float) -> None:
        try:
            self.archive_volume_label.configure(text=f"{int(round(value))}%")
        except Exception:
            pass

    def _preview_sound(self, name: str) -> None:
        slider = (
            self.capture_volume_slider if name == "capture" else self.archive_volume_slider
        )
        fallback = (
            self.cfg.capture_sound_volume
            if name == "capture"
            else self.cfg.archive_sound_volume
        )
        try:
            volume = int(round(slider.get()))
        except Exception:
            volume = fallback
        play_sound(
            name,
            self.app.paths.assets_dir,
            True,
            volume,
            sounds_cache_dir(self.app.paths.data_dir),
        )

    def _refresh_photo_labels(self) -> None:
        base = resolve_photos_root(self.app.paths.root, self._pending_photos)
        if self._pending_photos.strip():
            header = str(base)
        else:
            header = f"Рядом с программой: {base}"
        try:
            self.photos_path_label.configure(text=header)
            self.photos_effective_label.configure(
                text=f"Снимки: {base / 'captures'}\nАрхивы: {base / 'saved_sets'}"
            )
        except Exception:
            pass

    def _choose_photos_dir(self) -> None:
        initial = resolve_photos_root(self.app.paths.root, self._pending_photos)
        try:
            selected = filedialog.askdirectory(
                parent=self,
                title="Выберите папку для снимков и архивов",
                initialdir=str(initial if initial.exists() else self.app.paths.root),
                mustexist=False,
            )
        except Exception as exc:
            messagebox.showerror("Не удалось выбрать папку", str(exc), parent=self)
            return
        if selected:
            self._pending_photos = str(Path(selected))
            self._refresh_photo_labels()

    def _reset_photos_dir(self) -> None:
        self._pending_photos = ""
        self._refresh_photo_labels()

    def _open_photos_dir(self) -> None:
        path = resolve_photos_root(self.app.paths.root, self._pending_photos)
        try:
            path.mkdir(parents=True, exist_ok=True)
            os.startfile(path)  # type: ignore[attr-defined]
        except Exception as exc:
            messagebox.showerror("Не удалось открыть папку", str(exc), parent=self)

    def _open_provider_help(self, _event=None) -> None:
        try:
            webbrowser.open(self._help_url)
        except Exception:
            pass

    def _on_provider_change(self, value: str) -> None:
        provider = self.provider_map.get(value, "pixhost")
        if provider == "imgur":
            self.client_entry.configure(
                state="normal",
                border_color=COLORS["accent"] if not self.client_entry.get().strip() else COLORS["stroke"],
            )
            self.provider_hint.configure(
                text="Imgur загружает кадры анонимно и пытается собрать публичный альбом. "
                "Client-ID обязателен. Если сервис не даст создать альбом, будут скопированы "
                "отдельные ссылки по порядку.",
                text_color=COLORS["muted"],
            )
            self.help_link.configure(text="api.imgur.com/oauth2/addclient")
            self._help_url = IMGUR_REGISTER_URL
        elif provider == "fastpic":
            self.client_entry.configure(state="disabled", border_color=COLORS["stroke"])
            self.provider_hint.configure(
                text="Fastpic — российский хостинг без ключа и регистрации. Загружает набор "
                "одним пакетом (до 30 кадров) и возвращает одну страницу со всеми кадрами "
                "и готовыми ссылками. Работает из России без VPN.",
                text_color=COLORS["muted"],
            )
            self.help_link.configure(text="fastpic.org")
            self._help_url = FASTPIC_URL
        elif provider == "imgbox":
            self.client_entry.configure(state="disabled", border_color=COLORS["stroke"])
            self.provider_hint.configure(
                text="Imgbox работает без ключа и регистрации и сам создаёт публичную галерею — "
                "одна ссылка на весь набор. Если сервис не открывается из вашей сети, "
                "выберите Pixhost или Fastpic.",
                text_color=COLORS["muted"],
            )
            self.help_link.configure(text="imgbox.com")
            self._help_url = IMGBOX_URL
        elif provider == "catbox":
            self.client_entry.configure(state="disabled", border_color=COLORS["stroke"])
            self.provider_hint.configure(
                text="Catbox работает без ключа и собирает публичный альбом — одна ссылка на набор. "
                "Из России сервис может открываться только через VPN. Ключ не нужен.",
                text_color=COLORS["muted"],
            )
            self.help_link.configure(text="catbox.moe")
            self._help_url = CATBOX_URL
        else:
            self.client_entry.configure(state="disabled", border_color=COLORS["stroke"])
            self.provider_hint.configure(
                text="Pixhost работает без ключа, доступен из России и собирает публичную галерею — "
                "одна ссылка на весь набор. Рекомендуется по умолчанию. Если соединение с Pixhost "
                "нестабильно, выберите Fastpic.",
                text_color=COLORS["muted"],
            )
            self.help_link.configure(text="pixhost.to")
            self._help_url = PIXHOST_URL

    def on_close(self) -> None:
        for name in ("cap_recorder", "grp_recorder", "tgl_recorder"):
            recorder = getattr(self, name, None)
            if recorder is not None:
                try:
                    recorder.cancel()
                except Exception:
                    pass
        super().on_close()
        try:
            self.app._resume_hotkeys()
        except Exception:
            pass

    def save(self) -> None:
        for name in ("cap_recorder", "grp_recorder", "tgl_recorder"):
            recorder = getattr(self, name, None)
            if recorder is not None:
                try:
                    recorder.cancel()
                except Exception:
                    pass
        try:
            cap_keys = normalize_hotkey_list(self.cap_recorder.get())
            grp_keys = normalize_hotkey_list(self.grp_recorder.get())
            tgl_keys = normalize_hotkey_list(self.tgl_recorder.get())
        except ValueError as exc:
            messagebox.showerror("Ошибка хоткея", str(exc), parent=self)
            return
        if not (cap_keys and grp_keys and tgl_keys):
            messagebox.showerror(
                "Хоткей не задан",
                "У каждого из трёх действий должна быть хотя бы одна клавиша.",
                parent=self,
            )
            return
        cap_norm = ", ".join(cap_keys)
        grp_norm = ", ".join(grp_keys)
        tgl_norm = ", ".join(tgl_keys)
        all_keys = cap_keys + grp_keys + tgl_keys
        if len(set(all_keys)) != len(all_keys):
            messagebox.showerror(
                "Хоткеи совпадают",
                "Клавиши съёмки, сборки набора и показа/скрытия окна не должны повторяться.",
                parent=self,
            )
            return
        risky = [
            norm
            for norm in all_keys
            if hotkey_needs_modifier_warning(norm)
        ]
        if risky:
            if len(risky) == 1:
                subject = f"Клавиша {risky[0]} назначена"
            else:
                subject = f"Клавиши {', '.join(risky)} назначены"
            proceed = messagebox.askyesno(
                "Хоткей без модификатора",
                subject + " без Ctrl / Shift / Alt / Win.\n\n"
                "Такая клавиша будет перехватываться во всех программах, пока ShotSet "
                "запущен, и может мешать печатать или работать в играх.\n\n"
                "Всё равно сохранить?",
                parent=self,
            )
            if not proceed:
                return
        try:
            keep_days = int(self.keep_var.get())
        except ValueError:
            keep_days = 7
        theme_by_label = {THEME_NAMES[key]: key for key in THEME_ORDER}
        cfg = AppConfig(
            theme=theme_by_label.get(self.theme_var.get(), self.cfg.theme),
            capture_hotkey=cap_norm,
            group_hotkey=grp_norm,
            toggle_hotkey=tgl_norm,
            capture_monitor="all" if self.monitor_var.get() == "Все мониторы" else "primary",
            image_format=self.format_map.get(self.format_var.get(), "png"),
            image_quality=int(round(self.quality_slider.get())),
            sounds_enabled=bool(self.sounds_var.get()),
            capture_sound_volume=int(round(self.capture_volume_slider.get())),
            archive_sound_volume=int(round(self.archive_volume_slider.get())),
            photos_dir=self._pending_photos.strip(),
            upload_provider=self.provider_map.get(self.provider_var.get(), "pixhost"),
            imgur_client_id=self.client_entry.get().strip(),
            auto_link_on_group=bool(self.auto_link_var.get()),
            keep_temp_days=keep_days,
            autostart=bool(self.autostart_var.get()),
        )
        try:
            cfg.validate()
        except Exception as exc:
            messagebox.showerror("Ошибка настроек", str(exc), parent=self)
            return
        want_autostart = bool(self.autostart_var.get())
        desired_command = autostart.launch_command(
            self.app.paths.root, self.app.paths.app_dir
        )
        previous_command = autostart.registered_command()
        autostart_changed = (
            previous_command != desired_command
            if want_autostart
            else previous_command is not None
        )
        if autostart_changed:
            try:
                autostart.set_enabled(want_autostart, desired_command)
            except autostart.AutostartError as exc:
                messagebox.showerror(
                    "Не удалось изменить автозапуск",
                    f"{exc}\n\nОстальные настройки не сохранены.",
                    parent=self,
                )
                return
        try:
            applied = self.app._apply_settings(cfg)
        except Exception:
            if autostart_changed:
                try:
                    autostart.set_enabled(
                        previous_command is not None, previous_command or ""
                    )
                except autostart.AutostartError:
                    pass
            raise
        if not applied:
            if autostart_changed:
                try:
                    autostart.set_enabled(
                        previous_command is not None, previous_command or ""
                    )
                except autostart.AutostartError:
                    pass
            self._on_provider_change(self.provider_var.get())
            return
        self.on_close()


class AddFramesDialog(ModalBase):
    def __init__(self, app, set_id: str):
        super().__init__(app, "Добавить кадры в набор", (820, 620))
        self.set_id = set_id
        self.selected: set[str] = {f.id for f in app.library.buffer}
        self._images: list = []
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self._header()
        self.grid_frame = FastScrollFrame(
            self,
            bg=COLORS["bg"],
            button_color=COLORS["scrollbar"],
            button_hover_color=COLORS["scrollbar_hover"],
        )
        self.grid_frame.grid(row=1, column=0, sticky="nsew", padx=10, pady=4)
        for col in range(3):
            self.grid_frame.grid_columnconfigure(col, weight=1, uniform="add")
        self._footer()
        self.refresh()

    def _header(self) -> None:
        frame = ctk.CTkFrame(self, fg_color="transparent")
        frame.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 8))
        frame.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            frame,
            text="Добавить кадры из буфера",
            font=font(20, "bold"),
            text_color=COLORS["text"],
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self.header_sub = ctk.CTkLabel(
            frame,
            text="",
            font=font(10),
            text_color=COLORS["muted"],
            anchor="w",
        )
        self.header_sub.grid(row=1, column=0, sticky="w", pady=(2, 0))
        ctk.CTkButton(
            frame,
            text="Обновить",
            command=self.refresh,
            width=92,
            height=28,
            corner_radius=8,
            fg_color="transparent",
            hover_color=COLORS["button"],
            border_width=1,
            border_color=COLORS["stroke"],
            text_color=COLORS["muted"],
            font=font(9),
        ).grid(row=0, column=1, rowspan=2, sticky="e")

    def _footer(self) -> None:
        frame = ctk.CTkFrame(self, corner_radius=0, fg_color=COLORS["footer"], height=58)
        frame.grid(row=2, column=0, sticky="ew")
        frame.grid_columnconfigure(0, weight=1)
        self.count_label = ctk.CTkLabel(
            frame,
            text="",
            font=font(10),
            text_color=COLORS["muted"],
            anchor="w",
        )
        self.count_label.grid(row=0, column=0, sticky="w", padx=20, pady=12)
        ctk.CTkButton(
            frame,
            text="Отмена",
            command=self.on_close,
            width=100,
            height=32,
            corner_radius=8,
            fg_color="transparent",
            hover_color=COLORS["button"],
            border_width=1,
            border_color=COLORS["stroke"],
            text_color=COLORS["muted"],
            font=font(10),
        ).grid(row=0, column=1, padx=8, pady=12)
        self.add_btn = ctk.CTkButton(
            frame,
            text="Добавить",
            command=self._add,
            width=140,
            height=32,
            corner_radius=8,
            fg_color=COLORS["primary"],
            hover_color=COLORS["primary_hover"],
            text_color=COLORS["on_primary"],
            font=font(10, "bold"),
        )
        self.add_btn.grid(row=0, column=2, padx=(0, 16), pady=12)

    def refresh(self) -> None:
        for widget in self.grid_frame.winfo_children():
            widget.destroy()
        self._images.clear()
        buffer = self.app.library.buffer
        valid = {f.id for f in buffer}
        self.selected &= valid
        self.header_sub.configure(
            text=f"В буфере {len(buffer)} {plural_frames(len(buffer))}. "
            "Снимите галочки с ненужных. Новые снимки появятся после «Обновить»."
        )
        if not buffer:
            ctk.CTkLabel(
                self.grid_frame,
                text="Буфер пуст. Сделайте кадры глобальным хоткеем.",
                font=font(12),
                text_color=COLORS["muted"],
            ).grid(row=0, column=0, columnspan=3, pady=80)
            self._update_count()
            return
        for idx, frame in enumerate(buffer):
            self._card(frame).grid(
                row=idx // 3,
                column=idx % 3,
                sticky="nsew",
                padx=6,
                pady=6,
            )
        self._update_count()

    def _card(self, frame: Frame) -> ctk.CTkFrame:
        card = ctk.CTkFrame(
            self.grid_frame,
            fg_color=COLORS["card"],
            corner_radius=11,
            border_width=1,
            border_color=COLORS["stroke"],
        )
        image = self.app._thumb(frame, (210, 118))
        self._images.append(image)
        card_bg = COLORS["card"]
        self.app._image_label(card, image, bg=card_bg, cursor="arrow").pack(
            padx=8, pady=(8, 4)
        )
        row = tk.Frame(card, bg=card_bg)
        row.pack(fill="x", padx=10, pady=(0, 8))
        row.grid_columnconfigure(1, weight=1)
        var = BooleanVar(value=frame.id in self.selected)
        self._vars = getattr(self, "_vars", {})
        self._vars[frame.id] = var
        check = MiniCheck(
            row,
            var,
            command=lambda fid=frame.id: self._toggle(fid),
            bg=card_bg,
            border_color=COLORS["stroke"],
            accent=COLORS["accent"],
            accent_hover=COLORS["accent_hover"],
            on_accent=COLORS["on_accent"],
        )
        check.grid(row=0, column=0, sticky="w")
        caption = tk.Label(
            row,
            text=format_ts(frame.captured_at, "%d.%m %H:%M:%S"),
            font=font(9),
            bg=card_bg,
            fg=COLORS["muted"],
            anchor="w",
            cursor="hand2",
        )
        caption.grid(row=0, column=1, sticky="w", padx=(4, 0))
        caption.bind("<Button-1>", lambda _e, c=check: c.toggle())
        return card

    def _toggle(self, frame_id: str) -> None:
        var = getattr(self, "_vars", {}).get(frame_id)
        if var is None:
            return
        if var.get():
            self.selected.add(frame_id)
        else:
            self.selected.discard(frame_id)
        self._update_count()

    def _update_count(self) -> None:
        count = len(self.selected)
        self.count_label.configure(text=f"Выбрано: {count}")
        self.add_btn.configure(
            text=f"Добавить ({count})" if count else "Добавить",
            state="normal" if count else "disabled",
        )

    def _add(self) -> None:
        if not self.selected:
            return
        added = self.app.add_selected_to_set(self.set_id, sorted(self.selected))
        if added:
            self.on_close()

    def on_close(self) -> None:
        self.app._add_dialog = None
        super().on_close()


class ImageViewer(ctk.CTkToplevel):
    def __init__(self, app, frames: list[Frame], index: int, title: str):
        super().__init__(app, fg_color=COLORS["bg"])
        self.app = app
        self.frames = frames
        self.index = max(0, min(index, len(frames) - 1))
        self.set_title = title
        self._image_ref = None
        self._resize_job = None
        self.title(f"{title} — ShotSet")
        self.transient(app)
        screen_w = app.winfo_screenwidth()
        screen_h = app.winfo_screenheight()
        width = min(1500, max(720, screen_w - 120))
        height = min(960, max(520, screen_h - 140))
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2 - 10)
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.minsize(700, 480)
        self.configure(fg_color=COLORS["bg"])
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self._build()
        self._show()
        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<Left>", lambda _e: self._step(-1))
        self.bind("<Right>", lambda _e: self._step(1))
        self.bind("<Configure>", self._on_configure, add="+")
        self.after(100, self._focus)

    def _on_configure(self, event) -> None:
        if event.widget is not self:
            return
        if self._resize_job is not None:
            try:
                self.after_cancel(self._resize_job)
            except Exception:
                pass
        self._resize_job = self.after(150, self._resize_render)

    def _resize_render(self) -> None:
        self._resize_job = None
        self._render_image()

    def _focus(self) -> None:
        try:
            self.lift()
            self.focus_force()
        except Exception:
            pass

    def _build(self) -> None:
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=18, pady=(12, 4))
        top.grid_columnconfigure(0, weight=1)
        self.top_label = ctk.CTkLabel(
            top,
            text="",
            font=font(13, "bold"),
            text_color=COLORS["text"],
            anchor="w",
        )
        self.top_label.grid(row=0, column=0, sticky="w")
        ctk.CTkButton(
            top,
            text="Закрыть  Esc",
            command=self.destroy,
            width=100,
            height=28,
            corner_radius=8,
            fg_color=COLORS["button"],
            hover_color=COLORS["button_hover"],
            text_color=COLORS["muted"],
            font=font(9),
        ).grid(row=0, column=1, sticky="e")

        self.image_label = ctk.CTkLabel(
            self,
            text="",
            fg_color=COLORS["card"],
            corner_radius=14,
        )
        self.image_label.grid(row=1, column=0, sticky="nsew", padx=18, pady=8)
        self.info_label = ctk.CTkLabel(
            self,
            text="",
            font=font(10),
            text_color=COLORS["muted"],
            anchor="w",
            justify="left",
        )
        self.info_label.grid(row=2, column=0, sticky="w", padx=20, pady=(0, 4))
        bottom = ctk.CTkFrame(self, fg_color="transparent")
        bottom.grid(row=3, column=0, sticky="ew", padx=18, pady=(4, 14))
        bottom.grid_columnconfigure(0, weight=1)
        ctk.CTkButton(
            bottom,
            text="←  Предыдущий",
            command=lambda: self._step(-1),
            width=130,
            height=32,
            corner_radius=8,
            fg_color=COLORS["button"],
            hover_color=COLORS["button_hover"],
            text_color=COLORS["text"],
            font=font(10),
        ).grid(row=0, column=0, sticky="w")
        self.counter = ctk.CTkLabel(
            bottom,
            text="",
            font=font(10),
            text_color=COLORS["muted"],
        )
        self.counter.grid(row=0, column=1, padx=10)
        ctk.CTkButton(
            bottom,
            text="Следующий  →",
            command=lambda: self._step(1),
            width=130,
            height=32,
            corner_radius=8,
            fg_color=COLORS["button"],
            hover_color=COLORS["button_hover"],
            text_color=COLORS["text"],
            font=font(10),
        ).grid(row=0, column=2, sticky="e")

    def destroy(self) -> None:
        if self._resize_job is not None:
            try:
                self.after_cancel(self._resize_job)
            except Exception:
                pass
            self._resize_job = None
        super().destroy()

    def _show(self) -> None:
        if not self.frames:
            self.image_label.configure(text="Кадров нет", image=None)
            return
        self.index = max(0, min(self.index, len(self.frames) - 1))
        frame = self.frames[self.index]
        self.top_label.configure(text=f"{self.set_title}  •  кадр {self.index + 1} из {len(self.frames)}")
        self.counter.configure(text=f"{self.index + 1} / {len(self.frames)}")
        path = self.app.library.frame_path(frame)
        note = "  •  ФАЙЛ НЕ НАЙДЕН" if not path.exists() else ""
        self.info_label.configure(
            text=f"{path.name}  •  {format_ts(frame.captured_at)}  •  "
            f"{frame.width}×{frame.height}{note}",
            text_color=COLORS["danger"] if note else COLORS["muted"],
        )
        self._render_image()

    def _render_image(self) -> None:
        if not self.frames:
            return
        frame = self.frames[self.index]
        path = self.app.library.frame_path(frame)
        avail_w = self.image_label.winfo_width()
        avail_h = self.image_label.winfo_height()
        if avail_w <= 40 or avail_h <= 40:
            avail_w = max(400, self.winfo_width() - 80)
            avail_h = max(260, self.winfo_height() - 270)
        else:
            avail_w = max(200, avail_w - 36)
            avail_h = max(140, avail_h - 16)
        try:
            with Image.open(path) as img:
                img = ImageOps.exif_transpose(img).convert("RGB")
                img.thumbnail((avail_w, avail_h), Image.Resampling.LANCZOS)
                image = img.copy()
        except Exception:
            image = self.app.thumbs.get_placeholder().copy()
            image.thumbnail((avail_w, avail_h), Image.Resampling.LANCZOS)
        self._image_ref = ctk.CTkImage(
            light_image=image,
            dark_image=image,
            size=(image.width, image.height),
        )
        self.image_label.configure(image=self._image_ref, text="")

    def _step(self, delta: int) -> None:
        new_index = self.index + delta
        if 0 <= new_index < len(self.frames):
            self.index = new_index
            self._show()
