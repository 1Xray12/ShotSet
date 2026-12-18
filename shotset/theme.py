from __future__ import annotations

DEFAULT_THEME = "midnight"

THEME_ORDER: tuple[str, ...] = (
    "midnight",
    "graphite",
    "amethyst",
    "emerald",
    "sunset",
    "newyear",
)

THEME_NAMES: dict[str, str] = {
    "midnight": "Синяя",
    "graphite": "Графит",
    "amethyst": "Аметист",
    "emerald": "Изумруд",
    "sunset": "Закат",
    "newyear": "Новогодняя",
}

THEMES: dict[str, dict[str, str]] = {
    "midnight": {
        "bg": "#0E1118",
        "sidebar": "#131820",
        "card": "#191F2A",
        "card_hover": "#1F2633",
        "card_border": "#283040",
        "accent": "#5B8CFF",
        "accent_hover": "#719BFF",
        "accent_soft": "#1B2A4A",
        "text": "#EDF0F7",
        "muted": "#8C97A9",
        "muted_dark": "#637086",
        "success": "#63D69B",
        "success_bg": "#152A22",
        "warning": "#FFC466",
        "warning_bg": "#2D2416",
        "danger": "#FF7A86",
        "danger_bg": "#2D181D",
        "button": "#222A38",
        "button_hover": "#2C3647",
        "input": "#0F141C",
        "stroke": "#2A3242",
        "footer": "#10141B",
        "scrollbar": "#2B3445",
        "scrollbar_hover": "#3A455B",
        "footer_border": "#1B2230",
        "danger_hover": "#43222A",
        "on_accent": "#FFFFFF",
    },
    "graphite": {
        "bg": "#101216",
        "sidebar": "#15181D",
        "card": "#1B1F25",
        "card_hover": "#22272F",
        "card_border": "#2A3038",
        "accent": "#38BDF8",
        "accent_hover": "#5CCBFA",
        "accent_soft": "#12303D",
        "text": "#EEF2F7",
        "muted": "#96A3B5",
        "muted_dark": "#6B7889",
        "success": "#5FD39A",
        "success_bg": "#142A23",
        "warning": "#FFC857",
        "warning_bg": "#2C2515",
        "danger": "#FF7B85",
        "danger_bg": "#2C191D",
        "button": "#232930",
        "button_hover": "#2E363F",
        "input": "#0F1215",
        "stroke": "#2C343D",
        "footer": "#111418",
        "scrollbar": "#2E3640",
        "scrollbar_hover": "#3C4653",
        "footer_border": "#1E242B",
        "danger_hover": "#432228",
        "on_accent": "#06141C",
    },
    "amethyst": {
        "bg": "#120F1B",
        "sidebar": "#171324",
        "card": "#1E1930",
        "card_hover": "#261F3C",
        "card_border": "#322A4D",
        "accent": "#A78BFA",
        "accent_hover": "#BCA5FF",
        "accent_soft": "#2A2049",
        "text": "#F1EDFA",
        "muted": "#9D94B8",
        "muted_dark": "#6F6689",
        "success": "#6EE7B7",
        "success_bg": "#162B28",
        "warning": "#FCD34D",
        "warning_bg": "#2E2716",
        "danger": "#FB7185",
        "danger_bg": "#301A24",
        "button": "#262040",
        "button_hover": "#312951",
        "input": "#100D19",
        "stroke": "#322A4D",
        "footer": "#100D19",
        "scrollbar": "#352C52",
        "scrollbar_hover": "#463B69",
        "footer_border": "#241E38",
        "danger_hover": "#462430",
        "on_accent": "#140F22",
    },
    "emerald": {
        "bg": "#0B1310",
        "sidebar": "#0F1915",
        "card": "#14211B",
        "card_hover": "#1A2A22",
        "card_border": "#22362C",
        "accent": "#34D399",
        "accent_hover": "#52E0AB",
        "accent_soft": "#123127",
        "text": "#ECF5F0",
        "muted": "#8FA9A0",
        "muted_dark": "#637D74",
        "success": "#7EE2A8",
        "success_bg": "#143024",
        "warning": "#FFCF66",
        "warning_bg": "#2D2716",
        "danger": "#FF8088",
        "danger_bg": "#2E1A1E",
        "button": "#1B2B24",
        "button_hover": "#243930",
        "input": "#0A120F",
        "stroke": "#243A30",
        "footer": "#0A110E",
        "scrollbar": "#294238",
        "scrollbar_hover": "#36574A",
        "footer_border": "#182A22",
        "danger_hover": "#43262B",
        "on_accent": "#06140F",
    },
    "sunset": {
        "bg": "#161011",
        "sidebar": "#1C1416",
        "card": "#241A1C",
        "card_hover": "#2D2124",
        "card_border": "#3A2A2E",
        "accent": "#FF8A4C",
        "accent_hover": "#FFA26E",
        "accent_soft": "#3B2318",
        "text": "#FAF0EA",
        "muted": "#B49C94",
        "muted_dark": "#856E68",
        "success": "#7ADFA0",
        "success_bg": "#172B21",
        "warning": "#FFD166",
        "warning_bg": "#322817",
        "danger": "#FF7480",
        "danger_bg": "#341B20",
        "button": "#2E2225",
        "button_hover": "#3A2B2F",
        "input": "#120C0D",
        "stroke": "#3A2B2F",
        "footer": "#130D0E",
        "scrollbar": "#3D2D31",
        "scrollbar_hover": "#4E3A3F",
        "footer_border": "#2A1E21",
        "danger_hover": "#4A2329",
        "on_accent": "#1E0F06",
    },
    # Праздничная тёмно-зелёная палитра: хвойный фон, золотой акцент,
    # красные акценты опасности и снежно-белый текст.
    "newyear": {
        "bg": "#0B1512",
        "sidebar": "#0F1D18",
        "card": "#14261F",
        "card_hover": "#1B3128",
        "card_border": "#2C4A3E",
        "accent": "#F2C14E",
        "accent_hover": "#FFD77A",
        "accent_soft": "#3A2E14",
        "text": "#F4F8F3",
        "muted": "#9DB3A9",
        "muted_dark": "#70887D",
        "success": "#6FDD9C",
        "success_bg": "#143326",
        "warning": "#FFD166",
        "warning_bg": "#332812",
        "danger": "#F87171",
        "danger_bg": "#35191C",
        "button": "#1F342C",
        "button_hover": "#29463B",
        "input": "#09110E",
        "stroke": "#2C4A3E",
        "footer": "#09120F",
        "scrollbar": "#2F4D41",
        "scrollbar_hover": "#3F6254",
        "footer_border": "#1B3129",
        "danger_hover": "#4B2327",
        "on_accent": "#1B1404",
    },
}

