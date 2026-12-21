"""Lightweight GetAPI HTTP client and tensor/media utilities for ComfyUI."""

from __future__ import annotations

import base64
import io
import ipaddress
import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

try:
    import requests as _requests
except ImportError:
    _requests = None

try:
    import numpy as _np
except Exception:
    _np = None

try:
    import torch as _torch
except Exception:
    _torch = None

from PIL import Image

LOGGER = logging.getLogger("getapi_comfyui")

DEFAULT_BASE_URL = "https://api.getapi.pro"
DEFAULT_CATALOG_URL = "https://getapi.pro/api/public/catalog"
ALLOWED_BASE_HOSTS = ("api.getapi.pro", "cnapi.getapi.pro", "relay-api.getapi.pro")

MAX_IMAGE_AUDIO_BYTES = 50 * 1024 * 1024
MAX_VIDEO_BYTES = 250 * 1024 * 1024
MAX_REDIRECTS = 3
CATALOG_CACHE_TTL_SECONDS = 300.0

NANO_BANANA_WIRE_MODELS: Dict[str, str] = {
    "google/nano-banana-2": "gemini-3.1-flash-image",
    "google/nano-banana-2.1": "gemini-nano-banana-2.1",
    "google/nano-banana-3": "gemini-nano-banana-3",
    "google/nano-banana-pro": "gemini-3-pro-image",
}

_SK_SECRET_RE = re.compile(r"sk-[A-Za-z0-9_-]{8,}")
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_-]+")
_SENSITIVE_HEADER_KEYS = ("authorization", "x-goog-api-key", "proxy-authorization", "cookie")

_catalog_cache: Optional[List[Dict[str, Any]]] = None
_catalog_cache_ts: float = 0.0


def _is_truthy_env(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def redact_secrets(text: str, secret: str = "") -> str:
    """Mask explicit API keys and sk-* token patterns inside error strings."""
    result = str(text or "")
    cleaned_secret = (secret or "").strip()
    if len(cleaned_secret) >= 4:
        result = result.replace(cleaned_secret, "sk-***REDACTED***")
    result = _SK_SECRET_RE.sub("sk-***REDACTED***", result)
    return result


def _extract_secret_from_headers(headers: Optional[Dict[str, str]]) -> str:
    if not headers:
        return ""
    for k, v in headers.items():
        lk = k.lower()
        if lk == "authorization" and isinstance(v, str):
            parts = v.split(None, 1)
            return parts[1].strip() if len(parts) == 2 else v.strip()
        if lk == "x-goog-api-key" and isinstance(v, str):
            return v.strip()
    return ""


def _validate_base_url_hygiene(url: str) -> urllib.parse.SplitResult:
    parsed = urllib.parse.urlsplit(url)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"Unsupported GetAPI base_url scheme: {url!r}")
    if not parsed.hostname:
        raise ValueError(f"Invalid GetAPI base_url (missing hostname): {url!r}")
    # Accessing parsed.port validates malformed ports.
    _ = parsed.port
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(f"Refusing GetAPI base_url with embedded credentials: {url!r}")
    if parsed.query or parsed.fragment:
        raise ValueError(f"Refusing GetAPI base_url with query or fragment: {url!r}")
    if ".." in parsed.path:
        raise ValueError(f"Refusing GetAPI base_url with path traversal: {url!r}")
    return parsed


