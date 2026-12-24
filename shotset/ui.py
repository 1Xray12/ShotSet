from __future__ import annotations

import ctypes
import logging
import os
import queue
import sys
import threading
import time
import tkinter as tk
import webbrowser
from collections import OrderedDict
from pathlib import Path
from tkinter import BooleanVar, Menu, messagebox
from typing import Sequence

import customtkinter as ctk
from PIL import Image, ImageTk

from .capture import CaptureService
from .clipboard import copy_text_windows, read_clipboard_photos, send_ctrl_v
from .config import (
    AppConfig,
    load_config,
    normalize_hotkey_list,
    normalize_hotkeys,
    parse_hotkey,
    save_config,
)
from .dnd import FileDropTarget
from .fastscroll import FastScrollFrame
from .hotkeys import GlobalHotkeyListener, HotkeyBinding
from .importer import PhotoImporter
from .overlay import CountdownOverlay, OverlayNotifier
from .paths import (
    AppPaths,
    ensure_photos_ready,
    resolve_photos_root,
    with_photos_root,
)
from .sounds import play_sound, sounds_cache_dir
from .templates import TextTemplate, TemplateStore, collect_hotkeys
from .templates_ui import TemplatesView
from .storage import (
    Frame,
    FrameSet,
    Library,
    format_ts,
    now_iso,
    parse_dt,
    plural_frames,
)
from .theme import COLORS, STATUS_COLORS, apply_theme, font, theme_mode
from .thumbs import ThumbnailCache
from .upload import (
    FASTPIC_MAX_FILES,
    IMGBOX_CHUNK,
    UploadError,
    UploadItem,
    UploadResult,
    provider_label,
    upload_set,
)
from .widgets import FlatButton, MiniCheck

log = logging.getLogger(__name__)

APP_VERSION = "3.9"
SIDEBAR_WIDTH = 258
BUFFER_COLS = 4
DETAIL_COLS = 3
HOME_PAGE_SIZE = 10
DETAIL_PAGE_SIZE = 12
# Если после добавления фото в наборе не больше этого числа кадров,
# показываем весь набор и прокручиваем к добавленным в конец.
IMPORT_REVEAL_LIMIT = 60
CTK_THUMB_LIMIT = 320


def human_size(num: int) -> str:
    size = float(max(0, num))
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if size < 1024 or unit == "ГБ":
            return f"{size:.0f} {unit}" if unit == "Б" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{num} Б"


