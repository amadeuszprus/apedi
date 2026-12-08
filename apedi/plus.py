"""Install and load the first-party Apedi Plus AI module."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from functools import lru_cache
from pathlib import Path
from threading import Lock
from types import ModuleType
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import __version__
from .settings import CONFIG_DIR


CATALOG = "https://apedi.aprus.dev/api/plus"
SIGNING_KEY = bytes.fromhex("017e0188e6991909a387de060452859658f76e8a947007e17cde93358ea25d98")
MAGIC = b"APEDI-PLUS-AI-1\n"
MAX_PACKAGE = 512 * 1024
PROVIDERS = (
    ("claude", "Claude", "ANTHROPIC_API_KEY"),
    ("openai", "OpenAI", "OPENAI_API_KEY"),
    ("deepseek", "DeepSeek", "DEEPSEEK_API_KEY"),
)
_install_lock = Lock()
_load_lock = Lock()


class PlusError(Exception):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def package_path() -> Path:
    snap_common = os.environ.get("SNAP_USER_COMMON")
    base = Path(snap_common) if snap_common else CONFIG_DIR
    return base / "plus/ai.apediplus"


def _fetch(request: Request, limit: int) -> bytes:
    request.add_header("User-Agent", f"Apedi/{__version__}")
    try:
        with build_opener(_NoRedirect()).open(request, timeout=15) as response:
            data = response.read(limit + 1)
    except HTTPError as exc:
        license_denied = exc.code in (401, 403) and exc.headers.get_content_type() == "application/json"
        exc.close()
        if license_denied:
            raise PlusError("license") from None
        raise PlusError("download") from None
    except OSError:
        raise PlusError("download") from None
    if len(data) > limit:
        raise PlusError("package")
    return data


def _verify(data: bytes, public_key: bytes) -> tuple[int, str]:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    if not data.startswith(MAGIC) or len(data) > MAX_PACKAGE:
        raise PlusError("package")
    signature_start = len(MAGIC)
    payload_start = signature_start + 64
    payload = data[payload_start:]
    try:
        key = Ed25519PublicKey.from_public_bytes(public_key)
        key.verify(data[signature_start:payload_start], payload)
        metadata = json.loads(payload)
        if metadata["api"] != 1:
            raise PlusError("compatibility")
        version, source = metadata["version"], metadata["source"]
        if type(version) is not int or version < 1 or not isinstance(source, str):
            raise PlusError("package")
        return version, source
    except (InvalidSignature, ValueError, TypeError, KeyError):
        raise PlusError("package") from None


def _read_package(path: Path) -> bytes:
    try:
        with path.open("rb") as file:
            return file.read(MAX_PACKAGE + 1)
    except FileNotFoundError:
        raise PlusError("missing") from None
    except OSError:
        raise PlusError("storage") from None


def installed_version() -> int | None:
    try:
        version, _source = _verify(_read_package(package_path()), SIGNING_KEY)
    except PlusError:
        return None
    return version


def install(license_key: str) -> int:
    if not re.fullmatch(r"aplus_[A-Za-z0-9_-]{43}", license_key):
        raise PlusError("license")
    response = _fetch(Request(
        f"{CATALOG}/download-ticket",
        data=b"",
        headers={"Authorization": f"Bearer {license_key}"},
    ), 4096)
    try:
        ticket = json.loads(response)["ticket"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", ticket):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise PlusError("download") from None
    data = _fetch(Request(f"{CATALOG}/download/{ticket}"), MAX_PACKAGE)
    version, _source = _verify(data, SIGNING_KEY)
    path = package_path()
    with _install_lock:
        current_version = installed_version()
        if current_version is not None and version < current_version:
            raise PlusError("rollback")
        temp_path = None
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
                temp_path = Path(file.name)
                file.write(data)
            temp_path.replace(path)
        except OSError:
            raise PlusError("storage") from None
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
    return version


@lru_cache(maxsize=1)
def _load_verified(data: bytes) -> ModuleType:
    _version, source = _verify(data, SIGNING_KEY)
    name = "_apedi_plus_ai"
    module = ModuleType(name)
    previous = sys.modules.get(name)
    sys.modules[name] = module
    try:
        exec(compile(source, "apedi-plus-ai", "exec"), module.__dict__)
        if not all(callable(getattr(module, name, None)) for name in (
            "translate_markdown", "explain_topic",
        )) or not isinstance(getattr(module, "AIError", None), type):
            raise PlusError("compatibility")
    except Exception:
        if previous is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = previous
        raise PlusError("compatibility") from None
    return module


def load() -> ModuleType:
    with _load_lock:
        return _load_verified(_read_package(package_path()))
