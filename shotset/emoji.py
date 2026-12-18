from __future__ import annotations

# Каталог смайликов для палитры в редакторе шаблонов. Все символы — обычный
# Unicode: они сохраняются в data/templates.json (UTF-8) и копируются в буфер
# обмена как UTF-16 (CF_UNICODETEXT), поэтому корректно вставляются в игры.
EMOJI_CATEGORIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "Эмоции",
        (
            "😀", "😃", "😄", "😁", "😆", "😅", "😂", "🤣",
            "😊", "😇", "🙂", "😉", "😍", "🥰", "😘", "😋",
            "😜", "🤪", "🤔", "🤨", "😐", "😶", "🙄", "😏",
            "😣", "😥", "😢", "😭", "😤", "😠", "😡", "🤯",
            "😳", "🥵", "🥶", "😱", "😨", "🤗", "🤭", "😎",
        ),
    ),
    (
        "Жесты",
        (
            "👍", "👎", "👌", "✌️", "🤞", "🤟", "🤘", "🤙",
            "👈", "👉", "👆", "👇", "☝️", "✋", "🤚", "🖐️",
            "🖖", "👋", "🤝", "🙏", "💪", "🫡", "👏", "🙌",
            "👐", "🤲", "🫶", "💃", "🕺", "👯", "🥳", "🤓",
            "🫠", "🙃", "🤠", "🥷", "🧑", "🧒", "👦", "👧",
        ),
    ),
    (
        "Праздник",
        (
            "🎄", "🎅", "🤶", "🦌", "⛄", "☃️", "❄️", "🌨️",
            "🧦", "🛷", "🎁", "🎉", "🎊", "✨", "🌟", "⭐",
            "🕯️", "🔔", "🎶", "🎵", "🥂", "🍾", "🎂", "🍰",
            "🍬", "🍭", "🍪", "🍫", "🥛", "🍊", "🍎", "🎆",
            "🎇", "🧨", "🕰️", "🎈", "🎀", "🍗", "🥗", "🧣",
        ),
    ),
    (
        "RP и события",
        (
            "🚨", "⚠️", "🛑", "🚔", "🚓", "🚑", "🚒", "🏥",
            "💰", "💵", "💸", "🏦", "🔫", "🔪", "💣", "💥",
            "🩸", "💀", "☠️", "👻", "👽", "🤖", "🐕", "🐈",
            "🐺", "🐻", "🦁", "🐉", "🦅", "🕊️", "🚗", "🚙",
            "🚚", "🏍️", "🚁", "🏠", "🏢", "🌆", "🌃", "🌙",
            "☀️", "🌧️", "⛈️", "🌪️", "🔥", "💧", "🌊", "🗺️",
        ),
    ),
    (
        "Символы",
        (
            "❤️", "🧡", "💛", "💚", "💙", "💜", "🖤", "🤍",
            "💔", "❣️", "💕", "💞", "💓", "💗", "💖", "✅",
            "❌", "⭕", "🚫", "❗", "❓", "‼️", "⁉️", "➕",
            "➖", "➗", "✖️", "🔴", "🟠", "🟡", "🟢", "🔵",
            "🟣", "⚫", "⚪", "⬛", "⬜", "🔺", "🔻", "🔶",
        ),
    ),
)

EMOJI_FONT_FAMILY = "Segoe UI Emoji"

_EMOJI_PICKER_SIZE = 22
_EMOJI_PICKER_CELL = 28
_COLOR_FONT = None
_COLOR_FONT_SIZE = 0
_COLOR_FONT_FAILED = False
_COLOR_CACHE: dict[tuple[str, int], object] = {}


def emoji_font(size: int = 13):
    """Шрифт для кнопок палитры смайликов (Segoe UI Emoji есть в Windows)."""
    return (EMOJI_FONT_FAMILY, size)


def _emoji_font_path() -> str:
    import os

    windir = os.environ.get("WINDIR") or r"C:\Windows"
    return os.path.join(windir, "Fonts", "seguiemj.ttf")


def color_emoji_image(emoji: str, size: int = 28):
    """Цветная RGBA-картинка смайлика для палитры (Pillow + Segoe UI Emoji).

    Tk сам по себе умеет рисовать только одноцветные контуры эмодзи, поэтому
    для палитры смайлики рендерятся в цвете через Pillow (COLR-шрифт Windows)
    и вставляются в кнопки как картинки. Если Pillow или шрифт недоступны,
    возвращается None — интерфейс откатывается на обычные текстовые кнопки.
    """
    global _COLOR_FONT, _COLOR_FONT_SIZE, _COLOR_FONT_FAILED
    key = (emoji, int(size))
    cached = _COLOR_CACHE.get(key)
    if cached is not None:
        return cached
    if _COLOR_FONT_FAILED:
        return None
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:
        _COLOR_FONT_FAILED = True
        return None
    try:
        if _COLOR_FONT is None or _COLOR_FONT_SIZE != _EMOJI_PICKER_SIZE:
            _COLOR_FONT = ImageFont.truetype(_emoji_font_path(), _EMOJI_PICKER_SIZE)
            _COLOR_FONT_SIZE = _EMOJI_PICKER_SIZE
        # Рисуем на холсте с запасом: у цветных глифов разный левый отступ,
        # поэтому фиксированное смещение даёт ровную сетку без обрезки.
        canvas = Image.new("RGBA", (40, 32), (0, 0, 0, 0))
        draw = ImageDraw.Draw(canvas)
        draw.text((4, 4), emoji, font=_COLOR_FONT, embedded_color=True)
        cell = canvas.crop((4, 0, 4 + _EMOJI_PICKER_CELL, _EMOJI_PICKER_CELL))
        if cell.getbbox() is None:
            return None
        if int(size) != _EMOJI_PICKER_CELL:
            cell = cell.resize((int(size), int(size)), Image.LANCZOS)
        _COLOR_CACHE[key] = cell
        return cell
    except Exception:
        _COLOR_FONT_FAILED = True
        return None
