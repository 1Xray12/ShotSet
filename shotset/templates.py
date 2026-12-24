from __future__ import annotations

import json
import logging
import os
import secrets
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path

from .config import normalize_hotkey_list, normalize_hotkeys

log = logging.getLogger(__name__)

TEMPLATES_VERSION = 1
PASTE_MODES = ("copy", "paste")
AUTO_CAPTURE_DELAY_DEFAULT = 3
AUTO_CAPTURE_DELAY_MAX = 600


def normalize_auto_capture_delay(value: object) -> int:
    """Задержка автоскриншота шаблона в секундах (0–600)."""
    try:
        delay = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        delay = AUTO_CAPTURE_DELAY_DEFAULT
    return max(0, min(AUTO_CAPTURE_DELAY_MAX, delay))


# Стандартные глобальные клавиши режима «перебор + вставка». F8/F9/F10 заняты
# скриншотами, поэтому здесь соседние F5/F6/F7; любую можно очистить или сменить.
DEFAULT_NEXT_HOTKEY = "F6"
DEFAULT_PREV_HOTKEY = "F7"
DEFAULT_USE_HOTKEY = "F5"
DEFAULT_CATEGORY_HOTKEY = "F4"
# Клавиша «Убрать таймер» по умолчанию не назначена (пустая строка).
DEFAULT_TIMER_STOP_HOTKEY = ""


def new_template_id() -> str:
    return f"tpl_{datetime.now():%Y%m%d_%H%M%S}_{secrets.token_hex(3)}"


def normalize_optional_hotkey(value: str | list[str] | None) -> str:
    """Нормализовать один или несколько хоткеев; пусто — «не назначено»."""
    return normalize_hotkeys(value)


@dataclass
class TextTemplate:
    id: str
    title: str
    text: str
    hotkey: str = ""
    group: str = ""
    # Необязательные действия после применения шаблона.
    auto_capture: bool = False
    auto_capture_delay_seconds: int = AUTO_CAPTURE_DELAY_DEFAULT
    auto_group: bool = False

    @classmethod
    def from_dict(cls, data: dict) -> "TextTemplate":
        tpl = cls(
            id=str(data.get("id") or new_template_id()),
            title=str(data.get("title") or "Без названия"),
            text=str(data.get("text") or ""),
            hotkey=data.get("hotkey") if data.get("hotkey") is not None else "",
            group=str(data.get("group") or ""),
            auto_capture=bool(data.get("auto_capture", False)),
            auto_capture_delay_seconds=normalize_auto_capture_delay(
                data.get("auto_capture_delay_seconds", AUTO_CAPTURE_DELAY_DEFAULT)
            ),
            auto_group=bool(data.get("auto_group", False)),
        )
        try:
            tpl.hotkey = normalize_optional_hotkey(tpl.hotkey)
        except ValueError:
            log.warning("Шаблон %s: неизвестная клавиша %r — сброшено", tpl.title, tpl.hotkey)
            tpl.hotkey = ""
        return tpl

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "text": self.text,
            "hotkey": self.hotkey,
            "group": self.group,
            "auto_capture": bool(self.auto_capture),
            "auto_capture_delay_seconds": normalize_auto_capture_delay(
                self.auto_capture_delay_seconds
            ),
            "auto_group": bool(self.auto_group),
        }


