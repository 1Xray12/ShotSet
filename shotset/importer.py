from __future__ import annotations

import logging
import os
import secrets
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Sequence

from PIL import Image, ImageOps, UnidentifiedImageError

from .config import AppConfig
from .paths import AppPaths, from_stored_path, to_stored_path
from .storage import Frame
from .thumbs import ThumbnailCache

log = logging.getLogger(__name__)

# Форматы, которые можно сохранить в captures без перекодирования:
# исходный файл копируется целиком (анимация GIF/WEBP и качество сохраняются).
_DIRECT_COPY_FORMATS: dict[str, str] = {
    "PNG": ".png",
    "JPEG": ".jpg",
    "WEBP": ".webp",
    "GIF": ".gif",
    "BMP": ".bmp",
}
_PNG_MODES = {"1", "L", "LA", "P", "RGB", "RGBA", "I"}
_CLIPBOARD_FORMATS: dict[str, tuple[str, str]] = {
    "png": (".png", "PNG"),
    "jpeg": (".jpg", "JPEG"),
    "webp": (".webp", "WEBP"),
}


class PhotoImportError(Exception):
    """Понятная пользователю причина, почему фото не добавлено."""


@dataclass(frozen=True)
class SkippedPhoto:
    name: str
    reason: str


@dataclass
class ImportBatch:
    frames: list[Frame] = field(default_factory=list)
    skipped: list[SkippedPhoto] = field(default_factory=list)

    @property
    def added(self) -> int:
        return len(self.frames)

    @property
    def skipped_count(self) -> int:
        return len(self.skipped)


def describe_import_error(exc: BaseException) -> str:
    if isinstance(exc, PhotoImportError):
        return str(exc)
    if isinstance(exc, FileNotFoundError):
        return "файл не найден"
    if isinstance(exc, PermissionError):
        return "нет доступа к файлу"
    if isinstance(exc, IsADirectoryError):
        return "это папка, а не файл"
    if isinstance(exc, Image.DecompressionBombError):
        return "слишком большое изображение"
    if isinstance(exc, UnidentifiedImageError):
        return "формат не распознан как изображение"
    if isinstance(exc, OSError):
        detail = exc.strerror or str(exc)
        return f"ошибка файла: {detail}" if detail else "ошибка файла"
    return str(exc) or exc.__class__.__name__


def _has_alpha(image: Image.Image) -> bool:
    if image.mode in ("RGBA", "LA", "PA", "RGBa"):
        return True
    if image.mode == "P" and "transparency" in image.info:
        return True
    return "A" in image.getbands()


def _png_ready(image: Image.Image) -> Image.Image:
    if image.mode in _PNG_MODES:
        return image
    return image.convert("RGB")


def _flatten_for_jpeg(image: Image.Image) -> Image.Image:
    if _has_alpha(image):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    if image.mode != "RGB":
        return image.convert("RGB")
    return image


