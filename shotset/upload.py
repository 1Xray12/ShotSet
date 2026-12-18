from __future__ import annotations

import html
import http.cookiejar
import json
import logging
import mimetypes
import re
import secrets
import tempfile
import time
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
FASTPIC_BASE = "https://fastpic.org"
FASTPIC_UPLOAD_URL = f"{FASTPIC_BASE}/uploadmulti"
FASTPIC_MAX_FILES = 30
FASTPIC_MAX_BYTES = 24_500_000
FASTPIC_SUFFIXES = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".avif")
IMGBOX_BASE = "https://imgbox.com"
IMGBOX_MAX_BYTES = 9_800_000
IMGBOX_CHUNK = 10
IMGBOX_SUFFIXES = (".jpg", ".jpeg", ".png", ".gif")
PIXHOST_SUFFIXES = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".avif")
RETRY_HTTP_CODES = {408, 425, 429, 500, 502, 503, 504}
PROVIDER_IDS = ("pixhost", "fastpic", "imgbox", "catbox", "imgur")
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
    return {
        "imgur": "Imgur",
        "catbox": "Catbox",
        "pixhost": "Pixhost",
        "fastpic": "Fastpic",
        "imgbox": "Imgbox",
    }.get(provider, provider)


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


def _is_transient_error(exc: BaseException) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in RETRY_HTTP_CODES
    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", None)
        if isinstance(reason, BaseException):
            return _is_transient_error(reason)
        return True
    return isinstance(exc, (TimeoutError, ConnectionError))


class _HttpSession:
    """Обёртка над urllib: cookie для Imgbox и повторы при обрывах связи."""

    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )

    def request(
        self,
        method: str,
        url: str,
        *,
        label: str,
        data: bytes | None = None,
        content_type: str | None = None,
        headers: dict[str, str] | None = None,
        retries: int = 0,
        retry_delay: float = 1.5,
        accept: str = "application/json, text/plain, */*",
    ) -> tuple[bytes, dict[str, str]]:
        attempt = 0
        while True:
            request_headers = {"User-Agent": USER_AGENT, "Accept": accept}
            if content_type:
                request_headers["Content-Type"] = content_type
            if headers:
                request_headers.update(headers)
            req = urllib.request.Request(url, data=data, headers=request_headers, method=method)
            try:
                with self._opener.open(req, timeout=UPLOAD_TIMEOUT) as response:
                    raw = response.read()
                    response_headers = {k.lower(): v for k, v in response.headers.items()}
                    return raw, response_headers
            except urllib.error.HTTPError as exc:
                if attempt < retries and exc.code in RETRY_HTTP_CODES:
                    attempt += 1
                    log.warning("%s: HTTP %s, повтор %d/%d", label, exc.code, attempt, retries)
                    try:
                        exc.close()
                    except Exception:
                        pass
                    time.sleep(retry_delay * attempt)
                    continue
                raw = b""
                try:
                    raw = exc.read()
                except Exception:
                    pass
                text = raw.decode("utf-8", errors="replace").strip()
                detail = _extract_error(text)
                raise UploadError(f"{label}: HTTP {exc.code}. {detail}") from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                if attempt < retries and _is_transient_error(exc):
                    attempt += 1
                    log.warning(
                        "%s: сбой соединения (%s), повтор %d/%d", label, exc, attempt, retries
                    )
                    time.sleep(retry_delay * attempt)
                    continue
                if isinstance(exc, urllib.error.URLError):
                    reason = getattr(exc, "reason", exc)
                    if isinstance(reason, TimeoutError):
                        raise UploadError(f"{label}: истекло время ожидания.") from exc
                    raise UploadError(
                        f"{label}: нет соединения ({reason}). "
                        "Проверьте интернет, VPN или доступность сервиса."
                    ) from exc
                if isinstance(exc, TimeoutError):
                    raise UploadError(f"{label}: истекло время ожидания.") from exc
                raise UploadError(
                    f"{label}: нет соединения ({exc}). "
                    "Проверьте интернет, VPN или доступность сервиса."
                ) from exc


def _post(
    url: str,
    body: bytes,
    content_type: str,
    headers: dict[str, str] | None = None,
    *,
    label: str,
    retries: int = 0,
    retry_delay: float = 1.5,
) -> bytes:
    raw, _response_headers = _HttpSession().request(
        "POST",
        url,
        label=label,
        data=body,
        content_type=content_type,
        headers=headers,
        retries=retries,
        retry_delay=retry_delay,
    )
    return raw


def _html_to_text(text: str) -> str:
    text = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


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


