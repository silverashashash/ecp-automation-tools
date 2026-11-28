from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from pathlib import Path

from .config import data_root


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def _require_windows():
    if os.name != "nt" or not hasattr(ctypes, "windll"):
        raise RuntimeError("Windows DPAPI unavailable")
    return ctypes.windll.crypt32, ctypes.windll.kernel32


def _blob(data: bytes):
    buffer = ctypes.create_string_buffer(data)
    return _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte))), buffer


def protect_secret(secret: str) -> bytes:
    crypt32, kernel32 = _require_windows()
    source, source_buffer = _blob(secret.encode("utf-8"))
    result = _DataBlob()
    if not crypt32.CryptProtectData(
        ctypes.byref(source), None, None, None, None, 0, ctypes.byref(result)
    ):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        kernel32.LocalFree(result.pbData)
        del source_buffer


def unprotect_secret(blob: bytes) -> str:
    crypt32, kernel32 = _require_windows()
    source, source_buffer = _blob(blob)
    result = _DataBlob()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(source), None, None, None, None, 0, ctypes.byref(result)
    ):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(result.pbData, result.cbData).decode("utf-8")
    finally:
        kernel32.LocalFree(result.pbData)
        del source_buffer


def credential_path() -> Path:
    return data_root() / "credential.bin"


def save_credential(secret: str) -> None:
    root = data_root()
    root.mkdir(parents=True, exist_ok=True)
    credential_path().write_bytes(protect_secret(secret))


def load_credential() -> str | None:
    path = credential_path()
    return None if not path.is_file() else unprotect_secret(path.read_bytes())


def delete_credential() -> None:
    path = credential_path()
    if path.exists():
        path.unlink()
