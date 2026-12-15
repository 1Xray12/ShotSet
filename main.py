from __future__ import annotations

import argparse
import ctypes
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from shotset.paths import build_paths, ensure_dirs


def enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def setup_logging(log_dir: Path, verbose: bool = False) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    file_handler = RotatingFileHandler(
        log_dir / "app.log",
        maxBytes=1_500_000,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)
    if verbose:
        console = logging.StreamHandler()
        console.setFormatter(fmt)
        root.addHandler(console)


def main() -> int:
    parser = argparse.ArgumentParser(description="ShotSet — игровые отчёты скриншотами")
    parser.add_argument("--data-root", help="Каталог данных (для тестов и портативной работы)")
    parser.add_argument("--verbose", action="store_true", help="Подробный лог")
    args = parser.parse_args()

    paths = build_paths(args.data_root)
    ensure_dirs(paths)
    setup_logging(paths.log_dir, args.verbose)
    log = logging.getLogger("shotset")
    enable_dpi_awareness()

    try:
        from shotset.ui import ShotSetApp
    except ImportError as exc:
        message = (
            "Не удалось загрузить зависимости.\n\n"
            f"{exc}\n\n"
            "Установите их командой:\n"
            "  py -3 -m pip install -r requirements.txt\n"
        )
        log.exception("Ошибка импорта GUI")
        try:
            import tkinter.messagebox as mb

            mb.showerror("ShotSet", message)
        except Exception:
            print(message, file=sys.stderr)
        return 2

    try:
        app = ShotSetApp(paths)
        log.info("ShotSet запущен. Каталог данных: %s", paths.root)
        app.mainloop()
        return 0
    except Exception:
        log.exception("Критическая ошибка")
        try:
            from tkinter import messagebox

            messagebox.showerror(
                "Критическая ошибка ShotSet",
                "Подробности записаны в logs/app.log:\n\n" + str(sys.exc_info()[1]),
            )
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