def _canonical_origin(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    port = parsed.port
    default_port = 443 if scheme == "https" else 80
    netloc = f"{host}:{port}" if (port is not None and port != default_port) else host
    return f"{scheme}://{netloc}"


def _canonical_base_origin(url: str) -> str:
    parsed = _validate_base_url_hygiene(url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    port = parsed.port
    default_port = 443 if scheme == "https" else 80
    netloc = f"{host}:{port}" if (port is not None and port != default_port) else host
    return f"{scheme}://{netloc}{parsed.path.rstrip('/')}"


def _is_official_getapi_url(url: str) -> bool:
    parsed = _validate_base_url_hygiene(url)
    if parsed.scheme.lower() != "https":
        return False
    if parsed.port not in (None, 443):
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host or host.startswith("."):
        return False
    return host in ALLOWED_BASE_HOSTS or host.endswith(".getapi.pro")


def _is_blocked_ip(host: str) -> bool:
    bare = host.strip("[]").lower()
    if "%" in bare:
        bare = bare.split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(bare)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_unspecified
        or ip.is_reserved
    ):
        return True
    # Block RFC 6598 CGNAT range (100.64.0.0/10)
    if isinstance(ip, ipaddress.IPv4Address) and ip in ipaddress.ip_network("100.64.0.0/10"):
        return True
    return False


def _validate_download_url(url: str) -> urllib.parse.SplitResult:
    parsed = urllib.parse.urlsplit((url or "").strip())
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"Unsupported media download URL scheme: {url!r}")
    if not parsed.hostname:
        raise ValueError(f"Invalid media download URL (missing hostname): {url!r}")
    _ = parsed.port
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(f"Refusing media download URL with embedded credentials: {url!r}")

    env_base = os.environ.get("GETAPI_BASE_URL", "").strip()
    allow_custom = _is_truthy_env("GETAPI_ALLOW_CUSTOM_BASE_URL")
    if allow_custom:
        return parsed
    if env_base:
        try:
            if _canonical_origin(url) == _canonical_origin(env_base):
                return parsed
        except ValueError:
            pass

    if scheme != "https":
        raise ValueError(f"Refusing non-HTTPS media download URL: {url!r}")

    host = parsed.hostname.lower().rstrip(".")
    if (
        not host
        or host == "localhost"
        or host.endswith(".localhost")
        or host.endswith(".local")
        or host.endswith(".internal")
        or _is_blocked_ip(host)
    ):
        raise ValueError(f"Refusing media download from private or local host {host!r}")
    return parsed


def resolve_api_key(explicit: str = "") -> str:
    key = (explicit or "").strip() or os.environ.get("GETAPI_API_KEY", "").strip()
    if not key:
        raise ValueError(
            "Missing GetAPI API key. Pass api_key to the node, wire a GetAPI Config node, "
            "or set GETAPI_API_KEY (https://getapi.pro/keys)."
        )
    return key


def normalize_base_url(base_url: str = "") -> str:
    env_base = os.environ.get("GETAPI_BASE_URL", "").strip()
    val = (base_url or "").strip() or env_base or DEFAULT_BASE_URL
    _validate_base_url_hygiene(val)

    if _is_official_getapi_url(val):
        return val.rstrip("/")
    if _is_truthy_env("GETAPI_ALLOW_CUSTOM_BASE_URL"):
        return val.rstrip("/")
    if env_base and _canonical_base_origin(val) == _canonical_base_origin(env_base):
        return val.rstrip("/")

    raise ValueError(
        f"Refusing untrusted GetAPI base_url {val!r}. "
        "By default only https://api.getapi.pro and https://*.getapi.pro are allowed so workflow JSON files "
        "cannot redirect GETAPI_API_KEY. Set host-level GETAPI_BASE_URL to match your relay or "
        "GETAPI_ALLOW_CUSTOM_BASE_URL=1 to explicitly allow custom endpoints."
    )


def get_output_root() -> Path:
    """Return the canonical ComfyUI output root directory (or ./output fallback)."""
    try:
        import folder_paths  # type: ignore

        base_out = folder_paths.get_output_directory()
        if base_out:
            return Path(os.path.realpath(str(Path(base_out).expanduser())))
    except Exception:
        pass
    return Path(os.path.realpath(str(Path.cwd() / "output")))


def default_output_dir() -> str:
    return str(get_output_root() / "getapi")


def _is_within_root(root_real: Path, candidate_real: Path) -> bool:
    try:
        common = os.path.commonpath([str(root_real), str(candidate_real)])
    except ValueError:
        return False
    return os.path.normcase(common) == os.path.normcase(str(root_real))


