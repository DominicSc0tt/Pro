"""Безопасное хранение паролей почты в системном хранилище (keyring).

Пароли (``password`` и ``web_password``) хранятся в системном хранилище
учётных данных Windows (Credential Manager) через библиотеку ``keyring``
под сервисом ``PersonDB``.

Если ``keyring`` не установлен или его backend недоступен, программа не
падает: модуль пишет предупреждение в лог, а вызывающий код продолжает
хранить пароли в таблице ``mail_settings`` (поведение «как раньше»).
"""

import logging

logger = logging.getLogger(__name__)

KEYRING_SERVICE = "PersonDB"

# Ключи настроек почты, значения которых являются секретами.
SECRET_KEYS = ("password", "web_password")

_keyring_module = None
_keyring_checked = False


def _get_keyring():
    """Лениво импортирует keyring. Возвращает модуль или None, если он непригоден."""
    global _keyring_module, _keyring_checked
    if _keyring_checked:
        return _keyring_module
    _keyring_checked = True

    try:
        import keyring
    except Exception as exc:
        logger.warning(
            "Библиотека keyring не установлена или недоступна (%s). "
            "Пароли почты будут храниться в таблице mail_settings открытым текстом.",
            exc,
        )
        _keyring_module = None
        return None

    try:
        backend = keyring.get_keyring()
        from keyring.backends import fail as fail_backend, null as null_backend
        if isinstance(backend, (fail_backend.Keyring, null_backend.Keyring)):
            logger.warning(
                "Системное хранилище паролей (keyring) недоступно: backend %s. "
                "Пароли почты будут храниться в таблице mail_settings открытым текстом.",
                type(backend).__name__,
            )
            _keyring_module = None
            return None
    except Exception as exc:
        logger.warning(
            "Не удалось определить backend keyring (%s). "
            "Пароли почты будут храниться в таблице mail_settings открытым текстом.",
            exc,
        )
        _keyring_module = None
        return None

    _keyring_module = keyring
    return keyring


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
    except Exception as exc:
        logger.warning("Не удалось прочитать пароль '%s' из keyring: %s", key, exc)
        return default
    return value if value is not None else default


def set_secret(key: str, value: str) -> bool:
    """Сохраняет пароль в keyring (пустое значение удаляет запись).

    Возвращает True при успехе; False — если keyring недоступен или запись
    не удалась (тогда вызывающий код должен сохранить значение в БД).
    """
    kr = _get_keyring()
    if kr is None:
        return False
    try:
        if value:
            kr.set_password(KEYRING_SERVICE, key, value)
        else:
            _delete_password(kr, key)
    except Exception as exc:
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
    except Exception as exc:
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
        except Exception:
            PasswordDeleteError = ()
        if isinstance(exc, PasswordDeleteError):
            return
        raise