# Текущая палитра. Словарь меняется на месте, чтобы все модули, импортировавшие
# COLORS, сразу видели выбранную тему.
COLORS: dict[str, str] = {}
STATUS_COLORS: dict[str, str] = {}

FONT_UI = "Segoe UI"
FONT_ICON = "Segoe UI Symbol"


def normalize_theme(name: str | None) -> str:
    return name if name in THEMES else DEFAULT_THEME


def theme_label(name: str | None) -> str:
    return THEME_NAMES.get(normalize_theme(name), THEME_NAMES[DEFAULT_THEME])


def theme_mode(name: str | None = None) -> str:
    """Режим CustomTkinter для темы. Все темы пока тёмные."""
    return "dark"


def apply_theme(name: str | None) -> str:
    key = normalize_theme(name)
    COLORS.clear()
    COLORS.update(THEMES[key])
    STATUS_COLORS.clear()
    STATUS_COLORS.update(
        {
            "info": COLORS["muted"],
            "accent": COLORS["accent"],
            "success": COLORS["success"],
            "warning": COLORS["warning"],
            "error": COLORS["danger"],
            "muted": COLORS["muted_dark"],
        }
    )
    return key


_FONT_CACHE: dict[tuple[int, str, bool], object] = {}


def font(size: int, weight: str = "normal", underline: bool = False):
    """Возвращает переиспользуемый CTkFont: не создаёт новый объект и Tk-шрифт
    при каждой перерисовке интерфейса."""
    key = (size, weight, underline)
    cached = _FONT_CACHE.get(key)
    if cached is None:
        import customtkinter as ctk

        cached = ctk.CTkFont(family=FONT_UI, size=size, weight=weight, underline=underline)
        _FONT_CACHE[key] = cached
    return cached


apply_theme(DEFAULT_THEME)