def _prepare_image(
    item: UploadItem,
    tempdir: Path,
    *,
    max_bytes: int,
    label: str,
    supported_suffixes: tuple[str, ...],
) -> tuple[Path, str]:
    source = item.path
    try:
        size = source.stat().st_size
    except OSError as exc:
        raise UploadError(f"Файл кадра недоступен: {source.name}") from exc
    mime = mimetypes.guess_type(str(source))[0] or "application/octet-stream"
    if source.suffix.lower() in supported_suffixes and size <= max_bytes:
        return source, mime

    converted = tempdir / f"{secrets.token_hex(6)}.jpg"
    try:
        with Image.open(source) as image:
            img = image.convert("RGB")
            if max(img.size) > 3840:
                img.thumbnail((3840, 3840))
            for quality in (92, 88, 84, 80, 75):
                img.save(converted, "JPEG", quality=quality, optimize=False)
                if converted.stat().st_size <= max_bytes:
                    break
            else:
                img.thumbnail((2560, 2560))
                img.save(converted, "JPEG", quality=80, optimize=False)
    except Exception as exc:
        raise UploadError(f"Не удалось подготовить {item.path.name} к {label}: {exc}") from exc
    if converted.stat().st_size > max_bytes:
        raise UploadError(f"Кадр {item.path.name} слишком велик даже после сжатия")
    return converted, "image/jpeg"


def _pixhost_prepare(item: UploadItem, tempdir: Path) -> tuple[Path, str]:
    return _prepare_image(
        item,
        tempdir,
        max_bytes=PIXHOST_MAX_BYTES,
        label="Pixhost",
        supported_suffixes=PIXHOST_SUFFIXES,
    )


def _pixhost_create_gallery(title: str) -> tuple[str, str, str]:
    fields = urllib.parse.urlencode(
        {"gallery_name": title[:255], "include_manage_url": "0"}
    ).encode("utf-8")
    raw = _post(
        f"{PIXHOST_API}/galleries",
        fields,
        "application/x-www-form-urlencoded; charset=utf-8",
        label="Pixhost",
        retries=2,
        retry_delay=2.0,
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
    raw = _post(
        f"{PIXHOST_API}/images",
        body,
        content_type,
        label="Pixhost",
        retries=1,
        retry_delay=2.0,
    )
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
        retries=2,
        retry_delay=2.0,
    )


def _fastpic_session_url(raw: bytes, headers: dict[str, str]) -> str:
    refresh = headers.get("refresh", "")
    match = re.search(r"url\s*=\s*['\"]?([^'\"\s;]+)", refresh, re.IGNORECASE)
    if match:
        return urllib.parse.urljoin(f"{FASTPIC_BASE}/", match.group(1).strip())
    text = raw.decode("utf-8", errors="replace")
    match = re.search(r"https?://fastpic\.(?:org|ru)/session/[^'\"\s<>]+", text)
    if match:
        return match.group(0)
    detail = _html_to_text(text)
    raise UploadError(f"Fastpic не принял кадры: {detail[:300] or 'пустой ответ сервера'}")


def _fastpic_upload_batch(
    session: _HttpSession,
    items: Sequence[UploadItem],
    tempdir: Path,
) -> tuple[str, list[str]]:
    files: list[tuple[str, Path, str | None]] = []
    for item in items:
        upload_path, mime = _prepare_image(
            item,
            tempdir,
            max_bytes=FASTPIC_MAX_BYTES,
            label="Fastpic",
            supported_suffixes=FASTPIC_SUFFIXES,
        )
        files.append(("file[]", upload_path, mime))
    fields = [
        ("uploading", "1"),
        ("fp", "not-loaded"),
        ("check_thumb", "no"),
    ]
    body, content_type = _multipart(fields, files)
    raw, headers = session.request(
        "POST",
        FASTPIC_UPLOAD_URL,
        label="Fastpic",
        data=body,
        content_type=content_type,
        headers={"Referer": f"{FASTPIC_BASE}/", "Origin": FASTPIC_BASE},
        retries=1,
        retry_delay=2.0,
    )
    session_url = _fastpic_session_url(raw, headers)
    try:
        page_raw, _ = session.request(
            "GET",
            session_url,
            label="Fastpic",
            headers={"Referer": f"{FASTPIC_BASE}/"},
            accept="text/html,application/xhtml+xml,*/*",
            retries=1,
            retry_delay=2.0,
        )
    except Exception as exc:
        # The upload itself succeeded and the session page is already a valid
        # link; failing to parse individual view links must not lose it.
        log.warning("Fastpic: не удалось разобрать ссылки на странице %s: %s", session_url, exc)
        return session_url, []
    page = page_raw.decode("utf-8", errors="replace")
    links = list(
        dict.fromkeys(
            match.group(0)
            for match in re.finditer(
                r"https?://fastpic\.(?:org|ru)/view/\d+/\d{4}/\d{4}/"
                r"[0-9a-fA-F]+\.[A-Za-z0-9]+\.html",
                page,
            )
        )
    )
    return session_url, links


