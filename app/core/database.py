from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import tempfile
from contextlib import contextmanager
from datetime import date
from typing import Any

from app.core import secure_store
from app.core.paths import BACKUP_DIR, DB_PATH

logger = logging.getLogger(__name__)

# Имена таблиц и колонок, которые разрешено подставлять в SQL (whitelist).
# Схема неизменна, поэтому динамический SQL собирается только из констант и
# проверенных идентификаторов — значения всегда передаются параметрами.
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Стартовый список должностей (таблица positions). Редактируется в диалоге
# «Должности» (карточка человека, нормы должностей); карточка импортирует его
# как POSITIONS = ("",) + DEFAULT_POSITIONS.
DEFAULT_POSITIONS = (
    "Начальник части", "Заместитель начальника части", "Начальник караула",
    "Командир отделения", "Пожарный", "Водитель", "Диспетчер",
)


class DatabaseManager:
    """Единая точка доступа к SQLite: схема, миграции, запросы.

    Все методы открывают короткое соединение через self.session() — это
    исключает «забытые» незакрытые соединения и блокировки при работе
    фонового потока почты (журнал WAL + synchronous=NORMAL).
    """

    SCHEMA_VERSION = 14
    # Длины месяцев (февраль — 29: для ежегодных праздников год не важен).
    _MONTH_DAYS = (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)

    # Дополнительные сведения о человеке (схема v3): паспорт, ИНН, СНИЛС, образование.
    PERSON_DETAIL_COLUMNS = (
        "passport_series", "passport_number", "passport_issued_by", "passport_issue_date",
        "passport_registration", "passport_residence", "passport_department_code",
        "inn", "snils",
        "education_level", "education_institution", "education_specialty", "education_year",
    )

    def __init__(self, db_path: str = DB_PATH, init_immediately: bool = True):
        self.db_path = db_path
        # Сколько записей переведено миграцией Р→Я / О→ОТ (для InfoBar в UI).
        self.shift_migration_count = 0
        if init_immediately:
            self.init()

    def init(self) -> None:
        """Создаёт/обновляет схему, делает бэкапы и проверяет целостность.

        Вызывается сразу в конструкторе (по умолчанию) либо отложенно — из
        MainWindow через QTimer, чтобы запуск окна не блокировался. Метод
        идемпотентен и безопасен для повторного вызова.
        """
        self._init_tables()
        # Копия «до миграции» создаётся раньше самой миграции: если обновление
        # схемы прервётся, у пользователя останется рабочая база со старым
        # состоянием. Ежедневная копия при запуске делается уже после миграции.
        if self.db_path != ":memory:" and not self._is_temp_db_path(self.db_path):
            self.backup_before_migration()
        self._migrate()
        self._check_integrity()
        # Ежедневная резервная копия при запуске: временные БД (автотесты,
        # черновики в temp) пропускаем, чтобы не плодить копии.
        if self.db_path != ":memory:" and not self._is_temp_db_path(self.db_path):
            self.auto_backup_database()

    @staticmethod
    def _quote_ident(name: str) -> str:
        """Проверяет имя таблицы/колонки и возвращает его в кавычках для SQL.

        В SQL подставляются только имена из констант этого модуля, но проверка
        регэкспом делает это правило явным: любое «неожиданное» имя (пробел,
        кавычка, точка с запятой) приводит к ValueError, а не к подстановке
        произвольного текста в запрос.
        """
        if not _IDENT_RE.match(str(name or "")):
            raise ValueError(f"Недопустимое имя идентификатора SQL: {name!r}")
        return f'"{name}"'

    def connect(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    @contextmanager
    def session(self):
        """Контекстный менеджер: commit при успехе, rollback при ошибке, close всегда."""
        conn = self.connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_tables(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS people (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    surname TEXT NOT NULL,
                    name TEXT NOT NULL,
                    patronymic TEXT,
                    birth_date TEXT,
                    phone TEXT,
                    email TEXT,
                    notes TEXT,
                    hire_date TEXT,
                    position_date TEXT,
                    position TEXT,
                    passport_series TEXT,
                    passport_number TEXT,
                    passport_issued_by TEXT,
                    passport_issue_date TEXT,
                    passport_registration TEXT,
                    passport_residence TEXT,
                    passport_department_code TEXT,
                    inn TEXT,
                    snils TEXT,
                    education_level TEXT,
                    education_institution TEXT,
                    education_specialty TEXT,
                    education_year TEXT,
                    vacation_days INTEGER DEFAULT 28,
                    extra_vacation_days INTEGER DEFAULT 0,
                    harmful_work TEXT,
                    irregular_hours TEXT
                );
                CREATE TABLE IF NOT EXISTS categories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT UNIQUE NOT NULL
                );
                CREATE TABLE IF NOT EXISTS person_categories (
                    person_id INTEGER NOT NULL,
                    category_id INTEGER NOT NULL,
                    PRIMARY KEY (person_id, category_id)
                );
                CREATE TABLE IF NOT EXISTS documents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    person_id INTEGER NOT NULL,
                    title TEXT,
                    file_path TEXT
                );
                CREATE TABLE IF NOT EXISTS custom_fields (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    person_id INTEGER NOT NULL,
                    field_name TEXT NOT NULL,
                    field_value TEXT,
                    position INTEGER DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS schedule_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );
                CREATE TABLE IF NOT EXISTS shifts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    person_id INTEGER NOT NULL,
                    day TEXT NOT NULL,
                    shift TEXT,
                    hours REAL,
                    UNIQUE(person_id, day)
                );
                CREATE TABLE IF NOT EXISTS person_crews (
                    person_id INTEGER PRIMARY KEY,
                    crew TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS mail_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );
                CREATE TABLE IF NOT EXISTS parsed_emails (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    uid TEXT UNIQUE,
                    received_at TEXT,
                    mailbox TEXT,
                    sender TEXT,
                    subject TEXT,
                    body_preview TEXT,
                    deadline TEXT,
                    category TEXT,
                    folder_path TEXT,
                    files_list TEXT,
                    status TEXT DEFAULT 'В работе'
                );
                CREATE TABLE IF NOT EXISTS children (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    person_id INTEGER NOT NULL,
                    surname TEXT,
                    name TEXT,
                    patronymic TEXT,
                    birth_date TEXT
                );
                CREATE TABLE IF NOT EXISTS child_documents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    child_id INTEGER NOT NULL,
                    title TEXT,
                    file_path TEXT
                );
                CREATE TABLE IF NOT EXISTS vacations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    person_id INTEGER NOT NULL,
                    start_date TEXT NOT NULL,
                    end_date TEXT NOT NULL,
                    vacation_type TEXT DEFAULT 'Основной',
                    note TEXT,
                    main_days INTEGER DEFAULT 0,
                    harmful_days INTEGER DEFAULT 0,
                    extra_days INTEGER DEFAULT 0,
                    irregular_days INTEGER DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_people_fio ON people(surname, name);
                CREATE INDEX IF NOT EXISTS idx_documents_person ON documents(person_id);
                CREATE INDEX IF NOT EXISTS idx_custom_fields_person ON custom_fields(person_id);
                CREATE INDEX IF NOT EXISTS idx_person_categories_cat ON person_categories(category_id);
                CREATE INDEX IF NOT EXISTS idx_shifts_day ON shifts(day);
                CREATE INDEX IF NOT EXISTS idx_parsed_emails_status ON parsed_emails(status);
                CREATE INDEX IF NOT EXISTS idx_children_person ON children(person_id);
                CREATE INDEX IF NOT EXISTS idx_child_documents_child ON child_documents(child_id);
                CREATE INDEX IF NOT EXISTS idx_vacations_person ON vacations(person_id);
                CREATE INDEX IF NOT EXISTS idx_vacations_dates ON vacations(start_date, end_date);
            """)
            conn.commit()
        finally:
            conn.close()

    def _migrate(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version < 1:
                cols = {r[1] for r in conn.execute("PRAGMA table_info(people)").fetchall()}
                for col in ("hire_date", "position_date"):
                    if col not in cols:
                        conn.execute(
                            f"ALTER TABLE people ADD COLUMN {self._quote_ident(col)} TEXT")
            if version < 2:
                # Уникальность (person_id, day) уже задана в схеме таблицы,
                # отдельный индекс только замедляет запись.
                conn.execute("DROP INDEX IF EXISTS idx_shifts_person_day")
            if version < 3:
                # Паспорт, ИНН, СНИЛС, образование
                cols = {r[1] for r in conn.execute("PRAGMA table_info(people)").fetchall()}
                for col in self.PERSON_DETAIL_COLUMNS:
                    if col not in cols:
                        conn.execute(
                            f"ALTER TABLE people ADD COLUMN {self._quote_ident(col)} TEXT")
            if version < 4:
                # Табельные коды смен (v4): Р → Я, О → ОТ (В и Б не меняются).
                # Флаг в schedule_settings страхует от повторного UPDATE,
                # если user_version по какой-то причине откатился.
                done = conn.execute(
                    "SELECT value FROM schedule_settings WHERE key = 'shift_codes_migrated'"
                ).fetchone()
                self.shift_migration_count = 0
                if not (done and done[0] == "1"):
                    cur = conn.execute("UPDATE shifts SET shift = 'Я' WHERE shift = 'Р'")
                    to_ya = cur.rowcount
                    cur = conn.execute("UPDATE shifts SET shift = 'ОТ' WHERE shift = 'О'")
                    to_ot = cur.rowcount
                    self.shift_migration_count = to_ya + to_ot
                    if self.shift_migration_count:
                        logger.info(
                            "Миграция кодов смен: Р→Я %d записей, О→ОТ %d записей",
                            to_ya, to_ot,
                        )
                    conn.execute(
                        "INSERT OR REPLACE INTO schedule_settings (key, value) "
                        "VALUES ('shift_codes_migrated', '1')"
                    )
            if version < 5:
                # Должность сотрудника (v5): выпадающий список в карточке человека.
                cols = {r[1] for r in conn.execute("PRAGMA table_info(people)").fetchall()}
                if "position" not in cols:
                    conn.execute("ALTER TABLE people ADD COLUMN position TEXT")
            if version < 6:
                # Дети сотрудников (v6): таблицы children и child_documents.
                conn.executescript("""
                    CREATE TABLE IF NOT EXISTS children (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        person_id INTEGER NOT NULL,
                        surname TEXT,
                        name TEXT,
                        patronymic TEXT,
                        birth_date TEXT
                    );
                    CREATE TABLE IF NOT EXISTS child_documents (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        child_id INTEGER NOT NULL,
                        title TEXT,
                        file_path TEXT
                    );
                    CREATE INDEX IF NOT EXISTS idx_children_person ON children(person_id);
                    CREATE INDEX IF NOT EXISTS idx_child_documents_child ON child_documents(child_id);
                """)
            if version < 7:
                # Отпуск (v7): основной, дополнительные дни, вредность, ненормированный день.
                cols = {r[1] for r in conn.execute("PRAGMA table_info(people)").fetchall()}
                for col, ddl in (
                    ("vacation_days", "INTEGER DEFAULT 28"),
                    ("extra_vacation_days", "INTEGER DEFAULT 0"),
                    ("harmful_work", "TEXT"),
                    ("irregular_hours", "TEXT"),
                ):
                    if col not in cols:
                        conn.execute(
                            f"ALTER TABLE people ADD COLUMN {self._quote_ident(col)} {ddl}")
            if version < 8:
                # Перевод полей «Вредность» и «Ненормированный рабочий день» в строковый формат (v8):
                # убираем числовые значения 0 от v7, чтобы в текстовых полях не появлялся «0».
                for col in ("harmful_work", "irregular_hours"):
                    ident = self._quote_ident(col)
                    conn.execute(f"UPDATE people SET {ident} = '' WHERE {ident} = 0 OR {ident} = '0'")
                    conn.execute(f"UPDATE people SET {ident} = 'Да' WHERE {ident} = 1 OR {ident} = '1'")
            if version < 9:
                # График отпусков (v9): периоды отпусков личного состава.
                conn.executescript("""
                    CREATE TABLE IF NOT EXISTS vacations (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        person_id INTEGER NOT NULL,
                        start_date TEXT NOT NULL,
                        end_date TEXT NOT NULL,
                        vacation_type TEXT DEFAULT 'Основной',
                        note TEXT,
                        main_days INTEGER DEFAULT 0,
                        harmful_days INTEGER DEFAULT 0,
                        extra_days INTEGER DEFAULT 0,
                        irregular_days INTEGER DEFAULT 0
                    );
                    CREATE INDEX IF NOT EXISTS idx_vacations_person ON vacations(person_id);
                    CREATE INDEX IF NOT EXISTS idx_vacations_dates ON vacations(start_date, end_date);
                """)
            if version < 10:
                # Разбивка дней отпуска по категориям (v10): основной, вредность,
                # дополнительный, ненормированный.
                cols = {r[1] for r in conn.execute("PRAGMA table_info(vacations)").fetchall()}
                for col in ("main_days", "harmful_days", "extra_days", "irregular_days"):
                    if col not in cols:
                        conn.execute(
                            f"ALTER TABLE vacations ADD COLUMN {self._quote_ident(col)} "
                            "INTEGER DEFAULT 0")
                # Перенос старых записей (где суммы 0): длительность в основной/доп.
                rows = conn.execute(
                    "SELECT id, start_date, end_date, COALESCE(vacation_type, 'Основной'), "
                    "COALESCE(main_days, 0), COALESCE(harmful_days, 0), "
                    "COALESCE(extra_days, 0), COALESCE(irregular_days, 0) FROM vacations"
                ).fetchall()
                from datetime import date
                for vid, s_str, e_str, vtype, md, hd, ed, idays in rows:
                    if md or hd or ed or idays:
                        continue
                    try:
                        d1 = date.fromisoformat(str(s_str)[:10])
                        d2 = date.fromisoformat(str(e_str)[:10])
                        cnt = max(0, (d2 - d1).days + 1)
                    except ValueError:
                        cnt = 0
                    if vtype == "Дополнительный":
                        conn.execute("UPDATE vacations SET extra_days = ? WHERE id = ?", (cnt, vid))
                    else:
                        conn.execute("UPDATE vacations SET main_days = ? WHERE id = ?", (cnt, vid))
            if version < 11:
                # Код подразделения паспорта (v11): формат XXX-XXX.
                cols = {r[1] for r in conn.execute("PRAGMA table_info(people)").fetchall()}
                if "passport_department_code" not in cols:
                    conn.execute("ALTER TABLE people ADD COLUMN passport_department_code TEXT")
            if version < 12:
                # Справочник должностей (v12): добавлять/переименовывать/удалять
                # можно в диалоге «Должности». Стартуем со списка по умолчанию
                # и подтягиваем должности, уже указанные у сотрудников.
                conn.executescript("""
                    CREATE TABLE IF NOT EXISTS positions (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        name TEXT NOT NULL UNIQUE
                    );
                """)
                if conn.execute("SELECT COUNT(*) FROM positions").fetchone()[0] == 0:
                    for pos_name in DEFAULT_POSITIONS:
                        conn.execute("INSERT OR IGNORE INTO positions (name) VALUES (?)", (pos_name,))
                for (pos_name,) in conn.execute(
                        "SELECT DISTINCT position FROM people "
                        "WHERE position IS NOT NULL AND TRIM(position) <> ''"):
                    conn.execute("INSERT OR IGNORE INTO positions (name) VALUES (?)", (pos_name,))
            if version < 13:
                # Несколько телефонов (v13): таблица phones; первый телефон
                # остаётся основным и дублируется в people.phone.
                conn.executescript("""
                    CREATE TABLE IF NOT EXISTS phones (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        person_id INTEGER NOT NULL,
                        phone TEXT NOT NULL,
                        position INTEGER DEFAULT 0
                    );
                    CREATE INDEX IF NOT EXISTS idx_phones_person ON phones(person_id);
                """)
                for (pid, ph) in conn.execute(
                        "SELECT id, COALESCE(phone, '') FROM people "
                        "WHERE COALESCE(phone, '') <> ''"):
                    conn.execute("INSERT INTO phones (person_id, phone, position) VALUES (?, ?, 0)",
                                 (pid, ph))
            if version < 14:
                # Фактические часы за день (v14): вводятся вручную в графике
                # смен (например, выход на работу в свой выходной — «РВ»),
                # учитываются в табеле вместо нормы по должности.
                cols = {r[1] for r in conn.execute("PRAGMA table_info(shifts)").fetchall()}
                if "hours" not in cols:
                    conn.execute("ALTER TABLE shifts ADD COLUMN hours REAL")
            if version < self.SCHEMA_VERSION:
                conn.execute(f"PRAGMA user_version = {int(self.SCHEMA_VERSION)}")
            conn.commit()
        finally:
            conn.close()

    # ---------- Люди ----------


    def _check_integrity(self) -> None:
        """Проверяет целостность базы данных при запуске (PRAGMA integrity_check)."""
        try:
            with self.session() as conn:
                result = conn.execute("PRAGMA integrity_check").fetchone()
                if result and result[0] != "ok":
                    logger.error("Проверка целостности БД провалена: %s", result[0])
                else:
                    logger.info("Проверка целостности БД: OK")
        except Exception:
            logger.exception("Не удалось проверить целостность БД")

    def backup_database(self, backup_path: str) -> bool:
        """Создаёт резервную копию БД по указанному пути. Возвращает True при успехе."""
        import shutil
        try:
            shutil.copy2(self.db_path, backup_path)
            logger.info("Резервная копия создана: %s", backup_path)
            return True
        except Exception:
            logger.exception("Ошибка создания резервной копии")
            return False

    @staticmethod
    def _is_temp_db_path(db_path: str) -> bool:
        """Путь к БД внутри системной папки временных файлов (автотесты, черновики)."""
        try:
            real = os.path.normcase(os.path.abspath(db_path))
            tmp_root = os.path.normcase(os.path.abspath(tempfile.gettempdir()))
            return os.path.commonpath([real, tmp_root]) == tmp_root
        except (ValueError, OSError):
            return False

    def _schema_version(self) -> int:
        """Версия схемы БД из PRAGMA user_version (0 — база ещё без миграций)."""
        if not self.db_path or self.db_path == ":memory:":
            return 0
        try:
            conn = sqlite3.connect(self.db_path, timeout=10)
        except sqlite3.Error:
            logger.exception("Не удалось открыть БД для чтения версии схемы: %s", self.db_path)
            return 0
        try:
            return int(conn.execute("PRAGMA user_version").fetchone()[0])
        except sqlite3.Error:
            logger.exception("Не удалось прочитать PRAGMA user_version")
            return 0
        finally:
            conn.close()

    def backup_before_migration(self, backup_dir: str = BACKUP_DIR) -> str | None:
        """Копия БД перед обновлением схемы (``backups/database_before_migration.db``).

        Копия делается встроенным механизмом SQLite (``source.backup(target)``),
        поэтому согласована даже при журнале WAL. Создаётся только если файл БД
        существует и его версия схемы меньше ``SCHEMA_VERSION`` — то есть
        миграция действительно будет выполняться.

        Файл один и перезаписывается при каждом обновлении: список копий не
        растёт, а откат всегда возможен на состояние «до последней миграции».

        Возвращает путь к копии либо None (новая БД, актуальная версия, ошибка).
        """
        try:
            if (not self.db_path or self.db_path == ":memory:"
                    or not os.path.isfile(self.db_path)
                    or os.path.getsize(self.db_path) == 0):
                return None
            version = self._schema_version()
            if version == 0 or version >= self.SCHEMA_VERSION:
                return None
            os.makedirs(backup_dir, exist_ok=True)
            target = os.path.join(backup_dir, "database_before_migration.db")
            temp_target = target + ".tmp"
            src_conn = sqlite3.connect(self.db_path, timeout=10)
            try:
                dst_conn = sqlite3.connect(temp_target)
                try:
                    src_conn.backup(dst_conn)
                finally:
                    dst_conn.close()
            finally:
                src_conn.close()
            os.replace(temp_target, target)
            logger.info(
                "Перед миграцией схемы v%d→v%d создана копия БД: %s",
                version, self.SCHEMA_VERSION, target,
            )
            return target
        except Exception:
            logger.exception("Не удалось создать копию БД перед миграцией")
            return None

    def auto_backup_database(self, backup_dir: str = BACKUP_DIR,
                             keep_last: int = 7) -> str | None:
        """Ежедневная резервная копия БД (database_ГГГГ-ММ-ДД.db) с ротацией.

        Копия создаётся встроенным механизмом SQLite (source.backup(target)):
        при журнале WAL простое копирование файла может дать несогласованный
        снимок. Ошибки только логируются — запуск приложения не прерывается.

        Возвращает путь к созданной копии либо None: копия за сегодня уже есть,
        БД отсутствует/пуста или произошла ошибка.
        """
        try:
            os.makedirs(backup_dir, exist_ok=True)
            target = os.path.join(
                backup_dir, f"database_{date.today().isoformat()}.db")
            if os.path.exists(target):
                return None
            if (not self.db_path or self.db_path == ":memory:"
                    or not os.path.isfile(self.db_path)
                    or os.path.getsize(self.db_path) == 0):
                return None
            src_conn = sqlite3.connect(self.db_path, timeout=10)
            try:
                dst_conn = sqlite3.connect(target)
                try:
                    src_conn.backup(dst_conn)
                finally:
                    dst_conn.close()
            finally:
                src_conn.close()
            self._rotate_auto_backups(backup_dir, keep_last)
            logger.info("Ежедневная резервная копия БД создана: %s", target)
            return target
        except Exception:
            logger.exception("Не удалось создать ежедневную резервную копию БД")
            return None

    @staticmethod
    def _rotate_auto_backups(backup_dir: str, keep_last: int) -> None:
        """Оставляет только keep_last самых свежих копий database_ГГГГ-ММ-ДД.db."""
        if keep_last < 1:
            return
        pattern = re.compile(r"^database_\d{4}-\d{2}-\d{2}\.db$")
        try:
            names = sorted(n for n in os.listdir(backup_dir) if pattern.match(n))
        except OSError:
            logger.exception("Не удалось прочитать папку резервных копий: %s", backup_dir)
            return
        for name in names[:-keep_last]:
            try:
                os.remove(os.path.join(backup_dir, name))
                logger.info("Удалена старая резервная копия: %s", name)
            except OSError:
                logger.exception("Не удалось удалить старую резервную копию: %s", name)

    @staticmethod
    def _next_free_person_id(conn: sqlite3.Connection) -> int:
        """Наименьший свободный id человека (без пропусков).

        После удалений AUTOINCREMENT оставляет дыры (1, 3, 4…); здесь берём
        первый свободный номер, чтобы номера всегда шли подряд: 1, 2, 3…
        """
        used = {r[0] for r in conn.execute("SELECT id FROM people")}
        n = 1
        while n in used:
            n += 1
        return n

    def add_person(
        self, surname: str, name: str, patronymic: str = "", birth_date: str = "",
        hire_date: str = "", position_date: str = "", position: str = "",
        phone: str = "", email: str = "", notes: str = "",
    ) -> int:
        with self.session() as conn:
            # Явный id: заполняет пропуски (после удалений). При одновременной
            # вставке из другого потока пробуем следующий свободный номер.
            while True:
                new_id = self._next_free_person_id(conn)
                try:
                    conn.execute(
                        """INSERT INTO people (id, surname, name, patronymic, birth_date,
                           hire_date, position_date, position, phone, email, notes)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (new_id, surname, name, patronymic, birth_date,
                         hire_date or None, position_date or None, position or None,
                         phone, email, notes)
                    )
                    return new_id
                except sqlite3.IntegrityError:
                    continue  # другой поток успел занять этот id

    def update_person(
        self, person_id: int, surname: str, name: str, patronymic: str = "",
        birth_date: str = "", hire_date: str = "", position_date: str = "",
        position: str = "", phone: str = "", email: str = "", notes: str = "",
    ) -> None:
        with self.session() as conn:
            conn.execute(
                """UPDATE people SET surname=?, name=?, patronymic=?, birth_date=?, hire_date=?, position_date=?, position=?, phone=?, email=?, notes=?
                   WHERE id=?""",
                (surname, name, patronymic, birth_date, hire_date or None, position_date or None, position or None, phone, email, notes, person_id)
            )

    # ---------- Телефоны (несколько номеров) ----------

    def get_phones(self, person_id: int) -> list[str]:
        """Список телефонов человека в порядке: основной первым.

        Основной телефон хранится в people.phone и дублируется в phones;
        при расхождении (старые записи) основной добавляется первым.
        """
        with self.session() as conn:
            rows = [r[0] for r in conn.execute(
                "SELECT phone FROM phones WHERE person_id = ? ORDER BY position, id",
                (person_id,)).fetchall()]
            primary = conn.execute(
                "SELECT COALESCE(phone, '') FROM people WHERE id = ?", (person_id,)).fetchone()
            primary = primary[0] if primary else ""
            if primary and primary not in rows:
                rows.insert(0, primary)
            return rows

    def set_phones(self, person_id: int, phones: list[str] | None = None) -> list[str]:
        """Сохраняет список телефонов; первый становится основным (people.phone).

        Пустые и повторяющиеся номера отбрасываются. Возвращает сохранённый список.
        """
        unique, seen = [], set()
        for phone in (phones or []):
            phone = str(phone or "").strip()
            if phone and phone not in seen:
                seen.add(phone)
                unique.append(phone)
        with self.session() as conn:
            conn.execute("DELETE FROM phones WHERE person_id = ?", (person_id,))
            for idx, phone in enumerate(unique):
                conn.execute(
                    "INSERT INTO phones (person_id, phone, position) VALUES (?, ?, ?)",
                    (person_id, phone, idx))
            conn.execute("UPDATE people SET phone = ? WHERE id = ?",
                         (unique[0] if unique else "", person_id))
        return unique

    def get_person(self, person_id: int) -> tuple | None:
        cols = ("id", "surname", "name", "patronymic", "birth_date", "phone", "email", "notes",
                "hire_date", "position_date", "position") + self.PERSON_DETAIL_COLUMNS + (
            "vacation_days", "extra_vacation_days", "harmful_work", "irregular_hours")
        quoted = ", ".join(self._quote_ident(c) for c in cols)
        with self.session() as conn:
            return conn.execute(
                f"SELECT {quoted} FROM people WHERE id = ?",
                (person_id,)
            ).fetchone()

    def get_person_details(self, person_id: int) -> dict[str, str | None]:
        """Паспорт, ИНН, СНИЛС, образование — словарём {колонка: значение}."""
        cols = ", ".join(self._quote_ident(c) for c in self.PERSON_DETAIL_COLUMNS)
        with self.session() as conn:
            row = conn.execute(f"SELECT {cols} FROM people WHERE id = ?", (person_id,)).fetchone()
        return dict(zip(self.PERSON_DETAIL_COLUMNS, row)) if row else {}

    def update_person_details(self, person_id: int, details: dict[str, Any]) -> None:
        """Обновляет только переданные дополнительные сведения о человеке."""
        cols = [c for c in self.PERSON_DETAIL_COLUMNS if c in details]
        if not cols:
            return
        assignments = ", ".join(f"{self._quote_ident(c)} = ?" for c in cols)
        with self.session() as conn:
            conn.execute(
                f"UPDATE people SET {assignments} WHERE id = ?",
                [details[c] for c in cols] + [person_id]
            )

    def update_vacation_info(
        self, person_id: int, vacation_days: int, extra_vacation_days: int,
        harmful_work: str, irregular_hours: str,
    ) -> None:
        """Отпуск сотрудника: основной, доп. дни, вредность (строка), ненормированный рабочий день (строка)."""
        with self.session() as conn:
            conn.execute(
                "UPDATE people SET vacation_days=?, extra_vacation_days=?, harmful_work=?, "
                "irregular_hours=? WHERE id=?",
                (vacation_days, extra_vacation_days, harmful_work or "", irregular_hours or "", person_id)
            )

    def get_all_people_brief(self) -> list[tuple[int, str, str, str]]:
        """Список (id, surname, name, patronymic) для графика смен."""
        with self.session() as conn:
            return conn.execute(
                "SELECT id, surname, name, patronymic FROM people ORDER BY surname, name"
            ).fetchall()

    def get_people_with_details(self) -> list[tuple]:
        """Строки для таблицы «Люди»: человек + категории + документы + доп. сведения.

        Порядок колонок: 0 id, 1 surname, 2 name, 3 patronymic, 4 birth_date,
        5 cats, 6 phone, 7 email, 8 notes, 9 docs_count, 10 docs_titles,
        11 hire_date, 12 position_date, 13 position, далее — PERSON_DETAIL_COLUMNS,
        в конце — отпуск: vacation_days, extra_vacation_days, harmful_work, irregular_hours.
        """
        with self.session() as conn:
            return conn.execute("""
                SELECT p.id, p.surname, p.name, p.patronymic, p.birth_date,
                    (SELECT GROUP_CONCAT(c.name, ', ')
                     FROM categories c JOIN person_categories pc ON c.id = pc.category_id
                     WHERE pc.person_id = p.id) AS cats,
                    p.phone, p.email, p.notes,
                    COUNT(d.id), GROUP_CONCAT(d.title, ', '),
                    p.hire_date, p.position_date, p.position,
                    p.passport_series, p.passport_number, p.passport_issued_by, p.passport_issue_date,
                    p.passport_registration, p.passport_residence, p.passport_department_code,
                    p.inn, p.snils,
                    p.education_level, p.education_institution, p.education_specialty, p.education_year,
                    p.vacation_days, p.extra_vacation_days, p.harmful_work, p.irregular_hours
                FROM people p
                LEFT JOIN documents d ON p.id = d.person_id
                GROUP BY p.id ORDER BY p.id DESC
            """).fetchall()

    def delete_person(self, person_id: int) -> None:
        """Удаляет человека и все связанные записи (документы, поля, категории,
        смены, детей и их документы)."""
        with self.session() as conn:
            conn.execute("DELETE FROM documents WHERE person_id = ?", (person_id,))
            conn.execute("DELETE FROM custom_fields WHERE person_id = ?", (person_id,))
            conn.execute("DELETE FROM person_categories WHERE person_id = ?", (person_id,))
            conn.execute("DELETE FROM shifts WHERE person_id = ?", (person_id,))
            conn.execute("DELETE FROM person_crews WHERE person_id = ?", (person_id,))
            conn.execute("DELETE FROM phones WHERE person_id = ?", (person_id,))
            child_ids = [r[0] for r in conn.execute(
                "SELECT id FROM children WHERE person_id = ?", (person_id,)).fetchall()]
            conn.executemany("DELETE FROM child_documents WHERE child_id = ?",
                             [(child_id,) for child_id in child_ids])
            conn.execute("DELETE FROM children WHERE person_id = ?", (person_id,))
            conn.execute("DELETE FROM vacations WHERE person_id = ?", (person_id,))
            conn.execute("DELETE FROM people WHERE id = ?", (person_id,))

    def compact_person_ids(self) -> int:
        """Перенумеровывает людей без пропусков (1, 2, 3, … N).

        Обновляет все ссылки на person_id (смены, отпуска, документы, поля,
        категории, караулы, дети). Возвращает число перенумерованных записей;
        если пропусков нет — 0.
        """
        with self.session() as conn:
            ids = [r[0] for r in conn.execute("SELECT id FROM people ORDER BY id").fetchall()]
            mapping = {old: new for new, old in enumerate(ids, start=1) if old != new}
            if not mapping:
                return 0
            for table, col in (
                ("person_crews", "person_id"), ("person_categories", "person_id"),
                ("documents", "person_id"), ("custom_fields", "person_id"),
                ("children", "person_id"), ("shifts", "person_id"),
                ("vacations", "person_id"), ("phones", "person_id"),
            ):
                table_ident = self._quote_ident(table)
                col_ident = self._quote_ident(col)
                for old, new in mapping.items():
                    conn.execute(
                        f"UPDATE {table_ident} SET {col_ident} = ? WHERE {col_ident} = ?",
                        (new, old),
                    )
            # Идём по возрастанию: целевой (меньший) номер уже освобождён.
            for old, new in mapping.items():
                conn.execute("UPDATE people SET id = ? WHERE id = ?", (new, old))
            return len(mapping)

    # ---------- Категории ----------

    def get_all_categories(self):
        with self.session() as conn:
            return [r[0] for r in conn.execute("SELECT name FROM categories ORDER BY name").fetchall()]

    def add_category(self, name):
        with self.session() as conn:
            conn.execute("INSERT OR IGNORE INTO categories (name) VALUES (?)", (name,))

    def get_category_id(self, name):
        with self.session() as conn:
            row = conn.execute("SELECT id FROM categories WHERE name = ?", (name,)).fetchone()
            return row[0] if row else None

    def count_category_other_usage(self, category_id, exclude_person_id):
        with self.session() as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM person_categories WHERE category_id = ? AND person_id != ?",
                (category_id, exclude_person_id)
            ).fetchone()[0]

    def delete_category(self, category_id):
        with self.session() as conn:
            conn.execute("DELETE FROM person_categories WHERE category_id = ?", (category_id,))
            conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))

    def get_person_categories(self, person_id):
        with self.session() as conn:
            rows = conn.execute("""
                SELECT c.name FROM categories c
                JOIN person_categories pc ON c.id = pc.category_id
                WHERE pc.person_id = ? ORDER BY c.name
            """, (person_id,)).fetchall()
            return [r[0] for r in rows]

    def add_person_to_category(self, person_id, category_id):
        if category_id is None:
            return
        with self.session() as conn:
            conn.execute("INSERT OR IGNORE INTO person_categories (person_id, category_id) VALUES (?, ?)",
                         (person_id, category_id))

    def remove_person_from_category(self, person_id, category_id=None):
        with self.session() as conn:
            if category_id is None:
                conn.execute("DELETE FROM person_categories WHERE person_id = ?", (person_id,))
            else:
                conn.execute("DELETE FROM person_categories WHERE person_id = ? AND category_id = ?",
                             (person_id, category_id))

    # ---------- Дополнительные поля ----------

    def get_custom_fields(self, person_id):
        with self.session() as conn:
            return conn.execute(
                "SELECT field_name, field_value FROM custom_fields WHERE person_id = ? ORDER BY position, id",
                (person_id,)
            ).fetchall()

    def get_all_custom_fields_map(self):
        """{person_id: {field_name: field_value}} одним запросом (вместо N+1)."""
        result = {}
        with self.session() as conn:
            for pid, fname, fval in conn.execute(
                "SELECT person_id, field_name, field_value FROM custom_fields ORDER BY person_id, position, id"
            ):
                result.setdefault(pid, {})[fname] = fval
        return result

    def get_custom_field_names(self):
        with self.session() as conn:
            return [r[0] for r in conn.execute(
                "SELECT field_name FROM custom_fields GROUP BY field_name ORDER BY MIN(position), MIN(id)"
            ).fetchall()]

    def replace_custom_fields(self, person_id, fields):
        with self.session() as conn:
            conn.execute("DELETE FROM custom_fields WHERE person_id = ?", (person_id,))
            conn.executemany(
                "INSERT INTO custom_fields (person_id, field_name, field_value, position) VALUES (?, ?, ?, ?)",
                [(person_id, fname, fval, pos) for pos, (fname, fval) in enumerate(fields)]
            )

    # ---------- Документы ----------

    def get_documents(self, person_id):
        with self.session() as conn:
            return conn.execute(
                "SELECT id, title, file_path FROM documents WHERE person_id = ?", (person_id,)
            ).fetchall()

    def get_document_paths(self, person_id):
        with self.session() as conn:
            return [r[0] for r in conn.execute(
                "SELECT file_path FROM documents WHERE person_id = ?", (person_id,)
            ).fetchall()]

    def add_document(self, person_id, title, file_path):
        with self.session() as conn:
            conn.execute("INSERT INTO documents (person_id, title, file_path) VALUES (?, ?, ?)",
                         (person_id, title, file_path))

    def delete_document(self, doc_id):
        with self.session() as conn:
            conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))

    # ---------- Дети ----------

    def get_children(self, person_id):
        """Список (id, surname, name, patronymic, birth_date) детей человека."""
        with self.session() as conn:
            return conn.execute(
                "SELECT id, surname, name, patronymic, birth_date FROM children "
                "WHERE person_id = ? ORDER BY birth_date, id",
                (person_id,)
            ).fetchall()

    def get_child(self, child_id):
        """Строка (id, person_id, surname, name, patronymic, birth_date)."""
        with self.session() as conn:
            return conn.execute(
                "SELECT id, person_id, surname, name, patronymic, birth_date "
                "FROM children WHERE id = ?",
                (child_id,)
            ).fetchone()

    def add_child(self, person_id, surname, name, patronymic="", birth_date=""):
        with self.session() as conn:
            cur = conn.execute(
                "INSERT INTO children (person_id, surname, name, patronymic, birth_date) "
                "VALUES (?, ?, ?, ?, ?)",
                (person_id, surname, name, patronymic, birth_date or None)
            )
            return cur.lastrowid

    def update_child(self, child_id, surname, name, patronymic="", birth_date=""):
        with self.session() as conn:
            conn.execute(
                "UPDATE children SET surname=?, name=?, patronymic=?, birth_date=? WHERE id=?",
                (surname, name, patronymic, birth_date or None, child_id)
            )

    def delete_child(self, child_id):
        """Удаляет ребёнка и все его документы (записи БД; файлы удаляет вызывающий код)."""
        with self.session() as conn:
            conn.execute("DELETE FROM child_documents WHERE child_id = ?", (child_id,))
            conn.execute("DELETE FROM children WHERE id = ?", (child_id,))

    def get_child_documents(self, child_id):
        """Список (id, title, file_path) документов ребёнка."""
        with self.session() as conn:
            return conn.execute(
                "SELECT id, title, file_path FROM child_documents WHERE child_id = ?",
                (child_id,)
            ).fetchall()

    def add_child_document(self, child_id, title, file_path):
        with self.session() as conn:
            conn.execute(
                "INSERT INTO child_documents (child_id, title, file_path) VALUES (?, ?, ?)",
                (child_id, title, file_path)
            )

    def delete_child_document(self, doc_id):
        with self.session() as conn:
            conn.execute("DELETE FROM child_documents WHERE id = ?", (doc_id,))

    # ---------- График смен / караулы ----------

    def get_schedule_setting(self, key, default=None):
        with self.session() as conn:
            row = conn.execute("SELECT value FROM schedule_settings WHERE key = ?", (key,)).fetchone()
            return row[0] if row else default

    def set_schedule_setting(self, key, value):
        with self.session() as conn:
            conn.execute("INSERT OR REPLACE INTO schedule_settings (key, value) VALUES (?, ?)", (key, value))

    def get_holidays(self) -> set[str]:
        """Праздничные дни ('MM-DD', повторяются ежегодно) или пустой список."""
        raw = self.get_schedule_setting("holidays", "")
        if not raw:
            return []
        try:
            data = json.loads(raw)
        except ValueError:
            return []
        return self._valid_holidays(data) if isinstance(data, list) else []

    def set_holidays(self, holidays: list[str] | set[str] | tuple[str, ...]) -> None:
        """Сохраняет список праздничных дней ('MM-DD') в schedule_settings."""
        self.set_schedule_setting(
            "holidays", json.dumps(self._valid_holidays(holidays), ensure_ascii=False))

    @staticmethod
    def _valid_holidays(holidays):
        """Отбирает корректные 'MM-DD', сортирует, убирает дубли.

        Месяц 01–12, день не больше длины месяца (февраль — до 29, год
        не важен: праздники повторяются ежегодно).
        """
        result = set()
        for md in holidays or []:
            if (isinstance(md, str) and len(md) == 5 and md[2] == "-"
                    and md[:2].isdigit() and md[3:].isdigit()):
                month, day = int(md[:2]), int(md[3:])
                if 1 <= month <= 12 and 1 <= day <= DatabaseManager._MONTH_DAYS[month - 1]:
                    result.add(md)
        return sorted(result)

    def get_position_norms(self) -> dict[str, int]:
        """Норма рабочих часов в неделю по должностям {должность: ч/нед}.

        Хранится в schedule_settings ключом 'position_norms' (как праздники);
        значения вне 1–60 и пустые должности отбрасываются.
        """
        raw = self.get_schedule_setting("position_norms", "")
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except ValueError:
            return {}
        result = {}
        if isinstance(data, dict):
            for pos, hours in data.items():
                if isinstance(pos, str) and pos.strip() and self._valid_week_hours(hours):
                    result[pos.strip()] = int(hours)
        return result

    def set_position_norms(self, norms: dict[str, int]) -> None:
        """Сохраняет нормы часов в неделю по должностям в schedule_settings."""
        clean = {}
        for pos, hours in (norms or {}).items():
            pos = (pos or "").strip()
            if pos and self._valid_week_hours(hours):
                clean[pos] = int(hours)
        self.set_schedule_setting(
            "position_norms", json.dumps(clean, ensure_ascii=False))

    @staticmethod
    def _valid_week_hours(hours):
        """Целое число часов в неделю от 1 до 60 (0/мусор — должность без нормы)."""
        if isinstance(hours, bool) or not isinstance(hours, (int, float)):
            return False
        return 1 <= hours <= 60

    def get_positions_map(self) -> dict[int, str]:
        """{person_id: должность} сотрудников с указанной должностью.

        Для сопоставления строк графика смен с нормами часов; без запроса
        к БД на каждую строку.
        """
        with self.session() as conn:
            return {pid: pos for pid, pos in conn.execute(
                "SELECT id, COALESCE(position, '') FROM people").fetchall() if pos}

    # ---------- Справочник должностей (добавление / переименование / удаление) ----------

    def get_positions(self) -> list[str]:
        """Названия должностей в порядке добавления (без пустого элемента)."""
        with self.session() as conn:
            return [r[0] for r in conn.execute(
                "SELECT name FROM positions ORDER BY id").fetchall()]

    def add_position(self, name: str) -> str:
        """Добавляет должность; возвращает её название.

        ValueError — пустое название или уже есть в списке.
        """
        name = str(name or "").strip()
        if not name:
            raise ValueError("Введите название должности.")
        with self.session() as conn:
            try:
                conn.execute("INSERT INTO positions (name) VALUES (?)", (name,))
            except sqlite3.IntegrityError:
                raise ValueError(f"Должность «{name}» уже есть в списке.") from None
        return name

    def position_usage(self, name: str) -> int:
        """Сколько сотрудников имеют должность name."""
        with self.session() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM people WHERE COALESCE(position, '') = ?",
                (str(name or "").strip(),)).fetchone()
            return row[0]

    def rename_position(self, old_name: str, new_name: str) -> None:
        """Переименовывает должность у людей, в нормах и в справочнике.

        ValueError — новое название пустое/занято другой должностью.
        """
        old_name = str(old_name or "").strip()
        new_name = str(new_name or "").strip()
        if not new_name:
            raise ValueError("Введите название должности.")
        if old_name == new_name:
            return
        with self.session() as conn:
            dup = conn.execute("SELECT id FROM positions WHERE name = ?", (new_name,)).fetchone()
            if dup:
                raise ValueError(f"Должность «{new_name}» уже есть в списке.")
            cur = conn.execute("UPDATE positions SET name = ? WHERE name = ?",
                               (new_name, old_name))
            if cur.rowcount == 0:
                conn.execute("INSERT OR IGNORE INTO positions (name) VALUES (?)", (new_name,))
            conn.execute("UPDATE people SET position = ? WHERE position = ?",
                         (new_name, old_name))
        # Переименовать ключ в нормах часов (position_norms).
        norms = self.get_position_norms()
        if old_name in norms:
            norms[new_name] = norms.pop(old_name)
            self.set_position_norms(norms)

    def delete_position(self, name: str) -> None:
        """Удаляет должность из справочника (и норму для неё, если была).

        ValueError — должность присвоена сотрудникам (сначала измените её).
        """
        name = str(name or "").strip()
        used = self.position_usage(name)
        if used:
            suffix = "у" if used == 1 else "ам"
            raise ValueError(
                f"Должность «{name}» присвоена {used} сотрудник{suffix} — "
                "сначала измените её в карточках.")
        with self.session() as conn:
            conn.execute("DELETE FROM positions WHERE name = ?", (name,))
        norms = self.get_position_norms()
        if name in norms:
            norms.pop(name, None)
            self.set_position_norms(norms)

    def get_all_crews(self) -> dict[int, str]:
        with self.session() as conn:
            return {pid: crew for pid, crew in conn.execute("SELECT person_id, crew FROM person_crews").fetchall()}

    def get_person_crew(self, person_id: int) -> str:
        """Караул человека (К1…К4) или пустая строка, если караула нет."""
        with self.session() as conn:
            row = conn.execute(
                "SELECT crew FROM person_crews WHERE person_id = ?", (person_id,)
            ).fetchone()
            return row[0] if row else ""

    def save_crew(self, person_id: int, crew: str) -> None:
        with self.session() as conn:
            if crew:
                conn.execute("INSERT OR REPLACE INTO person_crews (person_id, crew) VALUES (?, ?)",
                             (person_id, crew))
            else:
                conn.execute("DELETE FROM person_crews WHERE person_id = ?", (person_id,))

    def save_crews_bulk(self, mapping: dict[int, str]) -> None:
        if not mapping:
            return
        with self.session() as conn:
            conn.executemany("INSERT OR REPLACE INTO person_crews (person_id, crew) VALUES (?, ?)",
                             list(mapping.items()))

    def get_shifts_for_month(self, year: int, month: int) -> dict[tuple[int, str], str]:
        """{(person_id, 'YYYY-MM-DD'): shift} за указанный месяц."""
        prefix = f"{year:04d}-{month:02d}-%"
        with self.session() as conn:
            return {(pid, day): sh for pid, day, sh in conn.execute(
                "SELECT person_id, day, shift FROM shifts WHERE day LIKE ?", (prefix,)).fetchall()}

    def get_shift_hours(self, year: int, month: int) -> dict[tuple[int, str], float]:
        """{(person_id, 'YYYY-MM-DD'): часы} — фактически отработанные часы за день
        (вводятся вручную в графике смен; учитываются в табеле)."""
        prefix = f"{year:04d}-{month:02d}-%"
        with self.session() as conn:
            return {(pid, day): h for pid, day, h in conn.execute(
                "SELECT person_id, day, hours FROM shifts "
                "WHERE day LIKE ? AND hours IS NOT NULL", (prefix,)).fetchall()}

    def clear_shift_hours(self, person_id: int, day_str: str) -> None:
        """Сбрасывает введённые вручную часы дня (часы снова считаются по норме)."""
        with self.session() as conn:
            conn.execute("UPDATE shifts SET hours = NULL WHERE person_id = ? AND day = ?",
                         (person_id, day_str))

    def get_shift(self, person_id: int, day_str: str) -> str:
        """Код смены сотрудника на конкретный день ('' — не задан)."""
        with self.session() as conn:
            row = conn.execute(
                "SELECT shift FROM shifts WHERE person_id = ? AND day = ?",
                (person_id, day_str)).fetchone()
            return row[0] if row and row[0] else ""

    def set_shift(self, person_id: int, day_str: str, shift: str,
                  hours: float | None = None) -> None:
        with self.session() as conn:
            if shift:
                # UPSERT: при смене кода уже введённые часы дня сохраняются
                # (hours=None означает «не менять часы»).
                conn.execute(
                    "INSERT INTO shifts (person_id, day, shift, hours) "
                    "VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(person_id, day) DO UPDATE SET "
                    "shift = excluded.shift, "
                    "hours = COALESCE(excluded.hours, shifts.hours)",
                    (person_id, day_str, shift, hours))
            else:
                conn.execute("DELETE FROM shifts WHERE person_id = ? AND day = ?",
                             (person_id, day_str))

    def clear_month(self, year: int, month: int) -> None:
        prefix = f"{year:04d}-{month:02d}-%"
        with self.session() as conn:
            conn.execute("DELETE FROM shifts WHERE day LIKE ?", (prefix,))

    def replace_month_shifts(
        self, year: int, month: int, new_rows: list[tuple[int, str, str]],
        protected_rows: tuple[tuple[int, str, str], ...] = (),
        day_range: tuple[int, int] | None = None,
    ) -> None:
        """Перезаписывает смены месяца одной транзакцией.

        new_rows / protected_rows: списки (person_id, 'YYYY-MM-DD', shift).
        protected_rows — вручную выставленные О/Б/В, которые нужно сохранить.
        day_range — (first_day, last_day) включительно: перезаписывается только
        этот диапазон дней (например, 1–15 при заполнении первой половины);
        None — весь месяц.
        """
        prefix = f"{year:04d}-{month:02d}-%"
        with self.session() as conn:
            if day_range is None:
                conn.execute("DELETE FROM shifts WHERE day LIKE ?", (prefix,))
            else:
                first, last = day_range
                conn.execute(
                    "DELETE FROM shifts WHERE day LIKE ? "
                    "AND CAST(substr(day, 9, 2) AS INTEGER) BETWEEN ? AND ?",
                    (prefix, first, last),
                )
            conn.executemany(
                "INSERT INTO shifts (person_id, day, shift) VALUES (?, ?, ?)",
                list(protected_rows) + list(new_rows)
            )

    # ---------- Настройки почты ----------

    def get_mail_settings(self) -> dict[str, str]:
        """Читает настройки почты.

        Пароли (``password``, ``web_password``) хранятся в системном
        хранилище Windows через keyring (сервис «PersonDB»). Старые открытые
        пароли из таблицы ``mail_settings`` при первом чтении переносятся
        в keyring и очищаются в БД. Если keyring недоступен — пароль
        читается из БД, где он лежит в зашифрованном виде (DPAPI); открытый
        текст, оставшийся от старых версий, при чтении зашифровывается.
        """
        with self.session() as conn:
            settings = {k: v for k, v in conn.execute("SELECT key, value FROM mail_settings").fetchall()}

            if secure_store.is_available():
                cleared_keys = []
                for key in secure_store.SECRET_KEYS:
                    db_value = settings.get(key) or ""
                    keyring_value = secure_store.get_secret(key)
                    if db_value:
                        if keyring_value:
                            # в keyring уже есть значение — приоритет у него
                            cleared_keys.append(key)
                        elif secure_store.set_secret(key, db_value):
                            # миграция старого открытого пароля из БД в keyring
                            keyring_value = db_value
                            cleared_keys.append(key)
                            logger.info("Пароль '%s' перенесён из mail_settings в keyring", key)
                        else:
                            # keyring не принял значение — читаем зашифрованное из БД
                            settings[key] = secure_store.open_from_db(db_value)
                            continue
                    settings[key] = keyring_value or ""

                if cleared_keys:
                    conn.executemany(
                        "INSERT OR REPLACE INTO mail_settings (key, value) VALUES (?, ?)",
                        [(key, "") for key in cleared_keys],
                    )
                return settings

            # keyring недоступен: пароли в БД зашифрованы DPAPI.
            # Открытый текст старых версий (без префикса) шифруем на месте.
            reencrypted = []
            for key in secure_store.SECRET_KEYS:
                raw = settings.get(key) or ""
                settings[key] = secure_store.open_from_db(raw)
                if raw and not secure_store.is_sealed(raw):
                    sealed = secure_store.seal_for_db(settings[key])
                    if sealed:
                        reencrypted.append((key, sealed))
            if reencrypted:
                conn.executemany(
                    "INSERT OR REPLACE INTO mail_settings (key, value) VALUES (?, ?)",
                    reencrypted,
                )
                logger.info("Открытые пароли почты в mail_settings зашифрованы (DPAPI)")

            return settings

    def save_mail_settings(self, settings: dict[str, str]) -> None:
        """Сохраняет настройки почты.

        Пароли пишутся в keyring (сервис «PersonDB»), а в таблицу
        ``mail_settings`` вместо них сохраняется пустая строка. Если keyring
        недоступен — пароли сохраняются в БД в зашифрованном виде (DPAPI);
        открытым текстом пароли в БД не пишутся никогда.
        """
        db_settings = []
        for k, v in settings.items():
            value = "" if v is None else str(v)
            if k in secure_store.SECRET_KEYS:
                if secure_store.set_secret(k, value):
                    value = ""
                else:
                    # keyring недоступен — в БД только зашифрованным (DPAPI)
                    value = secure_store.seal_for_db(value)
            db_settings.append((k, value))

        with self.session() as conn:
            conn.executemany("INSERT OR REPLACE INTO mail_settings (key, value) VALUES (?, ?)",
                             db_settings)

    # ---------- Разобранные письма ----------

    def get_parsed_emails(self, exclude_status: str = "Удалено") -> list[tuple]:
        with self.session() as conn:
            return conn.execute("""
                SELECT id, received_at, mailbox, sender, subject, deadline, category, files_list, status, folder_path
                FROM parsed_emails WHERE status != ? ORDER BY id DESC
            """, (exclude_status,)).fetchall()

    def get_parsed_email(self, email_id: int) -> tuple | None:
        with self.session() as conn:
            return conn.execute(
                """SELECT subject, sender, received_at, deadline, files_list, body_preview, folder_path
                   FROM parsed_emails WHERE id = ?""",
                (email_id,)
            ).fetchone()

    def get_parsed_email_subject_folder(self, email_id: int) -> tuple[str, str] | None:
        with self.session() as conn:
            return conn.execute(
                "SELECT subject, folder_path FROM parsed_emails WHERE id = ?", (email_id,)
            ).fetchone()

    def set_email_status(self, email_id: int, status: str) -> None:
        with self.session() as conn:
            conn.execute("UPDATE parsed_emails SET status = ? WHERE id = ?", (status, email_id))

    def update_parsed_email_analysis(
        self, email_id: int, body_preview: str, category: str, deadline: str,
    ) -> None:
        with self.session() as conn:
            conn.execute(
                "UPDATE parsed_emails SET body_preview = ?, category = ?, deadline = ? WHERE id = ?",
                (body_preview, category, deadline, email_id)
            )

    def delete_parsed_email(self, email_id: int) -> None:
        with self.session() as conn:
            conn.execute("DELETE FROM parsed_emails WHERE id = ?", (email_id,))

    def mark_parsed_email_deleted(self, email_id: int) -> None:
        with self.session() as conn:
            conn.execute(
                """UPDATE parsed_emails
                   SET status = 'Удалено', body_preview = '', files_list = '', folder_path = ''
                   WHERE id = ?""",
                (email_id,)
            )

    # ---------- График отпусков ----------

    def get_people_for_vacation(self) -> list[tuple[int, str, str, str, str]]:
        """Список сотрудников с их должностью, караулом и положенными днями отпуска."""
        with self.session() as conn:
            return conn.execute("""
                SELECT p.id, p.surname, p.name, p.patronymic, p.position,
                       COALESCE(pc.crew, ''),
                       COALESCE(p.vacation_days, 28),
                       COALESCE(p.extra_vacation_days, 0),
                       COALESCE(p.harmful_work, ''),
                       COALESCE(p.irregular_hours, '')
                FROM people p
                LEFT JOIN person_crews pc ON pc.person_id = p.id
                ORDER BY p.surname, p.name, p.patronymic
            """).fetchall()

    def get_vacations_for_year(self, year: int):
        """Все периоды отпусков, пересекающиеся с указанным годом."""
        start_y = f"{year:04d}-01-01"
        end_y = f"{year:04d}-12-31"
        with self.session() as conn:
            return conn.execute("""
                SELECT id, person_id, start_date, end_date,
                       COALESCE(vacation_type, 'Основной'), COALESCE(note, ''),
                       COALESCE(main_days, 0), COALESCE(harmful_days, 0),
                       COALESCE(extra_days, 0), COALESCE(irregular_days, 0)
                FROM vacations
                WHERE start_date <= ? AND end_date >= ?
                ORDER BY start_date, id
            """, (end_y, start_y)).fetchall()

    def get_person_vacations(self, person_id: int, year: int | None = None) -> list[tuple]:
        """Периоды отпуска сотрудника (за указанный год или все)."""
        with self.session() as conn:
            if year is None:
                return conn.execute("""
                    SELECT id, start_date, end_date,
                           COALESCE(vacation_type, 'Основной'), COALESCE(note, ''),
                           COALESCE(main_days, 0), COALESCE(harmful_days, 0),
                           COALESCE(extra_days, 0), COALESCE(irregular_days, 0)
                    FROM vacations WHERE person_id = ?
                    ORDER BY start_date, id
                """, (person_id,)).fetchall()
            start_y = f"{year:04d}-01-01"
            end_y = f"{year:04d}-12-31"
            return conn.execute("""
                SELECT id, start_date, end_date,
                       COALESCE(vacation_type, 'Основной'), COALESCE(note, ''),
                       COALESCE(main_days, 0), COALESCE(harmful_days, 0),
                       COALESCE(extra_days, 0), COALESCE(irregular_days, 0)
                FROM vacations
                WHERE person_id = ? AND start_date <= ? AND end_date >= ?
                ORDER BY start_date, id
            """, (person_id, end_y, start_y)).fetchall()

    def add_vacation(self, person_id: int, start_date: str, end_date: str,
                     vacation_type: str = "Основной", note: str = "",
                     main_days: int = 0, harmful_days: int = 0,
                     extra_days: int = 0, irregular_days: int = 0):
        with self.session() as conn:
            cur = conn.execute(
                "INSERT INTO vacations "
                "(person_id, start_date, end_date, vacation_type, note, "
                "main_days, harmful_days, extra_days, irregular_days) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (person_id, start_date, end_date, vacation_type or "Основной", note or "",
                 int(main_days or 0), int(harmful_days or 0),
                 int(extra_days or 0), int(irregular_days or 0))
            )
            return cur.lastrowid

    def update_vacation(self, vacation_id: int, start_date: str, end_date: str,
                        vacation_type: str = "Основной", note: str = "",
                        main_days: int = 0, harmful_days: int = 0,
                        extra_days: int = 0, irregular_days: int = 0):
        with self.session() as conn:
            conn.execute(
                "UPDATE vacations SET start_date=?, end_date=?, vacation_type=?, note=?, "
                "main_days=?, harmful_days=?, extra_days=?, irregular_days=? WHERE id=?",
                (start_date, end_date, vacation_type or "Основной", note or "",
                 int(main_days or 0), int(harmful_days or 0),
                 int(extra_days or 0), int(irregular_days or 0), vacation_id)
            )

    def delete_vacation(self, vacation_id: int):
        with self.session() as conn:
            conn.execute("DELETE FROM vacations WHERE id = ?", (vacation_id,))



