"""Шифрование секретов средствами Windows DPAPI (без сторонних зависимостей).

Модуль нужен как резервный способ хранения паролей почты в таблице
``mail_settings``: если системное хранилище ``keyring`` недоступно, пароль
шифруется ключом текущего пользователя Windows (``CryptProtectData``) и
сохраняется строкой ``dpapi:<base64>``. Открытым текстом пароли в БД не
пишутся никогда.

Ключ DPAPI привязан к учётной записи Windows (флаг
``CRYPTPROTECT_LOCAL_MACHINE`` не используется), поэтому копия ``database.db``,
перенесённая на другой ПК или к другому пользователю, пароль не раскрывает:
расшифровка там просто не удастся, и пароль нужно ввести заново в настройках
почты.

Модуль не импортирует ничего из ``app.*``: его используют низкоуровневые
модули (``app.core.secure_store``) и автотесты.
"""

from __future__ import annotations

import base64
import ctypes
import logging
from ctypes import wintypes

logger = logging.getLogger(__name__)

# Префикс значения, зашифрованного DPAPI, в таблице mail_settings.
PREFIX = "dpapi:"

# Не показывать системный запрос подтверждения при шифровании/расшифровке.
_CRYPTPROTECT_UI_FORBIDDEN = 0x1

_IS_WINDOWS = hasattr(ctypes, "WinDLL")
_api_cache = None


class _DataBlob(ctypes.Structure):
    """Структура DATA_BLOB из wincrypt.h."""

    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _api():
    """Возвращает (crypt32, kernel32) с заданными прототипами функций.

    Прототипы важны: без них ctypes на 64-битной платформе может испортить
    указатели, а ``use_last_error=True`` позволяет получить код ошибки Windows.
    """
    global _api_cache
    if _api_cache is not None:
        return _api_cache
    if not _IS_WINDOWS:
        raise RuntimeError("DPAPI доступен только в Windows")

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob), wintypes.LPCWSTR, ctypes.POINTER(_DataBlob),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptProtectData.restype = wintypes.BOOL
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob), ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p,
        wintypes.DWORD, ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    _api_cache = (crypt32, kernel32)
    return _api_cache


def is_available() -> bool:
    """True, если шифрование DPAPI доступно в текущей системе."""
    try:
        _api()
    except (RuntimeError, OSError):
        return False
    return True


def protect(text: str) -> bytes:
    """Шифрует строку ключом текущего пользователя Windows.

    Возвращает зашифрованные байты; при ошибке Windows поднимает OSError.
    """
    crypt32, kernel32 = _api()
    data = text.encode("utf-8")
    buf_in = ctypes.create_string_buffer(data, len(data))
    blob_in = _DataBlob(len(data), ctypes.cast(buf_in, ctypes.POINTER(ctypes.c_char)))
    blob_out = _DataBlob()
    ok = crypt32.CryptProtectData(
        ctypes.byref(blob_in), "PersonDB", None, None, None,
        _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out),
    )
    if not ok:
        raise OSError(f"CryptProtectData: код ошибки Windows {ctypes.get_last_error()}")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def unprotect(blob: bytes) -> str:
    """Расшифровывает данные, созданные protect() на этой учётной записи Windows."""
    crypt32, kernel32 = _api()
    buf_in = ctypes.create_string_buffer(blob, len(blob))
    blob_in = _DataBlob(len(blob), ctypes.cast(buf_in, ctypes.POINTER(ctypes.c_char)))
    blob_out = _DataBlob()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(blob_in), None, None, None, None,
        _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out),
    )
    if not ok:
        raise OSError(f"CryptUnprotectData: код ошибки Windows {ctypes.get_last_error()}")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData).decode("utf-8")
    finally:
        kernel32.LocalFree(blob_out.pbData)


def seal(value: str) -> str:
    """Шифрует значение для хранения в БД: пустая строка или ``dpapi:<base64>``."""
    if not value:
        return ""
    return PREFIX + base64.b64encode(protect(value)).decode("ascii")


def is_sealed(stored: str) -> bool:
    """True, если значение в БД зашифровано DPAPI."""
    return bool(stored) and stored.startswith(PREFIX)


def unseal(stored: str) -> str:
    """Расшифровывает значение из БД.

    Значение без префикса считается старым открытым текстом и возвращается
    как есть (так читаются БД, созданные до появления шифрования).
    """
    if not stored:
        return ""
    if not is_sealed(stored):
        return stored
    return unprotect(base64.b64decode(stored[len(PREFIX):].encode("ascii")))