@dataclass
class TemplateSettings:
    next_hotkey: str = DEFAULT_NEXT_HOTKEY
    prev_hotkey: str = DEFAULT_PREV_HOTKEY
    use_hotkey: str = DEFAULT_USE_HOTKEY
    category_hotkey: str = DEFAULT_CATEGORY_HOTKEY
    timer_stop_hotkey: str = DEFAULT_TIMER_STOP_HOTKEY
    auto_advance: bool = False
    timer_enabled: bool = False
    timer_minutes: int = 10
    # Задержка старта таймера после копирования/вставки шаблона, секунды.
    # 0 — старт сразу; по умолчанию 10 — чтобы успеть вставить текст.
    timer_delay_seconds: int = 10
    # Таймеры по категориям: {название категории: минуты}. Пустое значение
    # или 0 в интерфейсе означает «для этой категории таймер выключен».
    category_timers: dict[str, int] = field(default_factory=dict)
    # Шаблон-стартер для таймера категории: {категория: id шаблона}.
    # Таймер запускается только при применении этого шаблона.
    category_timer_triggers: dict[str, str] = field(default_factory=dict)
    paste_mode: str = "copy"  # copy | paste
    switch_sound: bool = True

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "TemplateSettings":
        if not isinstance(data, dict):
            data = {}
        known = {f.name for f in fields(cls)}
        clean = {k: v for k, v in data.items() if k in known}
        settings = cls(**clean)
        settings.validate()
        return settings

    def validate(self) -> None:
        for field_name, default in (
            ("next_hotkey", DEFAULT_NEXT_HOTKEY),
            ("prev_hotkey", DEFAULT_PREV_HOTKEY),
            ("use_hotkey", DEFAULT_USE_HOTKEY),
            ("category_hotkey", DEFAULT_CATEGORY_HOTKEY),
            ("timer_stop_hotkey", DEFAULT_TIMER_STOP_HOTKEY),
        ):
            raw = getattr(self, field_name)
            try:
                setattr(self, field_name, normalize_optional_hotkey(raw))
            except (ValueError, TypeError):
                log.warning("Настройки шаблонов: некорректная клавиша %r — сброшено", raw)
                setattr(self, field_name, default)
        self.auto_advance = bool(self.auto_advance)
        self.timer_enabled = bool(self.timer_enabled)
        try:
            minutes = int(self.timer_minutes)
        except (TypeError, ValueError):
            minutes = 10
        self.timer_minutes = max(1, min(1440, minutes))
        try:
            delay = int(self.timer_delay_seconds)
        except (TypeError, ValueError):
            delay = 10
        self.timer_delay_seconds = max(0, min(600, delay))
        timers: dict[str, int] = {}
        raw_timers = self.category_timers
        if isinstance(raw_timers, dict):
            for raw_name, raw_value in raw_timers.items():
                if not isinstance(raw_name, str):
                    continue
                name = raw_name.strip()
                if not name:
                    continue
                try:
                    value = int(raw_value)
                except (TypeError, ValueError):
                    continue
                if 1 <= value <= 1440:
                    timers[name] = value
        self.category_timers = timers
        triggers: dict[str, str] = {}
        raw_triggers = self.category_timer_triggers
        if isinstance(raw_triggers, dict):
            for raw_name, raw_id in raw_triggers.items():
                if not isinstance(raw_name, str) or not isinstance(raw_id, str):
                    continue
                name = raw_name.strip()
                tpl_id = raw_id.strip()
                if name and tpl_id:
                    triggers[name] = tpl_id
        self.category_timer_triggers = triggers
        if self.paste_mode not in PASTE_MODES:
            self.paste_mode = "copy"
        self.switch_sound = bool(self.switch_sound)


def collect_hotkeys(
    settings: TemplateSettings,
    templates: list[TextTemplate],
) -> tuple[list[tuple[str, str]], list[str]]:
    """Собрать уникальные (действие, нормализованный хоткей) для регистрации.

    Возвращает список пар и список предупреждений о пропущенных/дублирующихся
    клавишах. Никогда не бросает исключений на пустых или некорректных данных.
    """
    entries: list[tuple[str, str, str]] = [
        ("template_next", settings.next_hotkey, "Следующий шаблон"),
        ("template_prev", settings.prev_hotkey, "Предыдущий шаблон"),
        ("template_use", settings.use_hotkey, "Использовать текущий шаблон"),
        ("template_category", settings.category_hotkey, "Сменить категорию"),
        ("template_timer_stop", settings.timer_stop_hotkey, "Убрать таймер"),
    ]
    for tpl in templates:
        entries.append((f"template_item:{tpl.id}", tpl.hotkey, f"Шаблон «{tpl.title}»"))
    result: list[tuple[str, str]] = []
    warnings: list[str] = []
    seen: dict[str, str] = {}
    for action, raw, label in entries:
        try:
            keys = normalize_hotkey_list(raw)
        except (ValueError, TypeError):
            warnings.append(f"{label}: неизвестная клавиша «{raw}» — пропущено")
            continue
        for normalized in keys:
            if normalized in seen:
                warnings.append(
                    f"{label}: клавиша {normalized} уже занята ({seen[normalized]}) — пропущено"
                )
                continue
            seen[normalized] = label
            result.append((action, normalized))
    return result, warnings