def normalize_output_subdir(output_dir: str = "") -> str:
    """Validate and normalize output_dir as a safe relative subdirectory under ComfyUI's output root."""
    raw = str(output_dir or "").strip()
    if raw in {"", ".", "./", "./output/getapi", "output/getapi"}:
        return "getapi"
    if any(ord(ch) < 32 for ch in raw):
        raise ValueError("Invalid output_dir: control characters are not allowed")
    if raw.startswith("~"):
        raise ValueError(f"Refusing output_dir outside ComfyUI output directory: {raw!r}")
    if raw.startswith(("/", "\\")) or os.path.isabs(raw) or re.match(r"^[A-Za-z]:", raw):
        raise ValueError(f"Refusing absolute or drive-prefixed output_dir: {raw!r}")

    parts = [p for p in re.split(r"[/\\]+", raw) if p != ""]
    cleaned: List[str] = []
    for part in parts:
        if part == ".":
            continue
        if part == "..":
            raise ValueError(f"Refusing output_dir with parent directory traversal ('..'): {raw!r}")
        if ":" in part:
            raise ValueError(f"Refusing output_dir containing ':': {raw!r}")
        cleaned.append(part)
    if not cleaned:
        return "getapi"
    return "/".join(cleaned)


def resolve_output_dir(output_dir: str = "") -> Path:
    """Resolve output_dir strictly inside ComfyUI's output directory, blocking symlink escapes."""
    root_real = get_output_root()
    subdir = normalize_output_subdir(output_dir)

    cur = root_real
    for part in subdir.split("/"):
        cur = cur / part
        if cur.is_symlink() or cur.exists():
            resolved = Path(os.path.realpath(str(cur)))
            if not _is_within_root(root_real, resolved):
                raise ValueError(f"Refusing output_dir escaping ComfyUI output directory via symlink: {output_dir!r}")

    target_real = Path(os.path.realpath(str(cur)))
    if not _is_within_root(root_real, target_real):
        raise ValueError(f"Refusing output_dir outside ComfyUI output directory: {output_dir!r}")
    if target_real.exists() and not target_real.is_dir():
        raise ValueError(f"Resolved output_dir is not a directory: {output_dir!r}")
    return target_real


def resolve_connection(
    api_key: str = "",
    base_url: str = "",
    output_dir: str = "",
    config: Optional[Dict[str, str]] = None,
) -> Tuple[str, str, str]:
    """Resolve effective (api_key, base_url, output_dir) from widget, config node, and env."""
    cfg = config if isinstance(config, dict) else {}
    effective_key = resolve_api_key((api_key or "").strip() or str(cfg.get("api_key") or ""))

    raw_base = (base_url or "").strip()
    cfg_base = str(cfg.get("base_url") or "").strip()
    if raw_base and raw_base.rstrip("/") != DEFAULT_BASE_URL:
        effective_base_raw = raw_base
    else:
        effective_base_raw = cfg_base or raw_base
    effective_base = normalize_base_url(effective_base_raw)

    raw_out = (output_dir or "").strip()
    cfg_out = str(cfg.get("output_dir") or "").strip()
    if raw_out and raw_out not in {"./output/getapi", "output/getapi", "getapi"}:
        effective_out_raw = raw_out
    else:
        effective_out_raw = cfg_out or raw_out
    effective_out = normalize_output_subdir(effective_out_raw)
    resolve_output_dir(effective_out)

    return effective_key, effective_base, effective_out


def fetch_public_catalog(timeout: float = 8.0, force_refresh: bool = False) -> List[Dict[str, Any]]:
    """Fetch public GetAPI model catalog with 5-minute in-memory TTL cache (no API key sent)."""
    global _catalog_cache, _catalog_cache_ts
    now = time.monotonic()
    if not force_refresh and _catalog_cache is not None and (now - _catalog_cache_ts) < CATALOG_CACHE_TTL_SECONDS:
        return _catalog_cache
    try:
        raw = download_bytes(DEFAULT_CATALOG_URL, timeout=int(max(1.0, timeout)), max_bytes=10 * 1024 * 1024)
        parsed = json.loads(raw.decode("utf-8"))
        container = parsed.get("data") if isinstance(parsed, dict) and isinstance(parsed.get("data"), dict) else parsed
        models = container.get("models") if isinstance(container, dict) else None
        if isinstance(models, list):
            _catalog_cache = [m for m in models if isinstance(m, dict)]
            _catalog_cache_ts = now
            return _catalog_cache
    except Exception as exc:
        LOGGER.debug("GetAPI public catalog fetch skipped: %s", exc)
    return _catalog_cache or []


