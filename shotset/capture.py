from __future__ import annotations

import logging
import secrets
import threading
from datetime import datetime
from pathlib import Path

import mss
from PIL import Image

from .config import AppConfig
from .paths import AppPaths, to_stored_path
from .sounds import play_sound, sounds_cache_dir
from .storage import Frame, now_iso
from .thumbs import ThumbnailCache

log = logging.getLogger(__name__)

_EXT_FORMAT = {"png": (".png", "PNG"), "jpeg": (".jpg", "JPEG"), "webp": (".webp", "WEBP")}


class CaptureService:
    def __init__(self, paths: AppPaths, thumbs: ThumbnailCache):
        self.paths = paths
        self.thumbs = thumbs
        self._lock = threading.Lock()

    def capture(self, cfg: AppConfig) -> Frame:
        with self._lock:
            now = datetime.now().astimezone()
            stamp = now.strftime("%Y%m%d_%H%M%S_%f")[:-3]
            fid = f"f_{stamp}_{secrets.token_hex(3)}"
            ext, _ = _EXT_FORMAT.get(cfg.image_format, (".png", "PNG"))
            dest = self.paths.captures_dir / f"shot_{stamp}_{secrets.token_hex(2)}{ext}"
            dest.parent.mkdir(parents=True, exist_ok=True)

            with mss.mss() as sct:
                monitors = sct.monitors
                if not monitors:
                    raise RuntimeError("Не удалось определить экран")
                if cfg.capture_monitor == "all":
                    monitor = monitors[0]
                else:
                    monitor = monitors[1] if len(monitors) > 1 else monitors[0]
                raw = sct.grab(monitor)
                image = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

            play_sound(
                "capture",
                self.paths.assets_dir,
                cfg.sounds_enabled,
                cfg.capture_sound_volume,
                sounds_cache_dir(self.paths.data_dir),
            )
            image = self._save_image(image, dest, cfg)
            frame = Frame(
                id=fid,
                path=to_stored_path(self.paths.root, dest),
                captured_at=now_iso(),
                width=image.width,
                height=image.height,
                size_bytes=dest.stat().st_size if dest.exists() else 0,
            )
            try:
                # Миниатюра делается из уже готового кадра в памяти, без повторного
                # чтения и декодирования сохранённого файла с диска.
                self.thumbs.ensure(frame, dest, source_image=image)
            except Exception:
                log.exception("Не удалось подготовить миниатюру")
            return frame

    @staticmethod
    def _save_image(image: Image.Image, dest: Path, cfg: AppConfig) -> Image.Image:
        if cfg.image_format == "jpeg":
            image.convert("RGB").save(
                dest,
                "JPEG",
                quality=cfg.image_quality,
                optimize=False,
                progressive=False,
            )
        elif cfg.image_format == "webp":
            image.convert("RGB").save(
                dest,
                "WEBP",
                quality=cfg.image_quality,
                method=1,
            )
        else:
            # compress_level=1 сохраняет PNG заметно быстрее; на скриншотах
            # разница в размере небольшая.
            image.save(dest, "PNG", compress_level=1)
        return image
