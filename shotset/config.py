from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from .theme import DEFAULT_THEME, normalize_theme

log = logging.getLogger(__name__)

MODIFIERS = ("Ctrl", "Shift", "Alt", "Win")
MOD_FLAGS = {"Ctrl": 0x0002, "Shift": 0x0004, "Alt": 0x0001, "Win": 0x0008}
MODIFIER_ORDER = ("Ctrl", "Shift", "Alt", "Win")
MODIFIER_ALIASES = {
    "control": "Ctrl",
    "ctl": "Ctrl",
    "option": "Alt",
    "windows": "Win",
    "meta": "Win",
    "super": "Win",
}

# Полная таблица виртуальных клавиш Windows, которые можно назначать
# глобальным хоткеем. Имена используются в config.json и в интерфейсе.
KEY_CODES: dict[str, int] = {
    # Управляющие и навигация
    "Backspace": 0x08,
    "Tab": 0x09,
    "Clear": 0x0C,
    "Enter": 0x0D,
    "Pause": 0x13,
    "CapsLock": 0x14,
    "Escape": 0x1B,
    "Space": 0x20,
    "PageUp": 0x21,
    "PageDown": 0x22,
    "End": 0x23,
    "Home": 0x24,
    "Left": 0x25,
    "Up": 0x26,
    "Right": 0x27,
    "Down": 0x28,
    "PrintScreen": 0x2C,
    "Insert": 0x2D,
    "Delete": 0x2E,
    "Help": 0x2F,
    "AppsKey": 0x5D,
    "Sleep": 0x5F,
    # Буквы и цифры верхнего ряда
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{chr(c): c for c in range(ord("0"), ord("9") + 1)},
    # Цифровой блок (NumLock)
    **{f"Num{i}": 0x60 + i for i in range(10)},
    "NumMultiply": 0x6A,
    "NumAdd": 0x6B,
    "NumSeparator": 0x6C,
    "NumSubtract": 0x6D,
    "NumDecimal": 0x6E,
    "NumDivide": 0x6F,
    # Функциональные клавиши F1–F24
    **{f"F{i}": 0x6F + i for i in range(1, 25)},
    "NumLock": 0x90,
    "ScrollLock": 0x91,
    # Клавиши браузера, медиа и запуска приложений
    "BrowserBack": 0xA6,
    "BrowserForward": 0xA7,
    "BrowserRefresh": 0xA8,
    "BrowserStop": 0xA9,
    "BrowserSearch": 0xAA,
    "BrowserFavorites": 0xAB,
    "BrowserHome": 0xAC,
    "VolumeMute": 0xAD,
    "VolumeDown": 0xAE,
    "VolumeUp": 0xAF,
    "MediaNextTrack": 0xB0,
    "MediaPrevTrack": 0xB1,
    "MediaStop": 0xB2,
    "MediaPlayPause": 0xB3,
    "LaunchMail": 0xB4,
    "LaunchMediaSelect": 0xB5,
    "LaunchApp1": 0xB6,
    "LaunchApp2": 0xB7,
    # Знаки препинания и OEM-клавиши
    "Semicolon": 0xBA,
    "Equals": 0xBB,
    "Comma": 0xBC,
    "Minus": 0xBD,
    "Period": 0xBE,
    "Slash": 0xBF,
    "Grave": 0xC0,
    "BracketLeft": 0xDB,
    "Backslash": 0xDC,
    "BracketRight": 0xDD,
    "Quote": 0xDE,
    "OEM102": 0xE2,
}
KEY_CHOICES = list(KEY_CODES.keys())
VK_TO_KEY: dict[int, str] = {vk: name for name, vk in KEY_CODES.items()}
_KEY_BY_LOWER: dict[str, str] = {name.lower(): name for name in KEY_CODES}
# Дружественные варианты для ручного редактирования config.json.
KEY_ALIASES: dict[str, str] = {
    "esc": "Escape",
    "return": "Enter",
    "del": "Delete",
    "ins": "Insert",
    "pgup": "PageUp",
    "pgdn": "PageDown",
    "spacebar": "Space",
    "prtsc": "PrintScreen",
    "print": "PrintScreen",
    "scroll": "ScrollLock",
    "menu": "AppsKey",
    "contextmenu": "AppsKey",
    "plus": "Equals",
    "equal": "Equals",
    "hyphen": "Minus",
    "dash": "Minus",
    "dot": "Period",
    "backtick": "Grave",
    "tilde": "Grave",
    "apostrophe": "Quote",
    ";": "Semicolon",
    ":": "Semicolon",
    "=": "Equals",
    ",": "Comma",
    "-": "Minus",
    ".": "Period",
    "/": "Slash",
    "`": "Grave",
    "\\": "Backslash",
    "[": "BracketLeft",
    "]": "BracketRight",
    "'": "Quote",
    **{f"numpad{i}": f"Num{i}" for i in range(10)},
    "numpadadd": "NumAdd",
    "numpadplus": "NumAdd",
    "numpadsubtract": "NumSubtract",
    "numpadminus": "NumSubtract",
    "numpadmultiply": "NumMultiply",
    "numpaddivide": "NumDivide",
    "numpaddecimal": "NumDecimal",
    "numpadseparator": "NumSeparator",
}
# Keysym Tk -> каноническое имя (запасной путь, если keycode не распознан).
KEYSYM_TO_KEY: dict[str, str] = {
    "Return": "Enter",
    "KP_Enter": "Enter",
    "BackSpace": "Backspace",
    "Tab": "Tab",
    "ISO_Left_Tab": "Tab",
    "Escape": "Escape",
    "space": "Space",
    "Delete": "Delete",
    "Insert": "Insert",
    "Home": "Home",
    "End": "End",
    "Prior": "PageUp",
    "Next": "PageDown",
    "Up": "Up",
    "Down": "Down",
    "Left": "Left",
    "Right": "Right",
    "Print": "PrintScreen",
    "Pause": "Pause",
    "Scroll_Lock": "ScrollLock",
    "Caps_Lock": "CapsLock",
    "Num_Lock": "NumLock",
    "Menu": "AppsKey",
    "Help": "Help",
    "Clear": "Clear",
    "Sleep": "Sleep",
    "minus": "Minus",
    "equal": "Equals",
    "bracketleft": "BracketLeft",
    "bracketright": "BracketRight",
    "backslash": "Backslash",
    "semicolon": "Semicolon",
    "apostrophe": "Quote",
    "comma": "Comma",
    "period": "Period",
    "slash": "Slash",
    "grave": "Grave",
    "less": "OEM102",
    **{f"KP_{i}": f"Num{i}" for i in range(10)},
    "KP_Add": "NumAdd",
    "KP_Subtract": "NumSubtract",
    "KP_Multiply": "NumMultiply",
    "KP_Divide": "NumDivide",
    "KP_Decimal": "NumDecimal",
    "KP_Separator": "NumSeparator",
    **{f"F{i}": f"F{i}" for i in range(1, 25)},
    "XF86AudioMute": "VolumeMute",
    "XF86AudioLowerVolume": "VolumeDown",
    "XF86AudioRaiseVolume": "VolumeUp",
    "XF86AudioPlay": "MediaPlayPause",
    "XF86AudioPause": "MediaPlayPause",
    "XF86AudioStop": "MediaStop",
    "XF86AudioNext": "MediaNextTrack",
    "XF86AudioPrev": "MediaPrevTrack",
    "XF86AudioMedia": "LaunchMediaSelect",
    "XF86Mail": "LaunchMail",
    "XF86WWW": "BrowserHome",
    "XF86Back": "BrowserBack",
    "XF86Forward": "BrowserForward",
    "XF86Refresh": "BrowserRefresh",
    "XF86Search": "BrowserSearch",
}

