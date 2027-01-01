"""Тесты безопасности и надёжности запуска: DPAPI, whitelist SQL, бэкапы и отложенная БД.

Запуск: python tests/test_db_security_and_startup.py (или pytest tests/test_db_security_and_startup.py).
"""
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("PRO_HEADLESS", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

from app.core import dpapi, secure_store
from app.core.database import DatabaseManager
from app.main_window import MainWindow


def check(cond, message):
    if not cond:
        raise AssertionError(message)


_APP = None


def get_app():
    global _APP
    if _APP is None:
        _APP = QApplication.instance() or QApplication(sys.argv)
    return _APP


def test_dpapi_and_mail_settings_fallback():
    """При недоступном keyring пароли почты шифруются DPAPI и не пишутся открытым текстом."""
    check(dpapi.is_available(), "на Windows DPAPI должен быть доступен")

    secret = "P@ssw0rd_Кириллица_123!"
    sealed = secure_store.seal_for_db(secret)
    check(secure_store.is_sealed(sealed), f"ожидался префикс dpapi:, получено: {sealed!r}")
    check(secret not in sealed, "секрет не должен храниться в открытом виде")
    check(secure_store.open_from_db(sealed) == secret, "DPAPI roundtrip не совпал")
    check(secure_store.seal_for_db("") == "", "пустая строка остаётся пустой")
    check(secure_store.open_from_db("") == "", "пустая строка расшифровывается в пустую")
    check(secure_store.open_from_db("legacy_plain") == "legacy_plain",
          "незашифрованное значение старой БД читается как есть")
    check(secure_store.open_from_db("dpapi:not_valid_base64!!!") == "",
          "повреждённый DPAPI-блок не падает и возвращает пустую строку")

    # Имитируем недоступность keyring на время теста.
    orig_is_avail = secure_store.is_available
    orig_set_secret = secure_store.set_secret
    orig_get_secret = secure_store.get_secret
    secure_store.is_available = lambda: False
    secure_store.set_secret = lambda k, v: False
    secure_store.get_secret = lambda k, default="": default
    try:
        db_path = os.path.join(tempfile.mkdtemp(), "mail_dpapi.db")
        db = DatabaseManager(db_path)

        # 1. Сохранение настроек через save_mail_settings() шифрует пароли в БД.
        db.save_mail_settings({
            "personal_email": "user@example.com",
            "password": "imap_secret_password",
            "web_password": "web_secret_password",
        })
        with db.session() as conn:
            raw = dict(conn.execute("SELECT key, value FROM mail_settings").fetchall())
        check(secure_store.is_sealed(raw["password"]), f"в БД пароль должен быть DPAPI: {raw}")
        check(secure_store.is_sealed(raw["web_password"]), f"в БД web_password должен быть DPAPI: {raw}")
        check("imap_secret_password" not in raw["password"], "в БД не должно быть открытого пароля")

        loaded = db.get_mail_settings()
        check(loaded["password"] == "imap_secret_password", f"get_mail_settings вернул {loaded}")
        check(loaded["web_password"] == "web_secret_password", f"get_mail_settings вернул {loaded}")

        # 2. Открытый текст из старой версии БД при первом чтении шифруется на месте.
        with db.session() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO mail_settings (key, value) VALUES ('password', 'old_plain_pass')"
            )
        migrated = db.get_mail_settings()
        check(migrated["password"] == "old_plain_pass", "старый пароль должен прочитаться")
        with db.session() as conn:
            stored_after = conn.execute(
                "SELECT value FROM mail_settings WHERE key = 'password'"
            ).fetchone()[0]
        check(secure_store.is_sealed(stored_after),
              f"открытый пароль должен быть перешифрован на месте: {stored_after!r}")
    finally:
        secure_store.is_available = orig_is_avail
        secure_store.set_secret = orig_set_secret
        secure_store.get_secret = orig_get_secret


def test_quote_ident_whitelist():
    """_quote_ident принимает только безопасные SQL-идентификаторы."""
    check(DatabaseManager._quote_ident("people") == '"people"', "обычное имя таблицы")
    check(DatabaseManager._quote_ident("passport_series_2") == '"passport_series_2"', "буквы, цифры, _")
    check(DatabaseManager._quote_ident("_col") == '"_col"', "ведущее подчёркивание")

    bad_inputs = [
        "",
        "1col",
        "bad name",
        'people"; DROP TABLE people; --',
        "a.b",
        "col-1",
        None,
    ]
    for bad in bad_inputs:
        try:
            DatabaseManager._quote_ident(bad)
        except ValueError:
            continue
        raise AssertionError(f"Ожидался ValueError для идентификатора {bad!r}")