def resolve_nano_banana_wire_model(model: str, catalog: Optional[Sequence[Dict[str, Any]]] = None) -> str:
    """Resolve canonical Nano Banana model ID to Gemini generateContent wire ID."""
    trimmed = (model or "").strip()
    if not trimmed:
        return NANO_BANANA_WIRE_MODELS["google/nano-banana-3"]

    def _lookup(items: Sequence[Dict[str, Any]]) -> str:
        needle = trimmed.lower()
        for entry in items:
            cid = str(entry.get("canonical_id") or "").strip()
            mid = str(entry.get("id") or "").strip()
            if cid.lower() == needle or mid.lower() == needle:
                if mid:
                    return mid
        return ""

    if catalog:
        hit = _lookup(catalog)
        if hit:
            return hit

    if trimmed in NANO_BANANA_WIRE_MODELS:
        return NANO_BANANA_WIRE_MODELS[trimmed]

    if not trimmed.startswith("gemini-"):
        fetched = fetch_public_catalog()
        hit = _lookup(fetched)
        if hit:
            return hit

    return trimmed[len("google/") :] if trimmed.startswith("google/") else trimmed


def resolve_speech_protocol(model: str) -> str:
    """Return 'minimax-speech' for MiniMax T2A models, otherwise 'openai-speech'."""
    low = (model or "").strip().lower()
    if "minimax/speech" in low or "speech-2." in low:
        return "minimax-speech"
    return "openai-speech"


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RuntimeError(f"Refusing HTTP {code} redirect on authenticated GetAPI request ({req.full_url})")


def http_json(
    method: str,
    url: str,
    headers: Dict[str, str],
    payload: Optional[Dict[str, Any]] = None,
    timeout: int = 120,
) -> Tuple[Dict[str, str], Dict[str, Any]]:
    secret = _extract_secret_from_headers(headers)
    if _requests is not None:
        resp = _requests.request(
            method,
            url,
            headers=headers,
            json=payload,
            timeout=timeout,
            allow_redirects=False,
        )
        if 300 <= resp.status_code < 400:
            raise RuntimeError(f"Refusing HTTP {resp.status_code} redirect on authenticated GetAPI request ({url})")
        if resp.status_code >= 400:
            raise RuntimeError(
                f"GetAPI HTTP {resp.status_code} ({url}): {redact_secrets(resp.text[:500], secret)}"
            )
        hdrs = {k.lower(): v for k, v in resp.headers.items()}
        return hdrs, resp.json()

    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=body, method=method)
    for k, v in headers.items():
        req.add_header(k, v)
    opener = urllib.request.build_opener(_NoRedirectHandler())
    try:
        with opener.open(req, timeout=timeout) as resp:
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return hdrs, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_text = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"GetAPI HTTP {exc.code} ({url}): {redact_secrets(err_text[:500], secret)}"
        ) from exc


def _read_bounded_stream(chunks, max_bytes: int, label: str) -> bytes:
    buf = bytearray()
    for chunk in chunks:
        if not chunk:
            continue
        buf.extend(chunk)
        if len(buf) > max_bytes:
            raise RuntimeError(f"Response from {label} exceeds {max_bytes // (1024 * 1024)} MB safety limit")
    return bytes(buf)


