from __future__ import annotations

import logging
import os
import threading
from collections import OrderedDict
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .paths import AppPaths
from .storage import Frame

log = logging.getLogger(__name__)

THUMB_SIZE = (480, 270)
_PLACEHOLDER_BG = (17, 22, 30)
_CACHE_LIMIT = 512


class ThumbnailCache:
    def __init__(self, paths: AppPaths):
        self.paths = paths
        self.paths.thumbs_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._cache_lock = threading.Lock()
        # Готовые изображения в нужном размере отображения: (frame_id, size) -> PIL.Image.
        self._cache: OrderedDict[tuple[str, tuple[int, int] | None], Image.Image] = OrderedDict()
        self._placeholder: Image.Image | None = None
        self._placeholder_cache: dict[tuple[int, int], Image.Image] = {}

    def path_for(self, frame_id: str) -> Path:
        return self.paths.thumbs_dir / f"{frame_id}.jpg"

    # ---------- in-memory cache ----------

    def _cache_get(self, key: tuple[str, tuple[int, int] | None]) -> Image.Image | None:
        with self._cache_lock:
            image = self._cache.get(key)
            if image is not None:
                self._cache.move_to_end(key)
            return image

    def _cache_put(self, key: tuple[str, tuple[int, int] | None], image: Image.Image) -> None:
        with self._cache_lock:
            self._cache[key] = image
            self._cache.move_to_end(key)
            while len(self._cache) > _CACHE_LIMIT:
                self._cache.popitem(last=False)

    def invalidate(self, frame_id: str) -> None:
        with self._cache_lock:
            for key in [k for k in self._cache if k[0] == frame_id]:
                self._cache.pop(key, None)

    def clear(self) -> None:
        """Сбросить in-memory кэш готовых миниатюр (файлы на диске не трогаются)."""
        with self._cache_lock:
            self._cache.clear()

    # ---------- file thumbnails ----------

    def ensure(
        self,
        frame: Frame,
        source: Path | None = None,
        source_image: Image.Image | None = None,
    ) -> Path | None:
        dest = self.path_for(frame.id)
        if dest.exists() and dest.stat().st_size > 0:
            return dest
        src = source or (self.paths.root / frame.path)
        with self._lock:
            if dest.exists() and dest.stat().st_size > 0:
                return dest
            try:
                if source_image is not None:
                    self._create_from_image(source_image, dest)
                else:
                    self._create(src, dest)
                self.invalidate(frame.id)
                return dest
            except Exception:
                log.exception("Не удалось создать миниатюру для %s", src)
                return None

    def remove(self, frame_id: str) -> None:
        self.invalidate(frame_id)
        try:
            self.path_for(frame_id).unlink(missing_ok=True)
        except OSError:
            log.exception("Не удалось удалить миниатюру %s", frame_id)

    def _create(self, source: Path, dest: Path) -> None:
        if not source.exists():
            raise FileNotFoundError(source)
        with Image.open(source) as raw:
            image = ImageOps.exif_transpose(raw).convert("RGB")
        self._create_from_image(image, dest)

    def _create_from_image(self, image: Image.Image, dest: Path) -> None:
        img = image.convert("RGB")
        img.thumbnail(THUMB_SIZE, Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", THUMB_SIZE, _PLACEHOLDER_BG)
        x = (THUMB_SIZE[0] - img.width) // 2
        y = (THUMB_SIZE[1] - img.height) // 2
        canvas.paste(img, (x, y))
        tmp = dest.with_suffix(".tmp.jpg")
        canvas.save(tmp, "JPEG", quality=84, optimize=False)
        os.replace(tmp, dest)

    @staticmethod
    def _load_fitted(thumb: Path, size: tuple[int, int] | None) -> Image.Image:
        with Image.open(thumb) as img:
            result = img.convert("RGB")
        if size is not None and result.size != tuple(size):
            result = result.resize(tuple(size), Image.Resampling.BILINEAR)
        return result

    # ---------- images for UI ----------

    def get_image(
        self,
        frame: Frame,
        source: Path | None = None,
        size: tuple[int, int] | None = None,
    ) -> tuple[Image.Image, bool]:
        """Вернуть PIL-изображение миниатюры (при необходимости уменьшенное до
        размера отображения). Результат кэшируется в памяти, чтобы не открывать
        JPEG с диска при каждой перерисовке."""
        key = (frame.id, tuple(size) if size is not None else None)
        cached = self._cache_get(key)
        if cached is not None:
            return cached, True
        thumb = self.ensure(frame, source)
        if thumb:
            try:
                image = self._load_fitted(thumb, size)
                self._cache_put(key, image)
                return image, True
            except Exception:
                log.exception("Не удалось открыть миниатюру %s", thumb)
        placeholder = self.get_placeholder()
        if size is not None and placeholder.size != tuple(size):
            size_key = tuple(size)
            resized = self._placeholder_cache.get(size_key)
            if resized is None:
                resized = placeholder.resize(size_key, Image.Resampling.BILINEAR)
                self._placeholder_cache[size_key] = resized
            placeholder = resized
        return placeholder, False

    def get_placeholder(self) -> Image.Image:
        if self._placeholder is None:
            img = Image.new("RGB", THUMB_SIZE, _PLACEHOLDER_BG)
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
