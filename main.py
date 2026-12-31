"""Точка входа приложения «Учет людей и документов».

Здесь только настройка логирования и запуск главного окна — вся логика лежит в
отдельных модулях (app.main_window, app.people.people_page, app.schedule..., app.mail...).
"""
import os
import sys
import logging
from logging.handlers import RotatingFileHandler

APP_VERSION = "5.3.0"


def setup_logging():
    """Логи в %LOCALAPPDATA%\\PersonDB\\logs\\app.log с ротацией (3 файла по 1 МБ)."""
    log_dir = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "PersonDB", "logs")
    try:
        os.makedirs(log_dir, exist_ok=True)
        handler = RotatingFileHandler(
            os.path.join(log_dir, "app.log"), maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
            handlers=[handler],
        )
    except OSError:
        logging.basicConfig(level=logging.INFO)


def _resolve_qt_platform():
    """Защита от «залипшей» переменной QT_QPA_PLATFORM=offscreen.

    Приложение — обычное настольное окно; offscreen-платформа нужна только для
    автотестов/запуска без монитора, которые явно выставляют PRO_HEADLESS=1.
    Если QT_QPA_PLATFORM=offscreen/minimal задан без PRO_HEADLESS (например,
    остался в сессии терминала от тестовых команд), игнорируем его, чтобы
    окно гарантированно появилось на экране.
    """
    platform = os.environ.get("QT_QPA_PLATFORM", "").strip().lower()
    if platform in ("offscreen", "minimal") and os.environ.get("PRO_HEADLESS") != "1":
        os.environ.pop("QT_QPA_PLATFORM", None)
        print(
            f"Переменная QT_QPA_PLATFORM={platform} проигнорирована — запускается обычное окно. "
            "Для запуска без окна (тесты, CI) задайте PRO_HEADLESS=1."
        )


def _prepare_headless_mode():
    """Подготовка к запуску без монитора (PRO_HEADLESS=1 + QT_QPA_PLATFORM=offscreen).

    В таком режиме Qt печатает безвредные предупреждения об отсутствии каталога
    шрифтов и о неподдержке propagateSizeHints() — отфильтровываем только их,
    остальные сообщения Qt идут в stderr как обычно. При обычном запуске
    (windows-плагин) функция ничего не делает.
    """
    if os.environ.get("QT_QPA_PLATFORM", "").strip().lower() not in ("offscreen", "minimal"):
        return

    from PyQt6.QtCore import qInstallMessageHandler

    noisy = (
        "Cannot find font directory",
        "Qt no longer ships fonts",
        "This plugin does not support propagateSizeHints()",
    )

    def _handler(mode, context, message):
        if any(part in message for part in noisy):
            return
        sys.stderr.write(message + "\n")

    qInstallMessageHandler(_handler)
    print("Внимание: включён offscreen-режим Qt (PRO_HEADLESS=1) — окно на экране не появится.")


def _install_excepthook():
    """Глобальный перехватчик необработанных исключений.

    Пишет трейсбек в лог приложения (app.log), чтобы ошибки в слотах Qt и
    фоновых вызовах не терялись. Ctrl+C (KeyboardInterrupt) обрабатывается
    стандартно, без записи в лог.
    """
    def _hook(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        try:
            # logging.exception берёт трейсбек из активного исключения —
            # «переподнимаем» пойманное, чтобы запись ушла в лог как ERROR.
            raise exc_value.with_traceback(exc_tb)
        except Exception:
            logging.exception("Необработанное исключение")
        except BaseException:
            logging.getLogger(__name__).error("Необработанное исключение: %s", exc_value)

    sys.excepthook = _hook


def main():
    setup_logging()
    _install_excepthook()
    _resolve_qt_platform()
    _prepare_headless_mode()
    print(f"main.py v{APP_VERSION}: дата устройства, дата в должности, счётчики стажа, график смен с караулами, современный интерфейс")

    from PyQt6.QtWidgets import QApplication
    from app.main_window import MainWindow

    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