FORMATS = ("png", "jpeg", "webp")
PROVIDERS = ("pixhost", "fastpic", "imgbox", "catbox", "imgur")


@dataclass
class AppConfig:
    theme: str = DEFAULT_THEME  # midnight | graphite | amethyst | emerald | sunset | newyear | redblack | mono
    capture_hotkey: str = "F8"
    group_hotkey: str = "F9"
    toggle_hotkey: str = "F10"
    capture_monitor: str = "primary"  # primary | all
    image_format: str = "png"  # png | jpeg | webp
    image_quality: int = 90
    sounds_enabled: bool = True
    capture_sound_volume: int = 100
    archive_sound_volume: int = 100
    photos_dir: str = ""  # empty = рядом с программой
    upload_provider: str = "pixhost"  # pixhost | fastpic | imgbox | catbox | imgur
    imgur_client_id: str = ""
    auto_link_on_group: bool = False  # сразу получать ссылку после сборки набора
    keep_temp_days: int = 7
    autostart: bool = False  # запускать вместе с Windows

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "AppConfig":
        known = {f.name for f in fields(cls)}
        clean = {k: v for k, v in data.items() if k in known}
        legacy_volume = data.get("sound_volume")
        if legacy_volume is not None:
            # Старые версии хранили одну общую громкость — переносим её в оба ползунка.
            clean.setdefault("capture_sound_volume", legacy_volume)
            clean.setdefault("archive_sound_volume", legacy_volume)
        cfg = cls(**clean)
        cfg.validate()
        return cfg

    def validate(self) -> None:
        self.theme = normalize_theme(self.theme)
        for field_name in ("capture_hotkey", "group_hotkey", "toggle_hotkey"):
            text = normalize_hotkeys(getattr(self, field_name))
            if not text:
                raise ValueError("Хоткей не задан")
            setattr(self, field_name, text)
        if self.capture_monitor not in ("primary", "all"):
            self.capture_monitor = "primary"
        if self.image_format not in FORMATS:
            self.image_format = "png"
        self.image_quality = max(1, min(100, int(self.image_quality)))
        self.sounds_enabled = bool(self.sounds_enabled)
        self.capture_sound_volume = max(0, min(100, int(self.capture_sound_volume)))
        self.archive_sound_volume = max(0, min(100, int(self.archive_sound_volume)))
        self.photos_dir = (self.photos_dir or "").strip()
        if self.upload_provider not in PROVIDERS:
            self.upload_provider = "pixhost"
        self.keep_temp_days = max(1, min(365, int(self.keep_temp_days)))
        self.imgur_client_id = (self.imgur_client_id or "").strip()
        self.auto_link_on_group = bool(self.auto_link_on_group)
        self.autostart = bool(self.autostart)


