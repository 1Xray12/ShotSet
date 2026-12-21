from __future__ import annotations

import logging
import sys
from pathlib import Path

log = logging.getLogger(__name__)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "ShotSet"


class AutostartError(RuntimeError):
    """Не удалось изменить запись автозагрузки Windows."""


def _winreg():
    if sys.platform != "win32":
        raise AutostartError("Автозапуск поддерживается только в Windows.")
    import winreg

    return winreg


def launch_command(
    data_root: Path | str | None = None,
    default_root: Path | str | None = None,
) -> str:
    """Команда, которая запускает ShotSet при входе в Windows."""
    if getattr(sys, "frozen", False):
        executable = Path(sys.executable).resolve()
        command = f'"{executable}"'
    else:
        executable = Path(sys.executable).resolve()
        # pythonw запускает GUI без лишнего консольного окна.
        pythonw = executable.with_name("pythonw.exe")
        if pythonw.exists():
            executable = pythonw
        main_py = Path(__file__).resolve().parent.parent / "main.py"
        command = f'"{executable}" "{main_py}"'
    if data_root is not None and default_root is not None:
        try:
            custom_root = Path(data_root).resolve()
            builtin_root = Path(default_root).resolve()
        except OSError:
            custom_root = builtin_root = None
        if custom_root is not None and custom_root != builtin_root:
            command += f' --data-root "{custom_root}"'
    return command


def registered_command(value_name: str = VALUE_NAME) -> str | None:
    """Текущая команда автозапуска из реестра или None, если записи нет."""
    try:
        winreg = _winreg()
    except AutostartError:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            value, _kind = winreg.QueryValueEx(key, value_name)
    except FileNotFoundError:
        return None
    except OSError as exc:
        log.warning("Не удалось прочитать автозапуск ShotSet: %s", exc)
        return None
    text = str(value).strip()
    return text or None


def is_enabled(value_name: str = VALUE_NAME) -> bool:
    return registered_command(value_name) is not None


def set_enabled(
    enabled: bool,
    command: str = "",
    value_name: str = VALUE_NAME,
) -> None:
    """Включить или выключить автозапуск текущего пользователя."""
    winreg = _winreg()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                if not command.strip():
                    raise AutostartError("Не задана команда запуска ShotSet.")
                winreg.SetValueEx(key, value_name, 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, value_name)
                except FileNotFoundError:
                    pass
    except AutostartError:
        raise
    except OSError as exc:
        action = "включить" if enabled else "выключить"
        raise AutostartError(f"Не удалось {action} автозапуск ShotSet: {exc}") from exc
