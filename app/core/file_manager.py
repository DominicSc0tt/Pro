import os
import shutil
import uuid

from app.core.paths import BASE_DIR, STORAGE_DIR

def resolve_path(file_path: str) -> str:
    """Абсолютный путь к файлу документа.

    Новые документы хранятся с абсолютным путём в documents_storage; у записей,
    прикреплённых до перехода на app.core.paths, путь относительный
    (documents_storage\\...) — достраиваем его от корня приложения, а не от
    текущей рабочей директории запуска.
    """
    if not file_path or os.path.isabs(file_path):
        return file_path
    return os.path.join(BASE_DIR, file_path)


def copy_file_to_storage(src_path: str) -> str:
    os.makedirs(STORAGE_DIR, exist_ok=True)
    ext = os.path.splitext(src_path)[1]
    unique_name = f"{uuid.uuid4().hex}{ext}"
    dest_path = os.path.join(STORAGE_DIR, unique_name)
    shutil.copy2(src_path, dest_path)
    return dest_path


def open_file(file_path: str):
    resolved = resolve_path(file_path)
    if not resolved or not os.path.exists(resolved):
        raise FileNotFoundError("Файл документа не найден на диске.")
    os.startfile(os.path.normpath(resolved))


def delete_file(file_path: str):
    resolved = resolve_path(file_path)
    if resolved and os.path.exists(resolved):
        os.remove(resolved)