def canonical_key(name: str) -> str:
    """Привести имя клавиши (включая псевдонимы) к каноническому виду."""
    text = (name or "").strip()
    if not text:
        raise ValueError("Клавиша не задана")
    lower = text.lower()
    if lower in _KEY_BY_LOWER:
        return _KEY_BY_LOWER[lower]
    alias = KEY_ALIASES.get(lower)
    if alias is not None:
        return alias
    raise ValueError(f"Неизвестная клавиша: {name}")


def key_from_vk(vk: int) -> str | None:
    """Каноническое имя клавиши по виртуальному коду Windows."""
    try:
        return VK_TO_KEY.get(int(vk))
    except (TypeError, ValueError):
        return None


def key_from_keysym(keysym: str) -> str | None:
    """Каноническое имя клавиши по Tk keysym."""
    if not keysym:
        return None
    mapped = KEYSYM_TO_KEY.get(keysym)
    if mapped is not None:
        return mapped
    if len(keysym) == 1:
        upper = keysym.upper()
        if upper in KEY_CODES:
            return upper
    return None


def key_from_event(event) -> str | None:
    """Определить клавишу по событию Tk (сначала VK, затем keysym)."""
    vk = getattr(event, "keycode", None)
    if vk:
        key = key_from_vk(vk)
        if key is not None:
            return key
    return key_from_keysym(getattr(event, "keysym", "") or "")


def _canonical_modifier(part: str) -> str | None:
    lower = part.lower()
    for name in MODIFIERS:
        if lower == name.lower():
            return name
    return MODIFIER_ALIASES.get(lower)


