from __future__ import annotations

import json
import logging
import mimetypes
import secrets
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

from PIL import Image

log = logging.getLogger(__name__)

IMGUR_IMAGE_URL = "https://api.imgur.com/3/image"
IMGUR_ALBUM_URL = "https://api.imgur.com/3/album"
CATBOX_API = "https://catbox.moe/user/api.php"
PIXHOST_API = "https://api.pixhost.to"
PIXHOST_MAX_BYTES = 9_800_000
USER_AGENT = "ShotSet/0.1 (Windows report helper)"
UPLOAD_TIMEOUT = 70

ProgressCallback = Callable[[int, int, str], None]


class UploadError(RuntimeError):
    pass


class ConfigError(UploadError):
    pass


@dataclass
class UploadItem:
    path: Path
    title: str


@dataclass
class UploadResult:
    provider: str
    mode: str  # album | links
    album_url: str | None = None
    links: list[str] = field(default_factory=list)
    warning: str = ""

    @property
    def clipboard_text(self) -> str:
        if self.mode == "album" and self.album_url:
            return self.album_url
        return "\n".join(self.links)

    @property
    def copied_count(self) -> int:
        return 1 if self.mode == "album" and self.album_url else len(self.links)


def provider_label(provider: str) -> str:
    return {"imgur": "Imgur", "catbox": "Catbox", "pixhost": "Pixhost"}.get(provider, provider)