def http_bytes(
    method: str,
    url: str,
    headers: Dict[str, str],
    payload: Optional[Dict[str, Any]] = None,
    timeout: int = 180,
    max_bytes: int = MAX_IMAGE_AUDIO_BYTES,
) -> Tuple[Dict[str, str], bytes]:
    """Authenticated request returning raw bytes (used for /v1/audio/speech) without redirects."""
    secret = _extract_secret_from_headers(headers)
    if _requests is not None:
        resp = _requests.request(
            method,
            url,
            headers=headers,
            json=payload,
            timeout=timeout,
            allow_redirects=False,
            stream=True,
        )
        try:
            if 300 <= resp.status_code < 400:
                raise RuntimeError(
                    f"Refusing HTTP {resp.status_code} redirect on authenticated GetAPI request ({url})"
                )
            if resp.status_code >= 400:
                err_txt = resp.text[:500]
                raise RuntimeError(
                    f"GetAPI HTTP {resp.status_code} ({url}): {redact_secrets(err_txt, secret)}"
                )
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            data = _read_bounded_stream(resp.iter_content(chunk_size=65536), max_bytes, url)
            return hdrs, data
        finally:
            resp.close()

    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=body, method=method)
    for k, v in headers.items():
        req.add_header(k, v)
    opener = urllib.request.build_opener(_NoRedirectHandler())
    try:
        with opener.open(req, timeout=timeout) as resp:
            hdrs = {k.lower(): v for k, v in resp.headers.items()}

            def _iter_resp():
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    yield chunk

            return hdrs, _read_bounded_stream(_iter_resp(), max_bytes, url)
    except urllib.error.HTTPError as exc:
        err_text = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"GetAPI HTTP {exc.code} ({url}): {redact_secrets(err_text[:500], secret)}"
        ) from exc


def _sanitize_header_param(value: str) -> str:
    return re.sub(r'[\r\n"]+', "_", str(value or ""))


def build_multipart_form_data(
    fields: Sequence[Tuple[str, str]],
    files: Sequence[Tuple[str, str, str, bytes]],
) -> Tuple[bytes, str]:
    """Pure-Python multipart/form-data encoder for /v1/images/edits."""
    boundary = f"----GetAPIComfyBoundary{uuid.uuid4().hex}"
    chunks: List[bytes] = []
    for name, value in fields:
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{_sanitize_header_param(name)}"\r\n\r\n'
                f"{value}\r\n"
            ).encode("utf-8")
        )
    for field_name, filename, content_type, data in files:
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{_sanitize_header_param(field_name)}"; '
                f'filename="{_sanitize_header_param(filename)}"\r\n'
                f"Content-Type: {_sanitize_header_param(content_type or 'application/octet-stream')}\r\n\r\n"
            ).encode("utf-8")
        )
        chunks.append(data)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def http_multipart_json(
    url: str,
    headers: Dict[str, str],
    fields: Sequence[Tuple[str, str]],
    files: Sequence[Tuple[str, str, str, bytes]],
    timeout: int = 240,
) -> Tuple[Dict[str, str], Dict[str, Any]]:
    """Authenticated multipart POST returning parsed JSON without redirects."""
    secret = _extract_secret_from_headers(headers)
    body, content_type = build_multipart_form_data(fields, files)
    req_headers = {k: v for k, v in headers.items() if k.lower() != "content-type"}
    req_headers["Content-Type"] = content_type

    if _requests is not None:
        resp = _requests.post(
            url,
            headers=req_headers,
            data=body,
            timeout=timeout,
            allow_redirects=False,
        )
        if 300 <= resp.status_code < 400:
            raise RuntimeError(
                f"Refusing HTTP {resp.status_code} redirect on authenticated GetAPI request ({url})"
            )
        if resp.status_code >= 400:
            raise RuntimeError(
                f"GetAPI HTTP {resp.status_code} ({url}): {redact_secrets(resp.text[:500], secret)}"
            )
        hdrs = {k.lower(): v for k, v in resp.headers.items()}
        return hdrs, resp.json()

    req = urllib.request.Request(url, data=body, method="POST")
    for k, v in req_headers.items():
        req.add_header(k, v)
    opener = urllib.request.build_opener(_NoRedirectHandler())
    try:
        with opener.open(req, timeout=timeout) as resp:
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return hdrs, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_text = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"GetAPI HTTP {exc.code} ({url}): {redact_secrets(err_text[:500], secret)}"
        ) from exc


