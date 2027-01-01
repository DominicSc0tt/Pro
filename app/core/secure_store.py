"""Безопасное хранение паролей почты.

Основной способ — системное хранилище учётных данных Windows (Credential
Manager) через библиотеку ``keyring`` под сервисом ``PersonDB``.

Если ``keyring`` не установлен или его backend недоступен, программа не
падает: пароли шифруются Windows DPAPI (``app.core.dpapi``) и хранятся в
таблице ``mail_settings`` строкой ``dpapi:<base64>``. Открытым текстом в БД
пароли не записываются; копия БД, перенесённая на другой ПК, пароль не
раскрывает.
"""

import logging

from app.core import dpapi

logger = logging.getLogger(__name__)

KEYRING_SERVICE = "PersonDB"

# Ключи настроек почты, значения которых являются секретами.
SECRET_KEYS = ("password", "web_password")

_keyring_module = None
_keyring_checked = False


def _get_keyring(force_retry: bool = False):
    """Лениво импортирует keyring. Возвращает модуль или None, если он непригоден.

    ``force_retry=True`` сбрасывает кэш неудачной проверки и пробует снова:
    backend может заработать позже (разблокирован вход в браузер, поднят
    сервис и т. п.), и повторная попытка не должна быть заблокирована на
    всё время жизни процесса.
    """
    global _keyring_module, _keyring_checked
    if force_retry:
        reset_cache()
    if _keyring_checked:
        return _keyring_module
    _keyring_checked = True

    try:
        import keyring
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Библиотека keyring не установлена или недоступна (%s). "
            "Пароли почты будут храниться в mail_settings в зашифрованном виде (DPAPI).",
            exc,
        )
        _keyring_module = None
        return None

    try:
        backend = keyring.get_keyring()
        from keyring.backends import fail as fail_backend
        from keyring.backends import null as null_backend
        if isinstance(backend, (fail_backend.Keyring, null_backend.Keyring)):
            logger.warning(
                "Системное хранилище паролей (keyring) недоступно: backend %s. "
                "Пароли почты будут храниться в mail_settings в зашифрованном виде (DPAPI).",
                type(backend).__name__,
            )
            _keyring_module = None
            return None
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Не удалось определить backend keyring (%s). "
            "Пароли почты будут храниться в mail_settings в зашифрованном виде (DPAPI).",
            exc,
        )
        _keyring_module = None
        return None

    _keyring_module = keyring
    return keyring


def reset_cache() -> None:
    """Сбрасывает кэш проверки keyring, чтобы следующая проверка была повторной."""
    global _keyring_module, _keyring_checked
    _keyring_module = None
    _keyring_checked = False


def is_available() -> bool:
    """True, если keyring установлен и его системное хранилище доступно."""
    return _get_keyring() is not None


def get_secret(key: str, default: str = "") -> str:
    """Читает пароль из keyring. При недоступности keyring возвращает default."""
    kr = _get_keyring()
    if kr is None:
        return default
    try:
        value = kr.get_password(KEYRING_SERVICE, key)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Не удалось прочитать пароль '%s' из keyring: %s", key, exc)
        return default
    return value if value is not None else default


def set_secret(key: str, value: str) -> bool:
    """Сохраняет пароль в keyring (пустое значение удаляет запись).

    Возвращает True при успехе; False — если keyring недоступен или запись
    не удалась (тогда вызывающий код хранит значение в БД зашифрованным через
    :func:`seal_for_db`).
    """
    kr = _get_keyring()
    if kr is None:
        # Одна повторная попытка: backend мог стать доступен после сбоя.
        kr = _get_keyring(force_retry=True)
    if kr is None:
        return False
    try:
        if value:
            kr.set_password(KEYRING_SERVICE, key, value)
        else:
            _delete_password(kr, key)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Не удалось сохранить пароль '%s' в keyring: %s", key, exc)
        return False
    return True


def delete_secret(key: str) -> bool:
    """Удаляет пароль из keyring. Возвращает True при успехе."""
    kr = _get_keyring()
    if kr is None:
        return False
    try:
        _delete_password(kr, key)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Не удалось удалить пароль '%s' из keyring: %s", key, exc)
        return False
    return True


def _delete_password(kr, key: str):
    """Удаляет запись; отсутствие записи (PasswordDeleteError) ошибкой не считается."""
    try:
        kr.delete_password(KEYRING_SERVICE, key)
    except Exception as exc:
        try:
            from keyring.errors import PasswordDeleteError
        except ImportError:
            PasswordDeleteError = ()
        if isinstance(exc, PasswordDeleteError):
            return
        raise


# ---------- Резервное хранение секретов в БД (Windows DPAPI) ----------

def seal_for_db(value: str) -> str:
    """Шифрует секрет для хранения в таблице mail_settings.

    Пустое значение остаётся пустой строкой. Если DPAPI недоступен (не
    Windows), возвращается пустая строка: открытым текстом пароль не
    сохраняется ни при каких условиях — пароль придётся ввести заново.
    """
    if not value:
        return ""
    try:
        return dpapi.seal(value)
    except Exception:
        logger.exception(
            "Не удалось зашифровать пароль почты (DPAPI). "
            "Пароль не сохранён в БД — его нужно будет ввести заново."
        )
        return ""


def open_from_db(stored: str) -> str:
    """Читает секрет из таблицы mail_settings.

    Значение ``dpapi:<base64>`` расшифровывается; старый открытый текст
    (БД до появления шифрования) возвращается как есть. Если расшифровка не
    удалась (БД перенесена с другого ПК/пользователя), пишется предупреждение
    и возвращается пустая строка.
    """
    if not stored:
        return ""
    try:
        return dpapi.unseal(stored)
    except Exception:  # noqa: BLE001
        logger.warning(
            "Не удалось расшифровать пароль почты из БД (DPAPI). "
            "Скорее всего, база перенесена с другого ПК или пользователя — "
            "укажите пароль заново в настройках почты."
        )
        return ""


def is_sealed(stored: str) -> bool:
    """True, если значение в таблице mail_settings зашифровано DPAPI."""
    return dpapi.is_sealed(stored or "")