def _multipart(
    fields: Sequence[tuple[str, str]],
    files: Sequence[tuple[str, Path, str | None]] = (),
) -> tuple[bytes, str]:
    boundary = "----ShotSetBoundary" + secrets.token_hex(14)
    chunks: list[bytes] = []
    for name, value in fields:
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(
            f'Content-Disposition: form-data; name="{name}"\r\n'
            "Content-Type: text/plain; charset=utf-8\r\n\r\n".encode("ascii")
        )
        chunks.append(str(value).encode("utf-8"))
        chunks.append(b"\r\n")
    for field_name, path, mime in files:
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise UploadError(f"Не удалось прочитать файл {path.name}: {exc}") from exc
        filename = path.name.replace('"', "_").replace("\\", "_")
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(
            (
                f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
                f"Content-Type: {mime or 'application/octet-stream'}\r\n\r\n"
            ).encode("utf-8")
        )
        chunks.append(data)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("ascii"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _post(
    url: str,
    body: bytes,
    content_type: str,
    headers: dict[str, str] | None = None,
    *,
    label: str,
) -> bytes:
    request_headers = {
        "User-Agent": USER_AGENT,
        "Content-Type": content_type,
        "Accept": "application/json, text/plain, */*",
    }
    if headers:
        request_headers.update(headers)
    req = urllib.request.Request(url, data=body, headers=request_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=UPLOAD_TIMEOUT) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        raw = b""
        try:
            raw = exc.read()
        except Exception:
            pass
        text = raw.decode("utf-8", errors="replace").strip()
        detail = _extract_error(text)
        raise UploadError(f"{label}: HTTP {exc.code}. {detail}") from exc
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        raise UploadError(f"{label}: нет соединения ({reason}). Проверьте интернет, VPN или доступность сервиса.") from exc
    except TimeoutError as exc:
        raise UploadError(f"{label}: истекло время ожидания.") from exc


def _extract_error(text: str) -> str:
    if not text:
        return "Пустой ответ сервера."
    try:
        payload = json.loads(text)
        if isinstance(payload, dict):
            data = payload.get("data")
            if isinstance(data, dict) and data.get("error"):
                return str(data["error"])
            if payload.get("error"):
                return str(payload["error"])
    except Exception:
        pass
    return text[:500]


def _imgur_headers(client_id: str) -> dict[str, str]:
    return {"Authorization": f"Client-ID {client_id}"}


def _imgur_upload(
    item: UploadItem,
    client_id: str,
    *,
    description: str,
    tempdir: Path,
) -> tuple[str, str, str]:
    upload_path = item.path
    mime = mimetypes.guess_type(str(upload_path))[0] or "application/octet-stream"
    convert = upload_path.suffix.lower() == ".webp"
    try:
        convert = convert or upload_path.stat().st_size > 9_500_000
    except OSError as exc:
        raise UploadError(f"Файл кадра недоступен: {upload_path.name}") from exc
    if convert:
        converted = tempdir / f"{secrets.token_hex(6)}.jpg"
        try:
            with Image.open(upload_path) as image:
                image.convert("RGB").save(converted, "JPEG", quality=92, optimize=False)
            upload_path = converted
            mime = "image/jpeg"
        except Exception as exc:
            raise UploadError(f"Не удалось подготовить {item.path.name} к Imgur: {exc}") from exc

    body, content_type = _multipart(
        [
            ("type", "file"),
            ("title", item.title),
            ("description", description),
        ],
        [("image", upload_path, mime)],
    )
    raw = _post(IMGUR_IMAGE_URL, body, content_type, _imgur_headers(client_id), label="Imgur")
    try:
        payload = json.loads(raw.decode("utf-8"))
        if not payload.get("success"):
            raise UploadError(str(payload.get("data") or "неизвестная ошибка"))
        data = payload["data"]
        link = data.get("link")
        deletehash = data.get("deletehash")
        if not link or not deletehash:
            raise UploadError("Imgur не вернул ссылку на изображение")
        return str(link), str(deletehash), mime
    except UploadError:
        raise
    except Exception as exc:
        raise UploadError(f"Imgur вернул неожиданный ответ: {raw[:300]!r}") from exc


def _imgur_create_album(
    client_id: str,
    *,
    title: str,
    description: str,
    deletehashes: list[str],
) -> str:
    fields: list[tuple[str, str]] = [
        ("title", title),
        ("description", description),
    ]
    fields.extend(("deletehashes[]", h) for h in deletehashes)
    body, content_type = _multipart(fields)
    raw = _post(IMGUR_ALBUM_URL, body, content_type, _imgur_headers(client_id), label="Imgur")
    try:
        payload = json.loads(raw.decode("utf-8"))
        if not payload.get("success"):
            raise UploadError(str(payload.get("data") or "неизвестная ошибка"))
        data = payload["data"]
        link = data.get("link")
        if link:
            return str(link)
        album_id = data.get("id")
        if album_id:
            return f"https://imgur.com/a/{album_id}"
        raise UploadError("Imgur не вернул ссылку на альбом")
    except UploadError:
        raise
    except Exception as exc:
        raise UploadError(f"Imgur вернул неожиданный ответ: {raw[:300]!r}") from exc


def _catbox_upload(item: UploadItem) -> str:
    mime = mimetypes.guess_type(str(item.path))[0] or "application/octet-stream"
    body, content_type = _multipart(
        [("reqtype", "fileupload")],
        [("fileToUpload", item.path, mime)],
    )
    raw = _post(CATBOX_API, body, content_type, label="Catbox")
    text = raw.decode("utf-8", errors="replace").strip()
    if not (text.startswith("https://") or text.startswith("http://")):
        raise UploadError(f"Catbox отклонил кадр: {text[:300]}")
    return text


def _catbox_create_album(title: str, description: str, file_urls: list[str]) -> str:
    filenames = [url.rsplit("/", 1)[-1] for url in file_urls if "/" in url]
    if not filenames:
        raise UploadError("Catbox не вернул имена загруженных файлов")
    fields = [
        ("reqtype", "createalbum"),
        ("title", title),
        ("desc", description),
        ("files", " ".join(filenames)),
    ]
    body, content_type = _multipart(fields)
    raw = _post(CATBOX_API, body, content_type, label="Catbox")
    text = raw.decode("utf-8", errors="replace").strip()
    if text.startswith("https://") or text.startswith("http://"):
        return text
    if text and " " not in text and len(text) <= 20:
        return f"https://catbox.moe/c/{text}"
    raise UploadError(f"Catbox не создал альбом: {text[:300]}")


def _pixhost_prepare(item: UploadItem, tempdir: Path) -> tuple[Path, str]:
    source = item.path
    try:
        size = source.stat().st_size
    except OSError as exc:
        raise UploadError(f"Файл кадра недоступен: {source.name}") from exc
    mime = mimetypes.guess_type(str(source))[0] or "application/octet-stream"
    supported = source.suffix.lower() in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".avif")
    if supported and size <= PIXHOST_MAX_BYTES:
        return source, mime

    converted = tempdir / f"{secrets.token_hex(6)}.jpg"
    try:
        with Image.open(source) as image:
            img = image.convert("RGB")
            if max(img.size) > 3840:
                img.thumbnail((3840, 3840))
            for quality in (92, 88, 84, 80, 75):
                img.save(converted, "JPEG", quality=quality, optimize=False)
                if converted.stat().st_size <= PIXHOST_MAX_BYTES:
                    break
            else:
                img.thumbnail((2560, 2560))
                img.save(converted, "JPEG", quality=80, optimize=False)
    except Exception as exc:
        raise UploadError(f"Не удалось подготовить {item.path.name} к Pixhost: {exc}") from exc
    if converted.stat().st_size > PIXHOST_MAX_BYTES:
        raise UploadError(f"Кадр {item.path.name} слишком велик даже после сжатия")
    return converted, "image/jpeg"