def download_bytes(
    url: str,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 180,
    max_bytes: int = MAX_VIDEO_BYTES,
) -> bytes:
    """Download external media safely with SSRF validation, credential stripping, and byte caps."""
    safe_headers = {
        k: v for k, v in (headers or {}).items() if k.lower() not in _SENSITIVE_HEADER_KEYS
    }
    current = (url or "").strip()
    for hop in range(MAX_REDIRECTS + 1):
        _validate_download_url(current)
        if _requests is not None:
            resp = _requests.get(
                current,
                headers=safe_headers,
                timeout=timeout,
                allow_redirects=False,
                stream=True,
            )
            try:
                if 300 <= resp.status_code < 400:
                    loc = resp.headers.get("Location") or resp.headers.get("location") or ""
                    if not loc:
                        raise RuntimeError(f"Download redirect missing Location header: {current}")
                    if hop >= MAX_REDIRECTS:
                        raise RuntimeError(f"Download exceeded maximum redirects ({MAX_REDIRECTS}): {url}")
                    current = urllib.parse.urljoin(current, loc)
                    continue
                if resp.status_code >= 400:
                    raise RuntimeError(f"Download failed HTTP {resp.status_code}: {current}")
                return _read_bounded_stream(resp.iter_content(chunk_size=65536), max_bytes, current)
            finally:
                resp.close()

        req = urllib.request.Request(current, headers=safe_headers, method="GET")
        opener = urllib.request.build_opener(_NoRedirectHandler())
        try:
            with opener.open(req, timeout=timeout) as resp:
                def _iter_resp():
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        yield chunk

                return _read_bounded_stream(_iter_resp(), max_bytes, current)
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                loc = exc.headers.get("Location") or ""
                if not loc:
                    raise RuntimeError(f"Download redirect missing Location header: {current}") from exc
                if hop >= MAX_REDIRECTS:
                    raise RuntimeError(f"Download exceeded maximum redirects ({MAX_REDIRECTS}): {url}") from exc
                current = urllib.parse.urljoin(current, loc)
                continue
            raise RuntimeError(f"Download failed HTTP {exc.code}: {current}") from exc
        except RuntimeError as exc:
            if "Refusing HTTP" in str(exc) and "redirect" in str(exc):
                raise ValueError(f"Blocked unsafe redirect during media download: {current}") from exc
            raise
    raise RuntimeError(f"Download exceeded maximum redirects ({MAX_REDIRECTS}): {url}")


def _sanitize_filename_part(value: str, fallback: str) -> str:
    cleaned = _SAFE_NAME_RE.sub("_", str(value or "").strip()).strip("_-")
    return cleaned[:48] or fallback


