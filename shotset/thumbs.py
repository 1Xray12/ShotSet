from __future__ import annotations

import logging
import os
import threading
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .paths import AppPaths
from .storage import Frame

log = logging.getLogger(__name__)

THUMB_SIZE = (480, 270)


class ThumbnailCache:
    def __init__(self, paths: AppPaths):
        self.paths = paths
        self.paths.thumbs_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._placeholder: Image.Image | None = None

    def path_for(self, frame_id: str) -> Path:
        return self.paths.thumbs_dir / f"{frame_id}.jpg"

    def ensure(self, frame: Frame, source: Path | None = None) -> Path | None:
        dest = self.path_for(frame.id)
        if dest.exists() and dest.stat().st_size > 0:
            return dest
        src = source or (self.paths.root / frame.path)
        with self._lock:
            if dest.exists() and dest.stat().st_size > 0:
                return dest
            try:
                self._create(src, dest)
                return dest
            except Exception:
                log.exception("Не удалось создать миниатюру для %s", src)
                return None

    def remove(self, frame_id: str) -> None:
        try:
            self.path_for(frame_id).unlink(missing_ok=True)
        except OSError:
            log.exception("Не удалось удалить миниатюру %s", frame_id)

    def _create(self, source: Path, dest: Path) -> None:
        if not source.exists():
            raise FileNotFoundError(source)
        with Image.open(source) as raw:
            img = ImageOps.exif_transpose(raw).convert("RGB")
            img.thumbnail(THUMB_SIZE, Image.Resampling.LANCZOS)
            canvas = Image.new("RGB", THUMB_SIZE, (17, 22, 30))
            x = (THUMB_SIZE[0] - img.width) // 2
            y = (THUMB_SIZE[1] - img.height) // 2
            canvas.paste(img, (x, y))
        tmp = dest.with_suffix(".tmp.jpg")
        canvas.save(tmp, "JPEG", quality=84, optimize=False)
        os.replace(tmp, dest)

    def get_image(self, frame: Frame, source: Path | None = None) -> tuple[Image.Image, bool]:
        thumb = self.ensure(frame, source)
        if thumb:
            try:
                with Image.open(thumb) as img:
                    return img.convert("RGB").copy(), True
            except Exception:
                log.exception("Не удалось открыть миниатюру %s", thumb)
        return self.get_placeholder().copy(), False

    def get_placeholder(self) -> Image.Image:
        if self._placeholder is None:
            img = Image.new("RGB", THUMB_SIZE, (17, 22, 30))
            draw = ImageDraw.Draw(img)
            draw.rounded_rectangle((155, 75, 325, 195), radius=16, outline=(71, 82, 102), width=3)
            draw.ellipse((215, 115, 265, 165), outline=(88, 101, 124), width=3)
            try:
                font = ImageFont.truetype("segoeui.ttf", 18)
            except OSError:
                font = ImageFont.load_default()
            text = "файл не найден"
            box = draw.textbbox((0, 0), text, font=font)
            tw = box[2] - box[0]
            draw.text(((THUMB_SIZE[0] - tw) / 2, 205), text, fill=(120, 133, 154), font=font)
            self._placeholder = img
        return self._placeholder