def _pixhost_create_gallery(title: str) -> tuple[str, str, str]:
    fields = urllib.parse.urlencode(
        {"gallery_name": title[:255], "include_manage_url": "0"}
    ).encode("utf-8")
    raw = _post(
        f"{PIXHOST_API}/galleries",
        fields,
        "application/x-www-form-urlencoded; charset=utf-8",
        label="Pixhost",
    )
    try:
        payload = json.loads(raw.decode("utf-8"))
        gallery_url = payload.get("gallery_url")
        gallery_hash = payload.get("gallery_hash")
        upload_hash = payload.get("gallery_upload_hash")
        if not gallery_url or not gallery_hash or not upload_hash:
            raise UploadError("Pixhost не вернул данные галереи")
        return str(gallery_url), str(gallery_hash), str(upload_hash)
    except UploadError:
        raise
    except Exception as exc:
        raise UploadError(f"Pixhost вернул неожиданный ответ: {raw[:300]!r}") from exc


def _pixhost_upload_image(
    item: UploadItem,
    tempdir: Path,
    gallery_hash: str | None = None,
    upload_hash: str | None = None,
) -> str:
    upload_path, mime = _pixhost_prepare(item, tempdir)
    fields: list[tuple[str, str]] = [
        ("content_type", "0"),
        ("max_th_size", "420"),
    ]
    if gallery_hash and upload_hash:
        fields.append(("gallery_hash", gallery_hash))
        fields.append(("gallery_upload_hash", upload_hash))
    body, content_type = _multipart(fields, [("img", upload_path, mime)])
    raw = _post(f"{PIXHOST_API}/images", body, content_type, label="Pixhost")
    try:
        payload = json.loads(raw.decode("utf-8"))
        link = payload.get("show_url")
        if not link:
            raise UploadError("Pixhost не вернул ссылку на кадр")
        return str(link)
    except UploadError:
        raise
    except Exception as exc:
        raise UploadError(f"Pixhost вернул неожиданный ответ: {raw[:300]!r}") from exc


def _pixhost_finalize_gallery(gallery_hash: str, upload_hash: str) -> None:
    body = urllib.parse.urlencode({"gallery_upload_hash": upload_hash}).encode("utf-8")
    _post(
        f"{PIXHOST_API}/galleries/{gallery_hash}/finalize",
        body,
        "application/x-www-form-urlencoded; charset=utf-8",
        label="Pixhost",
    )