def _imgbox_meta_content(page: str, name: str) -> str:
    escaped = re.escape(name)
    match = re.search(
        rf'<meta[^>]*name="{escaped}"[^>]*content="([^"]*)"', page, re.IGNORECASE
    ) or re.search(
        rf'<meta[^>]*content="([^"]*)"[^>]*name="{escaped}"', page, re.IGNORECASE
    )
    return match.group(1) if match else ""


def _imgbox_start_gallery(session: _HttpSession, album_title: str) -> dict[str, str]:
    raw, _ = session.request(
        "GET",
        f"{IMGBOX_BASE}/",
        label="Imgbox",
        accept="text/html,application/xhtml+xml,*/*",
        retries=1,
        retry_delay=2.0,
    )
    page = raw.decode("utf-8", errors="replace")
    token_match = re.search(
        r'<input[^>]*name="authenticity_token"[^>]*value="([^"]+)"', page
    ) or re.search(
        r'<input[^>]*value="([^"]+)"[^>]*name="authenticity_token"', page
    )
    csrf = html.unescape(_imgbox_meta_content(page, "csrf-token"))
    if not token_match or not csrf:
        raise UploadError(
            "Imgbox: не удалось получить токен (сервис изменил страницу или недоступен)"
        )
    form = urllib.parse.urlencode(
        {
            "gallery": "true",
            "gallery_title": album_title[:100],
            "comments_enabled": "0",
        }
    ).encode("utf-8")
    raw, _ = session.request(
        "POST",
        f"{IMGBOX_BASE}/ajax/token/generate",
        label="Imgbox",
        data=form,
        content_type="application/x-www-form-urlencoded; charset=UTF-8",
        headers={
            "X-Requested-With": "XMLHttpRequest",
            "X-CSRF-Token": csrf,
            "Referer": f"{IMGBOX_BASE}/",
            "Origin": IMGBOX_BASE,
        },
        retries=1,
        retry_delay=2.0,
    )
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise UploadError(f"Imgbox вернул неожиданный ответ: {raw[:300]!r}") from exc
    if not isinstance(payload, dict) or not payload.get("token_id"):
        raise UploadError(f"Imgbox не выдал токен: {raw[:300]!r}")
    token = {
        "authenticity_token": html.unescape(token_match.group(1)),
        "token_id": str(payload.get("token_id", "")),
        "token_secret": str(payload.get("token_secret", "")),
        "gallery_id": str(payload.get("gallery_id", "")),
        "gallery_secret": str(payload.get("gallery_secret", "")),
    }
    if not (token["token_secret"] and token["gallery_id"] and token["gallery_secret"]):
        raise UploadError(f"Imgbox не вернул данные галереи: {raw[:300]!r}")
    return token


