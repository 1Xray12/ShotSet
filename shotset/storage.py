from __future__ import annotations

import json
import logging
import os
import secrets
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from .paths import AppPaths, from_stored_path, to_stored_path

log = logging.getLogger(__name__)

LIBRARY_VERSION = 1


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def parse_dt(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def format_ts(value: str, fmt: str = "%d.%m.%Y %H:%M:%S") -> str:
    dt = parse_dt(value)
    return dt.strftime(fmt) if dt else value


def plural_frames(n: int) -> str:
    n = abs(n) % 100
    if 11 <= n <= 19:
        return "кадров"
    n %= 10
    if n == 1:
        return "кадр"
    if 2 <= n <= 4:
        return "кадра"
    return "кадров"


@dataclass
class Frame:
    id: str
    path: str
    captured_at: str
    width: int = 0
    height: int = 0
    size_bytes: int = 0

    @classmethod
    def from_dict(cls, data: dict) -> "Frame":
        return cls(
            id=str(data["id"]),
            path=str(data["path"]),
            captured_at=str(data.get("captured_at") or now_iso()),
            width=int(data.get("width") or 0),
            height=int(data.get("height") or 0),
            size_bytes=int(data.get("size_bytes") or 0),
        )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "path": self.path,
            "captured_at": self.captured_at,
            "width": self.width,
            "height": self.height,
            "size_bytes": self.size_bytes,
        }


@dataclass
class FrameSet:
    id: str
    number: int
    name: str
    created_at: str
    frames: list[Frame] = field(default_factory=list)
    saved_dir: str | None = None
    album_url: str | None = None
    last_links: list[str] = field(default_factory=list)
    link_mode: str | None = None
    link_provider: str | None = None
    uploaded_at: str | None = None

    @property
    def count(self) -> int:
        return len(self.frames)

    @property
    def title(self) -> str:
        return f"{self.name} • {self.count} фото"

    @property
    def has_links(self) -> bool:
        return bool(self.album_url or self.last_links)

    def invalidate_links(self) -> None:
        self.album_url = None
        self.last_links = []
        self.link_mode = None
        self.link_provider = None
        self.uploaded_at = None

    def sort_frames(self) -> None:
        self.frames.sort(key=lambda f: f.captured_at)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "number": self.number,
            "name": self.name,
            "created_at": self.created_at,
            "frames": [f.to_dict() for f in self.frames],
            "saved_dir": self.saved_dir,
            "album_url": self.album_url,
            "last_links": self.last_links,
            "link_mode": self.link_mode,
            "link_provider": self.link_provider,
            "uploaded_at": self.uploaded_at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "FrameSet":
        frames = [Frame.from_dict(x) for x in data.get("frames", []) if x.get("path")]
        fs = cls(
            id=str(data["id"]),
            number=int(data.get("number") or 0),
            name=str(data.get("name") or "Набор"),
            created_at=str(data.get("created_at") or now_iso()),
            frames=frames,
            saved_dir=data.get("saved_dir"),
            album_url=data.get("album_url"),
            last_links=[str(x) for x in data.get("last_links", []) if x],
            link_mode=data.get("link_mode"),
            link_provider=data.get("link_provider"),
            uploaded_at=data.get("uploaded_at"),
        )
        fs.sort_frames()
        return fs


@dataclass
class CleanupPlan:
    old_buffer: list[Frame]
    orphan_files: list[Path]
    stale_thumbs: list[Path]

    @property
    def empty(self) -> bool:
        return not (self.old_buffer or self.orphan_files or self.stale_thumbs)

    @property
    def total_files(self) -> int:
        return len(self.old_buffer) + len(self.orphan_files) + len(self.stale_thumbs)


