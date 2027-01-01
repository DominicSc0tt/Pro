"""Проверка вкладки «Люди»: колонка «Должность» в общей таблице и поиск.

Запуск: python tests/test_people_page.py (код возврата 0 — успех; без pytest).
"""
import os
import sys
import tempfile
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("PRO_HEADLESS", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from app.core.database import DatabaseManager
from app.people.people_page import PeoplePage
from app.people.people_utils import (
    has_pension_service, is_birthday_this_month, upcoming_jubilee_age,
)

_APP = None


def get_app():
    global _APP
    if _APP is None:
        _APP = QApplication.instance() or QApplication(sys.argv)
    return _APP


def check(cond, message):
    if not cond:
        raise AssertionError(message)


def test_people_table_positions():
    """У каждого человека в таблице показывается своя должность."""
    get_app()
    tmpdir = tempfile.mkdtemp()
    db = DatabaseManager(os.path.join(tmpdir, "pp.db"))
    pid1 = db.add_person("Калаев", "Дмитрий", position="Начальник караула")
    pid2 = db.add_person("Ткачев", "Андрей", position="Командир отделения")
    pid3 = db.add_person("Саянов", "Николай", position="Водитель автомобиля (пожарного)")
    expected = {
        pid1: "Начальник караула",
        pid2: "Командир отделения",
        pid3: "Водитель автомобиля (пожарного)",
    }

    page = PeoplePage(db, None)
    page.load_people()
    tbl = page.people_table
    check(tbl.rowCount() == 3, f"строк в таблице: {tbl.rowCount()}")
    seen = {}
    for i in range(tbl.rowCount()):
        pid = int(tbl.item(i, 0).text())
        seen[pid] = tbl.item(i, 10).text()
    check(seen == expected, f"должности в таблице: {seen}")


def test_people_table_search_keeps_position():
    """Поиск не «сливает» должности: после фильтрации колонка верная."""
    get_app()
    tmpdir = tempfile.mkdtemp()
    db = DatabaseManager(os.path.join(tmpdir, "pp2.db"))
    db.add_person("Иванов", "Иван", position="Пожарный")
    pid2 = db.add_person("Петров", "Пётр", position="Водитель")

    page = PeoplePage(db, None)
    page.search_line.setText("Петров")
    page.load_people()
    tbl = page.people_table
    check(tbl.rowCount() == 1, f"после поиска строк: {tbl.rowCount()}")
    check(tbl.item(0, 10).text() == "Водитель",
          f"должность после поиска: {tbl.item(0, 10).text()!r}")


def test_phone_format():
    """Телефон приводится к виду +7 (999) 111-11-11."""
    from app.people.people_utils import format_phone
    check(format_phone("8 (999) 111-11-11") == "+7 (999) 111-11-11", "8 → +7")
    check(format_phone("89991111111") == "+7 (999) 111-11-11", "цифры без разделителей")
    check(format_phone("9991111111") == "+7 (999) 111-11-11", "десятизначный местный")
    check(format_phone("+7 (999) 111-11-11") == "+7 (999) 111-11-11", "уже в нужном формате")
    check(format_phone("") == "" and format_phone("не номер") == "не номер",
          "пустое/непригодное значение не ломается")


def test_person_id_no_gaps():
    """Новые люди получают номера без пропусков (1, 2, 3…)."""
    get_app()
    tmpdir = tempfile.mkdtemp()
    db = DatabaseManager(os.path.join(tmpdir, "ids.db"))
    a = db.add_person("Иванов", "Иван")
    b = db.add_person("Петров", "Пётр")
    c = db.add_person("Сидоров", "Сидор")
    check([a, b, c] == [1, 2, 3], f"первые номера: {[a, b, c]}")

    db.delete_person(b)          # остаются 1 и 3 — дыра на 2
    d = db.add_person("Козлов", "Козьма")
    check(d == 2, f"новый человек заполняет пропуск: {d}")
    e = db.add_person("Орлов", "Орёл")
    ids = sorted(r[0] for r in db.get_people_with_details())
    check(ids == [1, 2, 3, 4], f"номера без пропусков: {ids}")
    check(db.compact_person_ids() == 0, "при отсутствии пропусков уплотнять нечего")


def test_compact_person_ids():
    """Уплотнение номеров перенумеровывает людей и правит ссылки."""
    get_app()
    tmpdir = tempfile.mkdtemp()
    db = DatabaseManager(os.path.join(tmpdir, "compact.db"))
    p1 = db.add_person("Иванов", "Иван")
    db.add_person("Петров", "Пётр")
    p3 = db.add_person("Сидоров", "Сидор")
    db.delete_person(p1)         # остаются 2 и 3
    db.delete_person(p3)         # остаётся только 2
    db.add_vacation(2, "2026-06-05", "2026-06-18", "Основной", "Часть 1", main_days=14)
    phones = ["+7 (999) 111-11-11", "8 (900) 222-33-44"]
    db.set_phones(2, phones)

    moved = db.compact_person_ids()
    check(moved == 1, f"перенумеровано записей: {moved}")
    ids = [r[0] for r in db.get_people_with_details()]
    check(ids == [1], f"номера после уплотнения: {ids}")
    vacs = db.get_vacations_for_year(2026)
    check(len(vacs) == 1 and vacs[0][1] == 1,
          f"ссылки отпуска обновлены: {vacs}")
    check(db.get_phones(1) == phones,
          f"телефоны перенесены на новый person_id: {db.get_phones(1)}")
    check(db.get_phones(2) == [],
          f"за старым person_id телефонов не осталось: {db.get_phones(2)}")


def test_multiple_phones():
    """Хранение нескольких телефонов: список, основной, дубли/пустые."""
    get_app()
    tmpdir = tempfile.mkdtemp()
    db = DatabaseManager(os.path.join(tmpdir, "phones.db"))
    pid = db.add_person("Иванов", "Иван", phone="+7 (999) 111-11-11")
    check(db.get_phones(pid) == ["+7 (999) 111-11-11"], "основной телефон из people")

    saved = db.set_phones(pid, ["+7 (999) 111-11-11", "8 (900) 222-33-44",
                                "", "+7 (999) 111-11-11"])
    check(saved == ["+7 (999) 111-11-11", "8 (900) 222-33-44"],
          f"пустые и дубли отброшены: {saved}")
    check(db.get_phones(pid) == ["+7 (999) 111-11-11", "8 (900) 222-33-44"],
          "несколько телефонов сохранены")
    check(db.get_person(pid)[5] == "+7 (999) 111-11-11", "people.phone = основной")

    # Первый в списке становится основным (people.phone).
    db.set_phones(pid, ["8 (900) 222-33-44", "+7 (999) 111-11-11"])
    check(db.get_person(pid)[5] == "8 (900) 222-33-44", "people.phone обновлён")
    check(db.get_phones(pid) == ["8 (900) 222-33-44", "+7 (999) 111-11-11"],
          "порядок сохранён")


def test_people_card_preview_shows_all_phones():
    """В полной таблице — основной телефон, в предпросмотре карточки — все."""
    get_app()
    tmpdir = tempfile.mkdtemp()
    db = DatabaseManager(os.path.join(tmpdir, "ph_preview.db"))
    pid = db.add_person("Иванов", "Иван", phone="+7 (999) 111-11-11")
    db.set_phones(pid, ["+7 (999) 111-11-11", "+7 (900) 222-33-44"])

    page = PeoplePage(db, None)
    page.load_people()
    tbl = page.people_table
    check(tbl.rowCount() == 1, f"строк в таблице: {tbl.rowCount()}")
    # В полной таблице — только основной (первый) телефон.
    check(tbl.item(0, 12).text() == "+7 (999) 111-11-11",
          f"таблица: основной телефон: {tbl.item(0, 12).text()!r}")

    # В предпросмотре «Карточка человека» — все добавленные телефоны.
    tbl.selectRow(0)
    page.on_person_selected()
    text = page.person_info_label.text()
    check("Телефоны: +7 (999) 111-11-11, +7 (900) 222-33-44" in text,
          f"предпросмотр карточки: {text!r}")


def test_birthday_jubilee_and_service_helpers():
    """Дни рождения, юбилеи и выслуга: вспомогательные функции и фильтр «События»."""
    today = date.today()

    # --- День рождения в текущем месяце ---
    check(is_birthday_this_month(f"1990-{today.month:02d}-15", today),
          "день рождения в этом месяце")
    other_month = today.month % 12 + 1
    check(not is_birthday_this_month(f"1990-{other_month:02d}-15", today),
          "день рождения в другом месяце")
    check(is_birthday_this_month(f"15.{today.month:02d}.1990", today),
          "формат ДД.ММ.ГГГГ")
    check(not is_birthday_this_month("", today) and not is_birthday_this_month("не дата", today),
          "пустая/битая дата — False")

    # --- Юбилей в указанном году: возраст ≥ 20 и кратен 5 ---
    check(upcoming_jubilee_age("1996-03-10", 2026) == 30, "30 лет в 2026")
    check(upcoming_jubilee_age("2006-03-10", 2026) == 20, "20 лет в 2026")
    check(upcoming_jubilee_age("1990-03-10", 2026) is None, "36 лет — не юбилей")
    check(upcoming_jubilee_age("2007-03-10", 2026) is None, "19 лет — не юбилей")
    check(upcoming_jubilee_age("1996-03-10", 2027) is None, "31 год в 2027 — не юбилей")
    check(upcoming_jubilee_age("", 2026) is None, "без даты рождения — None")
    check(upcoming_jubilee_age(f"{today.year - 45}-01-01") == 45,
          "по умолчанию берётся текущий год")

    # --- Выслуга ≥ 20 лет ---
    check(has_pension_service(f"{today.year - 25}-01-01"), "25 лет стажа — выслуга есть")
    check(not has_pension_service(f"{today.year - 3}-01-01"), "3 года стажа — выслуги нет")
    check(not has_pension_service(""), "стаж не заполнен")
    check(has_pension_service(f"{today.year - 32}-01-01", min_years=30), "порог 30 лет")
    check(not has_pension_service(f"{today.year - 25}-01-01", min_years=30),
          "25 лет меньше порога 30")

    # --- Фильтр «События» во вкладке «Люди» ---
    get_app()
    db = DatabaseManager(os.path.join(tempfile.mkdtemp(), "events.db"))
    birthday_iso = f"{today.year - 30}-{today.month:02d}-05"      # именинник + юбилей 30
    jubilee_iso = f"{today.year - 40}-{other_month:02d}-05"       # юбилей 40, не именинник
    plain_iso = f"{today.year - 36}-{other_month:02d}-15"         # без событий
    pid_birthday = db.add_person("Иванов", "Иван", birth_date=birthday_iso,
                                 hire_date=f"{today.year - 2}-01-10")
    pid_jubilee = db.add_person("Петров", "Пётр", birth_date=jubilee_iso,
                                hire_date=f"{today.year - 25}-01-10")   # выслуга 25 лет
    pid_plain = db.add_person("Сидоров", "Сидор", birth_date=plain_iso,
                              hire_date=f"{today.year - 5}-01-10")

    page = PeoplePage(db, None)

    def shown_ids():
        table = page.people_table
        return sorted(int(table.item(r, 0).data(Qt.ItemDataRole.UserRole))
                      for r in range(table.rowCount()))

    page.load_people()
    check(shown_ids() == sorted([pid_birthday, pid_jubilee, pid_plain]),
          f"«Все»: {shown_ids()}")

    page.event_combo.setCurrentText("Именинники месяца")
    page.load_people()
    check(shown_ids() == [pid_birthday], f"именинники месяца: {shown_ids()}")

    page.event_combo.setCurrentText("Юбиляры года")
    page.load_people()
    check(shown_ids() == sorted([pid_birthday, pid_jubilee]), f"юбиляры года: {shown_ids()}")

    page.event_combo.setCurrentText("Выслуга ≥ 20 лет")
    page.load_people()
    check(shown_ids() == [pid_jubilee], f"выслуга ≥ 20 лет: {shown_ids()}")

    page.reset_filters()
    check(page.event_combo.currentIndex() == 0, "«Сбросить» возвращает фильтр «Все»")
    check(shown_ids() == sorted([pid_birthday, pid_jubilee, pid_plain]),
          f"после сброса: {shown_ids()}")

    # --- Подсветка ячеек и подсказки ---
    page.event_combo.setCurrentText("Все")
    page.load_people()
    table = page.people_table
    row_of = {int(table.item(r, 0).data(Qt.ItemDataRole.UserRole)): r
              for r in range(table.rowCount())}
    birth_item = table.item(row_of[pid_birthday], 4)
    check(birth_item.background().color().alpha() == 65,
          f"именинник/юбиляр подсвечен мягким фоном: {birth_item.background().color().getRgb()}")
    check("День рождения" in birth_item.toolTip() and "Юбилей" in birth_item.toolTip(),
          f"подсказка дня рождения: {birth_item.toolTip()!r}")
    svc_item = table.item(row_of[pid_jubilee], 7)
    check(svc_item.background().color().alpha() == 65,
          f"выслуга подсвечена мягким фоном: {svc_item.background().color().getRgb()}")
    check(svc_item.toolTip() == "Выслуга 20+ лет",
          f"подсказка выслуги: {svc_item.toolTip()!r}")
    plain_birth = table.item(row_of[pid_plain], 4)
    check(plain_birth.background().style() == Qt.BrushStyle.NoBrush,
          "без событий подсветки нет")
    page.close()


def test_auto_backup_database():
    """Ежедневная резервная копия БД: создание, отсутствие дубля, ротация."""
    import sqlite3

    get_app()
    today = date.today().isoformat()
    tmpdir = tempfile.mkdtemp()
    db_path = os.path.join(tmpdir, "app.db")
    db = DatabaseManager(db_path)
    check(DatabaseManager._is_temp_db_path(db_path),
          "БД во временной папке помечена как временная (автотесты)")
    db.add_person("Иванов", "Иван")

    backup_dir = os.path.join(tmpdir, "backups")
    created = db.auto_backup_database(backup_dir)
    expected = os.path.join(backup_dir, f"database_{today}.db")
    check(created == expected, f"создана копия за сегодня: {created}")
    check(os.path.isfile(expected) and os.path.getsize(expected) > 0,
          "файл копии не пустой")

    # Копия консистентна: данные читаются (снимок через sqlite3.backup).
    conn = sqlite3.connect(expected)
    try:
        surnames = [r[0] for r in conn.execute("SELECT surname FROM people").fetchall()]
    finally:
        conn.close()
    check(surnames == ["Иванов"], f"данные в копии: {surnames}")

    # Повторный вызов в тот же день вторую копию не создаёт.
    check(db.auto_backup_database(backup_dir) is None,
          "повторный вызов в тот же день — копия не создаётся")
    today_copies = [n for n in os.listdir(backup_dir) if n == f"database_{today}.db"]
    check(len(today_copies) == 1, f"копий за сегодня: {today_copies}")

    # Ротация: остаются только последние keep_last копий.
    rot_dir = os.path.join(tmpdir, "backups_rot")
    os.makedirs(rot_dir)
    old_names = [f"database_2020-01-{d:02d}.db" for d in range(1, 6)]
    for name in old_names:
        with open(os.path.join(rot_dir, name), "wb") as fh:
            fh.write(b"old")
    created = db.auto_backup_database(rot_dir, keep_last=3)
    check(created == os.path.join(rot_dir, f"database_{today}.db"),
          f"новая копия в папке ротации: {created}")
    left = sorted(os.listdir(rot_dir))
    check(len(left) == 3, f"после ротации остаётся 3 копии: {left}")
    check(left == sorted([f"database_{today}.db", old_names[-1], old_names[-2]]),
          f"сохранены самые свежие копии: {left}")


def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"OK   {name}")
    print("Все проверки пройдены.")


if __name__ == "__main__":
    main()