def _imgbox_upload_chunk(
    session: _HttpSession,
    token: dict[str, str],
    items: Sequence[UploadItem],
    tempdir: Path,
) -> tuple[list[str], list[str]]:
    files: list[tuple[str, Path, str | None]] = []
    for item in items:
        upload_path, mime = _prepare_image(
            item,
            tempdir,
            max_bytes=IMGBOX_MAX_BYTES,
            label="Imgbox",
            supported_suffixes=IMGBOX_SUFFIXES,
        )
        files.append(("files[]", upload_path, mime))
    fields = [
        ("utf8", "✓"),
        ("authenticity_token", token["authenticity_token"]),
        ("token_id", token["token_id"]),
        ("token_secret", token["token_secret"]),
        ("content_type", "1"),
        ("thumbnail_size", "100c"),
        ("comments_enabled", "0"),
        ("gallery_id", token["gallery_id"]),
        ("gallery_secret", token["gallery_secret"]),
    ]
    body, content_type = _multipart(fields, files)
    raw, _ = session.request(
        "POST",
        f"{IMGBOX_BASE}/upload/process",
        label="Imgbox",
        data=body,
        content_type=content_type,
        headers={
            "X-Requested-With": "XMLHttpRequest",
            "Referer": f"{IMGBOX_BASE}/",
            "Origin": IMGBOX_BASE,
            "Accept": "application/json",
        },
    )
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise UploadError(f"Imgbox вернул неожиданный ответ: {raw[:300]!r}") from exc
    entries = payload.get("files") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        raise UploadError(f"Imgbox не вернул список кадров: {raw[:300]!r}")
    links: list[str] = []
    errors: list[str] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        url = entry.get("url")
        if url and not entry.get("error"):
            links.append(str(url))
        else:
            name = entry.get("name") or "кадр"
            errors.append(f"{name}: {entry.get('error') or 'нет ссылки'}")
    if not links:
        detail = f": {'; '.join(errors)[:400]}" if errors else ""
        raise UploadError(f"Imgbox не принял кадры{detail}")
    return links, errors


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
    if provider not in PROVIDER_IDS:
        raise UploadError("Неизвестный провайдер загрузки")
    if provider == "imgur" and not imgur_client_id.strip():
        raise ConfigError(
            "Для Imgur нужен Client-ID.\n\n"
            "Откройте Настройки → Ссылка на набор, вставьте Client-ID "
            "(api.imgur.com/oauth2/addclient) или выберите Pixhost / Fastpic — "
            "они работают без ключа, доступны из РФ и создают одну ссылку на набор."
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
                first_error = str(exc)
                if not first_error.startswith("Pixhost"):
                    first_error = f"Pixhost: {first_error}"
                raise UploadError(
                    f"{first_error}\nОтдельные ссылки тоже не загрузились: {fallback_exc}"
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

    if provider == "fastpic":
        # Fastpic (RU): no key, uploads up to 30 files per request and returns
        # a session page with all thumbnails and ready links.
        chunks = [
            list(items[i : i + FASTPIC_MAX_FILES])
            for i in range(0, len(items), FASTPIC_MAX_FILES)
        ]
        total_steps = len(chunks) + 1
        done = 0
        session = _HttpSession()
        session_urls: list[str] = []
        view_links: list[str] = []
        with tempfile.TemporaryDirectory(prefix="shotset_fastpic_") as tmp:
            tempdir = Path(tmp)
            uploaded = 0
            for chunk in chunks:
                first = uploaded + 1
                uploaded += len(chunk)
                if len(chunks) == 1:
                    report(f"Fastpic: загружаю кадры ({len(chunk)} шт.)")
                elif first == uploaded:
                    report(f"Fastpic: загружаю кадр {first} из {len(items)}")
                else:
                    report(f"Fastpic: загружаю кадры {first}–{uploaded} из {len(items)}")
                session_url, links_part = _fastpic_upload_batch(session, chunk, tempdir)
                session_urls.append(session_url)
                view_links.extend(links_part)
                done += 1
                report(f"Fastpic: загружено {uploaded} из {len(items)}")
        done += 1
        if len(session_urls) == 1:
            report("Fastpic: страница с кадрами готова")
            return UploadResult(
                provider="fastpic",
                mode="album",
                album_url=session_urls[0],
                links=view_links,
            )
        report("Fastpic: страницы с кадрами готовы")
        return UploadResult(
            provider="fastpic",
            mode="links",
            links=session_urls,
            warning=(
                f"Fastpic принимает не больше {FASTPIC_MAX_FILES} кадров за раз, "
                f"поэтому набор разбит на несколько страниц загрузки "
                f"(ссылок: {len(session_urls)})."
            ),
        )

    if provider == "imgbox":
        # Imgbox: no key, creates a public gallery for the whole set.
        chunks = [
            list(items[i : i + IMGBOX_CHUNK])
            for i in range(0, len(items), IMGBOX_CHUNK)
        ]
        total_steps = len(chunks) + 2
        done = 0
        session = _HttpSession()
        report("Imgbox: создаю галерею")
        token = _imgbox_start_gallery(session, album_title)
        done += 1
        report("Imgbox: галерея создана")
        links: list[str] = []
        errors: list[str] = []
        with tempfile.TemporaryDirectory(prefix="shotset_imgbox_") as tmp:
            tempdir = Path(tmp)
            uploaded = 0
            for chunk in chunks:
                first = uploaded + 1
                uploaded += len(chunk)
                if first == uploaded:
                    report(f"Imgbox: загружаю кадр {first} из {len(items)}")
                else:
                    report(f"Imgbox: загружаю кадры {first}–{uploaded} из {len(items)}")
                chunk_links, chunk_errors = _imgbox_upload_chunk(
                    session, token, chunk, tempdir
                )
                links.extend(chunk_links)
                errors.extend(chunk_errors)
                done += 1
                report(f"Imgbox: загружено {uploaded} из {len(items)}")
        done += 1
        report("Imgbox: галерея готова")
        warning = ""
        if errors:
            warning = (
                f"Imgbox не принял часть кадров ({len(errors)}): "
                f"{'; '.join(errors)[:300]}"
            )
        return UploadResult(
            provider="imgbox",
            mode="album",
            album_url=f"{IMGBOX_BASE}/g/{token['gallery_id']}",
            links=links,
            warning=warning,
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