class Library:
    def __init__(self, paths: AppPaths):
        self.paths = paths
        self.buffer: list[Frame] = []
        self.sets: list[FrameSet] = []
        self.next_set_number = 1
        self.load_warning = ""
        self.load()

    # ---------- persistence ----------

    def load(self) -> None:
        path = self.paths.library_file
        if not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("library.json должен содержать объект")
            self.buffer = [Frame.from_dict(x) for x in data.get("buffer", []) if x.get("path")]
            self.buffer.sort(key=lambda f: f.captured_at)
            self.sets = [FrameSet.from_dict(x) for x in data.get("sets", []) if x.get("id")]
            self.next_set_number = int(data.get("next_set_number") or 1)
            max_number = max((s.number for s in self.sets), default=0)
            self.next_set_number = max(self.next_set_number, max_number + 1)
        except Exception as exc:
            self.load_warning = f"Библиотека повреждена: {exc}. Создан пустой список."
            log.exception("Не удалось прочитать library.json")
            try:
                backup = path.with_name(f"library.corrupt-{datetime.now():%Y%m%d-%H%M%S}.json")
                shutil.copy2(path, backup)
                self.load_warning += f" Резервная копия: {backup.name}"
            except OSError:
                log.exception("Не удалось сохранить резервную копию library.json")
            self.buffer = []
            self.sets = []
            self.next_set_number = 1

    def save(self) -> None:
        data = {
            "version": LIBRARY_VERSION,
            "next_set_number": self.next_set_number,
            "buffer": [f.to_dict() for f in self.buffer],
            "sets": [s.to_dict() for s in self.sets],
        }
        self.paths.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.paths.library_file.with_name(self.paths.library_file.name + ".tmp")
        tmp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, self.paths.library_file)

    # ---------- helpers ----------

    def frame_path(self, frame: Frame) -> Path:
        return from_stored_path(self.paths.root, frame.path)

    def thumb_path(self, frame_id: str) -> Path:
        return self.paths.thumbs_dir / f"{frame_id}.jpg"

    def get_set(self, set_id: str) -> FrameSet | None:
        return next((s for s in self.sets if s.id == set_id), None)

    def all_frames(self) -> list[Frame]:
        frames = list(self.buffer)
        for s in self.sets:
            frames.extend(s.frames)
        return frames

    def total_frames(self) -> int:
        return len(self.buffer) + sum(s.count for s in self.sets)

    def _delete_frame_files(self, frame: Frame) -> None:
        self._unlink(self.frame_path(frame))
        self._unlink(self.thumb_path(frame.id))

    @staticmethod
    def _unlink(path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            log.exception("Не удалось удалить файл %s", path)

    def _saved_dir_path(self, frame_set: FrameSet) -> Path | None:
        if not frame_set.saved_dir:
            return None
        return from_stored_path(self.paths.root, frame_set.saved_dir)

    def saved_dir_path(self, frame_set: FrameSet) -> Path | None:
        return self._saved_dir_path(frame_set)

    def _is_shotset_archive(self, saved_path: Path) -> bool:
        manifest = saved_path / "manifest.json"
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            return isinstance(data, dict) and data.get("app") == "ShotSet"
        except (OSError, ValueError):
            return False

    def is_archived(self, frame_set: FrameSet) -> bool:
        if not frame_set.saved_dir or not frame_set.frames:
            return False
        saved_path = self._saved_dir_path(frame_set)
        if not saved_path or not saved_path.exists():
            return False
        return all(
            self._is_inside(self.frame_path(f), saved_path) and self.frame_path(f).exists()
            for f in frame_set.frames
        )

    def has_unarchived_frames(self, frame_set: FrameSet) -> bool:
        if not frame_set.saved_dir:
            return bool(frame_set.frames)
        saved_path = self._saved_dir_path(frame_set)
        if not saved_path:
            return True
        return any(not self._is_inside(self.frame_path(f), saved_path) for f in frame_set.frames)

    def missing_frames(self, frame_set: FrameSet) -> int:
        return sum(1 for f in frame_set.frames if not self.frame_path(f).exists())

    @staticmethod
    def _is_inside(path: Path, parent: Path) -> bool:
        try:
            path.resolve().relative_to(parent.resolve())
            return True
        except ValueError:
            return False

    # ---------- buffer ----------

    def add_capture(self, frame: Frame) -> None:
        self.buffer.append(frame)
        self.buffer.sort(key=lambda f: f.captured_at)
        self.save()

    def delete_buffer_frame(self, frame_id: str) -> Frame | None:
        frame = next((f for f in self.buffer if f.id == frame_id), None)
        if not frame:
            return None
        self.buffer = [f for f in self.buffer if f.id != frame_id]
        self._delete_frame_files(frame)
        self.save()
        return frame

    # ---------- sets ----------

    def group_buffer(self, frame_ids: list[str] | None = None) -> FrameSet | None:
        if frame_ids is None:
            selected = list(self.buffer)
        else:
            wanted = set(frame_ids)
            selected = [f for f in self.buffer if f.id in wanted]
        if not selected:
            return None
        selected_ids = {f.id for f in selected}
        self.buffer = [f for f in self.buffer if f.id not in selected_ids]
        number = self.next_set_number
        self.next_set_number += 1
        frame_set = FrameSet(
            id=f"set_{datetime.now():%Y%m%d_%H%M%S}_{secrets.token_hex(3)}",
            number=number,
            name=f"Набор #{number}",
            created_at=now_iso(),
            frames=selected,
        )
        frame_set.sort_frames()
        self.sets.insert(0, frame_set)
        self.save()
        return frame_set

    def add_frames_to_set(self, set_id: str, frame_ids: list[str]) -> int:
        frame_set = self.get_set(set_id)
        if not frame_set:
            return 0
        wanted = set(frame_ids)
        frames = [f for f in self.buffer if f.id in wanted]
        if not frames:
            return 0
        self.buffer = [f for f in self.buffer if f.id not in wanted]
        frame_set.frames.extend(frames)
        frame_set.sort_frames()
        frame_set.invalidate_links()
        self.save()
        return len(frames)

    def add_imported_frames(
        self, set_id: str, frames: list[Frame]
    ) -> tuple[list[Frame], bool]:
        """Добавить в набор уже сохранённые фото (drag&drop / буфер обмена).

        Возвращает (добавленные кадры, были ли у набора ссылки, которые устарели).
        При ошибке записи library.json изменения в памяти откатываются.
        """
        frame_set = self.get_set(set_id)
        if not frame_set or not frames:
            return [], False
        existing_ids = {f.id for f in self.all_frames()}
        fresh: list[Frame] = []
        seen: set[str] = set()
        for frame in frames:
            if frame.id in existing_ids or frame.id in seen:
                continue
            seen.add(frame.id)
            fresh.append(frame)
        if not fresh:
            return [], False

        had_links = frame_set.has_links
        snapshot_frames = list(frame_set.frames)
        snapshot_links = (
            frame_set.album_url,
            list(frame_set.last_links),
            frame_set.link_mode,
            frame_set.link_provider,
            frame_set.uploaded_at,
        )
        frame_set.frames.extend(fresh)
        frame_set.sort_frames()
        frame_set.invalidate_links()
        try:
            self.write_manifest_if_saved(frame_set)
            self.save()
        except Exception:
            frame_set.frames = snapshot_frames
            (
                frame_set.album_url,
                frame_set.last_links,
                frame_set.link_mode,
                frame_set.link_provider,
                frame_set.uploaded_at,
            ) = snapshot_links
            try:
                self.write_manifest_if_saved(frame_set)
            except Exception:
                log.exception("Не удалось восстановить manifest.json после ошибки")
            raise
        return fresh, had_links

    def delete_set(self, set_id: str) -> FrameSet | None:
        frame_set = self.get_set(set_id)
        if not frame_set:
            return None
        self.sets = [s for s in self.sets if s.id != set_id]
        saved_path = self._saved_dir_path(frame_set)
        default_saved_root = self.paths.root / "saved_sets"
        safe_to_remove = bool(
            saved_path
            and saved_path.exists()
            and saved_path not in (self.paths.saved_dir, default_saved_root, self.paths.root)
            and (
                self._is_inside(saved_path, self.paths.saved_dir)
                or self._is_inside(saved_path, default_saved_root)
                or (
                    saved_path.parent.name == "saved_sets"
                    and self._is_shotset_archive(saved_path)
                )
            )
        )
        if saved_path and safe_to_remove:
            try:
                shutil.rmtree(saved_path)
            except OSError:
                log.exception("Не удалось удалить папку набора %s", saved_path)
        # Files inside the saved folder are already removed with it. Frames added
        # after the last "save separately" still live in captures and must be
        # deleted explicitly, otherwise they become orphans.
        for frame in frame_set.frames:
            path = self.frame_path(frame)
            if saved_path and self._is_inside(path, saved_path):
                self._unlink(self.thumb_path(frame.id))
            else:
                self._delete_frame_files(frame)
        self.save()
        return frame_set

    def delete_set_frame(self, set_id: str, frame_id: str) -> tuple[FrameSet | None, int]:
        frame_set = self.get_set(set_id)
        if not frame_set:
            return None, 0
        frame = next((f for f in frame_set.frames if f.id == frame_id), None)
        if not frame:
            return frame_set, len(frame_set.frames)
        frame_set.frames = [f for f in frame_set.frames if f.id != frame_id]
        self._delete_frame_files(frame)
        frame_set.invalidate_links()
        self.write_manifest_if_saved(frame_set)
        self.save()
        return frame_set, len(frame_set.frames)

    # ---------- save separately ----------

    def save_set_separately(self, set_id: str) -> tuple[FrameSet, Path, int]:
        frame_set = self.get_set(set_id)
        if not frame_set:
            raise ValueError("Набор не найден")
        if not frame_set.frames:
            raise ValueError("В наборе нет кадров")

        saved_path = self._saved_dir_path(frame_set)
        if saved_path is None:
            safe_name = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in frame_set.name)
            base = f"{safe_name}_{datetime.now():%Y-%m-%d_%H-%M-%S}"
            saved_path = self.paths.saved_dir / base
            counter = 2
            while saved_path.exists():
                saved_path = self.paths.saved_dir / f"{base}_{counter}"
                counter += 1
            saved_path.mkdir(parents=True, exist_ok=False)
        else:
            saved_path.mkdir(parents=True, exist_ok=True)

        copied = 0
        try:
            for idx, frame in enumerate(frame_set.frames, start=1):
                src = self.frame_path(frame)
                if not src.exists():
                    raise FileNotFoundError(f"Файл кадра не найден: {src.name}")
                if self._is_inside(src, saved_path):
                    continue
                dst_name = f"{idx:03d}_{src.name}"
                dst = saved_path / dst_name
                if dst.exists():
                    dst = saved_path / f"{idx:03d}_{src.stem}_{secrets.token_hex(2)}{src.suffix}"
                shutil.copy2(src, dst)
                frame.path = to_stored_path(self.paths.root, dst)
                copied += 1
            frame_set.saved_dir = to_stored_path(self.paths.root, saved_path)
            self.write_manifest_if_saved(frame_set)
            self.save()
        except Exception:
            log.exception("Не удалось сохранить набор отдельно")
            raise
        return frame_set, saved_path, copied

    def write_manifest_if_saved(self, frame_set: FrameSet) -> None:
        saved_path = self._saved_dir_path(frame_set)
        if not saved_path or not saved_path.exists():
            return
        frames = []
        for frame in frame_set.frames:
            path = self.frame_path(frame)
            try:
                rel = path.resolve().relative_to(saved_path.resolve()).as_posix()
            except ValueError:
                rel = path.name
            frames.append(
                {
                    "file": rel,
                    "captured_at": frame.captured_at,
                    "width": frame.width,
                    "height": frame.height,
                    "present": path.exists(),
                }
            )
        manifest = {
            "app": "ShotSet",
            "name": frame_set.name,
            "number": frame_set.number,
            "created_at": frame_set.created_at,
            "saved_at": now_iso(),
            "frames": frames,
            "album_url": frame_set.album_url,
            "last_links": frame_set.last_links,
            "link_mode": frame_set.link_mode,
            "link_provider": frame_set.link_provider,
        }
        try:
            tmp = saved_path / "manifest.json.tmp"
            tmp.write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(tmp, saved_path / "manifest.json")
        except OSError:
            log.exception("Не удалось записать manifest.json")

    def update_link_result(
        self,
        set_id: str,
        *,
        album_url: str | None,
        links: list[str],
        link_mode: str,
        provider: str,
    ) -> FrameSet | None:
        frame_set = self.get_set(set_id)
        if not frame_set:
            return None
        frame_set.album_url = album_url
        frame_set.last_links = links
        frame_set.link_mode = link_mode
        frame_set.link_provider = provider
        frame_set.uploaded_at = now_iso()
        self.write_manifest_if_saved(frame_set)
        self.save()
        return frame_set

    # ---------- cleanup ----------

    def cleanup_plan(self, keep_days: int) -> CleanupPlan:
        cutoff = datetime.now().astimezone() - timedelta(days=keep_days)
        cutoff_ts = cutoff.timestamp()
        old_buffer = [
            f for f in self.buffer if (parse_dt(f.captured_at) or datetime.now()).timestamp() < cutoff_ts
        ]
        referenced_paths = {self.frame_path(f).resolve() for f in self.all_frames()}
        referenced_thumbs = {f.id for f in self.all_frames()}

        orphan_files: list[Path] = []
        if self.paths.captures_dir.exists():
            for path in self.paths.captures_dir.iterdir():
                if not path.is_file():
                    continue
                try:
                    if path.stat().st_mtime >= cutoff_ts:
                        continue
                    if path.resolve() in referenced_paths:
                        continue
                except OSError:
                    continue
                orphan_files.append(path)

        stale_thumbs: list[Path] = []
        if self.paths.thumbs_dir.exists():
            for path in self.paths.thumbs_dir.glob("*.jpg"):
                if path.stem not in referenced_thumbs:
                    stale_thumbs.append(path)

        return CleanupPlan(old_buffer, orphan_files, stale_thumbs)

    def apply_cleanup(self, plan: CleanupPlan) -> int:
        removed = 0
        old_ids = {f.id for f in plan.old_buffer}
        self.buffer = [f for f in self.buffer if f.id not in old_ids]
        for frame in plan.old_buffer:
            self._delete_frame_files(frame)
            removed += 1
        for path in plan.orphan_files:
            self._unlink(path)
            removed += 1
        for path in plan.stale_thumbs:
            if path.stem in old_ids:
                continue
            self._unlink(path)
            removed += 1
        self.save()
        return removed