class TemplateStore:
    """Хранилище текстовых шаблонов и их настроек (data/templates.json)."""

    def __init__(self, path: Path):
        self.path = path
        self.templates: list[TextTemplate] = []
        self.settings = TemplateSettings()
        self.active_index: int = -1
        # Выбранная категория для перебора: "" — все категории.
        self.active_category: str = ""
        self.load_warning = ""
        self.load()

    # ---------- persistence ----------

    def load(self) -> None:
        if not self.path.exists():
            self._normalize_active()
            self.active_category = ""
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("templates.json должен содержать объект")
            raw_templates = data.get("templates") or []
            if not isinstance(raw_templates, list):
                raise ValueError("Поле templates должно быть списком")
            templates: list[TextTemplate] = []
            seen_ids: set[str] = set()
            for item in raw_templates:
                if not isinstance(item, dict):
                    continue
                tpl = TextTemplate.from_dict(item)
                if tpl.id in seen_ids:
                    tpl.id = new_template_id()
                seen_ids.add(tpl.id)
                templates.append(tpl)
            self.templates = templates
            settings_data = data.get("settings")
            self.settings = TemplateSettings.from_dict(
                settings_data if isinstance(settings_data, dict) else {}
            )
            try:
                self.active_index = int(data.get("active_index", 0))
            except (TypeError, ValueError):
                self.active_index = 0
            raw_category = data.get("active_category")
            self.active_category = raw_category.strip() if isinstance(raw_category, str) else ""
            if self.active_category not in self.categories():
                self.active_category = ""
            self._normalize_active()
            self._ensure_active_in_category()
            self._prune_category_timers()
        except Exception as exc:
            log.exception("Не удалось прочитать templates.json")
            self.load_warning = f"Шаблоны повреждены: {exc}. Создан пустой список."
            try:
                backup = self.path.with_name(
                    f"templates.corrupt-{datetime.now():%Y%m%d-%H%M%S}.json"
                )
                self.path.replace(backup)
                self.load_warning += f" Резервная копия: {backup.name}"
            except OSError:
                log.exception("Не удалось сохранить резервную копию templates.json")
            self.templates = []
            self.settings = TemplateSettings()
            self.active_index = -1
            self.active_category = ""

    def save(self) -> bool:
        self._prune_category_timers()
        data = {
            "version": TEMPLATES_VERSION,
            "active_index": self.active_index,
            "active_category": self.active_category,
            "settings": self.settings.to_dict(),
            "templates": [t.to_dict() for t in self.templates],
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(tmp, self.path)
            return True
        except OSError:
            log.exception("Не удалось сохранить templates.json")
            return False

    # ---------- helpers ----------

    def _normalize_active(self) -> None:
        if not self.templates:
            self.active_index = -1
        elif self.active_index < 0 or self.active_index >= len(self.templates):
            self.active_index = 0

    # ---------- категории ----------

    def categories(self) -> list[str]:
        """Названия непустых категорий в порядке появления в списке."""
        result: list[str] = []
        for tpl in self.templates:
            group = (tpl.group or "").strip()
            if group and group not in result:
                result.append(group)
        return result

    def category_options(self) -> list[str]:
        """Варианты переключения категории: сначала «Все категории» ("")."""
        return [""] + self.categories()

    def _prune_category_timers(self) -> None:
        """Убрать таймеры и стартеры удалённых категорий и шаблонов."""
        timers = self.settings.category_timers
        if not isinstance(timers, dict):
            self.settings.category_timers = {}
            timers = {}
        known = set(self.categories())
        cleaned = {name: value for name, value in timers.items() if name in known}
        if cleaned != timers:
            self.settings.category_timers = cleaned
        raw_triggers = self.settings.category_timer_triggers
        if not isinstance(raw_triggers, dict):
            raw_triggers = {}
        valid_templates = {
            (tpl.id, (tpl.group or "").strip()) for tpl in self.templates
        }
        triggers: dict[str, str] = {}
        for raw_name, raw_id in raw_triggers.items():
            if not isinstance(raw_name, str) or not isinstance(raw_id, str):
                continue
            name = raw_name.strip()
            tpl_id = raw_id.strip()
            if name in known and (tpl_id, name) in valid_templates:
                triggers[name] = tpl_id
        if triggers != self.settings.category_timer_triggers:
            self.settings.category_timer_triggers = triggers

    def category_timer_minutes(self, category: str) -> int | None:
        """Минуты таймера категории или None, если таймер для неё выключен."""
        name = (category or "").strip()
        if not name:
            return None
        try:
            value = int(self.settings.category_timers.get(name, 0))
        except (TypeError, ValueError):
            return None
        return value if 1 <= value <= 1440 else None

    def category_timer_trigger_id(self, category: str) -> str:
        """id шаблона-стартера таймера категории ('' — не выбран)."""
        name = (category or "").strip()
        if not name:
            return ""
        raw = self.settings.category_timer_triggers.get(name, "")
        if not isinstance(raw, str):
            return ""
        tpl_id = raw.strip()
        tpl = self.get(tpl_id)
        if tpl is None or (tpl.group or "").strip() != name:
            return ""
        return tpl.id

    def category_timer_trigger(self, category: str) -> TextTemplate | None:
        """Шаблон, применение которого запускает таймер категории."""
        tpl_id = self.category_timer_trigger_id(category)
        return self.get(tpl_id) if tpl_id else None

    def set_category_timer_trigger(self, category: str, template_id: str) -> bool:
        """Назначить (или очистить) шаблон-стартер таймера категории."""
        name = (category or "").strip()
        if not name or name not in self.categories():
            return False
        tpl_id = (template_id or "").strip()
        if tpl_id:
            tpl = self.get(tpl_id)
            if tpl is None or (tpl.group or "").strip() != name:
                return False
        triggers = dict(self.settings.category_timer_triggers)
        if not tpl_id:
            if name not in triggers:
                return False
            triggers.pop(name, None)
        else:
            if triggers.get(name) == tpl_id:
                return False
            triggers[name] = tpl_id
        self.settings.category_timer_triggers = triggers
        self.save()
        return True

    def _first_template_id_in_category(self, category: str) -> str:
        for tpl in self.templates:
            if (tpl.group or "").strip() == category:
                return tpl.id
        return ""

    def set_category_timer(self, category: str, minutes: int | None) -> bool:
        """Задать или выключить (None/0) таймер существующей категории."""
        name = (category or "").strip()
        if not name or name not in self.categories():
            return False
        timers = dict(self.settings.category_timers)
        triggers = dict(self.settings.category_timer_triggers)
        changed = False
        if minutes is None or int(minutes) <= 0:
            if name in timers:
                timers.pop(name, None)
                changed = True
            if name in triggers:
                triggers.pop(name, None)
                changed = True
        else:
            value = max(1, min(1440, int(minutes)))
            if timers.get(name) != value:
                timers[name] = value
                changed = True
            if not self.category_timer_trigger_id(name):
                first_id = self._first_template_id_in_category(name)
                if first_id and triggers.get(name) != first_id:
                    triggers[name] = first_id
                    changed = True
        if not changed:
            return False
        self.settings.category_timers = timers
        self.settings.category_timer_triggers = triggers
        self.save()
        return True

    def filtered_indices(self, category: str | None = None) -> list[int]:
        """Индексы шаблонов выбранной категории (или всех, если категория пуста)."""
        cat = self.active_category if category is None else (category or "").strip()
        if not cat:
            return list(range(len(self.templates)))
        return [
            i
            for i, tpl in enumerate(self.templates)
            if (tpl.group or "").strip() == cat
        ]

    def _ensure_active_in_category(self) -> bool:
        """Если активный шаблон вне выбранной категории — выбрать первый в ней."""
        if not self.templates:
            self.active_index = -1
            return False
        indices = self.filtered_indices()
        if indices and self.active_index not in indices:
            self.active_index = indices[0]
            return True
        return False

    def normalize_category(self) -> bool:
        """Сбросить несуществующую категорию и вернуть активный шаблон в фильтр."""
        changed = False
        if self.active_category and self.active_category not in self.categories():
            self.active_category = ""
            changed = True
        if self._ensure_active_in_category():
            changed = True
        if changed:
            self.save()
        return changed

    def set_category(self, category: str) -> list[int]:
        """Выбрать категорию ("" — все). Возвращает индексы видимых шаблонов."""
        value = (category or "").strip()
        if value not in self.categories():
            value = ""
        changed = value != self.active_category
        self.active_category = value
        if self._ensure_active_in_category():
            changed = True
        if changed:
            self.save()
        return self.filtered_indices()

    def cycle_category(self, delta: int = 1) -> tuple[str, list[int]] | None:
        """Переключить категорию по кругу. None — категорий ещё нет."""
        options = self.category_options()
        if len(options) <= 1:
            return None
        current = self.active_category if self.active_category in options else ""
        step = 1 if delta >= 0 else -1
        self.active_category = options[(options.index(current) + step) % len(options)]
        self._ensure_active_in_category()
        self.save()
        return self.active_category, self.filtered_indices()

    def get(self, template_id: str) -> TextTemplate | None:
        return next((t for t in self.templates if t.id == template_id), None)

    def index_of(self, template_id: str) -> int:
        return next((i for i, t in enumerate(self.templates) if t.id == template_id), -1)

    def active_template(self) -> TextTemplate | None:
        self._normalize_active()
        if 0 <= self.active_index < len(self.templates):
            return self.templates[self.active_index]
        return None

    def set_active(self, index: int) -> TextTemplate | None:
        if not self.templates:
            self.active_index = -1
            return None
        old_index = self.active_index
        self.active_index = max(0, min(len(self.templates) - 1, int(index)))
        if self.active_index != old_index:
            self.save()
        return self.templates[self.active_index]

    def step_active(
        self, delta: int, indices: list[int] | None = None
    ) -> tuple[int, TextTemplate] | None:
        """Следующий/предыдущий по кругу; indices ограничивает перебор категорией."""
        count = len(self.templates)
        if count == 0:
            self.active_index = -1
            return None
        if indices is None:
            pool = list(range(count))
        else:
            pool = [i for i in indices if 0 <= i < count]
        if not pool:
            return None
        old_index = self.active_index
        step = 1 if delta >= 0 else -1
        if old_index in pool:
            new_index = pool[(pool.index(old_index) + step) % len(pool)]
        else:
            new_index = pool[0] if step > 0 else pool[-1]
        self.active_index = new_index
        if self.active_index != old_index:
            self.save()
        return self.active_index, self.templates[self.active_index]

    # ---------- CRUD ----------

    def add(
        self,
        title: str,
        text: str,
        hotkey: str = "",
        group: str = "",
        auto_capture: bool = False,
        auto_capture_delay_seconds: int = AUTO_CAPTURE_DELAY_DEFAULT,
        auto_group: bool = False,
    ) -> TextTemplate:
        template_id = new_template_id()
        while self.get(template_id) is not None:
            template_id = new_template_id()
        tpl = TextTemplate(
            id=template_id,
            title=(title or "").strip() or "Без названия",
            text=text or "",
            hotkey=normalize_optional_hotkey(hotkey),
            group=(group or "").strip(),
            auto_capture=bool(auto_capture),
            auto_capture_delay_seconds=normalize_auto_capture_delay(
                auto_capture_delay_seconds
            ),
            auto_group=bool(auto_group),
        )
        self.templates.append(tpl)
        if self.active_index < 0:
            self.active_index = len(self.templates) - 1
        self._normalize_active()
        self._ensure_active_in_category()
        self.save()
        return tpl

    def update(
        self,
        template_id: str,
        *,
        title: str,
        text: str,
        hotkey: str = "",
        group: str = "",
        auto_capture: bool = False,
        auto_capture_delay_seconds: int = AUTO_CAPTURE_DELAY_DEFAULT,
        auto_group: bool = False,
    ) -> TextTemplate | None:
        tpl = self.get(template_id)
        if tpl is None:
            return None
        tpl.title = (title or "").strip() or "Без названия"
        tpl.text = text or ""
        tpl.hotkey = normalize_optional_hotkey(hotkey)
        tpl.group = (group or "").strip()
        tpl.auto_capture = bool(auto_capture)
        tpl.auto_capture_delay_seconds = normalize_auto_capture_delay(
            auto_capture_delay_seconds
        )
        tpl.auto_group = bool(auto_group)
        if self.active_category and self.active_category not in self.categories():
            self.active_category = ""
        self._ensure_active_in_category()
        self.save()
        return tpl

    def delete(self, template_id: str) -> bool:
        index = self.index_of(template_id)
        if index < 0:
            return False
        was_active = index == self.active_index
        del self.templates[index]
        if not self.templates:
            self.active_index = -1
        elif was_active:
            self.active_index = min(index, len(self.templates) - 1)
        elif index < self.active_index:
            self.active_index -= 1
        self._normalize_active()
        if self.active_category and self.active_category not in self.categories():
            self.active_category = ""
        self._ensure_active_in_category()
        self.save()
        return True

    def move(
        self, index: int, delta: int, indices: list[int] | None = None
    ) -> bool:
        """Переставить шаблон на delta позиций в пределах indices (или всего списка)."""
        count = len(self.templates)
        if count == 0 or index < 0 or index >= count or delta == 0:
            return False
        if indices is None:
            indices = self.filtered_indices()
        pool = [i for i in indices if 0 <= i < count]
        if index not in pool:
            return False
        pos = pool.index(index)
        new_pos = pos + (1 if delta > 0 else -1)
        if new_pos < 0 or new_pos >= len(pool):
            return False
        new_index = pool[new_pos]
        active = self.active_template()
        active_id = active.id if active is not None else None
        self.templates[index], self.templates[new_index] = (
            self.templates[new_index],
            self.templates[index],
        )
        if active_id is not None:
            self.active_index = self.index_of(active_id)
        self._normalize_active()
        self._ensure_active_in_category()
        self.save()
        return True

    def update_settings(self, settings: TemplateSettings) -> None:
        settings.validate()
        self.settings = settings
        self.save()
