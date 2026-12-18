from __future__ import annotations

import array
import logging
import os
import sys
import threading
import wave
from pathlib import Path

log = logging.getLogger(__name__)

try:
    import winsound
except ImportError:  # pragma: no cover - Windows only project
    winsound = None  # type: ignore[assignment]

SOUND_FILES = {
    "capture": "click.wav",
    "archive": "archive.wav",
}

_cache_lock = threading.Lock()


def _scale_16bit(frames: bytes, gain: float) -> bytes:
    samples = array.array("h")
    samples.frombytes(frames)
    if sys.byteorder != "little":
        samples.byteswap()
    for index, value in enumerate(samples):
        samples[index] = max(-32768, min(32767, int(value * gain)))
    if sys.byteorder != "little":
        samples.byteswap()
    return samples.tobytes()


def _scale_8bit(frames: bytes, gain: float) -> bytes:
    scaled = bytearray(len(frames))
    for index, value in enumerate(frames):
        centered = value - 128
        scaled[index] = max(0, min(255, int(centered * gain) + 128))
    return bytes(scaled)


def _write_scaled_wav(source: Path, dest: Path, volume: int) -> bool:
    """Create a quieter copy of a PCM WAV file. Returns False if unsupported."""
    gain = max(0, min(100, volume)) / 100.0
    try:
        with wave.open(str(source), "rb") as src:
            channels = src.getnchannels()
            width = src.getsampwidth()
            rate = src.getframerate()
            comptype = src.getcomptype()
            frames = src.readframes(src.getnframes())
    except (OSError, wave.Error) as exc:
        log.debug("Не удалось прочитать звук %s: %s", source, exc)
        return False
    if comptype != "NONE":
        return False
    if width == 2:
        data = _scale_16bit(frames, gain)
    elif width == 1:
        data = _scale_8bit(frames, gain)
    else:
        return False

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f"{dest.name}.{os.getpid()}.tmp")
    try:
        with wave.open(str(tmp), "wb") as out:
            out.setnchannels(channels)
            out.setsampwidth(width)
            out.setframerate(rate)
            out.writeframes(data)
        os.replace(tmp, dest)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    return True


def _cached_path(
    name: str,
    source: Path,
    volume: int,
    cache_dir: Path | None,
) -> Path | None:
    if volume >= 100 or cache_dir is None:
        return None
    dest = cache_dir / f"{name}_{volume}.wav"
    try:
        if dest.is_file() and dest.stat().st_mtime >= source.stat().st_mtime:
            return dest
    except OSError:
        pass
    with _cache_lock:
        try:
            if dest.is_file() and dest.stat().st_mtime >= source.stat().st_mtime:
                return dest
        except OSError:
            pass
        if not _write_scaled_wav(source, dest, volume):
            return None
    return dest


def play_sound(
    name: str,
    assets_dir: Path,
    enabled: bool = True,
    volume: int = 100,
    cache_dir: Path | None = None,
) -> None:
    """Play a short UI sound without blocking Tk or the capture thread.

    Volume is applied per app by generating a scaled copy of the WAV file.
    The system mixer volume is not changed.
    """
    if not enabled or winsound is None:
        return
    try:
        volume = max(0, min(100, int(volume)))
    except (TypeError, ValueError):
        volume = 100
    if volume <= 0:
        return
    filename = SOUND_FILES.get(name)
    if not filename:
        return
    path = assets_dir / filename
    if not path.is_file():
        log.debug("Звуковой файл не найден: %s", path)
        return
    play_path = path
    cached = _cached_path(name, path, volume, cache_dir)
    if cached is not None:
        play_path = cached
    elif volume < 100:
        log.warning(
            "Не удалось подготовить звук %s громкостью %s%% (кэш: %s)",
            name,
            volume,
            cache_dir,
        )
        return
    try:
        winsound.PlaySound(
            str(play_path),
            winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
        )
        log.debug("Звук %s (%s%%)", name, volume)
    except Exception:
        log.debug("Не удалось воспроизвести звук %s", play_path, exc_info=True)


def sounds_cache_dir(data_dir: Path) -> Path:
    return data_dir / "sound_cache"
