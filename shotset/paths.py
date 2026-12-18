from __future__ import annotations

import os
import sys
from dataclasses import dataclass, replace
from pathlib import Path


@dataclass(frozen=True)
class AppPaths:
    root: Path
    app_dir: Path
    config_file: Path
    data_dir: Path
    photos_root: Path
    captures_dir: Path
    saved_dir: Path
    thumbs_dir: Path
    library_file: Path
    templates_file: Path
    log_dir: Path

    @property
    def assets_dir(self) -> Path:
        # В собранном PyInstaller exe ресурсы лежат во временной папке _MEIPASS.
        if getattr(sys, "frozen", False):
            bundled = getattr(sys, "_MEIPASS", None)
            if bundled:
                candidate = Path(bundled) / "assets"
                if candidate.is_dir():
                    return candidate
        return self.app_dir / "assets"


def build_paths(root_override: str | Path | None = None) -> AppPaths:
    if getattr(sys, "frozen", False):
        app_dir = Path(sys.executable).resolve().parent
    else:
        app_dir = Path(__file__).resolve().parent.parent
    if root_override:
        root = Path(root_override).expanduser().resolve()
    else:
        root = app_dir
    data_dir = root / "data"
    return AppPaths(
        root=root,
        app_dir=app_dir,
        config_file=root / "config.json",
        data_dir=data_dir,
        photos_root=root,
        captures_dir=root / "captures",
        saved_dir=root / "saved_sets",
        thumbs_dir=data_dir / "thumbs",
        library_file=data_dir / "library.json",
        templates_file=data_dir / "templates.json",
        log_dir=root / "logs",
    )


def resolve_photos_root(root: Path, value: str | None) -> Path:
    text = (value or "").strip()
    if not text:
        return root.resolve()
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = root / path
    return path.resolve()


def with_photos_root(paths: AppPaths, photos_root: Path) -> AppPaths:
    photos_root = photos_root.resolve()
    if photos_root == paths.photos_root:
        return paths
    return replace(
        paths,
        photos_root=photos_root,
        captures_dir=photos_root / "captures",
        saved_dir=photos_root / "saved_sets",
    )


def ensure_photos_ready(paths: AppPaths) -> None:
    """Create the photo folders and make sure the capture folder is writable."""
    for directory in (paths.photos_root, paths.captures_dir, paths.saved_dir):
        directory.mkdir(parents=True, exist_ok=True)
    probe = paths.captures_dir / f".shotset_write_{os.getpid()}.tmp"
    try:
        probe.write_text("ok", encoding="utf-8")
    finally:
        try:
            probe.unlink(missing_ok=True)
        except OSError:
            pass


def ensure_dirs(paths: AppPaths) -> None:
    for directory in (
        paths.root,
        paths.data_dir,
        paths.photos_root,
        paths.captures_dir,
        paths.saved_dir,
        paths.thumbs_dir,
        paths.log_dir,
    ):
        directory.mkdir(parents=True, exist_ok=True)


def to_stored_path(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def from_stored_path(root: Path, stored: str) -> Path:
    p = Path(stored)
    return p if p.is_absolute() else (root / p)