def test_backup_before_migration():
    """Копия до миграции создаётся перед обновлением схемы, но не для новой/актуальной БД."""
    tmpdir = tempfile.mkdtemp()
    db_path = os.path.join(tmpdir, "mig.db")
    backup_dir = os.path.join(tmpdir, "backups")

    # 1. Для новой БД (ещё не существует / version == 0) копия перед миграцией не нужна.
    db_new = DatabaseManager(db_path, init_immediately=False)
    check(db_new.backup_before_migration(backup_dir) is None,
          "для несуществующей БД копия до миграции не создаётся")
    db_new.init()
    check(db_new.backup_before_migration(backup_dir) is None,
          "для актуальной БД (version == SCHEMA_VERSION) копия до миграции не создаётся")

    # 2. Имитируем старую БД версии 13 (без колонки hours в таблице shifts).
    old_db_path = os.path.join(tmpdir, "old_v13.db")
    old_backup_dir = os.path.join(tmpdir, "backups_v13")
    db_old = DatabaseManager(old_db_path)
    with db_old.session() as conn:
        conn.executescript("""
            DROP TABLE shifts;
            CREATE TABLE shifts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                person_id INTEGER NOT NULL,
                day TEXT NOT NULL,
                shift TEXT,
                UNIQUE(person_id, day)
            );
            PRAGMA user_version = 13;
        """)

    # Проверяем порядок в init(): backup_before_migration -> _migrate -> auto_backup_database.
    db_mig = DatabaseManager(old_db_path, init_immediately=False)
    bpath = db_mig.backup_before_migration(old_backup_dir)
    check(bpath is not None and os.path.isfile(bpath), f"ожидался файл бэкапа до миграции: {bpath}")

    # В копии до миграции сохранилась версия 13 и старая схема без hours.
    bconn = sqlite3.connect(bpath)
    try:
        b_ver = bconn.execute("PRAGMA user_version").fetchone()[0]
        b_cols = {r[1] for r in bconn.execute("PRAGMA table_info(shifts)").fetchall()}
    finally:
        bconn.close()
    check(b_ver == 13, f"в бэкапе ожидалась версия 13, получено {b_ver}")
    check("hours" not in b_cols, f"в бэкапе не должно быть колонки hours: {b_cols}")

    # После миграции сама БД обновилась до SCHEMA_VERSION и получила колонку hours.
    db_mig._migrate()
    check(db_mig._schema_version() == DatabaseManager.SCHEMA_VERSION, "БД должна обновиться до SCHEMA_VERSION")
    with db_mig.session() as conn:
        new_cols = {r[1] for r in conn.execute("PRAGMA table_info(shifts)").fetchall()}
    check("hours" in new_cols, f"после миграции должна появиться колонка hours: {new_cols}")


def test_deferred_database_init_and_mainwindow():
    """DatabaseManager(init_immediately=False) не трогает БД до .init(), а MainWindow запускается отложенно."""
    tmpdir = tempfile.mkdtemp()
    db_path = os.path.join(tmpdir, "deferred.db")

    db = DatabaseManager(db_path, init_immediately=False)
    check(not os.path.exists(db_path), "до вызова init() файл БД не должен создаваться")

    db.init()
    check(os.path.exists(db_path), "после init() файл БД должен быть создан")
    check(db._schema_version() == DatabaseManager.SCHEMA_VERSION, "схема должна иметь актуальную версию")
    # Повторный вызов init() идемпотентен.
    db.init()
    check(db._schema_version() == DatabaseManager.SCHEMA_VERSION, "повторный init() не ломает схему")

    # Проверяем, что MainWindow не блокируется на синхронной инициализации БД в __init__.
    app = get_app()
    win = MainWindow()
    try:
        check(not win._db_ready, "сразу после __init__ БД ещё не должна быть инициализирована синхронно")
        QTimer.singleShot(0, win._complete_db_init)
        for _ in range(20):
            app.processEvents()
            if win._db_ready:
                break
        check(win._db_ready, "после обработки событий _db_ready должен стать True")
    finally:
        win.close()


if __name__ == "__main__":
    test_dpapi_and_mail_settings_fallback()
    test_quote_ident_whitelist()
    test_backup_before_migration()
    test_deferred_database_init_and_mainwindow()
    print("OK")