class PhotoImporter:
    """Сохраняет фото (файлы или изображения из буфера) в captures и делает миниатюры.

    Метод import_batch не изменяет library.json: кадры возвращаются вызывающему
    коду, который добавляет их в набор через Library.add_imported_frames.
    """

    def __init__(self, paths: AppPaths, thumbs: ThumbnailCache, cfg: AppConfig):
        self.paths = paths
        self.thumbs = thumbs
        self.cfg = cfg

    # ---------- batch ----------

    def import_batch(
        self,
        files: Sequence[str | Path] = (),
        images: Sequence[Image.Image] = (),
        *,
        source: str = "drop",
    ) -> ImportBatch:
        batch = ImportBatch()
        base = datetime.now().astimezone()
        stamp = base.strftime("%Y%m%d_%H%M%S_%f")[:-3]
        kind = "paste" if source in ("paste", "clipboard") else "drop"
        seq = 0
        for raw_path in files:
            seq += 1
            src = Path(raw_path)
            label = src.name or str(src)
            try:
                frame = self._import_file(
                    src, kind, stamp, seq, self._iso_time(base, seq)
                )
            except Exception as exc:
                reason = describe_import_error(exc)
                log.warning("Фото «%s» не добавлено: %s", src, reason)
                log.debug("Подробности ошибки импорта «%s»", src, exc_info=True)
                batch.skipped.append(SkippedPhoto(label, reason))
            else:
                batch.frames.append(frame)
        image_list = list(images)
        for idx, image in enumerate(image_list):
            seq += 1
            label = (
                "Изображение из буфера"
                if len(image_list) == 1
                else f"Изображение из буфера #{idx + 1}"
            )
            try:
                frame = self._import_pil(
                    image, kind, stamp, seq, self._iso_time(base, seq)
                )
            except Exception as exc:
                reason = describe_import_error(exc)
                log.warning("%s не добавлено: %s", label, reason)
                log.debug("Подробности ошибки импорта из буфера", exc_info=True)
                batch.skipped.append(SkippedPhoto(label, reason))
            else:
                batch.frames.append(frame)
        return batch

    # ---------- helpers ----------

    @staticmethod
    def _iso_time(base: datetime, index: int) -> str:
        return (base + timedelta(milliseconds=index)).isoformat(timespec="milliseconds")

    def discard(self, frames: Sequence[Frame]) -> None:
        """Удалить файлы и миниатюры импортированных кадров (откат импорта)."""
        for frame in frames:
            self._safe_unlink(from_stored_path(self.paths.root, frame.path))
            self.thumbs.remove(frame.id)

    def _new_dest(self, kind: str, stamp: str, seq: int, suffix: str) -> Path:
        self.paths.captures_dir.mkdir(parents=True, exist_ok=True)
        for _ in range(30):
            dest = self.paths.captures_dir / (
                f"{kind}_{stamp}_{seq:02d}_{secrets.token_hex(2)}{suffix}"
            )
            if not dest.exists():
                return dest
        raise PhotoImportError("не удалось подобрать имя файла в папке captures")

    def _new_frame(
        self,
        dest: Path,
        captured_at: str,
        width: int,
        height: int,
        *,
        stamp: str,
        seq: int,
    ) -> Frame:
        return Frame(
            id=f"f_{stamp}_{seq:02d}_{secrets.token_hex(4)}",
            path=to_stored_path(self.paths.root, dest),
            captured_at=captured_at,
            width=width,
            height=height,
            size_bytes=0,
        )

    @staticmethod
    def _safe_unlink(path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            log.debug("Не удалось удалить временный файл %s", path, exc_info=True)

    @staticmethod
    def _copy_atomic(source: Path, dest: Path) -> None:
        tmp = dest.with_name(dest.name + ".part")
        try:
            shutil.copyfile(source, tmp)
            os.replace(tmp, dest)
        except Exception:
            PhotoImporter._safe_unlink(tmp)
            raise

    @staticmethod
    def _save_atomic(image: Image.Image, dest: Path, fmt: str, **kwargs) -> None:
        tmp = dest.with_name(dest.name + ".part")
        try:
            image.save(tmp, fmt, **kwargs)
            os.replace(tmp, dest)
        except Exception:
            PhotoImporter._safe_unlink(tmp)
            raise

    # ---------- файлы ----------

    def _import_file(
        self,
        src: Path,
        kind: str,
        stamp: str,
        seq: int,
        captured_at: str,
    ) -> Frame:
        if not src.exists():
            raise PhotoImportError("файл не найден")
        if not src.is_file():
            raise PhotoImportError("это папка, а не файл")
        try:
            if src.stat().st_size == 0:
                raise PhotoImportError("пустой файл")
        except OSError as exc:
            raise PhotoImportError(describe_import_error(exc)) from exc

        try:
            with Image.open(src) as raw:
                # exif_transpose заодно полностью декодирует первый кадр:
                # повреждённые и не-изображения отсеиваются до копирования.
                display = ImageOps.exif_transpose(raw)
                source_format = str(raw.format or "").upper()
        except UnidentifiedImageError as exc:
            raise PhotoImportError("формат не распознан как изображение") from exc
        except Image.DecompressionBombError as exc:
            raise PhotoImportError("слишком большое изображение") from exc
        except PermissionError as exc:
            raise PhotoImportError("нет доступа к файлу") from exc
        except OSError as exc:
            if isinstance(exc, FileNotFoundError):
                raise PhotoImportError("файл не найден") from exc
            raise PhotoImportError("не удалось прочитать файл как изображение") from exc

        direct_copy = source_format in _DIRECT_COPY_FORMATS
        if direct_copy:
            suffix = _DIRECT_COPY_FORMATS[source_format]
        elif source_format in ("JPEG", "MPO"):
            suffix = ".jpg"
        else:
            suffix = ".png"

        dest = self._new_dest(kind, stamp, seq, suffix)
        frame = self._new_frame(
            dest,
            captured_at,
            display.width,
            display.height,
            stamp=stamp,
            seq=seq,
        )
        try:
            if direct_copy:
                # Копируем исходный файл целиком: без пережатия и потери анимации.
                self._copy_atomic(src, dest)
                saved_image = display
            else:
                saved_image = self._convert_and_save(display, source_format, dest)
            frame.size_bytes = dest.stat().st_size
            thumb = self.thumbs.ensure(frame, dest, source_image=saved_image)
            if not thumb:
                raise PhotoImportError("не удалось подготовить миниатюру")
        except Exception:
            self._safe_unlink(dest)
            self.thumbs.remove(frame.id)
            raise
        return frame

    def _convert_and_save(
        self, image: Image.Image, source_format: str, dest: Path
    ) -> Image.Image:
        if source_format in ("JPEG", "MPO"):
            out = _flatten_for_jpeg(image)
            self._save_atomic(out, dest, "JPEG", quality=95, optimize=False)
            return out
        out = _png_ready(image)
        self._save_atomic(out, dest, "PNG", compress_level=6)
        return out

    # ---------- буфер обмена ----------

    def _import_pil(
        self,
        image: Image.Image,
        kind: str,
        stamp: str,
        seq: int,
        captured_at: str,
    ) -> Frame:
        if not isinstance(image, Image.Image):
            raise PhotoImportError("в буфере обмена не изображение")
        try:
            display = ImageOps.exif_transpose(image)
        except Exception as exc:
            raise PhotoImportError("не удалось прочитать изображение из буфера") from exc
        fmt_key = str(self.cfg.image_format or "png").lower()
        if fmt_key not in _CLIPBOARD_FORMATS:
            fmt_key = "png"
        suffix, pil_format = _CLIPBOARD_FORMATS[fmt_key]
        quality = max(1, min(100, int(self.cfg.image_quality or 90)))
        has_alpha = _has_alpha(display)

        dest = self._new_dest(kind, stamp, seq, suffix)
        frame = self._new_frame(
            dest,
            captured_at,
            display.width,
            display.height,
            stamp=stamp,
            seq=seq,
        )
        try:
            if pil_format == "JPEG":
                out = _flatten_for_jpeg(display)
                self._save_atomic(
                    out,
                    dest,
                    "JPEG",
                    quality=quality,
                    optimize=False,
                    progressive=False,
                )
            elif pil_format == "WEBP":
                out = (
                    display.convert("RGBA")
                    if has_alpha
                    else _flatten_for_jpeg(display)
                )
                self._save_atomic(out, dest, "WEBP", quality=quality, method=1)
            else:
                out = _png_ready(display)
                self._save_atomic(out, dest, "PNG", compress_level=1)
            frame.size_bytes = dest.stat().st_size
            thumb = self.thumbs.ensure(frame, dest, source_image=out)
            if not thumb:
                raise PhotoImportError("не удалось подготовить миниатюру")
        except Exception:
            self._safe_unlink(dest)
            self.thumbs.remove(frame.id)
            raise
        return frame