class ShotSetApp(ctk.CTk):
    def __init__(self, paths: AppPaths):
        config = load_config(paths.config_file)
        apply_theme(config.theme)
        ctk.set_appearance_mode(theme_mode(config.theme))
        ctk.set_default_color_theme("blue")
        super().__init__(fg_color=COLORS["bg"])
        self.config: AppConfig = config
        self._photos_warning = ""
        try:
            photos_root = resolve_photos_root(paths.root, self.config.photos_dir)
            prepared = with_photos_root(paths, photos_root)
            ensure_photos_ready(prepared)
        except OSError as exc:
            log.exception("Папка для фото недоступна: %s", self.config.photos_dir)
            self._photos_warning = (
                f"Папка для фото недоступна ({exc}). Новые кадры сохраняются "
                "рядом с программой. Проверьте путь в настройках."
            )
            prepared = paths
            try:
                ensure_photos_ready(prepared)
            except OSError:
                log.exception("Не удалось подготовить папку фото по умолчанию")
        self.paths = prepared
        log.info("Папка фото: %s", prepared.photos_root)
        self.thumbs = ThumbnailCache(prepared)
        self.library = Library(prepared)
        self.templates_store = TemplateStore(prepared.templates_file)
        self.capture_service = CaptureService(prepared, self.thumbs)
        self._overlay = OverlayNotifier(self)
        self._timer_overlay = CountdownOverlay(self)
        self.events: queue.Queue = queue.Queue()
        self.current_set_id: str | None = None
        self.buffer_selection: set[str] = set()
        self.uploading_sets: set[str] = set()
        self.upload_progress: dict[str, tuple[int, int, str]] = {}
        self.capture_inflight = 0
        self.capture_errors = 0
        self._capture_seq = 0
        self._capture_meta: dict[int, dict] = {}
        self._hotkeys: GlobalHotkeyListener | None = None
        self._hotkey_errors: dict[str, int] = {}
        self._hotkey_parse_error: str | None = None
        self._settings_window = None
        self._add_dialog = None
        self._viewer = None
        self._menu = None
        self._content_images: list = []
        self._sidebar_icon_img: ctk.CTkImage | None = None
        self._buffer_vars: dict[str, BooleanVar] = {}
        self._buffer_cards: dict[str, tk.Frame] = {}
        self._buffer_checks: dict[str, MiniCheck] = {}
        self._buffer_group_btn: ctk.CTkButton | None = None
        self._detail_progress: ctk.CTkProgressBar | None = None
        self._detail_progress_label: ctk.CTkLabel | None = None
        self._upload_snapshots: dict[str, dict] = {}
        self._icon_photos: list = []
        self._detail_set_for_limit: str | None = None
        self._detail_limit = DETAIL_PAGE_SIZE
        # Кэш CTkImage (уже масштабированных PhotoImage) для миниатюр.
        self._ctk_thumbs: OrderedDict[tuple[str, tuple[int, int]], ctk.CTkImage] = OrderedDict()
        # Отложенная перерисовка, пока окно скрыто или свёрнуто.
        self._content_dirty = False
        self._home_scroll = None
        self._home_buffer_card = None
        self._home_buffer_grid = None
        self._home_buffer_count_label = None
        self._home_buffer_rendered = 0
        self._home_buffer_pill_num = None
        self._home_sets_pill_num = None
        self._home_sets_more_btn = None
        self._home_sets_end_spacer = None
        self._home_sets_rendered = 0
        self._home_sets_next_row = 0
        self._detail_scroll = None
        self._detail_grid = None
        self._detail_add_btn = None
        self._detail_more_btn = None
        self._detail_more_spacer = None
        self._detail_frames_rendered = 0
        self._detail_more_row = 0
        self._buffer_select_all_btn = None
        # Вкладки: «Скриншоты» (текущий функционал) и «Текстовые шаблоны / Бинды».
        self._active_tab = "screenshots"
        self._tabbar = None
        self._tab_buttons: dict[str, ctk.CTkButton] = {}
        self._templates_count_label: tk.Label | None = None
        self._templates_view: TemplatesView | None = None
        # Глобальные хоткеи шаблонов и их таймер/вставка Ctrl+V.
        self._template_recording = False
        self._template_hotkey_warnings: list[str] = []
        self._template_timer_job = None
        self._template_timer_tick_job = None
        self._template_timer_deadline: float | None = None
        self._template_timer_title = ""
        self._template_timer_category = ""
        # Отложенный старт таймера (задержка после копирования шаблона).
        self._template_timer_pending_job = None
        self._template_timer_pending_deadline: float | None = None
        self._template_timer_pending_minutes: int | None = None
        self._template_timer_pending_title = ""
        self._template_timer_pending_category = ""
        self._template_paste_job = None
        # Отложенные действия после применения шаблона (автоскриншот/сборка).
        self._template_auto_job = None
        self._template_auto_deadline: float | None = None
        self._template_auto_title = ""
        self._template_auto_template_id = ""
        self._template_auto_capture = False
        self._template_auto_group = False
        self._tray = None
        self._tray_balloon_shown = False
        self._drop_target: FileDropTarget | None = None
        self._import_busy = False
        self._closing = False

        self.title("ShotSet — игровые отчёты")
        self.minsize(1020, 660)
        self._setup_window()
        self._build_shell()
        self._build_sidebar()
        self._build_footer()
        self._refresh_content()
        self._update_stats()
        self._start_hotkeys()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._start_tray()
        self.bind("<Control-comma>", lambda _e: self.open_settings())
        self.bind("<Control-KeyPress>", self._on_control_key, add="+")
        self.bind("<Map>", self._on_window_mapped, add="+")
        self._install_file_drop()
        self.after(40, self._poll_events)
        if self._photos_warning:
            self.set_status(self._photos_warning, "warning")
        elif self.library.load_warning:
            self.set_status(self.library.load_warning, "error")
        elif self.templates_store.load_warning:
            self.set_status(self.templates_store.load_warning, "error")
        else:
            self.set_status(
                f"Готово. {self.config.capture_hotkey} — снять экран, "
                f"{self.config.group_hotkey} — собрать набор, "
                f"{self.config.toggle_hotkey} — скрыть/показать окно.",
                "muted",
            )

    # ------------------------------------------------------------------ shell

    def _setup_window(self) -> None:
        self.update_idletasks()
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        width = min(1180, max(1020, screen_w - 80))
        height = min(760, max(660, screen_h - 110))
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2)
        self.geometry(f"{width}x{height}+{x}+{y}")
        ico = self.paths.assets_dir / "app.ico"
        png = self.paths.assets_dir / "app.png"
        try:
            if ico.exists():
                self.iconbitmap(str(ico))
            elif png.exists():
                image = Image.open(png)
                photo = ImageTk.PhotoImage(image)
                self.iconphoto(True, photo)
                self._icon_photos.append(photo)
        except Exception:
            log.debug("Не удалось установить иконку приложения", exc_info=True)

    def _build_shell(self) -> None:
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=1)
        self.sidebar = ctk.CTkFrame(
            self,
            width=SIDEBAR_WIDTH,
            corner_radius=0,
            fg_color=COLORS["sidebar"],
        )
        self.sidebar.grid(row=0, column=0, sticky="nsw")
        self.sidebar.grid_propagate(False)
        self.main = ctk.CTkFrame(self, corner_radius=0, fg_color=COLORS["bg"])
        self.main.grid(row=0, column=1, sticky="nsew")
        # Строка 0 — панель вкладок, строка 1 — содержимое, строка 2 — футер.
        self.main.grid_rowconfigure(1, weight=1)
        self.main.grid_columnconfigure(0, weight=1)
        self._templates_view = None
        self._build_tabbar()
        self.content = ctk.CTkFrame(self.main, corner_radius=0, fg_color="transparent")
        self.content.grid(row=1, column=0, sticky="nsew")
        self.content.grid_rowconfigure(0, weight=1)
        self.content.grid_columnconfigure(0, weight=1)
        self.templates_container = ctk.CTkFrame(
            self.main, corner_radius=0, fg_color=COLORS["bg"]
        )
        self.templates_container.grid(row=1, column=0, sticky="nsew")
        self.templates_container.grid_rowconfigure(0, weight=1)
        self.templates_container.grid_columnconfigure(0, weight=1)
        if self._active_tab == "templates":
            self.content.grid_remove()
            self._ensure_templates_view()
        else:
            self.templates_container.grid_remove()

    def _build_tabbar(self) -> None:
        bar_bg = COLORS["bg"]
        bar = tk.Frame(self.main, bg=bar_bg)
        bar.grid(row=0, column=0, sticky="ew")
        bar.grid_columnconfigure(0, weight=1)
        inner = tk.Frame(bar, bg=bar_bg)
        inner.grid(row=0, column=0, sticky="ew")
        inner.grid_columnconfigure(2, weight=1)
        self._tabbar = bar
        self._tab_buttons = {}
        tabs = (
            ("screenshots", "Скриншоты", 126),
            ("templates", "Текстовые шаблоны / Бинды", 214),
        )
        for col, (key, label, width) in enumerate(tabs):
            btn = ctk.CTkButton(
                inner,
                text=label,
                command=lambda k=key: self.switch_tab(k),
                height=34,
                width=width,
                corner_radius=9,
                fg_color="transparent",
                hover_color=COLORS["button"],
                text_color=COLORS["muted"],
                font=font(11, "bold"),
            )
            btn.grid(row=0, column=col, sticky="w", padx=(22 if col == 0 else 6, 0), pady=8)
            self._tab_buttons[key] = btn
        self._templates_count_label = tk.Label(
            inner,
            text="",
            bg=bar_bg,
            fg=COLORS["muted_dark"],
            font=font(9),
            anchor="e",
        )
        self._templates_count_label.grid(row=0, column=2, sticky="e", padx=(8, 24))
        tk.Frame(bar, bg=COLORS["footer_border"], height=1).grid(
            row=1, column=0, sticky="ew"
        )
        self._style_tabs()
        self._update_tab_info()

    def _style_tabs(self) -> None:
        for key, btn in self._tab_buttons.items():
            active = key == self._active_tab
            try:
                btn.configure(
                    fg_color=COLORS["accent_soft"] if active else "transparent",
                    text_color=COLORS["accent"] if active else COLORS["muted"],
                    hover_color=COLORS["button_hover"] if active else COLORS["button"],
                )
            except Exception:
                pass

    def _update_tab_info(self) -> None:
        label = self._templates_count_label
        if label is None:
            return
        try:
            if not label.winfo_exists():
                return
            store = self.templates_store
            count = len(store.templates)
            active = store.active_template()
            if active is not None:
                idx = store.index_of(active.id)
                title = active.title
                if len(title) > 34:
                    title = title[:33] + "…"
                if store.active_category:
                    pos, total = self._template_position(idx)
                    text = (
                        f"Шаблонов: {count}  •  «{store.active_category}» "
                        f"[{pos}/{total}]: {title}"
                    )
                else:
                    text = f"Шаблонов: {count}  •  активный [{idx + 1}/{count}]: {title}"
            else:
                text = "Шаблонов: 0"
            label.configure(text=text)
        except Exception:
            pass

    def _ensure_templates_view(self) -> TemplatesView | None:
        view = self._templates_view
        if view is not None:
            try:
                if view.winfo_exists():
                    return view
            except Exception:
                pass
        try:
            view = TemplatesView(self.templates_container, self)
            view.grid(row=0, column=0, sticky="nsew")
            self._templates_view = view
            return view
        except Exception:
            log.exception("Не удалось построить вкладку шаблонов")
            self._templates_view = None
            return None

    def switch_tab(self, tab: str) -> None:
        if tab not in ("screenshots", "templates"):
            return
        self._active_tab = tab
        try:
            if tab == "templates":
                self.content.grid_remove()
                self.templates_container.grid()
                view = self._ensure_templates_view()
                if view is not None:
                    view.on_shown()
                self._update_tab_info()
            else:
                self.templates_container.grid_remove()
                self.content.grid()
                if self._content_dirty:
                    self._flush_pending_content()
        except Exception:
            log.exception("Не удалось переключить вкладку")
        self._style_tabs()

    def _build_sidebar(self) -> None:
        pad = 18
        logo_row = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        logo_row.pack(fill="x", padx=pad, pady=(22, 6))
        icon_path = self.paths.assets_dir / "app.png"
        if icon_path.exists():
            try:
                pil_icon = Image.open(icon_path).convert("RGBA")
                icon_img = ctk.CTkImage(light_image=pil_icon, dark_image=pil_icon, size=(38, 38))
                icon_label = ctk.CTkLabel(logo_row, text="", image=icon_img)
                icon_label.pack(side="left", padx=(0, 10))
                # Держим ссылку отдельно: _clear_content() очищает _content_images,
                # а иконка сайдбара должна оставаться на месте.
                self._sidebar_icon_img = icon_img
            except Exception:
                log.debug("Не удалось загрузить иконку", exc_info=True)
        title_box = ctk.CTkFrame(logo_row, fg_color="transparent")
        title_box.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(
            title_box,
            text="ShotSet",
            font=font(23, "bold"),
            text_color=COLORS["text"],
            anchor="w",
        ).pack(fill="x")
        ctk.CTkLabel(
            title_box,
            text="игровые отчёты",
            font=font(11),
            text_color=COLORS["muted"],
            anchor="w",
        ).pack(fill="x")
        # Секретный клик по логотипу и названию (включая внутренние виджеты CTkLabel).
        self._bind_logo_click(logo_row)

        ctk.CTkLabel(
            self.sidebar,
            text="SETS  •  SCREENSHOTS  •  LINKS",
            font=font(9, "bold"),
            text_color=COLORS["muted_dark"],
            anchor="w",
        ).pack(fill="x", padx=pad, pady=(2, 20))

        self.capture_btn = ctk.CTkButton(
            self.sidebar,
            text="",
            command=self.start_capture,
            height=46,
            corner_radius=12,
            fg_color=COLORS["primary"],
            hover_color=COLORS["primary_hover"],
            text_color=COLORS["on_primary"],
            font=font(14, "bold"),
            anchor="w",
        )
        self.capture_btn.pack(fill="x", padx=pad, pady=(0, 9))
        self.group_btn = ctk.CTkButton(
            self.sidebar,
            text="",
            command=self.group_all,
            height=44,
            corner_radius=12,
            fg_color=COLORS["button"],
            hover_color=COLORS["button_hover"],
            text_color=COLORS["text"],
            font=font(13, "bold"),
            anchor="w",
        )
        self.group_btn.pack(fill="x", padx=pad, pady=(0, 18))

        ctk.CTkLabel(
            self.sidebar,
            text="ИНСТРУМЕНТЫ",
            font=font(9, "bold"),
            text_color=COLORS["muted_dark"],
            anchor="w",
        ).pack(fill="x", padx=pad, pady=(0, 6))
        self._sidebar_btn("Настройки", self.open_settings).pack(fill="x", padx=pad, pady=3)
        self.window_btn = self._sidebar_btn("Скрыть / показать окно", self.toggle_window)
        self.window_btn.pack(fill="x", padx=pad, pady=3)
        self._sidebar_btn("Очистка старых файлов", self.run_cleanup).pack(
            fill="x", padx=pad, pady=3
        )
        self._sidebar_btn("Открыть папку фото", self.open_photos_folder).pack(
            fill="x", padx=pad, pady=3
        )
        self._sidebar_btn("Открыть папку данных", self.open_data_folder).pack(
            fill="x", padx=pad, pady=3
        )

        spacer = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        spacer.pack(fill="both", expand=True)

        hint_box = ctk.CTkFrame(
            self.sidebar,
            fg_color=COLORS["card"],
            corner_radius=12,
            border_width=1,
            border_color=COLORS["stroke"],
        )
        hint_box.pack(fill="x", padx=pad, pady=(8, 10))
        ctk.CTkLabel(
            hint_box,
            text="GLOBAL HOTKEYS",
            font=font(9, "bold"),
            text_color=COLORS["muted_dark"],
            anchor="w",
        ).pack(fill="x", padx=12, pady=(10, 2))
        self.hotkey_hint = ctk.CTkLabel(
            hint_box,
            text="Хоткеи активны поверх окон и игр.",
            font=font(11),
            text_color=COLORS["muted"],
            anchor="w",
            justify="left",
            wraplength=SIDEBAR_WIDTH - 60,
        )
        self.hotkey_hint.pack(fill="x", padx=12, pady=(0, 4))
        ctk.CTkLabel(
            hint_box,
            text="Если клавиша не срабатывает — запустите приложение от имени администратора.",
            font=font(9),
            text_color=COLORS["muted_dark"],
            anchor="w",
            justify="left",
            wraplength=SIDEBAR_WIDTH - 60,
        ).pack(fill="x", padx=12, pady=(0, 10))

        self.stats_label = ctk.CTkLabel(
            self.sidebar,
            text="",
            font=font(10),
            text_color=COLORS["muted_dark"],
            anchor="w",
        )
        self.stats_label.pack(fill="x", padx=pad, pady=(0, 2))
        ctk.CTkLabel(
            self.sidebar,
            text=f"ShotSet {APP_VERSION}",
            font=font(9),
            text_color=COLORS["muted_dark"],
            anchor="w",
        ).pack(fill="x", padx=pad, pady=(0, 14))
        self._update_hotkey_labels()

    def _sidebar_btn(self, text: str, command) -> ctk.CTkButton:
        return ctk.CTkButton(
            self.sidebar,
            text=text,
            command=command,
            height=34,
            corner_radius=9,
            fg_color="transparent",
            hover_color=COLORS["button"],
            text_color=COLORS["muted"],
            font=font(12),
            anchor="w",
        )

    def _build_footer(self) -> None:
        footer = ctk.CTkFrame(
            self.main,
            height=44,
            corner_radius=0,
            fg_color=COLORS["footer"],
            border_width=1,
            border_color=COLORS["footer_border"],
        )
        footer.grid(row=2, column=0, sticky="ew")
        footer.grid_columnconfigure(1, weight=1)
        self.status_dot = ctk.CTkLabel(
            footer, text="●", font=font(11), text_color=COLORS["muted"], width=22
        )
        self.status_dot.grid(row=0, column=0, padx=(18, 0), pady=10)
        self.status_label = ctk.CTkLabel(
            footer,
            text="",
            font=font(11),
            text_color=COLORS["muted"],
            anchor="w",
            justify="left",
            wraplength=560,
        )
        self.status_label.grid(row=0, column=1, sticky="ew", padx=(0, 16), pady=10)
        self.timer_footer_label = ctk.CTkLabel(
            footer,
            text="",
            font=font(11, "bold"),
            text_color=COLORS["warning"],
            anchor="e",
        )
        self.timer_footer_label.grid(row=0, column=2, sticky="e", padx=(0, 16), pady=10)

    # ------------------------------------------------------------------ utils

    def set_status(self, text: str, kind: str = "info") -> None:
        color = STATUS_COLORS.get(kind, COLORS["muted"])
        self.status_label.configure(text=text, text_color=color)
        self.status_dot.configure(text_color=color)
        if kind in ("error", "warning"):
            log.warning("STATUS: %s", text)
        else:
            log.info("STATUS: %s", text)

    def _update_stats(self) -> None:
        sets = len(self.library.sets)
        total = self.library.total_frames()
        self.stats_label.configure(
            text=f"{sets} набор(ов)  •  {total} {plural_frames(total)}  •  буфер: {len(self.library.buffer)}"
        )

    def _update_hotkey_labels(self) -> None:
        try:
            cap = normalize_hotkeys(self.config.capture_hotkey)
            grp = normalize_hotkeys(self.config.group_hotkey)
            tgl = normalize_hotkeys(self.config.toggle_hotkey)
        except ValueError:
            cap, grp, tgl = (
                self.config.capture_hotkey,
                self.config.group_hotkey,
                self.config.toggle_hotkey,
            )
        self.capture_btn.configure(text=f"Снять экран      {cap}")
        self.group_btn.configure(text=f"Собрать набор    {grp}")
        self.window_btn.configure(text=f"Скрыть / показать    {tgl}")
        self.title(f"ShotSet — игровые отчёты")

    def _clear_content(self) -> None:
        for widget in self.content.winfo_children():
            widget.destroy()
        self._content_images.clear()
        self._buffer_vars.clear()
        self._buffer_cards.clear()
        self._buffer_checks.clear()
        self._buffer_group_btn = None
        self._buffer_select_all_btn = None
        self._detail_progress = None
        self._detail_progress_label = None
        self._home_scroll = None
        self._home_buffer_card = None
        self._home_buffer_grid = None
        self._home_buffer_count_label = None
        self._home_buffer_rendered = 0
        self._home_buffer_pill_num = None
        self._home_sets_pill_num = None
        self._home_sets_more_btn = None
        self._home_sets_end_spacer = None
        self._home_sets_rendered = 0
        self._home_sets_next_row = 0
        self._detail_scroll = None
        self._detail_grid = None
        self._detail_add_btn = None
        self._detail_more_btn = None
        self._detail_more_spacer = None
        self._detail_frames_rendered = 0
        self._detail_more_row = 0

    def _drop_thumbs(self, frame_id: str) -> None:
        for key in [k for k in self._ctk_thumbs if k[0] == frame_id]:
            self._ctk_thumbs.pop(key, None)
        self.thumbs.invalidate(frame_id)

    def _thumb(self, frame: Frame | None, size: tuple[int, int]) -> ctk.CTkImage:
        frame_id = frame.id if frame is not None else "_placeholder"
        key = (frame_id, size)
        cached = self._ctk_thumbs.get(key)
        if cached is not None:
            self._ctk_thumbs.move_to_end(key)
            return cached
        if frame is None:
            image, ok = self.thumbs.get_image(
                Frame(id="_placeholder", path="__missing__", captured_at=now_iso()),
                size=size,
            )
        else:
            image, ok = self.thumbs.get_image(frame, self.library.frame_path(frame), size=size)
        ctk_image = ctk.CTkImage(light_image=image, dark_image=image, size=size)
        # Плейсхолдеры не кэшируем: если файл восстановят, миниатюра появится.
        if ok:
            self._ctk_thumbs[key] = ctk_image
            while len(self._ctk_thumbs) > CTK_THUMB_LIMIT:
                self._ctk_thumbs.popitem(last=False)
        return ctk_image

    def _scroll(self) -> FastScrollFrame:
        scroll = FastScrollFrame(
            self.content,
            bg=COLORS["bg"],
            button_color=COLORS["scrollbar"],
            button_hover_color=COLORS["scrollbar_hover"],
        )
        scroll.pack(fill="both", expand=True)
        scroll.grid_columnconfigure(0, weight=1)
        return scroll

    def _count_pill(self, parent, text: str) -> tk.Label:
        return tk.Label(
            parent,
            text=text,
            font=font(11, "bold"),
            bg=COLORS["button"],
            fg=COLORS["muted"],
            padx=8,
            pady=2,
        )

    def _badge(self, parent, text: str, bg: str, fg: str) -> tk.Label:
        return tk.Label(
            parent,
            text=text,
            font=font(9, "bold"),
            bg=bg,
            fg=fg,
            padx=8,
            pady=3,
        )

    def _image_label(
        self,
        parent,
        image: ctk.CTkImage,
        bg: str,
        cursor: str = "hand2",
    ) -> tk.Label:
        """Обычный tk.Label с картинкой из CTkImage: без Canvas и DrawEngine.

        Масштабированный PhotoImage кэшируется внутри CTkImage, поэтому при
        повторном показе кадра не создаётся заново.
        """
        try:
            scaling = self._get_widget_scaling()
        except Exception:
            scaling = 1.0
        try:
            photo = image.create_scaled_photo_image(scaling, "dark")
        except Exception:
            photo = image.create_scaled_photo_image(1.0, "dark")
        label = tk.Label(
            parent,
            image=photo,
            bg=bg,
            bd=0,
            highlightthickness=0,
            cursor=cursor,
        )
        # Держим ссылки на объекты, пока жив виджет (важно при вытеснении из кэша).
        label._ctk_image = image  # type: ignore[attr-defined]
        label._photo_image = photo  # type: ignore[attr-defined]
        return label

    # ------------------------------------------------------------------ home

    def _refresh_content(self) -> None:
        if self.state() in ("withdrawn", "iconic"):
            self._content_dirty = True
            self._update_stats()
            return
        self._content_dirty = False
        if self.current_set_id and self.library.get_set(self.current_set_id):
            self._render_detail()
        else:
            self.current_set_id = None
            self._render_home()
        self._update_stats()

    def _render_home(self) -> None:
        if self.state() in ("withdrawn", "iconic"):
            self._content_dirty = True
            return
        self._clear_content()
        buffer_ids = {f.id for f in self.library.buffer}
        self.buffer_selection &= buffer_ids
        scroll = self._scroll()
        self._home_scroll = scroll
        bg = COLORS["bg"]

        header = tk.Frame(scroll, bg=bg)
        header.grid(row=0, column=0, sticky="ew", padx=30, pady=(26, 18))
        header.grid_columnconfigure(0, weight=1)
        left = tk.Frame(header, bg=bg)
        left.grid(row=0, column=0, sticky="w")
        tk.Label(
            left,
            text="БИБЛИОТЕКА ОТЧЁТОВ",
            bg=bg,
            fg=COLORS["accent"],
            font=font(9, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            left,
            text="Наборы кадров",
            bg=bg,
            fg=COLORS["text"],
            font=font(28, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(3, 2))
        tk.Label(
            left,
            text="Снимайте любое количество кадров, собирайте их в наборы и отправляйте одной ссылкой.",
            bg=bg,
            fg=COLORS["muted"],
            font=font(12),
            anchor="w",
        ).pack(fill="x")
        right = tk.Frame(header, bg=bg)
        right.grid(row=0, column=1, sticky="e")
        pill, self._home_buffer_pill_num = self._stat_pill(
            right, str(len(self.library.buffer)), "в буфере"
        )
        pill.pack(side="left", padx=(0, 10))
        pill, self._home_sets_pill_num = self._stat_pill(
            right, str(len(self.library.sets)), "наборов"
        )
        pill.pack(side="left")

        buffer_card = (
            self._buffer_card(scroll) if self.library.buffer else self._buffer_empty_card(scroll)
        )
        buffer_card.grid(row=1, column=0, sticky="ew", padx=30, pady=(0, 24))
        self._home_buffer_card = buffer_card

        sets_head = tk.Frame(scroll, bg=bg)
        sets_head.grid(row=2, column=0, sticky="ew", padx=30, pady=(0, 10))
        sets_head.grid_columnconfigure(0, weight=1)
        tk.Label(
            sets_head,
            text="Наборы",
            bg=bg,
            fg=COLORS["text"],
            font=font(18, "bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self._count_pill(sets_head, str(len(self.library.sets))).grid(
            row=0, column=1, sticky="e"
        )

        self._home_sets_rendered = 0
        self._home_sets_next_row = 3
        self._home_sets_more_btn = None
        self._home_sets_end_spacer = None
        if not self.library.sets:
            empty = ctk.CTkFrame(
                scroll,
                fg_color=COLORS["card"],
                corner_radius=16,
                border_width=1,
                border_color=COLORS["stroke"],
            )
            empty.grid(row=3, column=0, sticky="ew", padx=30, pady=(0, 30))
            card_bg = COLORS["card"]
            tk.Label(
                empty,
                text="Пока нет ни одного набора",
                bg=card_bg,
                fg=COLORS["text"],
                font=font(16, "bold"),
            ).pack(pady=(30, 4))
            tk.Label(
                empty,
                text=f"Нажмите {self.config.capture_hotkey}, чтобы сделать кадры, "
                f"затем {self.config.group_hotkey} — программа соберёт их в набор.",
                bg=card_bg,
                fg=COLORS["muted"],
                font=font(11),
                wraplength=560,
                justify="center",
            ).pack(padx=20, pady=(0, 18))
            ctk.CTkButton(
                empty,
                text="Сделать первый кадр",
                command=self.start_capture,
                height=38,
                width=190,
                corner_radius=10,
                fg_color=COLORS["primary"],
                hover_color=COLORS["primary_hover"],
                text_color=COLORS["on_primary"],
                font=font(12, "bold"),
            ).pack(pady=(0, 28))
        else:
            self._load_more_home_sets()

    def _load_more_home_sets(self) -> None:
        scroll = self._home_scroll
        if scroll is None:
            return
        sets = self.library.sets
        start = self._home_sets_rendered
        end = min(len(sets), start + HOME_PAGE_SIZE)
        if start >= end:
            return
        for index in range(start, end):
            card = self._set_card(scroll, sets[index])
            card.grid(row=self._home_sets_next_row, column=0, sticky="ew", padx=30, pady=(0, 10))
            self._home_sets_next_row += 1
        self._home_sets_rendered = end
        remaining = len(sets) - end
        if remaining > 0:
            btn = self._home_sets_more_btn
            if btn is None:
                btn = ctk.CTkButton(
                    scroll,
                    text="",
                    command=self._load_more_home_sets,
                    height=36,
                    width=220,
                    corner_radius=10,
                    fg_color="transparent",
                    hover_color=COLORS["button"],
                    border_width=1,
                    border_color=COLORS["stroke"],
                    text_color=COLORS["muted"],
                    font=font(11, "bold"),
                )
                self._home_sets_more_btn = btn
            btn.configure(text=f"Показать ещё ({remaining})")
            btn.grid(row=self._home_sets_next_row, column=0, pady=(4, 16))
        else:
            btn = self._home_sets_more_btn
            if btn is not None:
                try:
                    btn.destroy()
                except Exception:
                    pass
                self._home_sets_more_btn = None
            spacer = self._home_sets_end_spacer
            if spacer is None:
                spacer = tk.Frame(scroll, bg=COLORS["bg"], height=18)
                self._home_sets_end_spacer = spacer
            spacer.grid(row=self._home_sets_next_row, column=0)

    def _refresh_home_buffer_only(self) -> None:
        scroll = self._home_scroll
        try:
            scroll_ok = scroll is not None and scroll.winfo_exists()
        except Exception:
            scroll_ok = False
        if not scroll_ok:
            self._content_dirty = True
            return
        old = self._home_buffer_card
        self._buffer_vars.clear()
        self._buffer_cards.clear()
        self._buffer_checks.clear()
        self._buffer_group_btn = None
        self._buffer_select_all_btn = None
        self._home_buffer_grid = None
        self._home_buffer_count_label = None
        self._home_buffer_rendered = 0
        if old is not None:
            try:
                old.destroy()
            except Exception:
                pass
        card = self._buffer_card(scroll) if self.library.buffer else self._buffer_empty_card(scroll)
        card.grid(row=1, column=0, sticky="ew", padx=30, pady=(0, 24))
        self._home_buffer_card = card
        if self._home_buffer_pill_num is not None:
            try:
                self._home_buffer_pill_num.configure(text=str(len(self.library.buffer)))
            except Exception:
                pass

    def _append_captured_to_home(self, frame: Frame) -> bool:
        """Добавляет в карточку буфера только одну новую ячейку.

        Возвращает False, если карточка ещё не построена (буфер был пуст) —
        тогда вызывающий код перестраивает её целиком.
        """
        grid = self._home_buffer_grid
        scroll = self._home_scroll
        try:
            if (
                grid is None
                or scroll is None
                or not grid.winfo_exists()
                or not scroll.winfo_exists()
            ):
                return False
        except Exception:
            return False
        if frame.id in self._buffer_vars:
            return False
        idx = self._home_buffer_rendered
        try:
            cell = self._buffer_cell(grid, frame, idx)
            cell.grid(
                row=idx // BUFFER_COLS,
                column=idx % BUFFER_COLS,
                sticky="nsew",
                padx=6,
                pady=6,
            )
        except Exception:
            log.exception("Не удалось добавить кадр в карточку буфера")
            return False
        self._home_buffer_rendered = idx + 1
        count = str(len(self.library.buffer))
        if self._home_buffer_count_label is not None:
            try:
                self._home_buffer_count_label.configure(text=count)
            except Exception:
                pass
        if self._home_buffer_pill_num is not None:
            try:
                self._home_buffer_pill_num.configure(text=count)
            except Exception:
                pass
        return True

    def _stat_pill(self, parent, number: str, caption: str):
        frame = ctk.CTkFrame(
            parent,
            fg_color=COLORS["card"],
            corner_radius=12,
            border_width=1,
            border_color=COLORS["stroke"],
        )
        card_bg = COLORS["card"]
        num_label = tk.Label(
            frame,
            text=number,
            bg=card_bg,
            fg=COLORS["text"],
            font=font(20, "bold"),
            width=3,
        )
        num_label.pack(side="left", padx=(10, 2), pady=8)
        tk.Label(
            frame,
            text=caption,
            bg=card_bg,
            fg=COLORS["muted"],
            font=font(10),
        ).pack(side="left", padx=(0, 14), pady=8)
        return frame, num_label

    def _buffer_empty_card(self, parent) -> ctk.CTkFrame:
        card = ctk.CTkFrame(
            parent,
            fg_color=COLORS["card"],
            corner_radius=16,
            border_width=1,
            border_color=COLORS["stroke"],
        )
        card.grid_columnconfigure(0, weight=1)
        card_bg = COLORS["card"]
        top = tk.Frame(card, bg=card_bg)
        top.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 6))
        top.grid_columnconfigure(0, weight=1)
        tk.Label(
            top,
            text="Несгруппированные кадры",
            bg=card_bg,
            fg=COLORS["text"],
            font=font(16, "bold"),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        self._count_pill(top, "0").grid(row=0, column=1, sticky="e")
        tk.Label(
            card,
            text="Здесь появятся кадры, ещё не вошедшие в набор.\n"
            f"Нажмите {self.config.capture_hotkey} во время события — ограничений на количество нет.",
            bg=card_bg,
            fg=COLORS["muted"],
            font=font(11),
            justify="left",
            anchor="w",
        ).grid(row=1, column=0, sticky="ew", padx=20, pady=(4, 18))
        return card

    def _buffer_card(self, parent) -> ctk.CTkFrame:
        card = ctk.CTkFrame(
            parent,
            fg_color=COLORS["card"],
            corner_radius=16,
            border_width=1,
            border_color=COLORS["stroke"],
        )
        card.grid_columnconfigure(0, weight=1)
        card_bg = COLORS["card"]
        head = tk.Frame(card, bg=card_bg)
        head.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 4))
        head.grid_columnconfigure(0, weight=1)
        title_box = tk.Frame(head, bg=card_bg)
        title_box.grid(row=0, column=0, sticky="w")
        tk.Label(
            title_box,
            text="Несгруппированные кадры",
            bg=card_bg,
            fg=COLORS["text"],
            font=font(16, "bold"),
            anchor="w",
        ).pack(side="left")
        count_label = self._count_pill(title_box, str(len(self.library.buffer)))
        count_label.pack(side="left", padx=(8, 0))
        self._home_buffer_count_label = count_label
        tk.Label(
            head,
            text="Отметьте нужные и соберите отдельный набор",
            bg=card_bg,
            fg=COLORS["muted_dark"],
            font=font(10),
        ).grid(row=0, column=1, sticky="e")

        tools = tk.Frame(card, bg=card_bg)
        tools.grid(row=1, column=0, sticky="ew", padx=20, pady=(6, 2))
        tools.grid_columnconfigure(2, weight=1)
        selected_count = len(self.buffer_selection)
        select_all_text = (
            "Снять выбор" if selected_count == len(self.library.buffer) else "Выбрать все"
        )
        self._buffer_select_all_btn = ctk.CTkButton(
            tools,
            text=select_all_text,
            command=self._toggle_select_all,
            width=108,
            height=30,
            corner_radius=8,
            fg_color="transparent",
            hover_color=COLORS["button"],
            border_width=1,
            border_color=COLORS["stroke"],
            text_color=COLORS["muted"],
            font=font(10),
        )
        self._buffer_select_all_btn.grid(row=0, column=0, sticky="w")
        self._buffer_group_btn = ctk.CTkButton(
            tools,
            text=f"Собрать выбранные ({selected_count})",
            command=self._group_selected,
            width=174,
            height=30,
            corner_radius=8,
            fg_color=COLORS["accent_soft"],
            hover_color=COLORS["button_hover"],
            text_color=COLORS["accent"] if selected_count else COLORS["muted_dark"],
            font=font(10, "bold"),
            state="normal" if selected_count else "disabled",
        )
        self._buffer_group_btn.grid(row=0, column=1, sticky="w", padx=(8, 0))
        ctk.CTkButton(
            tools,
            text="Собрать все",
            command=self.group_all,
            width=118,
            height=30,
            corner_radius=8,
            fg_color=COLORS["primary"],
            hover_color=COLORS["primary_hover"],
            text_color=COLORS["on_primary"],
            font=font(10, "bold"),
        ).grid(row=0, column=3, sticky="e")

        grid = tk.Frame(card, bg=card_bg)
        grid.grid(row=2, column=0, sticky="ew", padx=14, pady=(12, 16))
        self._home_buffer_grid = grid
        self._home_buffer_rendered = len(self.library.buffer)
        for col in range(BUFFER_COLS):
            grid.grid_columnconfigure(col, weight=1, uniform="buffer")
        for idx, frame in enumerate(self.library.buffer):
            frame_card = self._buffer_cell(grid, frame, idx)
            frame_card.grid(
                row=idx // BUFFER_COLS,
                column=idx % BUFFER_COLS,
                sticky="nsew",
                padx=6,
                pady=6,
            )
        return card

    def _buffer_cell(self, parent, frame: Frame, index: int) -> tk.Frame:
        selected = frame.id in self.buffer_selection
        cell_bg = COLORS["card_hover"]
        border = COLORS["accent"] if selected else cell_bg
        cell = tk.Frame(
            parent,
            bg=cell_bg,
            highlightthickness=2,
            highlightbackground=border,
            highlightcolor=border,
            bd=0,
        )
        self._buffer_cards[frame.id] = cell
        thumb = self._thumb(frame, (158, 89))
        image_label = self._image_label(cell, thumb, bg=cell_bg)
        image_label.grid(row=0, column=0, columnspan=2, sticky="n", padx=8, pady=(8, 4))
        image_label.bind(
            "<Button-1>",
            lambda _e, f=frame: self._open_viewer(self.library.buffer, f.id, "Буфер кадров"),
        )
        info = tk.Frame(cell, bg=cell_bg)
        info.grid(row=1, column=0, columnspan=2, sticky="ew", padx=9)
        info.grid_columnconfigure(0, weight=1)
        dt = parse_dt(frame.captured_at)
        tk.Label(
            info,
            text=f"{dt:%H:%M:%S}" if dt else "—",
            font=font(10, "bold"),
            bg=cell_bg,
            fg=COLORS["text"],
            anchor="w",
        ).grid(row=0, column=0, sticky="w")
        tk.Label(
            info,
            text=f"{index + 1:02d}",
            font=font(9),
            bg=cell_bg,
            fg=COLORS["muted_dark"],
        ).grid(row=0, column=1, sticky="e")
        bottom = tk.Frame(cell, bg=cell_bg)
        bottom.grid(row=2, column=0, columnspan=2, sticky="ew", padx=8, pady=(4, 8))
        bottom.grid_columnconfigure(2, weight=1)
        var = BooleanVar(value=selected)
        self._buffer_vars[frame.id] = var
        check = MiniCheck(
            bottom,
            var,
            command=lambda fid=frame.id: self._on_checkbox(fid),
            bg=cell_bg,
            border_color=COLORS["stroke"],
            accent=COLORS["accent"],
            accent_hover=COLORS["accent_hover"],
            on_accent=COLORS["on_accent"],
        )
        check.grid(row=0, column=0, sticky="w")
        self._buffer_checks[frame.id] = check
        check_caption = FlatButton(
            bottom,
            text="Выбрать",
            command=check.toggle,
            bg=cell_bg,
            fg=COLORS["muted"],
            font=font(9),
            padx=3,
            pady=0,
        )
        check_caption.grid(row=0, column=1, sticky="w", padx=(3, 0))
        FlatButton(
            bottom,
            text="×",
            command=lambda fid=frame.id: self.delete_buffer_frame(fid),
            bg=cell_bg,
            fg=COLORS["muted"],
            hover_bg=COLORS["danger_bg"],
            hover_fg=COLORS["danger"],
            font=font(14, "bold"),
            padx=7,
            pady=0,
        ).grid(row=0, column=2, sticky="e")
        return cell

    def _sync_buffer_selection_ui(self) -> None:
        """Обновляет рамки, галочки и кнопки выбора без перерисовки всего экрана."""
        count = len(self.buffer_selection)
        total = len(self.library.buffer)
        for fid, var in self._buffer_vars.items():
            selected = fid in self.buffer_selection
            try:
                if bool(var.get()) != selected:
                    var.set(selected)
            except Exception:
                pass
            check = self._buffer_checks.get(fid)
            if check is not None:
                try:
                    check.set_selected(selected)
                except Exception:
                    pass
            cell = self._buffer_cards.get(fid)
            if cell is not None:
                try:
                    border = COLORS["accent"] if selected else COLORS["card_hover"]
                    cell.configure(highlightbackground=border, highlightcolor=border)
                except Exception:
                    pass
        if self._buffer_group_btn is not None:
            try:
                self._buffer_group_btn.configure(
                    text=f"Собрать выбранные ({count})",
                    state="normal" if count else "disabled",
                    text_color=COLORS["accent"] if count else COLORS["muted_dark"],
                )
            except Exception:
                pass
        if self._buffer_select_all_btn is not None:
            try:
                self._buffer_select_all_btn.configure(
                    text="Снять выбор" if total and count == total else "Выбрать все"
                )
            except Exception:
                pass

    def _on_checkbox(self, frame_id: str) -> None:
        var = self._buffer_vars.get(frame_id)
        if not var:
            return
        if var.get():
            self.buffer_selection.add(frame_id)
        else:
            self.buffer_selection.discard(frame_id)
        self._sync_buffer_selection_ui()

    def _toggle_select_all(self) -> None:
        if len(self.buffer_selection) == len(self.library.buffer):
            self.buffer_selection.clear()
        else:
            self.buffer_selection = {f.id for f in self.library.buffer}
        self._sync_buffer_selection_ui()

    def _group_selected(self) -> None:
        if not self.buffer_selection:
            self.set_status("Сначала отметьте кадры для набора.", "warning")
            return
        frame_set = self.library.group_buffer(sorted(self.buffer_selection))
        if not frame_set:
            self.set_status("Отмеченные кадры не найдены в буфере.", "warning")
            return
        self._play_archive_sound()
        self.buffer_selection.clear()
        self.set_status(f"{frame_set.title} — набор собран.", "success")
        self.open_set(frame_set.id)
        self._maybe_auto_link(frame_set.id)

    def _maybe_auto_link(self, set_id: str) -> None:
        if self.config.auto_link_on_group:
            self.get_link(set_id, auto=True)

    def _set_card(self, parent, frame_set: FrameSet) -> ctk.CTkFrame:
        card_bg = COLORS["card"]
        card = ctk.CTkFrame(
            parent,
            fg_color=card_bg,
            corner_radius=14,
            border_width=1,
            border_color=COLORS["stroke"],
        )
        card.grid_columnconfigure(1, weight=1)
        first = frame_set.frames[0] if frame_set.frames else None
        image = self._thumb(first, (150, 84))
        image_label = self._image_label(card, image, bg=card_bg)
        image_label.grid(row=0, column=0, rowspan=3, sticky="w", padx=(14, 14), pady=14)
        image_label.bind("<Button-1>", lambda _e, sid=frame_set.id: self.open_set(sid))

        title = tk.Label(
            card,
            text=frame_set.title,
            font=font(16, "bold"),
            bg=card_bg,
            fg=COLORS["text"],
            anchor="w",
            cursor="hand2",
        )
        title.grid(row=0, column=1, sticky="ew", pady=(14, 1))
        title.bind("<Button-1>", lambda _e, sid=frame_set.id: self.open_set(sid))
        subtitle = tk.Label(
            card,
            text=f"Создан {format_ts(frame_set.created_at, '%d.%m.%Y %H:%M')}"
            + (
                f"   •   последний кадр {format_ts(frame_set.frames[-1].captured_at, '%H:%M:%S')}"
                if frame_set.frames
                else ""
            ),
            font=font(10),
            bg=card_bg,
            fg=COLORS["muted"],
            anchor="w",
            cursor="hand2",
        )
        subtitle.grid(row=1, column=1, sticky="ew")
        subtitle.bind("<Button-1>", lambda _e, sid=frame_set.id: self.open_set(sid))

        badges = tk.Frame(card, bg=card_bg)
        badges.grid(row=2, column=1, sticky="w", pady=(5, 14))
        if frame_set.saved_dir:
            if self.library.is_archived(frame_set):
                self._badge(badges, "СОХРАНЁН ОТДЕЛЬНО", COLORS["success_bg"], COLORS["success"]).pack(
                    side="left", padx=(0, 6)
                )
            else:
                self._badge(badges, "ЕСТЬ НЕСОХРАНЁННЫЕ", COLORS["warning_bg"], COLORS["warning"]).pack(
                    side="left", padx=(0, 6)
                )
        if frame_set.id in self.uploading_sets:
            self._badge(badges, "ЗАГРУЗКА…", COLORS["accent_soft"], COLORS["accent"]).pack(
                side="left", padx=(0, 6)
            )
        elif frame_set.has_links:
            self._badge(badges, "ССЫЛКА ГОТОВА", COLORS["success_bg"], COLORS["success"]).pack(
                side="left", padx=(0, 6)
            )
        if self.library.missing_frames(frame_set):
            self._badge(badges, "НЕТ ФАЙЛОВ", COLORS["danger_bg"], COLORS["danger"]).pack(
                side="left", padx=(0, 6)
            )
        if not frame_set.frames:
            self._badge(badges, "ПУСТОЙ", COLORS["danger_bg"], COLORS["danger"]).pack(side="left")

        right = tk.Frame(card, bg=card_bg)
        right.grid(row=0, column=2, rowspan=3, sticky="e", padx=(8, 12), pady=12)
        menu_btn = FlatButton(
            right,
            text="⋮",
            command=lambda sid=frame_set.id, btn=None: self._show_set_menu(sid, menu_btn),
            bg=card_bg,
            fg=COLORS["muted"],
            hover_bg=COLORS["button"],
            hover_fg=COLORS["text"],
            font=font(18, "bold"),
            padx=10,
            pady=2,
        )
        menu_btn.pack(anchor="e")
        FlatButton(
            right,
            text="Открыть  →",
            command=lambda sid=frame_set.id: self.open_set(sid),
            bg=COLORS["button"],
            fg=COLORS["muted"],
            hover_bg=COLORS["button_hover"],
            hover_fg=COLORS["text"],
            font=font(10),
            padx=12,
            pady=5,
        ).pack(anchor="e", pady=(6, 0))
        return card

    def open_set(self, set_id: str) -> None:
        if not self.library.get_set(set_id):
            self._render_home()
            return
        if self.current_set_id != set_id:
            self._detail_set_for_limit = None
        self.current_set_id = set_id
        self._render_detail()
        self._update_stats()

    # ------------------------------------------------------------------ detail

    def _render_detail(self) -> None:
        frame_set = self.library.get_set(self.current_set_id or "")
        if not frame_set:
            self.current_set_id = None
            self._render_home()
            return
        if self.state() in ("withdrawn", "iconic"):
            self._content_dirty = True
            return
        same_set = self._detail_set_for_limit == frame_set.id
        old_fraction = 0.0
        if same_set and self._detail_scroll is not None:
            try:
                old_fraction = self._detail_scroll.scroll_fraction()
            except Exception:
                old_fraction = 0.0
        self._clear_content()
        scroll = self._scroll()
        self._detail_scroll = scroll
        bg = COLORS["bg"]
        uploading = frame_set.id in self.uploading_sets
        missing = self.library.missing_frames(frame_set)

        top = tk.Frame(scroll, bg=bg)
        top.grid(row=0, column=0, sticky="ew", padx=30, pady=(22, 6))
        top.grid_columnconfigure(0, weight=1)
        back = ctk.CTkButton(
            top,
            text="←  Все наборы",
            command=self.go_home,
            height=28,
            width=116,
            fg_color="transparent",
            hover_color=COLORS["button"],
            text_color=COLORS["muted"],
            font=font(11),
            anchor="w",
        )
        back.grid(row=0, column=0, sticky="w")

        title_row = tk.Frame(scroll, bg=bg)
        title_row.grid(row=1, column=0, sticky="ew", padx=30)
        title_row.grid_columnconfigure(0, weight=1)
        title_box = tk.Frame(title_row, bg=bg)
        title_box.grid(row=0, column=0, sticky="w")
        tk.Label(
            title_box,
            text=frame_set.title,
            font=font(27, "bold"),
            bg=bg,
            fg=COLORS["text"],
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            title_box,
            text=f"Создан {format_ts(frame_set.created_at)}",
            font=font(10),
            bg=bg,
            fg=COLORS["muted"],
            anchor="w",
        ).pack(fill="x", pady=(2, 0))
        menu_btn = ctk.CTkButton(
            title_row,
            text="⋮",
            command=lambda: self._show_set_menu(frame_set.id, menu_btn),
            width=38,
            height=34,
            corner_radius=9,
            fg_color=COLORS["button"],
            hover_color=COLORS["button_hover"],
            text_color=COLORS["text"],
            font=font(18, "bold"),
        )
        menu_btn.grid(row=0, column=1, sticky="e", padx=(12, 0))

        actions = tk.Frame(scroll, bg=bg)
        actions.grid(row=2, column=0, sticky="ew", padx=30, pady=(14, 8))
        add_btn = ctk.CTkButton(
            actions,
            text=f"Добавить кадры ({len(self.library.buffer)})",
            command=lambda: self.open_add_dialog(frame_set.id),
            height=34,
            width=158,
            corner_radius=9,
            fg_color=COLORS["button"],
            hover_color=COLORS["button_hover"],
            text_color=COLORS["text"],
            font=font(11, "bold"),
            state="normal" if self.library.buffer and not uploading else "disabled",
        )
        add_btn.pack(side="left")
        self._detail_add_btn = add_btn
        save_btn = ctk.CTkButton(
            actions,
            text="Сохранить набор отдельно",
            command=lambda: self.save_set(frame_set.id),
            height=34,
            width=188,
            corner_radius=9,
            fg_color=COLORS["button"],
            hover_color=COLORS["button_hover"],
            text_color=COLORS["text"],
            font=font(11, "bold"),
            state="normal" if frame_set.frames else "disabled",
        )
        save_btn.pack(side="left", padx=(8, 0))
        link_btn = ctk.CTkButton(
            actions,
            text="Получить ссылку",
            command=lambda: self.get_link(frame_set.id),
            height=34,
            width=148,
            corner_radius=9,
            fg_color=COLORS["primary"],
            hover_color=COLORS["primary_hover"],
            text_color=COLORS["on_primary"],
            font=font(11, "bold"),
            state="disabled" if uploading or not frame_set.frames else "normal",
        )
        link_btn.pack(side="left", padx=(8, 0))
        if frame_set.saved_dir:
            ctk.CTkButton(
                actions,
                text="Папка",
                command=lambda: self.open_set_folder(frame_set.id),
                height=34,
                width=66,
                corner_radius=9,
                fg_color="transparent",
                hover_color=COLORS["button"],
                border_width=1,
                border_color=COLORS["stroke"],
                text_color=COLORS["muted"],
                font=font(10),
            ).pack(side="left", padx=(8, 0))

        info_row = tk.Frame(scroll, bg=bg)
        info_row.grid(row=3, column=0, sticky="ew", padx=30)
        if frame_set.saved_dir:
            saved_path = self.library.saved_dir_path(frame_set)
            saved_label = frame_set.saved_dir
            if saved_path:
                for base in (self.paths.photos_root, self.paths.root):
                    try:
                        saved_label = saved_path.relative_to(base).as_posix()
                        break
                    except ValueError:
                        continue
            self._badge(
                info_row,
                f"СОХРАНЁН: {saved_label}",
                COLORS["success_bg"],
                COLORS["success"],
            ).pack(side="left", padx=(0, 6))
            if self.library.has_unarchived_frames(frame_set):
                self._badge(
                    info_row,
                    "ЕСТЬ НОВЫЕ КАДРЫ — СОХРАНИТЕ ЕЩЁ РАЗ",
                    COLORS["warning_bg"],
                    COLORS["warning"],
                ).pack(side="left", padx=(0, 6))
        if missing:
            self._badge(
                info_row,
                f"НЕ НАЙДЕНО ФАЙЛОВ: {missing}",
                COLORS["danger_bg"],
                COLORS["danger"],
            ).pack(side="left", padx=(0, 6))
        if frame_set.has_links:
            if frame_set.link_mode == "album" and frame_set.album_url:
                text = f"ССЫЛКА: {frame_set.album_url}"
            else:
                text = f"ОТДЕЛЬНЫЕ ССЫЛКИ: {len(frame_set.last_links)}"
            self._badge(
                info_row, text, COLORS["accent_soft"], COLORS["accent"]
            ).pack(side="left", padx=(0, 6))

        hint_row = tk.Frame(scroll, bg=bg)
        hint_row.grid(row=4, column=0, sticky="ew", padx=30, pady=(7, 0))
        tk.Label(
            hint_row,
            text="Добавить фото в набор: перетащите файлы в окно или нажмите Ctrl+V.",
            font=font(9),
            bg=bg,
            fg=COLORS["muted_dark"],
            anchor="w",
        ).pack(side="left")

        if uploading:
            progress = ctk.CTkFrame(
                scroll,
                fg_color=COLORS["card"],
                corner_radius=12,
                border_width=1,
                border_color=COLORS["stroke"],
            )
            progress.grid(row=5, column=0, sticky="ew", padx=30, pady=(12, 0))
            progress.grid_columnconfigure(0, weight=1)
            done, total, text = self.upload_progress.get(
                frame_set.id, (0, max(1, frame_set.count + 1), "Загрузка…")
            )
            self._detail_progress_label = ctk.CTkLabel(
                progress,
                text=text,
                font=font(10),
                text_color=COLORS["muted"],
                anchor="w",
            )
            self._detail_progress_label.grid(row=0, column=0, sticky="w", padx=14, pady=(9, 3))
            self._detail_progress = ctk.CTkProgressBar(
                progress,
                height=6,
                corner_radius=3,
                progress_color=COLORS["accent"],
                fg_color=COLORS["button"],
            )
            self._detail_progress.set(done / total if total else 0)
            self._detail_progress.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 10))

        body_row = 6 if uploading else 5
        if not frame_set.frames:
            card_bg = COLORS["card"]
            empty = ctk.CTkFrame(
                scroll,
                fg_color=card_bg,
                corner_radius=16,
                border_width=1,
                border_color=COLORS["stroke"],
            )
            empty.grid(row=body_row, column=0, sticky="ew", padx=30, pady=(18, 30))
            tk.Label(
                empty,
                text="В наборе не осталось кадров",
                font=font(17, "bold"),
                bg=card_bg,
                fg=COLORS["text"],
            ).pack(pady=(26, 3))
            tk.Label(
                empty,
                text="Перетащите фото в окно или нажмите Ctrl+V, чтобы добавить кадры, либо удалите пустой набор.",
                font=font(11),
                bg=card_bg,
                fg=COLORS["muted"],
            ).pack(pady=(0, 16))
            ctk.CTkButton(
                empty,
                text="Удалить пустой набор",
                command=lambda: self.delete_set(frame_set.id, confirm=True),
                width=190,
                height=36,
                corner_radius=9,
                fg_color=COLORS["danger_bg"],
                hover_color=COLORS["danger_hover"],
                text_color=COLORS["danger"],
                font=font(11, "bold"),
            ).pack(pady=(0, 24))
            return

        grid = tk.Frame(scroll, bg=bg)
        grid.grid(row=body_row, column=0, sticky="ew", padx=24, pady=(16, 24))
        self._detail_grid = grid
        for col in range(DETAIL_COLS):
            grid.grid_columnconfigure(col, weight=1, uniform="detail")

        total_frames = len(frame_set.frames)
        if self._detail_set_for_limit == frame_set.id:
            limit = min(total_frames, max(DETAIL_PAGE_SIZE, self._detail_limit))
        else:
            limit = min(total_frames, DETAIL_PAGE_SIZE)
            self._detail_set_for_limit = frame_set.id
        self._detail_limit = limit
        self._detail_frames_rendered = 0
        self._detail_more_btn = None
        self._detail_more_spacer = None
        self._render_detail_frames_upto(frame_set, limit)
        if same_set and old_fraction > 0.0:
            # Позиция удерживается, пока новое содержимое доезжает до
            # финальных размеров (или до первой ручной прокрутки).
            scroll.scroll_to_fraction(old_fraction)

    def _render_detail_frames_upto(self, frame_set: FrameSet, end_index: int) -> None:
        grid = self._detail_grid
        scroll = self._detail_scroll
        if grid is None or scroll is None:
            return
        total = len(frame_set.frames)
        end_index = min(total, max(0, end_index))
        start = min(self._detail_frames_rendered, end_index)
        if end_index > start:
            for idx in range(start, end_index):
                cell = self._detail_cell(grid, frame_set, frame_set.frames[idx], idx)
                cell.grid(
                    row=idx // DETAIL_COLS,
                    column=idx % DETAIL_COLS,
                    sticky="nsew",
                    padx=6,
                    pady=6,
                )
        self._detail_frames_rendered = end_index
        self._detail_limit = end_index
        rendered = self._detail_frames_rendered
        more_row = (rendered + DETAIL_COLS - 1) // DETAIL_COLS if rendered else 0
        remaining = total - rendered
        btn = self._detail_more_btn
        if remaining > 0:
            if btn is None:
                btn = ctk.CTkButton(
                    scroll,
                    text="",
                    command=self._load_more_detail,
                    height=36,
                    width=220,
                    corner_radius=10,
                    fg_color="transparent",
                    hover_color=COLORS["button"],
                    border_width=1,
                    border_color=COLORS["stroke"],
                    text_color=COLORS["muted"],
                    font=font(11, "bold"),
                )
                self._detail_more_btn = btn
            btn.configure(text=f"Показать ещё ({remaining})")
            btn.grid(row=more_row, column=0, columnspan=DETAIL_COLS, pady=(6, 10))
        else:
            if btn is not None:
                try:
                    btn.destroy()
                except Exception:
                    pass
                self._detail_more_btn = None
            spacer = self._detail_more_spacer
            if spacer is None:
                spacer = tk.Frame(scroll, bg=COLORS["bg"], height=10)
                self._detail_more_spacer = spacer
            spacer.grid(row=more_row, column=0, columnspan=DETAIL_COLS)
        self._detail_more_row = more_row

    def _load_more_detail(self) -> None:
        frame_set = self.library.get_set(self.current_set_id or "")
        if not frame_set:
            return
        target = min(
            len(frame_set.frames),
            self._detail_frames_rendered + DETAIL_PAGE_SIZE,
        )
        self._render_detail_frames_upto(frame_set, target)

    def _detail_cell(self, parent, frame_set: FrameSet, frame: Frame, index: int) -> tk.Frame:
        uploading = frame_set.id in self.uploading_sets
        cell_bg = COLORS["card"]
        cell = tk.Frame(
            parent,
            bg=cell_bg,
            highlightthickness=1,
            highlightbackground=COLORS["stroke"],
            highlightcolor=COLORS["stroke"],
            bd=0,
        )
        thumb = self._thumb(frame, (214, 120))
        image_label = self._image_label(cell, thumb, bg=cell_bg)
        image_label.grid(row=0, column=0, columnspan=2, sticky="n", padx=8, pady=(8, 5))
        image_label.bind(
            "<Button-1>",
            lambda _e: self._open_viewer(frame_set.frames, frame.id, frame_set.name),
        )
        tk.Label(
            cell,
            text=f"Кадр {index + 1}  •  {format_ts(frame.captured_at, '%H:%M:%S')}",
            font=font(10, "bold"),
            bg=cell_bg,
            fg=COLORS["text"],
            anchor="w",
        ).grid(row=1, column=0, sticky="w", padx=10)
        FlatButton(
            cell,
            text="Удалить",
            command=lambda fid=frame.id: self.delete_set_frame(frame_set.id, fid),
            bg=cell_bg,
            fg=COLORS["danger"] if not uploading else COLORS["muted_dark"],
            hover_bg=COLORS["danger_bg"] if not uploading else cell_bg,
            hover_fg=COLORS["danger"],
            font=font(9),
            padx=7,
            pady=3,
            enabled=not uploading,
        ).grid(row=1, column=1, sticky="e", padx=(2, 8))
        tk.Label(
            cell,
            text=format_ts(frame.captured_at, "%d.%m.%Y") + f"  •  {human_size(frame.size_bytes)}",
            font=font(9),
            bg=cell_bg,
            fg=COLORS["muted_dark"],
            anchor="w",
        ).grid(row=2, column=0, columnspan=2, sticky="w", padx=10, pady=(1, 8))
        cell.grid_columnconfigure(0, weight=1)
        if not self.library.frame_path(frame).exists():
            tk.Label(
                cell,
                text="Файл не найден на диске",
                font=font(9, "bold"),
                bg=cell_bg,
                fg=COLORS["danger"],
                anchor="w",
            ).grid(row=3, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 8))
        return cell

    def go_home(self) -> None:
        self.current_set_id = None
        self._detail_set_for_limit = None
        self._render_home()
        self._update_stats()

    # ------------------------------------------------------------------ menus

    def _show_set_menu(self, set_id: str, anchor_widget=None) -> None:
        frame_set = self.library.get_set(set_id)
        if not frame_set:
            return
        uploading = set_id in self.uploading_sets
        menu = Menu(
            self,
            tearoff=0,
            bg=COLORS["card"],
            fg=COLORS["text"],
            activebackground=COLORS["accent"],
            activeforeground=COLORS["on_accent"],
            bd=0,
            font=("Segoe UI", 10),
        )
        menu.add_command(
            label="Получить ссылку",
            command=lambda: self.get_link(set_id),
            state="disabled" if uploading or not frame_set.frames else "normal",
        )
        menu.add_command(
            label="Открыть в браузере",
            command=lambda: self.open_in_browser(set_id),
            state="disabled" if not frame_set.has_links else "normal",
        )
        menu.add_separator()
        menu.add_command(
            label="Сохранить набор отдельно",
            command=lambda: self.save_set(set_id),
            state="disabled" if not frame_set.frames else "normal",
        )
        if frame_set.saved_dir:
            menu.add_command(
                label="Открыть папку набора",
                command=lambda: self.open_set_folder(set_id),
            )
        menu.add_separator()
        menu.add_command(
            label="Удалить",
            command=lambda: self.delete_set(set_id, confirm=True),
            state="disabled" if uploading else "normal",
        )
        self._menu = menu
        try:
            if anchor_widget is not None and anchor_widget.winfo_exists():
                x = anchor_widget.winfo_rootx()
                y = anchor_widget.winfo_rooty() + anchor_widget.winfo_height() + 4
                menu.tk_popup(x, y)
            else:
                menu.tk_popup(self.winfo_pointerx(), self.winfo_pointery())
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass

    def open_in_browser(self, set_id: str) -> None:
        frame_set = self.library.get_set(set_id)
        if not frame_set:
            return
        if frame_set.album_url:
            webbrowser.open(frame_set.album_url)
            self.set_status(f"Открываю альбом {provider_label(frame_set.link_provider or '')} в браузере.", "accent")
            return
        if frame_set.last_links:
            webbrowser.open(frame_set.last_links[0])
            self.set_status(
                f"Хостинг вернул отдельные ссылки — открыт первый кадр из {len(frame_set.last_links)}.",
                "accent",
            )
            return
        self.set_status("Ссылки ещё нет. Выберите ⋮ → «Получить ссылку».", "warning")
        messagebox.showinfo(
            "Ссылки ещё нет",
            "Сначала нажмите ⋮ → «Получить ссылку». После загрузки ссылка попадёт в буфер обмена.",
            parent=self,
        )

    def open_set_folder(self, set_id: str) -> None:
        frame_set = self.library.get_set(set_id)
        if not frame_set or not frame_set.saved_dir:
            self.set_status("Набор ещё не сохранён отдельно.", "warning")
            return
        path = self.library.saved_dir_path(frame_set)
        if not path or not path.exists():
            self.set_status("Папка набора не найдена.", "error")
            messagebox.showerror("Папка не найдена", str(path), parent=self)
            return
        try:
            os.startfile(path)  # type: ignore[attr-defined]
        except Exception as exc:
            messagebox.showerror("Не удалось открыть папку", str(exc), parent=self)

    # ------------------------------------------------------------------ actions

    def start_capture(self, *, auto_group: bool = False) -> None:
        self.capture_inflight += 1
        self._capture_seq += 1
        capture_id = self._capture_seq
        self._capture_meta[capture_id] = {"auto_group": bool(auto_group)}
        self.set_status("Делаю скриншот…", "accent")

        def worker() -> None:
            try:
                frame = self.capture_service.capture(self.config)
            except Exception as exc:
                log.exception("Ошибка скриншота")
                self.events.put(("capture_error", str(exc), capture_id))
            else:
                self.events.put(("captured", frame, capture_id))

        threading.Thread(target=worker, name="ShotSetCapture", daemon=True).start()

    def _play_archive_sound(self) -> None:
        play_sound(
            "archive",
            self.paths.assets_dir,
            self.config.sounds_enabled,
            self.config.archive_sound_volume,
            sounds_cache_dir(self.paths.data_dir),
        )

    def group_all(self) -> None:
        if not self.library.buffer:
            self.set_status(
                f"Нечего собирать. Сначала сделайте кадры ({self.config.capture_hotkey}).",
                "warning",
            )
            return
        frame_set = self.library.group_buffer()
        if not frame_set:
            return
        self._play_archive_sound()
        self.buffer_selection.clear()
        self.set_status(f"{frame_set.title} — набор собран.", "success")
        self.open_set(frame_set.id)
        self._maybe_auto_link(frame_set.id)

    def _update_detail_add_btn(self) -> None:
        btn = self._detail_add_btn
        if btn is None:
            return
        uploading = bool(self.current_set_id and self.current_set_id in self.uploading_sets)
        count = len(self.library.buffer)
        try:
            btn.configure(
                text=f"Добавить кадры ({count})",
                state="normal" if count and not uploading else "disabled",
            )
        except Exception:
            pass

    def delete_buffer_frame(self, frame_id: str) -> None:
        deleted = self.library.delete_buffer_frame(frame_id)
        if not deleted:
            return
        self.buffer_selection.discard(frame_id)
        self._drop_thumbs(frame_id)
        self.set_status("Кадр удалён из буфера.", "info")
        if self.current_set_id and self.library.get_set(self.current_set_id):
            self._update_detail_add_btn()
        elif self._content_dirty:
            pass
        else:
            self._refresh_home_buffer_only()
        self._update_stats()

    def delete_set_frame(self, set_id: str, frame_id: str) -> None:
        if set_id in self.uploading_sets:
            self.set_status("Дождитесь завершения загрузки перед изменением набора.", "warning")
            return
        frame_set, remaining = self.library.delete_set_frame(set_id, frame_id)
        if not frame_set:
            return
        self._drop_thumbs(frame_id)
        if remaining == 0:
            answer = messagebox.askyesno(
                "Набор пуст",
                f"В наборе {frame_set.name} больше нет кадров.\n\nУдалить пустой набор?",
                parent=self,
            )
            if answer:
                for f in frame_set.frames:
                    self._drop_thumbs(f.id)
                self.library.delete_set(set_id)
                self.current_set_id = None
                self._detail_set_for_limit = None
                self.set_status("Пустой набор удалён.", "info")
                self._render_home()
                self._update_stats()
                return
        self.set_status(
            f"Кадр удалён. В наборе {remaining} {plural_frames(remaining)}.", "info"
        )
        self._refresh_content()

    def delete_set(self, set_id: str, confirm: bool = True) -> None:
        frame_set = self.library.get_set(set_id)
        if not frame_set:
            return
        if set_id in self.uploading_sets:
            self.set_status("Дождитесь завершения загрузки перед удалением набора.", "warning")
            return
        if confirm:
            extra = (
                "\n\nСохранённая папка набора и все файлы кадров будут удалены с диска."
                if frame_set.saved_dir
                else "\n\nВсе файлы кадров будут удалены с диска."
            )
            if not messagebox.askyesno(
                "Удалить набор?",
                f"Удалить {frame_set.title}?{extra}\nЭто действие необратимо.",
                parent=self,
            ):
                return
        frame_ids = [f.id for f in frame_set.frames]
        self.library.delete_set(set_id)
        for fid in frame_ids:
            self._drop_thumbs(fid)
        self.set_status(f"{frame_set.name} удалён.", "info")
        if self.current_set_id == set_id:
            self.current_set_id = None
            self._detail_set_for_limit = None
            self._render_home()
        else:
            self._refresh_content()
        self._update_stats()

    def save_set(self, set_id: str) -> None:
        frame_set = self.library.get_set(set_id)
        if not frame_set or not frame_set.frames:
            self.set_status("В наборе нет кадров для сохранения.", "warning")
            return
        try:
            frame_set, path, copied = self.library.save_set_separately(set_id)
        except Exception as exc:
            log.exception("Ошибка сохранения набора отдельно")
            self.set_status(f"Не удалось сохранить набор: {exc}", "error")
            messagebox.showerror(
                "Не удалось сохранить набор",
                f"{exc}\n\nПапка: {self.paths.saved_dir}",
                parent=self,
            )
            return
        self._play_archive_sound()
        log.info("Набор сохранён отдельно: %s", path)
        if self.current_set_id == set_id:
            self._render_detail()
        else:
            self._refresh_content()
        self._update_stats()
        suffix = f" Скопировано файлов: {copied}." if copied else ""
        self.set_status(f"Набор сохранён отдельно: {frame_set.saved_dir}.{suffix}", "success")

    def get_link(self, set_id: str, auto: bool = False) -> None:
        frame_set = self.library.get_set(set_id)
        if not frame_set or not frame_set.frames:
            self.set_status("В наборе нет кадров — ссылку получить нельзя.", "warning")
            return
        if set_id in self.uploading_sets:
            self.set_status("Этот набор уже загружается — дождитесь завершения.", "warning")
            return
        if self.config.upload_provider == "imgur" and not self.config.imgur_client_id.strip():
            message = (
                "Для Imgur не задан Client-ID.\n\n"
                "Откройте Настройки → Ссылка на набор и вставьте Client-ID "
                "(получить: api.imgur.com/oauth2/addclient).\n\n"
                "Либо выберите Pixhost или Fastpic — они работают без ключа, доступны из РФ "
                "и создают одну ссылку на набор."
            )
            self.set_status(
                "Imgur не настроен: укажите Client-ID или выберите Pixhost / Fastpic.",
                "warning",
            )
            if not auto:
                messagebox.showwarning("Imgur не настроен", message, parent=self)
            return
        missing = self.library.missing_frames(frame_set)
        if missing:
            self.set_status(
                f"Не хватает файлов кадров: {missing}. Удалите отсутствующие кадры и повторите.",
                "error",
            )
            if not auto:
                messagebox.showerror(
                    "Не хватает файлов",
                    f"У {missing} {plural_frames(missing)} нет файла на диске. "
                    "Удалите эти кадры из набора и попробуйте снова.",
                    parent=self,
                )
            return

        provider = self.config.upload_provider
        client_id = self.config.imgur_client_id
        label = provider_label(provider)
        items = [
            UploadItem(
                path=self.library.frame_path(frame),
                title=f"{frame_set.name} — {i + 1}/{frame_set.count} — "
                f"{format_ts(frame.captured_at, '%d.%m.%Y %H:%M:%S')}",
            )
            for i, frame in enumerate(frame_set.frames)
        ]
        first_time = format_ts(frame_set.frames[0].captured_at, "%d.%m.%Y %H:%M:%S")
        last_time = format_ts(frame_set.frames[-1].captured_at, "%d.%m.%Y %H:%M:%S")
        album_title = (
            f"{frame_set.name} • {frame_set.count} фото "
            f"• {format_ts(frame_set.created_at, '%d.%m.%Y')}"
        )
        album_description = (
            f"Игровой отчёт ShotSet\n{frame_set.name}\n"
            f"Кадров: {frame_set.count}\n{first_time} — {last_time}"
        )
        self.uploading_sets.add(set_id)
        if provider == "pixhost":
            steps = len(items) + 2
        elif provider == "fastpic":
            steps = (len(items) + FASTPIC_MAX_FILES - 1) // FASTPIC_MAX_FILES + 1
        elif provider == "imgbox":
            steps = (len(items) + IMGBOX_CHUNK - 1) // IMGBOX_CHUNK + 2
        else:
            steps = len(items) + 1
        self.upload_progress[set_id] = (0, steps, f"{label}: подготовка…")
        self._upload_snapshots[set_id] = {
            "items": items,
            "album_title": album_title,
            "album_description": album_description,
            "provider": provider,
            "client_id": client_id,
            "auto": auto,
        }
        if self.current_set_id == set_id:
            self._render_detail()
        self.set_status(
            f"Загружаю {frame_set.title} на {label} в фоне — интерфейс остаётся доступным…",
            "accent",
        )

        def progress(done: int, total: int, text: str) -> None:
            self.events.put(("upload_progress", set_id, done, total, text))

        def worker() -> None:
            try:
                result = upload_set(
                    provider=provider,
                    items=items,
                    set_name=frame_set.name,
                    album_title=album_title,
                    album_description=album_description,
                    imgur_client_id=client_id,
                    progress=progress,
                )
            except Exception as exc:
                log.exception("Ошибка загрузки набора")
                self.events.put(("upload_error", set_id, str(exc)))
            else:
                self.events.put(("upload_done", set_id, result))

        threading.Thread(target=worker, name="ShotSetUpload", daemon=True).start()

    def _finish_upload_success(self, set_id: str, result: UploadResult) -> None:
        self.uploading_sets.discard(set_id)
        self.upload_progress.pop(set_id, None)
        self._upload_snapshots.pop(set_id, None)
        frame_set = self.library.update_link_result(
            set_id,
            album_url=result.album_url if result.mode == "album" else None,
            links=result.links,
            link_mode=result.mode,
            provider=result.provider,
        )
        copied = self._copy_to_clipboard(result.clipboard_text)
        provider = provider_label(result.provider)
        if result.mode == "album" and result.album_url:
            photos = len(result.links) or (frame_set.count if frame_set else 1)
            status = (
                f"Готово: ссылка на альбом {provider} "
                f"({photos} фото) "
                + ("скопирована в буфер обмена." if copied else "готова, но скопировать её не удалось.")
            )
        else:
            count = len(result.links)
            status = (
                f"Готово: {provider} вернул отдельные ссылки ({count} шт.) — "
                f"все скопированы по порядку. Альбом не создан."
            )
            if not copied:
                status = (
                    f"{provider} вернул отдельные ссылки ({count} шт.), но скопировать их "
                    "не удалось. Откройте ссылки через меню набора."
                )
        self.set_status(status, "success" if copied else "warning")
        if result.warning:
            log.warning("Загрузка %s: %s", set_id, result.warning)
        if self.current_set_id == set_id and self.library.get_set(set_id):
            self._render_detail()
        else:
            self._refresh_content()
        self._update_stats()
        if frame_set:
            log.info(
                "Ссылка набора %s: %s",
                frame_set.name,
                result.album_url if result.mode == "album" else result.links,
            )

    def _finish_upload_error(self, set_id: str, text: str) -> None:
        snapshot = self._upload_snapshots.pop(set_id, None) or {}
        self.uploading_sets.discard(set_id)
        self.upload_progress.pop(set_id, None)
        first_line = text.splitlines()[0] if text.strip() else "неизвестная ошибка"
        if snapshot.get("auto"):
            log.warning("Автозагрузка набора %s не удалась: %s", set_id, text)
            self.set_status(
                f"Набор собран, но ссылку получить не удалось: {first_line}",
                "error",
            )
        else:
            self.set_status(f"Ошибка загрузки: {first_line}", "error")
        if self.current_set_id == set_id and self.library.get_set(set_id):
            self._render_detail()
        else:
            self._refresh_content()
        if not snapshot.get("auto"):
            messagebox.showerror("Не удалось загрузить набор", text, parent=self)

    def _copy_to_clipboard(self, text: str) -> bool:
        if not text:
            return False
        try:
            if copy_text_windows(text):
                return True
        except Exception:
            log.exception("Ошибка Win32-буфера обмена")
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.update_idletasks()
            return True
        except Exception:
            log.exception("Ошибка буфера обмена Tk")
            return False

    # ------------------------------------------------------------------ templates

    def _template_position(self, index: int) -> tuple[int, int]:
        """Позиция шаблона (1-based) и размер списка внутри выбранной категории."""
        store = self.templates_store
        indices = store.filtered_indices()
        if index in indices:
            return indices.index(index) + 1, len(indices)
        count = len(store.templates)
        return (index + 1 if 0 <= index < count else 0), count

    def _template_refresh_view(self, rebuild: bool = False) -> None:
        self._update_tab_info()
        view = self._templates_view
        if view is None:
            return
        try:
            if not view.winfo_exists():
                return
            if rebuild:
                view.refresh_list()
            else:
                view.highlight_active()
                view.refresh_timer_status()
        except Exception:
            log.debug("Не удалось обновить вкладку шаблонов", exc_info=True)

    def _template_overlay(
        self, text: str, kind: str = "info", duration_ms: int = 1700
    ) -> None:
        overlay = getattr(self, "_overlay", None)
        if overlay is None:
            return
        try:
            overlay.show(text, duration_ms=duration_ms, kind=kind)
        except Exception:
            log.debug("Не удалось показать оверлей", exc_info=True)

    def _template_play_switch_sound(self) -> None:
        try:
            play_sound(
                "capture",
                self.paths.assets_dir,
                self.config.sounds_enabled and self.templates_store.settings.switch_sound,
                55,
                sounds_cache_dir(self.paths.data_dir),
            )
        except Exception:
            log.debug("Не удалось воспроизвести звук переключения", exc_info=True)

    def _template_play_timer_sound(self) -> None:
        try:
            play_sound(
                "archive",
                self.paths.assets_dir,
                self.config.sounds_enabled,
                self.config.archive_sound_volume,
                sounds_cache_dir(self.paths.data_dir),
            )
        except Exception:
            log.debug("Не удалось воспроизвести звук таймера", exc_info=True)

    def _template_notify_switch(self, tpl: TextTemplate, index: int) -> None:
        pos, total = self._template_position(index)
        self._template_overlay(
            f"[{pos}/{total}] {tpl.title}", kind="info", duration_ms=1700
        )
        if self.templates_store.settings.switch_sound:
            self._template_play_switch_sound()

    def _template_hotkey_step(self, delta: int) -> None:
        store = self.templates_store
        if not store.templates:
            self.set_status(
                "Нет шаблонов. Добавьте шаблон на вкладке «Текстовые шаблоны / Бинды».",
                "warning",
            )
            self._template_overlay("Шаблонов пока нет", kind="warning")
            return
        indices = store.filtered_indices()
        result = store.step_active(delta, indices=indices)
        if result is None:
            return
        index, tpl = result
        self._template_refresh_view()
        self._template_notify_switch(tpl, index)
        pos, total = self._template_position(index)
        category = store.active_category
        prefix = f"Категория «{category}» — " if category else ""
        self.set_status(
            f"{prefix}активный шаблон [{pos}/{total}]: {tpl.title}", "info"
        )

    def _template_hotkey_category(self, delta: int = 1) -> None:
        """Переключить выбранную категорию по кругу и обновить список/оверлей."""
        store = self.templates_store
        view = self._templates_view
        if view is not None:
            try:
                if view.winfo_exists():
                    view._save_category_timer()
            except Exception:
                pass
        if not store.templates:
            self.set_status(
                "Нет шаблонов. Добавьте шаблон на вкладке «Текстовые шаблоны / Бинды».",
                "warning",
            )
            self._template_overlay("Шаблонов пока нет", kind="warning")
            return
        result = store.cycle_category(delta)
        if result is None:
            self.set_status(
                "Категорий пока нет — все шаблоны без категории. Укажите категорию в редакторе.",
                "info",
            )
            self._template_overlay("Категорий пока нет", kind="info")
            return
        category, _indices = result
        self._template_refresh_view(rebuild=True)
        category_label = category or "Все категории"
        active = store.active_template()
        if active is not None:
            idx = store.index_of(active.id)
            pos, total = self._template_position(idx)
            self._template_overlay(
                f"Категория: {category_label}  •  [{pos}/{total}] {active.title}",
                kind="info",
                duration_ms=1700,
            )
            self.set_status(
                f"Категория: {category_label} [{pos}/{total}] {active.title}.", "info"
            )
        else:
            self._template_overlay(f"Категория: {category_label}", kind="info")
            self.set_status(f"Категория: {category_label}.", "info")
        self._template_play_switch_sound()

    def _template_hotkey_use(self) -> None:
        store = self.templates_store
        tpl = store.active_template()
        if tpl is None:
            self.set_status(
                "Нет шаблонов. Добавьте шаблон на вкладке «Текстовые шаблоны / Бинды».",
                "warning",
            )
            self._template_overlay("Шаблонов пока нет", kind="warning")
            return
        index = store.index_of(tpl.id)
        self._template_apply(tpl, index=index, auto_advance=True)

    def _template_hotkey_timer_stop(self) -> None:
        """Сбросить активный таймер по глобальной клавише «Убрать таймер».

        Таймер именно отменяется (снимаются задача истечения и обратный
        отсчёт), а не просто прячется плашка: уведомление о конце не придёт.
        """
        if not self._template_timer_scheduled():
            self.set_status("Активного таймера нет.", "info")
            return
        category = self._template_timer_current_category()
        if self._template_timer_deadline is not None:
            title = self._template_timer_title
        else:
            title = self._template_timer_pending_title
        self._cancel_template_timer()
        if category:
            text = f"Таймер категории «{category}» убран"
        elif title:
            text = f"Таймер убран: {title}"
        else:
            text = "Таймер убран"
        self._template_overlay(f"⏹ {text}", kind="info", duration_ms=1500)
        self.set_status(text + ".", "success")

    def _template_hotkey_item(self, template_id: str) -> None:
        store = self.templates_store
        index = store.index_of(template_id)
        if index < 0:
            return
        tpl = store.templates[index]
        old_index = store.active_index
        old_category = store.active_category
        # Если выбрана конкретная категория, а личная клавиша принадлежит шаблону
        # из другой категории, переключаем фильтр на категорию этого шаблона.
        if old_category and (tpl.group or "").strip() != old_category:
            store.set_category((tpl.group or "").strip())
        if index != store.active_index:
            store.set_active(index)
        category_changed = store.active_category != old_category
        active_changed = index != old_index
        self._template_refresh_view(rebuild=category_changed)
        if active_changed and store.settings.switch_sound:
            self._template_play_switch_sound()
        self._template_apply(tpl, index=index, auto_advance=False)

    def _template_apply(
        self, tpl: TextTemplate, *, index: int, auto_advance: bool
    ) -> None:
        store = self.templates_store
        settings = store.settings
        text = tpl.text or ""
        if not text.strip():
            self.set_status(f"Шаблон «{tpl.title}» пуст — нечего вставлять.", "warning")
            return
        if not self._copy_to_clipboard(text):
            self.set_status(
                f"Не удалось скопировать шаблон «{tpl.title}» в буфер обмена.", "error"
            )
            self._template_overlay("Не удалось скопировать текст", kind="error")
            return
        paste = settings.paste_mode == "paste"
        if paste:
            self._schedule_ctrl_v()
        else:
            self._cancel_pending_paste()
        category = (tpl.group or "").strip()
        category_minutes = (
            store.category_timer_minutes(category) if category else None
        )
        if category_minutes is not None:
            # Таймер категории стартует только с выбранного шаблона-стартера
            # и не перезапускается, пока идёт (или ожидает отложенный старт).
            # Шаблон другой категории заменяет его своим таймером.
            scheduled_same = (
                self._template_timer_scheduled()
                and self._template_timer_current_category() == category
            )
            trigger_id = store.category_timer_trigger_id(category)
            delay = settings.timer_delay_seconds
            if scheduled_same:
                pass
            elif trigger_id and tpl.id == trigger_id:
                self._begin_template_timer(
                    category_minutes,
                    category,
                    category=category,
                    delay_seconds=delay,
                )
            elif self._template_timer_scheduled():
                self._cancel_template_timer()
        elif settings.timer_enabled:
            self._begin_template_timer(
                settings.timer_minutes,
                tpl.title,
                delay_seconds=settings.timer_delay_seconds,
            )
        else:
            self._cancel_template_timer()
        auto_note = self._schedule_template_auto(tpl, paste=paste)
        count = len(store.templates)
        pos, total = self._template_position(index)
        current_label = f"[{pos}/{total}] {tpl.title}"
        action = "вставлен (Ctrl+V)" if paste else "скопирован в буфер"
        if auto_advance and settings.auto_advance and count > 0:
            indices = store.filtered_indices()
            if index not in indices:
                indices = None
            result = store.step_active(1, indices=indices)
            if result is not None:
                next_index, next_tpl = result
                self._template_refresh_view()
                next_pos, next_total = self._template_position(next_index)
                next_label = f"[{next_pos}/{next_total}] {next_tpl.title}"
                self._template_overlay(
                    next_label,
                    kind="success",
                    duration_ms=1700,
                )
                if next_index != index and settings.switch_sound:
                    self._template_play_switch_sound()
                self.set_status(
                    f"Шаблон {current_label} {action}.{auto_note} "
                    f"Следующий: {next_label}.",
                    "success",
                )
                return
        self._template_overlay(current_label, kind="success", duration_ms=1600)
        self.set_status(f"Шаблон {current_label} {action}.{auto_note}", "success")

    # ------------------------------------------------------------------ template auto actions

    def _cancel_template_auto(self) -> None:
        job = self._template_auto_job
        self._template_auto_job = None
        if job is not None:
            try:
                self.after_cancel(job)
            except Exception:
                pass
        self._template_auto_deadline = None
        self._template_auto_title = ""
        self._template_auto_template_id = ""
        self._template_auto_capture = False
        self._template_auto_group = False

    def _schedule_template_auto(self, tpl: TextTemplate, *, paste: bool = False) -> str:
        """Запланировать автоскриншот и/или сборку набора после шаблона."""
        # Любое новое применение шаблона отменяет прежнее отложенное действие:
        # скриншот должен снимать результат последнего применённого шаблона.
        self._cancel_template_auto()
        auto_capture = bool(getattr(tpl, "auto_capture", False))
        auto_group = bool(getattr(tpl, "auto_group", False))
        if not auto_capture and not auto_group:
            return ""
        delay = 0
        if auto_capture:
            try:
                delay = max(
                    0,
                    min(600, int(getattr(tpl, "auto_capture_delay_seconds", 3))),
                )
            except (TypeError, ValueError):
                delay = 3
        delay_ms = max(0, delay * 1000)
        if auto_capture and delay_ms == 0 and paste:
            # В режиме вставки Ctrl+V отправляется через ~70 мс; при нулевой
            # задержке даём ему успеть сработать до скриншота.
            delay_ms = 120
        self._template_auto_deadline = time.monotonic() + delay_ms / 1000.0
        self._template_auto_title = tpl.title
        self._template_auto_template_id = tpl.id
        self._template_auto_capture = auto_capture
        self._template_auto_group = auto_group
        try:
            self._template_auto_job = self.after(
                delay_ms, self._on_template_auto_due
            )
        except Exception:
            log.exception("Не удалось запланировать действие после шаблона")
            self._cancel_template_auto()
            return ""
        if auto_capture:
            when = f"через {delay} с" if delay > 0 else "сразу"
            if auto_group:
                return f" Автоскриншот {when}, затем сборка набора."
            return f" Автоскриншот {when}."
        return " После применения набор будет собран."

    def _on_template_auto_due(self) -> None:
        self._template_auto_job = None
        capture = self._template_auto_capture
        group = self._template_auto_group
        self._template_auto_deadline = None
        self._template_auto_title = ""
        self._template_auto_template_id = ""
        self._template_auto_capture = False
        self._template_auto_group = False
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        if capture:
            self._template_overlay("📸 Автоскриншот", kind="info", duration_ms=1300)
            self.start_capture(auto_group=group)
        elif group:
            self.group_all()

    def _schedule_ctrl_v(self, delay_ms: int = 70) -> None:
        self._cancel_pending_paste()

        def fire() -> None:
            self._template_paste_job = None
            try:
                if not self.winfo_exists():
                    return
                if not send_ctrl_v():
                    log.warning("SendInput не отправил Ctrl+V для шаблона")
                    self.set_status(
                        "Текст в буфере, но эмуляция Ctrl+V не сработала — вставьте вручную.",
                        "warning",
                    )
            except Exception:
                log.exception("Ошибка эмуляции Ctrl+V")
                self.set_status(
                    "Текст в буфере, но эмуляция Ctrl+V не сработала — вставьте вручную.",
                    "warning",
                )

        try:
            self._template_paste_job = self.after(max(10, int(delay_ms)), fire)
        except Exception:
            log.exception("Не удалось запланировать Ctrl+V")
            self._template_paste_job = None

    def _cancel_pending_paste(self) -> None:
        job = self._template_paste_job
        self._template_paste_job = None
        if job is not None:
            try:
                self.after_cancel(job)
            except Exception:
                pass

    # ------------------------------------------------------------------ template timer

    def _template_timer_state(self) -> tuple[float, str] | None:
        deadline = self._template_timer_deadline
        if deadline is None:
            return None
        remaining = max(0.0, deadline - time.monotonic())
        return remaining, self._template_timer_title

    def _template_timer_pending_state(self) -> tuple[float, str] | None:
        """Оставшееся время до старта отложенного таймера и его название."""
        deadline = self._template_timer_pending_deadline
        if deadline is None:
            return None
        remaining = max(0.0, deadline - time.monotonic())
        return remaining, self._template_timer_pending_title

    def _template_timer_scheduled(self) -> bool:
        return (
            self._template_timer_deadline is not None
            or self._template_timer_pending_deadline is not None
        )

    def _template_timer_current_category(self) -> str:
        if self._template_timer_deadline is not None:
            return self._template_timer_category
        if self._template_timer_pending_deadline is not None:
            return self._template_timer_pending_category
        return ""

    @staticmethod
    def _format_countdown(remaining: float) -> str:
        total = int(max(0.0, remaining) + 0.999)
        minutes, seconds = divmod(total, 60)
        return f"{minutes:02d}:{seconds:02d}"

    @staticmethod
    def _timer_kind(remaining: float) -> str:
        if remaining <= 10:
            return "error"
        if remaining <= 60:
            return "warning"
        return "info"

    def _timer_display_text(self, remaining: float) -> str:
        clock = self._format_countdown(remaining)
        label = self._template_timer_title
        return f"⏳ {label} — {clock}" if label else f"⏳ {clock}"

    def _refresh_timer_display(self) -> None:
        """Обновить постоянную плашку поверх окон и отсчёт в футере."""
        state = self._template_timer_state()
        pending = (
            self._template_timer_pending_state() if state is None else None
        )
        footer = getattr(self, "timer_footer_label", None)
        overlay = getattr(self, "_timer_overlay", None)
        if state is None and pending is None:
            if overlay is not None:
                try:
                    overlay.hide()
                except Exception:
                    pass
            if footer is not None:
                try:
                    footer.configure(text="")
                except Exception:
                    pass
            return
        if pending is not None:
            # Пока идёт задержка, постоянная плашка ещё не показывается:
            # она не должна мешать вставить текст. Отсчёт виден в футере.
            if overlay is not None:
                try:
                    overlay.hide()
                except Exception:
                    pass
            if footer is not None:
                try:
                    remaining, label = pending
                    clock = self._format_countdown(remaining)
                    short = label if len(label) <= 22 else label[:21] + "…"
                    footer_text = (
                        f"⏳ Старт через {clock} — {short}"
                        if short
                        else f"⏳ Старт через {clock}"
                    )
                    footer.configure(text=footer_text, text_color=COLORS["muted"])
                except Exception:
                    pass
            return
        remaining, label = state
        text = self._timer_display_text(remaining)
        kind = self._timer_kind(remaining)
        if overlay is not None:
            try:
                overlay.update(text, kind=kind)
            except Exception:
                log.debug("Не удалось обновить таймер-оверлей", exc_info=True)
        if footer is not None:
            try:
                clock = self._format_countdown(remaining)
                short = label if len(label) <= 22 else label[:21] + "…"
                footer_text = f"⏳ {clock} — {short}" if short else f"⏳ {clock}"
                color = {
                    "info": COLORS["warning"],
                    "warning": COLORS["warning"],
                    "error": COLORS["danger"],
                }.get(kind, COLORS["warning"])
                footer.configure(text=footer_text, text_color=color)
            except Exception:
                pass

    def _schedule_timer_tick(self) -> None:
        job = self._template_timer_tick_job
        self._template_timer_tick_job = None
        if job is not None:
            try:
                self.after_cancel(job)
            except Exception:
                pass
        try:
            self._template_timer_tick_job = self.after(
                500, self._on_template_timer_tick
            )
        except Exception:
            self._template_timer_tick_job = None

    def _on_template_timer_tick(self) -> None:
        self._template_timer_tick_job = None
        deadline = self._template_timer_deadline
        pending_deadline = self._template_timer_pending_deadline
        if deadline is None and pending_deadline is None:
            return
        active_deadline = deadline if deadline is not None else pending_deadline
        remaining = max(0.0, float(active_deadline) - time.monotonic())
        self._refresh_timer_display()
        view = self._templates_view
        if view is not None:
            try:
                if view.winfo_exists():
                    view.refresh_timer_status()
            except Exception:
                pass
        if remaining > 0:
            self._schedule_timer_tick()

    def _begin_template_timer(
        self,
        minutes: int,
        title: str,
        *,
        category: str = "",
        delay_seconds: int = 0,
    ) -> None:
        """Запустить таймер сразу или отложенно (задержка в секундах)."""
        try:
            delay = max(0, min(600, int(delay_seconds)))
        except (TypeError, ValueError):
            delay = 0
        if delay <= 0:
            self._start_template_timer(minutes, title, category=category)
            return
        self._cancel_template_timer(refresh=False)
        try:
            minutes = max(1, min(1440, int(minutes)))
        except (TypeError, ValueError):
            minutes = 10
        self._template_timer_pending_deadline = time.monotonic() + delay
        self._template_timer_pending_minutes = minutes
        self._template_timer_pending_title = title
        self._template_timer_pending_category = (category or "").strip()
        try:
            self._template_timer_pending_job = self.after(
                delay * 1000, self._on_template_timer_start_due
            )
        except Exception:
            log.exception("Не удалось запланировать отложенный старт таймера")
            self._template_timer_pending_job = None
            self._template_timer_pending_deadline = None
            self._template_timer_pending_minutes = None
            self._template_timer_pending_title = ""
            self._template_timer_pending_category = ""
        self._schedule_timer_tick()
        self._refresh_timer_display()
        self._template_refresh_view()

    def _on_template_timer_start_due(self) -> None:
        job = self._template_timer_pending_job
        self._template_timer_pending_job = None
        if job is not None:
            try:
                self.after_cancel(job)
            except Exception:
                pass
        if self._template_timer_pending_deadline is None:
            return
        minutes = self._template_timer_pending_minutes or 10
        title = self._template_timer_pending_title
        category = self._template_timer_pending_category
        self._template_timer_pending_deadline = None
        self._template_timer_pending_minutes = None
        self._template_timer_pending_title = ""
        self._template_timer_pending_category = ""
        self._start_template_timer(minutes, title, category=category)

    def _start_template_timer(
        self, minutes: int, title: str, *, category: str = ""
    ) -> None:
        self._cancel_template_timer(refresh=False)
        try:
            minutes = max(1, min(1440, int(minutes)))
        except (TypeError, ValueError):
            minutes = 10
        self._template_timer_deadline = time.monotonic() + minutes * 60.0
        self._template_timer_title = title
        self._template_timer_category = (category or "").strip()
        try:
            self._template_timer_job = self.after(
                minutes * 60 * 1000, self._on_template_timer_expired
            )
        except Exception:
            log.exception("Не удалось запустить таймер шаблона")
            self._template_timer_job = None
            self._template_timer_deadline = None
            self._template_timer_title = ""
            self._template_timer_category = ""
        self._schedule_timer_tick()
        self._refresh_timer_display()
        self._template_refresh_view()

    def _cancel_template_timer(self, *, refresh: bool = True) -> None:
        for attr in (
            "_template_timer_job",
            "_template_timer_tick_job",
            "_template_timer_pending_job",
        ):
            job = getattr(self, attr, None)
            setattr(self, attr, None)
            if job is not None:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass
        self._template_timer_deadline = None
        self._template_timer_title = ""
        self._template_timer_category = ""
        self._template_timer_pending_deadline = None
        self._template_timer_pending_minutes = None
        self._template_timer_pending_title = ""
        self._template_timer_pending_category = ""
        self._refresh_timer_display()
        if refresh:
            self._template_refresh_view()

    def _on_template_timer_expired(self) -> None:
        self._template_timer_job = None
        tick = self._template_timer_tick_job
        self._template_timer_tick_job = None
        if tick is not None:
            try:
                self.after_cancel(tick)
            except Exception:
                pass
        pending_job = self._template_timer_pending_job
        self._template_timer_pending_job = None
        if pending_job is not None:
            try:
                self.after_cancel(pending_job)
            except Exception:
                pass
        title = self._template_timer_title
        category = self._template_timer_category
        self._template_timer_deadline = None
        self._template_timer_title = ""
        self._template_timer_category = ""
        self._template_timer_pending_deadline = None
        self._template_timer_pending_minutes = None
        self._template_timer_pending_title = ""
        self._template_timer_pending_category = ""
        self._refresh_timer_display()
        self._template_refresh_view()
        if category and title:
            text = f"Таймер категории «{title}» истёк"
        elif title:
            text = f"Таймер истёк: {title}"
        else:
            text = "Таймер истёк"
        self._template_overlay(f"⏰ {text}", kind="warning", duration_ms=2300)
        self._template_play_timer_sound()
        self.set_status(text + ".", "warning")

    def _set_template_recording(self, active: bool) -> None:
        active = bool(active)
        if active == self._template_recording:
            return
        self._template_recording = active
        if active:
            self._stop_hotkeys()
        else:
            self._resume_hotkeys()

    # ------------------------------------------------------------------ dialogs

    def open_settings(self) -> None:
        if self._settings_window is not None:
            try:
                if self._settings_window.winfo_exists():
                    self._settings_window.lift()
                    self._settings_window.focus_force()
                    return
            except Exception:
                pass
        from .dialogs import SettingsWindow

        # Пока открыты настройки, глобальные хоткеи приостановлены: иначе
        # запись нового сочетания, совпавшего с текущим, срабатывала бы в фоне.
        self._stop_hotkeys()
        try:
            self._settings_window = SettingsWindow(self, self.config)
        except Exception:
            self._start_hotkeys()
            raise

    def _apply_settings(self, cfg: AppConfig) -> bool:
        try:
            photos_root = resolve_photos_root(self.paths.root, cfg.photos_dir)
            prepared = with_photos_root(self.paths, photos_root)
            ensure_photos_ready(prepared)
        except OSError as exc:
            log.exception("Не удалось использовать папку для фото: %s", cfg.photos_dir)
            self.set_status(f"Папка для фото недоступна: {exc}", "error")
            messagebox.showerror(
                "Папка для фото недоступна",
                f"Не удалось создать папки для снимков и архивов:\n\n"
                f"{cfg.photos_dir or self.paths.root}\n\n{exc}\n\n"
                "Выберите другую папку или оставьте хранение рядом с программой.",
                parent=self,
            )
            return False
        cfg.photos_dir = "" if photos_root == self.paths.root.resolve() else str(photos_root)
        try:
            save_config(self.paths.config_file, cfg)
        except Exception as exc:
            messagebox.showerror("Не удалось сохранить настройки", str(exc), parent=self)
            return False
        theme_changed = cfg.theme != self.config.theme
        self.config = cfg
        self.paths = prepared
        self.library.paths = prepared
        self.thumbs.paths = prepared
        self.capture_service.paths = prepared
        if theme_changed:
            self._apply_theme()
        self._update_hotkey_labels()
        self._start_hotkeys()
        self.set_status(
            f"Настройки сохранены. Фото: {prepared.photos_root}. "
            f"Провайдер: {provider_label(cfg.upload_provider)}.",
            "success",
        )
        self._refresh_content()
        return True

    def _apply_theme(self) -> None:
        apply_theme(self.config.theme)
        ctk.set_appearance_mode(theme_mode(self.config.theme))
        try:
            self.configure(fg_color=COLORS["bg"])
        except Exception:
            pass
        self._ctk_thumbs.clear()
        self._content_images.clear()
        self._buffer_vars.clear()
        self._buffer_cards.clear()
        self._buffer_checks.clear()
        self._buffer_group_btn = None
        self._buffer_select_all_btn = None
        self._detail_progress = None
        self._detail_progress_label = None
        self._sidebar_icon_img = None
        self._home_scroll = None
        self._home_buffer_card = None
        self._home_buffer_grid = None
        self._home_buffer_count_label = None
        self._home_buffer_rendered = 0
        self._home_buffer_pill_num = None
        self._home_sets_pill_num = None
        self._home_sets_more_btn = None
        self._home_sets_end_spacer = None
        self._home_sets_rendered = 0
        self._home_sets_next_row = 0
        self._detail_scroll = None
        self._detail_grid = None
        self._detail_add_btn = None
        self._detail_more_btn = None
        self._detail_more_spacer = None
        self._detail_frames_rendered = 0
        self._detail_more_row = 0
        old_view = self._templates_view
        self._templates_view = None
        if old_view is not None:
            try:
                old_view.destroy()
            except Exception:
                pass
        self._tab_buttons = {}
        self._templates_count_label = None
        self._tabbar = None
        old_overlay = getattr(self, "_overlay", None)
        if old_overlay is not None:
            try:
                old_overlay.destroy()
            except Exception:
                pass
        old_timer_overlay = getattr(self, "_timer_overlay", None)
        if old_timer_overlay is not None:
            try:
                old_timer_overlay.destroy()
            except Exception:
                pass
        self._overlay = OverlayNotifier(self)
        self._timer_overlay = CountdownOverlay(self)
        self.sidebar.destroy()
        self.main.destroy()
        self._build_shell()
        self._build_sidebar()
        self._build_footer()
        self._update_hotkey_hint(self._hotkey_parse_error)
        self._refresh_timer_display()

    def open_add_dialog(self, set_id: str) -> None:
        if set_id in self.uploading_sets:
            self.set_status("Дождитесь завершения загрузки.", "warning")
            return
        if not self.library.buffer:
            self.set_status("В буфере нет несгруппированных кадров.", "warning")
            return
        if self._add_dialog is not None:
            try:
                if self._add_dialog.winfo_exists():
                    self._add_dialog.lift()
                    return
            except Exception:
                pass
        from .dialogs import AddFramesDialog

        self._add_dialog = AddFramesDialog(self, set_id)

    def add_selected_to_set(self, set_id: str, frame_ids: list[str]) -> int:
        added = self.library.add_frames_to_set(set_id, frame_ids)
        if added:
            self.set_status(f"В набор добавлено {added} {plural_frames(added)}.", "success")
            self._refresh_content()
        return added

    # ------------------------------------------------------------------ drag & drop / clipboard photos

    def _install_file_drop(self) -> None:
        if sys.platform != "win32" or self._drop_target is not None:
            return
        try:
            hwnd = self._root_hwnd()
            target = FileDropTarget(hwnd, self._on_files_dropped)
            if target.install():
                self._drop_target = target
                log.info("Drag & drop фото включён (hwnd=%s)", hwnd)
            else:
                log.warning(
                    "Drag & drop фото недоступен: %s",
                    target.error or "неизвестная ошибка",
                )
        except Exception:
            log.exception("Не удалось включить drag & drop фото")

    def _remove_file_drop(self) -> None:
        target = self._drop_target
        self._drop_target = None
        if target is None:
            return
        try:
            target.uninstall()
        except Exception:
            log.debug("Не удалось отключить drag & drop", exc_info=True)

    def _on_files_dropped(self, paths: list[str]) -> None:
        # Вызывается из оконной процедуры: только ставим задачу в очередь,
        # чтобы не перестраивать интерфейс внутри обработки сообщения Windows.
        if self._closing:
            return
        try:
            self.events.put(("photos_dropped", list(paths)))
        except Exception:
            log.debug("Не удалось поставить drag & drop в очередь", exc_info=True)

    @staticmethod
    def _is_text_input_widget(widget) -> bool:
        if widget is None:
            return False
        try:
            cls = str(widget.winfo_class())
        except Exception:
            return False
        return cls in {
            "Entry",
            "TEntry",
            "Text",
            "Spinbox",
            "TSpinbox",
            "TCombobox",
            "Listbox",
        }

    def _on_control_key(self, event):
        try:
            keycode = int(getattr(event, "keycode", 0) or 0)
            keysym = str(getattr(event, "keysym", "") or "").lower()
        except Exception:
            return None
        # VK_V = 0x56 не зависит от раскладки (Ctrl+V работает и в русской).
        if keycode != 0x56 and keysym not in ("v", "cyrillic_em", "cyrillic_ve", "м"):
            return None
        return self._on_paste_shortcut(event)

    def _on_paste_shortcut(self, event=None):
        if (
            self._closing
            or self._active_tab != "screenshots"
            or self._has_open_dialog()
        ):
            return None
        widget = event.widget if event is not None else self.focus_get()
        if self._is_text_input_widget(widget):
            return None
        frame_set = self.library.get_set(self.current_set_id or "")
        if not frame_set:
            self.set_status(
                "Откройте нужный набор, затем перетащите фото или нажмите Ctrl+V.",
                "warning",
            )
            return "break" if event is not None else None
        if frame_set.id in self.uploading_sets:
            self.set_status("Дождитесь завершения загрузки набора.", "warning")
            return "break" if event is not None else None
        if self._import_busy:
            self.set_status("Фото уже добавляются, подождите…", "warning")
            return "break" if event is not None else None
        files, images = read_clipboard_photos()
        if not files and not images:
            self.set_status(
                "В буфере обмена нет фото или файлов изображений.", "warning"
            )
        else:
            self._import_photos(files=files, images=images, source="paste")
        return "break" if event is not None else None

    def _import_photos(
        self,
        *,
        files: Sequence[str | Path] = (),
        images: Sequence[Image.Image] = (),
        source: str = "drop",
    ) -> int:
        if self._closing or self._active_tab != "screenshots" or self._has_open_dialog():
            return 0
        frame_set = self.library.get_set(self.current_set_id or "")
        if not frame_set:
            self.set_status(
                "Откройте нужный набор, затем перетащите фото или нажмите Ctrl+V.",
                "warning",
            )
            return 0
        if frame_set.id in self.uploading_sets:
            self.set_status("Дождитесь завершения загрузки набора.", "warning")
            return 0
        if self._import_busy:
            self.set_status("Фото уже добавляются, подождите…", "warning")
            return 0
        file_list = [str(path) for path in files]
        image_list = list(images)
        total = len(file_list) + len(image_list)
        if not total:
            if source == "paste":
                self.set_status(
                    "В буфере обмена нет фото или файлов изображений.", "warning"
                )
            else:
                self.set_status("Нечего добавить: файлы не переданы.", "warning")
            return 0

        self._import_busy = True
        try:
            self.set_status(f"Добавляю фото в набор ({total})…", "accent")
            try:
                self.update_idletasks()
            except Exception:
                pass
            importer = PhotoImporter(self.paths, self.thumbs, self.config)
            try:
                batch = importer.import_batch(file_list, image_list, source=source)
            except Exception:
                log.exception("Непредвиденная ошибка импорта фото")
                self.set_status("Не удалось добавить фото: непредвиденная ошибка.", "error")
                return 0
            if not batch.frames:
                self._report_skipped_photos(batch.skipped)
                return 0
            try:
                added, had_links = self.library.add_imported_frames(
                    frame_set.id, batch.frames
                )
            except Exception:
                log.exception("Не удалось сохранить добавленные фото в наборе")
                importer.discard(batch.frames)
                self.set_status(
                    "Не удалось сохранить набор (library.json) — фото не добавлены.",
                    "error",
                )
                return 0
            added_ids = {f.id for f in added}
            leftovers = [f for f in batch.frames if f.id not in added_ids]
            if leftovers:
                importer.discard(leftovers)
            if not added:
                self.set_status("Фото не добавлены.", "warning")
                return 0
            self._after_photos_added(frame_set.id, added, batch.skipped, had_links)
            return len(added)
        finally:
            self._import_busy = False

    def _report_skipped_photos(self, skipped) -> None:
        if not skipped:
            self.set_status("Фото не добавлены.", "warning")
            return
        first = skipped[0]
        extra = f" (и ещё {len(skipped) - 1})" if len(skipped) > 1 else ""
        self.set_status(
            f"Фото не добавлены: {first.name} — {first.reason}{extra}.",
            "warning",
        )

    def _after_photos_added(self, set_id: str, added: list[Frame], skipped, had_links: bool) -> None:
        frame_set = self.library.get_set(set_id)
        for frame in added:
            self._drop_thumbs(frame.id)
        reveal = bool(
            frame_set is not None
            and self.current_set_id == set_id
            and frame_set.count <= IMPORT_REVEAL_LIMIT
        )
        if reveal and frame_set is not None:
            self._detail_limit = frame_set.count
        self._refresh_content()
        count = len(added)
        name = frame_set.name if frame_set is not None else "набор"
        text = f"В набор «{name}» добавлено {count} {plural_frames(count)}."
        if skipped:
            first = skipped[0]
            extra = f" и ещё {len(skipped) - 1}" if len(skipped) > 1 else ""
            text += f" Пропущено {len(skipped)}: {first.name} — {first.reason}{extra}."
        if had_links:
            text += " Старая ссылка сброшена — получите новую."
        kind = "warning" if (skipped or had_links) else "success"
        self.set_status(text, kind)
        if reveal:
            try:
                self.after_idle(self._scroll_detail_to_end)
            except Exception:
                pass

    def _scroll_detail_to_end(self) -> None:
        scroll = self._detail_scroll
        if scroll is None or self._closing:
            return
        try:
            if scroll.winfo_exists() and self.current_set_id is not None:
                scroll.scroll_to_fraction(1.0)
        except Exception:
            log.debug("Не удалось прокрутить набор к добавленным кадрам", exc_info=True)

    def _open_viewer(self, frames: list[Frame], frame_id: str, title: str) -> None:
        if not frames:
            return
        try:
            index = next(i for i, f in enumerate(frames) if f.id == frame_id)
        except StopIteration:
            index = 0
        if self._viewer is not None:
            try:
                if self._viewer.winfo_exists():
                    self._viewer.destroy()
            except Exception:
                pass
        from .dialogs import ImageViewer

        self._viewer = ImageViewer(self, frames, index, title)

    # ------------------------------------------------------------------ utility actions

    def _bind_logo_click(self, widget) -> None:
        try:
            widget.bind("<Button-1>", self._open_easter_egg)
        except Exception:
            pass
        try:
            children = list(widget.winfo_children())
        except Exception:
            children = []
        for child in children:
            self._bind_logo_click(child)

    def _open_easter_egg(self, _event=None):
        try:
            egg = getattr(self, "_easter_egg", None)
            if egg is None:
                from .easter_egg import EasterEgg

                egg = EasterEgg(self)
                self._easter_egg = egg
            egg.show()
        except Exception:
            log.debug("Не удалось открыть пасхалку", exc_info=True)
        return "break"

    def run_cleanup(self) -> None:
        if self.capture_inflight:
            self.set_status("Дождитесь завершения скриншота.", "warning")
            return
        plan = self.library.cleanup_plan(self.config.keep_temp_days)
        if plan.empty:
            self.set_status("Нечего очищать: старых файлов и мусора нет.", "muted")
            messagebox.showinfo(
                "Очистка",
                f"Нечего очищать.\n\nНесгруппированные кадры старше "
                f"{self.config.keep_temp_days} дн. и файлы-сироты не найдены.",
                parent=self,
            )
            return
        details = (
            f"Будут удалены:\n"
            f"• старые кадры из буфера: {len(plan.old_buffer)};\n"
            f"• файлы-сироты в captures: {len(plan.orphan_files)};\n"
            f"• устаревшие миниатюры: {len(plan.stale_thumbs)}.\n\n"
            "Наборы и сохранённые отдельно папки не затрагиваются."
        )
        if not messagebox.askyesno("Очистка старых файлов", details, parent=self):
            return
        removed = self.library.apply_cleanup(plan)
        self.buffer_selection.clear()
        self._ctk_thumbs.clear()
        self.thumbs.clear()
        self._refresh_content()
        self._update_stats()
        self.set_status(f"Очистка завершена. Удалено объектов: {removed}.", "success")

    def open_photos_folder(self) -> None:
        try:
            os.startfile(self.paths.photos_root)  # type: ignore[attr-defined]
        except Exception as exc:
            messagebox.showerror("Не удалось открыть папку", str(exc), parent=self)

    def open_data_folder(self) -> None:
        try:
            os.startfile(self.paths.root)  # type: ignore[attr-defined]
        except Exception as exc:
            messagebox.showerror("Не удалось открыть папку", str(exc), parent=self)

    # ------------------------------------------------------------------ tray

    def _start_tray(self) -> None:
        if sys.platform != "win32" or getattr(self, "_tray", None) is not None:
            return
        try:
            from .tray import TrayIcon

            tray = TrayIcon(
                tooltip=f"ShotSet {APP_VERSION} — игровые отчёты",
                icon_path=self.paths.assets_dir / "app.ico",
                on_action=self._on_tray_action,
            )
            if tray.start():
                self._tray = tray
                # Крестик прячет окно в трей; выход — через меню значка.
                self.protocol("WM_DELETE_WINDOW", self._hide_to_tray)
                log.info("Значок в трее запущен")
            else:
                log.warning(
                    "Значок в трее недоступен: %s", tray.error or "неизвестная ошибка"
                )
        except Exception:
            log.exception("Не удалось запустить значок в трее")

    def _on_tray_action(self, action: str) -> None:
        # Вызывается из потока трея — передаём действие в очередь UI.
        try:
            self.events.put(("tray_action", action))
        except Exception:
            log.debug("Не удалось передать действие трея: %s", action, exc_info=True)

    def _dispatch_tray_action(self, action: str) -> None:
        if action == "show":
            self._show_main_window()
        elif action == "hide":
            self._hide_to_tray(notify=False)
        elif action == "capture":
            self.start_capture()
        elif action == "group":
            self.group_all()
        elif action == "settings":
            self._show_main_window()
            self.open_settings()
        elif action == "exit":
            self._on_close()
        else:
            log.debug("Неизвестное действие трея: %r", action)

    def _hide_to_tray(self, notify: bool = True) -> None:
        if getattr(self, "_closing", False):
            return
        try:
            if not self.winfo_exists():
                return
            self.withdraw()
        except Exception:
            log.exception("Не удалось скрыть окно в трей")
            return
        tray = getattr(self, "_tray", None)
        if notify and tray is not None and not self._tray_balloon_shown:
            self._tray_balloon_shown = True
            try:
                tray.notify(
                    "ShotSet свёрнут в трей",
                    "Значок ShotSet остался рядом с часами. Нажмите на него, "
                    "чтобы открыть окно; выход — в меню значка.",
                )
            except Exception:
                log.debug("Не удалось показать уведомление трея", exc_info=True)

    # ------------------------------------------------------------------ window toggle

    def _root_hwnd(self) -> int:
        try:
            hwnd = int(self.winfo_id())
            root = int(ctypes.windll.user32.GetAncestor(hwnd, 2))
            return root or hwnd
        except Exception:
            return 0

    def _app_is_foreground(self) -> bool:
        try:
            user32 = ctypes.windll.user32
            foreground = int(user32.GetForegroundWindow())
            if not foreground:
                return False
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(foreground, ctypes.byref(pid))
            return int(pid.value) == os.getpid()
        except Exception:
            return False

    def _has_open_dialog(self) -> bool:
        for attr in ("_settings_window", "_add_dialog", "_viewer"):
            window = getattr(self, attr, None)
            if window is None:
                continue
            try:
                if window.winfo_exists():
                    return True
            except Exception:
                pass
        return False

    def _drop_topmost(self) -> None:
        try:
            self.attributes("-topmost", False)
        except Exception:
            pass

    def _show_main_window(self) -> None:
        if self.state() in ("withdrawn", "iconic"):
            self.deiconify()
        if self._content_dirty:
            self.after_idle(self._flush_pending_content)
        self.update_idletasks()
        self.lift()
        self.focus_force()
        self.attributes("-topmost", True)
        self.after(180, self._drop_topmost)
        hwnd = self._root_hwnd()
        if hwnd:
            try:
                ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                ctypes.windll.user32.SetForegroundWindow(hwnd)
            except Exception:
                pass

    def toggle_window(self) -> None:
        try:
            if not self.winfo_exists():
                return
            state = self.state()
            if state in ("withdrawn", "iconic"):
                self._show_main_window()
            elif self._app_is_foreground():
                if self._has_open_dialog():
                    self.iconify()
                else:
                    self.withdraw()
            else:
                self._show_main_window()
        except Exception:
            log.exception("Ошибка переключения окна")

    # ------------------------------------------------------------------ events

    def _on_window_mapped(self, event=None) -> None:
        if event is not None and event.widget is not self:
            return
        if self._content_dirty:
            self.after_idle(self._flush_pending_content)

    def _flush_pending_content(self) -> None:
        if not self._content_dirty:
            return
        try:
            if not self.winfo_exists() or self.state() in ("withdrawn", "iconic"):
                return
        except Exception:
            return
        self._refresh_content()

    def _poll_events(self) -> None:
        try:
            while True:
                event = self.events.get_nowait()
                self._handle_event(event)
        except queue.Empty:
            pass
        except Exception:
            log.exception("Ошибка обработки события UI")
        try:
            self.after(40, self._poll_events)
        except Exception:
            pass

    def _dispatch_hotkey(self, action: str) -> None:
        if action == "capture":
            self.start_capture()
        elif action == "group":
            self.group_all()
        elif action == "toggle_window":
            self.toggle_window()
        elif action == "template_next":
            self._template_hotkey_step(1)
        elif action == "template_prev":
            self._template_hotkey_step(-1)
        elif action == "template_use":
            self._template_hotkey_use()
        elif action == "template_category":
            self._template_hotkey_category(1)
        elif action == "template_timer_stop":
            self._template_hotkey_timer_stop()
        elif action.startswith("template_item:"):
            self._template_hotkey_item(action.split(":", 1)[1])
        else:
            log.debug("Неизвестное действие хоткея: %r", action)

    def _handle_event(self, event: tuple) -> None:
        kind = event[0]
        if kind == "hotkey_pressed":
            self._dispatch_hotkey(str(event[1]))
        elif kind == "hotkeys_ready":
            self._hotkey_errors = event[1]
            self._update_hotkey_hint()
        elif kind == "captured":
            self.capture_inflight = max(0, self.capture_inflight - 1)
            capture_id = event[2] if len(event) > 2 else None
            meta = (
                self._capture_meta.pop(capture_id, None)
                if capture_id is not None
                else None
            )
            frame = event[1]
            self.library.add_capture(frame)
            self.buffer_selection.discard(frame.id)
            self.set_status(
                f"Кадр сохранён в буфер: {format_ts(frame.captured_at, '%H:%M:%S')} "
                f"({len(self.library.buffer)} в буфере).",
                "success",
            )
            if self.current_set_id and self.library.get_set(self.current_set_id):
                # На экране набора меняется только счётчик на кнопке «Добавить кадры».
                self._update_detail_add_btn()
            elif self._content_dirty:
                pass
            elif self._home_scroll is not None:
                # На главном экране добавляем только одну новую ячейку
                # в карточку буфера, не пересоздавая список наборов.
                if not self._append_captured_to_home(frame):
                    self._refresh_home_buffer_only()
            else:
                self._refresh_content()
            self._update_stats()
            if meta and meta.get("auto_group"):
                self.group_all()
        elif kind == "capture_error":
            self.capture_inflight = max(0, self.capture_inflight - 1)
            if len(event) > 2 and event[2] is not None:
                self._capture_meta.pop(event[2], None)
            self.capture_errors += 1
            self.set_status(f"Ошибка скриншота: {event[1]}", "error")
            if self.capture_errors == 1:
                messagebox.showerror("Не удалось сделать скриншот", str(event[1]), parent=self)
        elif kind == "upload_progress":
            _, set_id, done, total, text = event
            self.upload_progress[set_id] = (done, total, text)
            if self._detail_progress is not None and self.current_set_id == set_id:
                try:
                    self._detail_progress.set(done / total if total else 0)
                    if self._detail_progress_label is not None:
                        self._detail_progress_label.configure(text=text)
                except Exception:
                    pass
            self.set_status(f"Загрузка: {text}", "accent")
        elif kind == "upload_done":
            self._finish_upload_success(event[1], event[2])
        elif kind == "upload_error":
            self._finish_upload_error(event[1], event[2])
        elif kind == "hotkey_probe":
            pass
        elif kind == "tray_action":
            self._dispatch_tray_action(str(event[1]))
        elif kind == "photos_dropped":
            self._import_photos(files=list(event[1]), source="drop")
        else:
            log.debug("Неизвестное событие: %r", event)

    # ------------------------------------------------------------------ hotkeys

    def _start_hotkeys(self) -> None:
        self._stop_hotkeys()
        bindings: list[HotkeyBinding] = []
        self._hotkey_parse_error = None
        template_warnings: list[str] = []
        used: set[str] = set()
        try:
            global_groups = [
                ("capture", normalize_hotkey_list(self.config.capture_hotkey)),
                ("group", normalize_hotkey_list(self.config.group_hotkey)),
                ("toggle_window", normalize_hotkey_list(self.config.toggle_hotkey)),
            ]
            if any(not keys for _action, keys in global_groups):
                raise ValueError("Хоткей не задан")
            next_id = 1
            for action, keys in global_groups:
                for key in keys:
                    mods, vk, _ = parse_hotkey(key)
                    if key in used:
                        template_warnings.append(
                            f"{key}: клавиша уже занята другим действием ShotSet — пропущено"
                        )
                        continue
                    used.add(key)
                    bindings.append(HotkeyBinding(next_id, action, mods, vk))
                    next_id += 1
        except Exception as exc:
            log.exception("Не удалось разобрать хоткеи")
            self._hotkey_parse_error = str(exc)
            self._hotkey_errors = {"capture": -1}
            self._template_hotkey_warnings = []
            self._update_hotkey_hint(error_text=str(exc))
            return
        # Хоткеи шаблонов регистрируются после основных. Дубликаты, пустые и
        # некорректные значения пропускаются с предупреждением, а не роняют
        # регистрацию остальных клавиш.
        template_bindings: list[HotkeyBinding] = []
        try:
            entries, warnings = collect_hotkeys(
                self.templates_store.settings, self.templates_store.templates
            )
            template_warnings.extend(warnings)
            next_id = max(next_id, 10)
            for action, hotkey in entries:
                if hotkey in used:
                    template_warnings.append(
                        f"{hotkey}: клавиша уже занята другим хоткеем ShotSet — пропущено"
                    )
                    continue
                try:
                    mods, vk, _ = parse_hotkey(hotkey)
                except Exception as exc:
                    template_warnings.append(f"{hotkey}: {exc} — пропущено")
                    continue
                used.add(hotkey)
                template_bindings.append(HotkeyBinding(next_id, action, mods, vk))
                next_id += 1
        except Exception:
            log.exception("Не удалось собрать хоткеи шаблонов")
            template_warnings.append("Хоткеи шаблонов не зарегистрированы из-за ошибки.")
        for warning in template_warnings:
            log.warning("Хоткеи шаблонов: %s", warning)
        self._template_hotkey_warnings = template_warnings
        bindings.extend(template_bindings)
        self._hotkey_errors = {}
        self._hotkeys = GlobalHotkeyListener(bindings, self.events)
        self._hotkeys.start()

    def _stop_hotkeys(self) -> None:
        if self._hotkeys is not None:
            try:
                self._hotkeys.stop()
            except Exception:
                log.exception("Ошибка остановки хоткеев")
            self._hotkeys = None

    def _resume_hotkeys(self) -> None:
        """Возобновить хоткеи после закрытия окна настроек или записи клавиши."""
        if getattr(self, "_closing", False):
            return
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        if self._hotkeys is None:
            self._start_hotkeys()

    def _update_hotkey_hint(self, error_text: str | None = None) -> None:
        if error_text:
            self.hotkey_hint.configure(text=error_text, text_color=COLORS["danger"])
            return
        if self._hotkey_errors:
            parts = []
            ts = self.templates_store.settings
            hotkey_names = {
                "capture": self.config.capture_hotkey,
                "group": self.config.group_hotkey,
                "toggle_window": self.config.toggle_hotkey,
                "template_next": ts.next_hotkey or "Следующий шаблон",
                "template_prev": ts.prev_hotkey or "Предыдущий шаблон",
                "template_use": ts.use_hotkey or "Использовать текущий",
                "template_category": ts.category_hotkey or "Сменить категорию",
                "template_timer_stop": ts.timer_stop_hotkey or "Убрать таймер",
            }
            for tpl in self.templates_store.templates:
                hotkey_names[f"template_item:{tpl.id}"] = tpl.hotkey or tpl.title
            for action, code in self._hotkey_errors.items():
                key = hotkey_names.get(action, action)
                reason = "клавиша занята другой программой" if code == 1409 else f"код {code}"
                parts.append(f"{key}: {reason}")
            self.hotkey_hint.configure(
                text="⚠ Не зарегистрировано — "
                + "; ".join(parts)
                + ". Смените хоткей в настройках или на вкладке шаблонов.",
                text_color=COLORS["warning"],
            )
            self.set_status("Не все глобальные хоткеи зарегистрированы. Проверьте настройки.", "warning")
        elif getattr(self, "_template_hotkey_warnings", None):
            self.hotkey_hint.configure(
                text="⚠ " + self._template_hotkey_warnings[0],
                text_color=COLORS["warning"],
            )
        else:
            self.hotkey_hint.configure(
                text="Хоткеи активны поверх окон и игр.",
                text_color=COLORS["success"],
            )

    # ------------------------------------------------------------------ close

    def _on_close(self) -> None:
        if getattr(self, "_closing", False):
            return
        self._closing = True
        if self.uploading_sets:
            try:
                if self.state() in ("withdrawn", "iconic"):
                    self._show_main_window()
            except Exception:
                pass
            if not messagebox.askyesno(
                "Идёт загрузка",
                "Загрузка ещё не завершена. Если закрыть приложение сейчас, "
                "ссылка может не попасть в буфер обмена.\n\nЗакрыть?",
                parent=self,
            ):
                self._closing = False
                return
        try:
            self._cancel_template_auto()
            self._cancel_template_timer(refresh=False)
            self._cancel_pending_paste()
            overlay = getattr(self, "_overlay", None)
            if overlay is not None:
                try:
                    overlay.destroy()
                except Exception:
                    log.debug("Не удалось уничтожить оверлей", exc_info=True)
            timer_overlay = getattr(self, "_timer_overlay", None)
            if timer_overlay is not None:
                try:
                    timer_overlay.destroy()
                except Exception:
                    log.debug("Не удалось уничтожить таймер-оверлей", exc_info=True)
            tray = getattr(self, "_tray", None)
            if tray is not None:
                try:
                    tray.stop()
                except Exception:
                    log.debug("Не удалось остановить значок трея", exc_info=True)
                self._tray = None
            self._remove_file_drop()
            self._stop_hotkeys()
        finally:
            try:
                self.destroy()
            except Exception:
                pass




