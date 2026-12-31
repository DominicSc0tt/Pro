"""Проверка вкладки «Люди»: колонка «Должность» в общей таблице и поиск.

Запуск: python tests/test_people_page.py (код возврата 0 — успех; без pytest).
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("PRO_HEADLESS", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from app.core.database import DatabaseManager
from app.people.people_page import PeoplePage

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


def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"OK   {name}")
    print("Все проверки пройдены.")


if __name__ == "__main__":
    main()
