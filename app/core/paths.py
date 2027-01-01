"""Пути к данным приложения, не зависящие от текущей рабочей директории (CWD).

Корень данных — папка приложения (рядом с main.py), а не папка, из которой
запущен процесс:
- запуск из исходников (python main.py) — папка рядом с main.py;
- запуск из собранного exe (PyInstaller) — папка рядом с sys.executable.

Модуль не импортирует ничего из app.*: его используют как низкоуровневые
модули (app.core.database, app.core.file_manager), так и UI-модули.
"""
import os
import sys


def _detect_base_dir() -> str:
    """Корневая папка данных приложения."""
    if getattr(sys, "frozen", False):
        # Сборка exe: данные лежат рядом с исполняемым файлом.
        return os.path.dirname(os.path.abspath(sys.executable))
    # app/core/paths.py -> app/core -> app -> корень проекта (рядом с main.py)
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


BASE_DIR = _detect_base_dir()
DB_PATH = os.path.join(BASE_DIR, "database.db")
# Ежедневные резервные копии БД (database_ГГГГ-ММ-ДД.db) — рядом с приложением.
BACKUP_DIR = os.path.join(BASE_DIR, "backups")
STORAGE_DIR = os.path.join(BASE_DIR, "documents_storage")
EDGE_SESSION_DIR = os.path.join(BASE_DIR, "armgs_session")