def upload_set(
    *,
    provider: str,
    items: Sequence[UploadItem],
    set_name: str,
    album_title: str,
    album_description: str,
    imgur_client_id: str,
    progress: ProgressCallback | None = None,
) -> UploadResult:
    if not items:
        raise UploadError("В наборе нет кадров для загрузки")
    if provider not in ("pixhost", "catbox", "imgur"):
        raise UploadError("Неизвестный провайдер загрузки")
    if provider == "imgur" and not imgur_client_id.strip():
        raise ConfigError(
            "Для Imgur нужен Client-ID.\n\n"
            "Откройте Настройки → Ссылка на набор, вставьте Client-ID "
            "(api.imgur.com/oauth2/addclient) или выберите Pixhost — "
            "он работает без ключа, доступен из РФ и создаёт галерею."
        )

    total_steps = len(items) + (2 if provider == "pixhost" else 1)
    done = 0

    def report(text: str) -> None:
        if progress:
            try:
                progress(done, total_steps, text)
            except Exception:
                log.exception("Ошибка колбэка прогресса")

    if provider == "pixhost":
        try:
            with tempfile.TemporaryDirectory(prefix="shotset_pixhost_") as tmp:
                tempdir = Path(tmp)
                report("Pixhost: создаю галерею")
                gallery_url, gallery_hash, upload_hash = _pixhost_create_gallery(album_title)
                done += 1
                report("Pixhost: галерея создана")
                links: list[str] = []
                for idx, item in enumerate(items, start=1):
                    report(f"Pixhost: кадр {idx} из {len(items)}")
                    link = _pixhost_upload_image(
                        item,
                        tempdir,
                        gallery_hash=gallery_hash,
                        upload_hash=upload_hash,
                    )
                    links.append(link)
                    done += 1
                    report(f"Pixhost: загружено {done - 1} из {len(items)}")
                report("Pixhost: публикую галерею")
                _pixhost_finalize_gallery(gallery_hash, upload_hash)
                done += 1
                report("Pixhost: галерея готова")
                return UploadResult(
                    provider="pixhost",
                    mode="album",
                    album_url=gallery_url,
                    links=links,
                )
        except Exception as exc:
            log.warning("Pixhost gallery creation failed: %s", exc)
            # An unfinished Pixhost gallery is not public. Upload standalone
            # images instead so the set still gets usable links.
            total_steps = len(items)
            done = 0
            report("Pixhost: галерея недоступна, загружаю отдельные ссылки")
            try:
                with tempfile.TemporaryDirectory(prefix="shotset_pixhost_") as tmp:
                    tempdir = Path(tmp)
                    links = []
                    for idx, item in enumerate(items, start=1):
                        report(f"Pixhost: ссылка {idx} из {len(items)}")
                        links.append(_pixhost_upload_image(item, tempdir))
                        done += 1
                        report(f"Pixhost: загружено {done} из {len(items)}")
                return UploadResult(
                    provider="pixhost",
                    mode="links",
                    links=links,
                    warning=f"Галерею Pixhost создать не удалось: {exc}",
                )
            except Exception as fallback_exc:
                raise UploadError(
                    f"Pixhost: {exc}\nОтдельные ссылки тоже не загрузились: {fallback_exc}"
                ) from fallback_exc

    if provider == "imgur":
        client_id = imgur_client_id.strip()
        uploaded: list[tuple[str, str]] = []
        with tempfile.TemporaryDirectory(prefix="shotset_imgur_") as tmp:
            tempdir = Path(tmp)
            for idx, item in enumerate(items, start=1):
                report(f"Imgur: кадр {idx} из {len(items)}")
                link, deletehash, _ = _imgur_upload(
                    item,
                    client_id,
                    description=album_description,
                    tempdir=tempdir,
                )
                uploaded.append((link, deletehash))
                done += 1
                report(f"Imgur: загружено {done} из {len(items)}")
        links = [link for link, _ in uploaded]
        try:
            report("Imgur: создаю альбом")
            done += 1
            album_url = _imgur_create_album(
                client_id,
                title=album_title,
                description=album_description,
                deletehashes=[h for _, h in uploaded],
            )
            report("Imgur: альбом готов")
            return UploadResult(provider="imgur", mode="album", album_url=album_url, links=links)
        except Exception as exc:
            log.warning("Imgur album creation failed: %s", exc)
            report("Imgur: альбом недоступен, ссылки готовы")
            return UploadResult(
                provider="imgur",
                mode="links",
                links=links,
                warning=f"Альбом Imgur создать не удалось: {exc}",
            )

    # Catbox: no API key required, anonymous album is supported.
    links = []
    for idx, item in enumerate(items, start=1):
        report(f"Catbox: кадр {idx} из {len(items)}")
        link = _catbox_upload(item)
        links.append(link)
        done += 1
        report(f"Catbox: загружено {done} из {len(items)}")
    try:
        report("Catbox: создаю альбом")
        done += 1
        album_url = _catbox_create_album(album_title, album_description, links)
        report("Catbox: альбом готов")
        return UploadResult(provider="catbox", mode="album", album_url=album_url, links=links)
    except Exception as exc:
        log.warning("Catbox album creation failed: %s", exc)
        report("Catbox: альбом недоступен, ссылки готовы")
        return UploadResult(
            provider="catbox",
            mode="links",
            links=links,
            warning=f"Альбом Catbox создать не удалось: {exc}",
        )