def parse_hotkey(text: str) -> tuple[int, int, str]:
    """Return (win32 modifiers, virtual key, normalized text)."""
    if not text or not text.strip():
        raise ValueError("Хоткей не задан")
    parts = [p.strip() for p in text.replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ValueError("Хоткей не задан")
    key = canonical_key(parts[-1])
    mods = 0
    used_mods: list[str] = []
    for part in parts[:-1]:
        found = _canonical_modifier(part)
        if found is None:
            raise ValueError(f"Неизвестный модификатор: {part}")
        if found in used_mods:
            continue
        mods |= MOD_FLAGS[found]
        used_mods.append(found)
    ordered = [m for m in MODIFIER_ORDER if m in used_mods]
    normalized = "+".join(ordered + [key])
    return mods, KEY_CODES[key], normalized


def normalize_hotkey(text: str) -> str:
    return parse_hotkey(text)[2]


HOTKEY_SEPARATOR = ", "


def split_hotkeys(value) -> list[str]:
    """Разбить строку/список на отдельные хоткеи.

    В JSON и config.json поддерживаются как строка с разделителем-запятой
    («F3, Num6»), так и список строк (["F3", "Num6"]). Пустые элементы
    отбрасываются; порядок сохраняется.
    """
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        parts: list[str] = []
        for item in value:
            parts.extend(split_hotkeys(item))
        return parts
    text = str(value).strip()
    if not text:
        return []
    if text == ",":
        # Одиночная запятая — клавиша «Comma» (псевдоним из ручного config.json).
        return [","]
    parts: list[str] = []
    current: list[str] = []
    for ch in text:
        # Запятая сразу после «+» — это сама клавиша Comma (Ctrl+,), а не разделитель.
        if ch == "," and not (current and current[-1] == "+"):
            part = "".join(current).strip()
            if part:
                parts.append(part)
            current = []
        else:
            current.append(ch)
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return parts


def parse_hotkeys(value) -> list[tuple[int, int, str]]:
    """Разобрать один или несколько хоткеев в уникальные (mods, vk, текст)."""
    result: list[tuple[int, int, str]] = []
    seen: set[str] = set()
    for part in split_hotkeys(value):
        item = parse_hotkey(part)
        normalized = item[2]
        if normalized in seen:
            continue
        seen.add(normalized)
        result.append(item)
    return result


def normalize_hotkey_list(value) -> list[str]:
    """Нормализовать и дедуплицировать список клавиш, сохранив порядок."""
    return [item[2] for item in parse_hotkeys(value)]


def normalize_hotkeys(value) -> str:
    """Каноническая строка одного или нескольких хоткеев через «, »."""
    return HOTKEY_SEPARATOR.join(normalize_hotkey_list(value))


def format_hotkey_list(values) -> str:
    """Отформатировать переданные клавиши как каноническую строку."""
    return normalize_hotkeys(values)


def hotkey_needs_modifier_warning(text: str) -> bool:
    """Одиночная печатная клавиша (буква/цифра/знак) перехватит ввод везде."""
    mods, _vk, normalized = parse_hotkey(text)
    if mods:
        return False
    key = normalized.split("+")[-1]
    if len(key) == 1:
        return True
    return key in {
        "Space",
        "Enter",
        "Tab",
        "Backspace",
        "Escape",
        "Semicolon",
        "Equals",
        "Comma",
        "Minus",
        "Period",
        "Slash",
        "Grave",
        "BracketLeft",
        "Backslash",
        "BracketRight",
        "Quote",
        "OEM102",
    }


def load_config(path: Path) -> AppConfig:
    if not path.exists():
        cfg = AppConfig()
        try:
            save_config(path, cfg)
        except OSError:
            log.exception("Не удалось создать config.json")
        return cfg
    try:
        # utf-8-sig читает и обычный UTF-8, и файлы с BOM (например, из Блокнота).
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("config.json должен содержать объект")
        return AppConfig.from_dict(data)
    except Exception as exc:
        log.exception("Ошибка чтения config.json: %s", exc)
        try:
            backup = path.with_name(path.name + ".broken")
            if not backup.exists():
                path.replace(backup)
        except OSError:
            pass
        return AppConfig()


def save_config(path: Path, cfg: AppConfig) -> None:
    cfg.validate()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(cfg.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(tmp, path)
