from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from .theme import DEFAULT_THEME, THEME_ORDER

log = logging.getLogger(__name__)

MODIFIERS = ("Ctrl", "Shift", "Alt", "Win")
MOD_FLAGS = {"Ctrl": 0x0002, "Shift": 0x0004, "Alt": 0x0001, "Win": 0x0008}
MODIFIER_ORDER = ("Ctrl", "Shift", "Alt", "Win")

KEY_CODES: dict[str, int] = {
    **{f"F{i}": 0x6F + i for i in range(1, 13)},
    "PrintScreen": 0x2C,
    "Insert": 0x2D,
    "Delete": 0x2E,
    "Home": 0x24,
    "End": 0x23,
    "PageUp": 0x21,
    "PageDown": 0x22,
    "Pause": 0x13,
    "ScrollLock": 0x91,
}
KEY_CHOICES = list(KEY_CODES.keys())

FORMATS = ("png", "jpeg", "webp")
PROVIDERS = ("pixhost", "catbox", "imgur")


@dataclass
class AppConfig:
    theme: str = DEFAULT_THEME  # midnight | graphite | amethyst | emerald | sunset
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
    upload_provider: str = "pixhost"  # pixhost | catbox | imgur
    imgur_client_id: str = ""
    auto_link_on_group: bool = False  # сразу получать ссылку после сборки набора
    keep_temp_days: int = 7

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
        if self.theme not in THEME_ORDER:
            self.theme = DEFAULT_THEME
        self.capture_hotkey = parse_hotkey(self.capture_hotkey)[2]
        self.group_hotkey = parse_hotkey(self.group_hotkey)[2]
        self.toggle_hotkey = parse_hotkey(self.toggle_hotkey)[2]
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


def parse_hotkey(text: str) -> tuple[int, int, str]:
    """Return (win32 modifiers, virtual key, normalized text)."""
    if not text or not text.strip():
        raise ValueError("Хоткей не задан")
    parts = [p.strip() for p in text.replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ValueError("Хоткей не задан")
    key = parts[-1]
    if key not in KEY_CODES:
        matches = [k for k in KEY_CODES if k.lower() == key.lower()]
        if not matches:
            raise ValueError(f"Неизвестная клавиша: {key}")
        key = matches[0]
    mods = 0
    used_mods: list[str] = []
    for part in parts[:-1]:
        found = None
        for name in MODIFIERS:
            if part.lower() == name.lower():
                found = name
                break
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


def load_config(path: Path) -> AppConfig:
    if not path.exists():
        cfg = AppConfig()
        try:
            save_config(path, cfg)
        except OSError:
            log.exception("Не удалось создать config.json")
        return cfg
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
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