def save_media_file(raw: bytes, output_dir: str, prefix: str, ext: str) -> str:
    root_real = get_output_root()
    target_dir = resolve_output_dir(output_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    target_real = Path(os.path.realpath(str(target_dir)))
    if not _is_within_root(root_real, target_real):
        raise ValueError("Refusing to write media outside ComfyUI output directory")
    safe_prefix = _sanitize_filename_part(prefix, "getapi")
    safe_ext = _sanitize_filename_part(ext.lstrip("."), "bin")
    ts = int(time.time() * 1000)
    out = target_real / f"{safe_prefix}_{ts}.{safe_ext}"
    if out.is_symlink():
        raise ValueError("Refusing to write media through a symlink target")
    out_real = Path(os.path.realpath(str(out)))
    if out_real.parent != target_real or not _is_within_root(root_real, out_real):
        raise ValueError("Refusing to write media outside target output directory")
    out_real.write_bytes(raw)
    return str(out_real)


def record_task_submission(
    output_dir: str,
    engine: str,
    model: str,
    task_id: str,
    generation_id: str,
    save_journal: bool = False,
) -> None:
    """Log submitted task/generation IDs immediately so interrupted jobs remain recoverable."""
    LOGGER.info(
        "[GetAPI] submitted engine=%s model=%s task_id=%s generation_id=%s",
        engine,
        model,
        task_id,
        generation_id,
    )
    if not save_journal:
        return
    root_real = get_output_root()
    target_dir = resolve_output_dir(output_dir)
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        target_real = Path(os.path.realpath(str(target_dir)))
        if not _is_within_root(root_real, target_real):
            raise ValueError("Refusing to write task journal outside ComfyUI output directory")
        journal = target_real / "getapi_tasks.jsonl"
        if journal.is_symlink():
            raise ValueError("Refusing to write task journal through a symlink")
        journal_real = Path(os.path.realpath(str(journal)))
        if journal_real.parent != target_real or not _is_within_root(root_real, journal_real):
            raise ValueError("Refusing to write task journal outside target output directory")
        entry = {
            "ts": int(time.time()),
            "engine": engine,
            "model": model,
            "task_id": task_id,
            "generation_id": generation_id,
        }
        with journal_real.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        # Never block generation if local journal storage is read-only.
        pass


def _frame_to_png_bytes(frame: Any) -> bytes:
    if hasattr(frame, "detach"):
        try:
            frame = frame.detach().cpu().numpy()
        except Exception:
            frame = frame.detach().cpu().tolist()
    if _np is not None and isinstance(frame, _np.ndarray):
        arr = (_np.clip(frame, 0.0, 1.0) * 255.0).astype(_np.uint8)
        pil_img = Image.fromarray(arr).convert("RGB")
    elif isinstance(frame, Image.Image):
        pil_img = frame.convert("RGB")
    elif isinstance(frame, list):
        height = len(frame)
        width = len(frame[0]) if height else 0
        pil_img = Image.new("RGB", (width, height))
        flat = [
            tuple(max(0, min(255, int(round(ch * 255.0)))) for ch in px[:3])
            for row in frame
            for px in row
        ]
        pil_img.putdata(flat)
    else:
        raise TypeError("Unsupported ComfyUI image input; expected Tensor, ndarray, list, or PIL.Image")
    buf = io.BytesIO()
    pil_img.save(buf, format="PNG")
    return buf.getvalue()


def _extract_image_frames(image_tensor: Any, max_images: int = 6) -> List[Any]:
    if image_tensor is None:
        return []
    if isinstance(image_tensor, Image.Image):
        return [image_tensor]
    if hasattr(image_tensor, "ndim"):
        ndim = int(image_tensor.ndim)
        if ndim == 4:
            count = min(int(image_tensor.shape[0]), max_images)
            return [image_tensor[i] for i in range(count)]
        return [image_tensor]
    if isinstance(image_tensor, (list, tuple)) and image_tensor:
        first = image_tensor[0]
        # List of PIL Images or 4D nested list [B, H, W, C]
        if isinstance(first, Image.Image):
            return list(image_tensor[:max_images])
        if (
            isinstance(first, list)
            and first
            and isinstance(first[0], list)
            and first[0]
            and isinstance(first[0][0], (list, tuple))
        ):
            return list(image_tensor[:max_images])
        return [image_tensor]
    return [image_tensor]


def tensor_batch_to_png_bytes_list(image_tensor: Any, max_images: int = 6) -> List[bytes]:
    """Convert ComfyUI IMAGE tensor ([B, H, W, C] or [H, W, C]) into PNG byte slices."""
    frames = _extract_image_frames(image_tensor, max_images=max_images)
    return [_frame_to_png_bytes(frame) for frame in frames]


def tensor_batch_to_png_base64_list(image_tensor: Any, max_images: int = 6) -> List[str]:
    """Convert ComfyUI IMAGE tensor batch into base64-encoded PNG strings."""
    return [base64.b64encode(raw).decode("ascii") for raw in tensor_batch_to_png_bytes_list(image_tensor, max_images=max_images)]


def tensor_to_png_base64(image_tensor: Any) -> str:
    """Convert first frame of a ComfyUI IMAGE tensor [B, H, W, C] into a base64 PNG string."""
    encoded = tensor_batch_to_png_base64_list(image_tensor, max_images=1)
    return encoded[0] if encoded else ""


def png_bytes_to_comfy_tensor(raw: bytes) -> Any:
    """Convert PNG/JPEG/WebP bytes into ComfyUI IMAGE tensor [1, H, W, 3] float32."""
    pil_img = Image.open(io.BytesIO(raw)).convert("RGB")
    if _np is not None and _torch is not None:
        try:
            arr = _np.array(pil_img, dtype=_np.float32) / 255.0
            return _torch.from_numpy(arr)[None, ...]
        except Exception:
            pass
    width, height = pil_img.size
    pixels = list(pil_img.getdata())
    rows = []
    for y in range(height):
        row = pixels[y * width : (y + 1) * width]
        rows.append([[r / 255.0, g / 255.0, b / 255.0] for (r, g, b) in row])
    if _torch is not None:
        return _torch.tensor([rows], dtype=_torch.float32)
    return [rows]


def _extract_numeric_progress(payload: Dict[str, Any]) -> Optional[int]:
    if not isinstance(payload, dict):
        return None
    for candidate in (
        payload.get("progress"),
        (payload.get("output") or {}).get("progress") if isinstance(payload.get("output"), dict) else None,
        (payload.get("task") or {}).get("progress") if isinstance(payload.get("task"), dict) else None,
    ):
        if isinstance(candidate, (int, float)):
            pct = candidate * 100.0 if 0.0 < candidate <= 1.0 else float(candidate)
            return max(0, min(95, int(round(pct))))
    return None


def _sleep_with_interrupt(seconds: float, check_interrupt: Optional[Callable[[], None]]) -> None:
    remaining = max(0.0, seconds)
    while remaining > 0.0:
        if check_interrupt is not None:
            check_interrupt()
        step = min(0.25, remaining)
        time.sleep(step)
        remaining -= step


def poll_until_ready(
    poll_fn,
    terminal_success: Tuple[str, ...],
    terminal_failure: Tuple[str, ...],
    interval_seconds: float,
    timeout_seconds: float,
    progress_callback: Optional[Callable[[int, int], None]] = None,
    check_interrupt: Optional[Callable[[], None]] = None,
    task_label: str = "",
) -> Dict[str, Any]:
    """Poll an async job with optional ComfyUI ProgressBar and prompt Cancel support."""
    if check_interrupt is None:
        try:
            import comfy.model_management as _mm  # type: ignore

            check_interrupt = _mm.throw_exception_if_processing_interrupted
        except Exception:
            check_interrupt = None

    if progress_callback is None:
        try:
            from comfy.utils import ProgressBar  # type: ignore

            pbar = ProgressBar(100)

            def _comfy_progress(current: int, total: int = 100) -> None:
                pbar.update_absolute(current, total)

            progress_callback = _comfy_progress
        except Exception:
            progress_callback = None

    start = time.monotonic()
    deadline = start + max(5.0, timeout_seconds)
    sleep_for = max(0.05, interval_seconds)
    attempt = 0
    label_suffix = f" ({task_label})" if task_label else ""

    while True:
        if check_interrupt is not None:
            check_interrupt()
        state, payload = poll_fn()
        norm = (state or "").strip().lower()
        if norm in terminal_success:
            if progress_callback is not None:
                try:
                    progress_callback(100, 100)
                except Exception:
                    pass
            return payload
        if norm in terminal_failure:
            detail = redact_secrets(json.dumps(payload, ensure_ascii=False)[:500])
            raise RuntimeError(f"GetAPI async task failed{label_suffix} with state={state}: {detail}")
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"GetAPI async task timed out after {timeout_seconds}s{label_suffix} (last state={state})"
            )
        attempt += 1
        if progress_callback is not None:
            upstream_pct = _extract_numeric_progress(payload)
            if upstream_pct is not None:
                pct = upstream_pct
            else:
                elapsed = time.monotonic() - start
                pct = min(95, max(5, int(round(95.0 * (elapsed / (elapsed + 45.0))))))
            try:
                progress_callback(pct, 100)
            except Exception:
                pass
        _sleep_with_interrupt(sleep_for, check_interrupt)


def query_generation_receipt(
    api_key: str,
    base_url: str,
    generation_id: str,
    config: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    effective_key, effective_base, _ = resolve_connection(api_key=api_key, base_url=base_url, config=config)
    url = f"{effective_base}/v1/generation?{urllib.parse.urlencode({'id': generation_id.strip()})}"
    _, body = http_json("GET", url, {"Authorization": f"Bearer {effective_key}"})
    return body.get("data") or {}
