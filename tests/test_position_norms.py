"""Проверка норм часов в неделю по должностям: БД, диалог, расчёт нормы и отклонения.

Запуск: python tests/test_position_norms.py (код возврата 0 — успех; без pytest).
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("PRO_HEADLESS", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import date

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QTableWidgetItem

from app.core.database import DatabaseManager
from app.schedule.position_norms_dialog import PositionNormsDialog, MAX_WEEK_HOURS

_APP = None


def get_app():
    """Живой QApplication на всё время тестов: ссылка в модуле, иначе падение."""
    global _APP
    if _APP is None:
        _APP = QApplication.instance() or QApplication(sys.argv)
    return _APP


def check(cond, message):
    if not cond:
        raise AssertionError(message)


def _set_position(db, person_id, position):
    with db.session() as conn:
        conn.execute("UPDATE people SET position = ? WHERE id = ?", (position, person_id))


def test_norms_db():
    tmpdir = tempfile.mkdtemp()
    db_path = os.path.join(tmpdir, "norms.db")
    db = DatabaseManager(db_path)
    check(db.get_position_norms() == {}, "нормы по умолчанию пустые")
    check(db.get_positions_map() == {}, "карта должностей пустой БД")

    pid = db.add_person("Иванов", "Иван")
    check(db.get_positions_map() == {}, "пустая должность не попадает в карту")
    _set_position(db, pid, "Водитель")
    check(db.get_positions_map() == {pid: "Водитель"},
          f"карта должностей: {db.get_positions_map()}")

    db.set_position_norms({"Водитель": 40, "Начальник караула": 36})
    check(db.get_position_norms() == {"Водитель": 40, "Начальник караула": 36},
          f"сохранение и чтение норм: {db.get_position_norms()}")
    check(db.get_schedule_setting("position_norms")
          == '{"Водитель": 40, "Начальник караула": 36}',
          f"JSON в schedule_settings: {db.get_schedule_setting('position_norms')!r}")

    # Новый экземпляр (перезапуск приложения) читает те же нормы.
    check(DatabaseManager(db_path).get_position_norms()
          == {"Водитель": 40, "Начальник караула": 36}, "нормы читаются из БД заново")

    # Валидация: 0, вне 1–60, пустые должности и мусор отбрасываются.
    db.set_position_norms({"Водитель": 0, "Пожарный": 61, "Диспетчер": -8,
                           "": 40, "Командир отделения": "сорок"})
    check(db.get_position_norms() == {},
          f"некорректные значения отброшены: {db.get_position_norms()}")
    db.set_schedule_setting("position_norms", '{"Водитель": "мусор"')
    check(db.get_position_norms() == {}, "битый JSON — пустой словарь")
    db.set_schedule_setting("position_norms", '{"Водитель": 40.9, "Пожарный": 36.0}')
    check(db.get_position_norms() == {"Водитель": 40, "Пожарный": 36},
          f"дробные часы округляются: {db.get_position_norms()}")


def test_norm_dialog():
    get_app()
    dlg = PositionNormsDialog({"Водитель": 40},
                              extra_positions=["Начальник караула", "Водитель", ""])
    rows = dlg.table.rowCount()
    check(rows >= 2, f"таблица должностей заполнена: {rows} строк")
    labels = [dlg.table.item(r, 0).text() for r in range(rows)]
    check(labels[0] == "Начальник части", "должности идут в порядке POSITIONS")
    check(len(labels) == len(set(labels)), "дубли должностей исключены")
    check("Начальник караула" in labels, "должность из БД добавлена в список")

    spin = dlg.table.cellWidget(labels.index("Водитель"), 1)
    check(spin.value() == 40, f"норма из БД подставлена: {spin.value()}")
    check(spin.maximum() == MAX_WEEK_HOURS, f"верхняя граница: {spin.maximum()}")
    check(spin.minimum() == 0 and spin.specialValueText() == "— без нормы",
          "0 — должность без нормы")

    dlg.table.cellWidget(labels.index("Начальник караула"), 1).setValue(36)
    dlg.accept()
    check(dlg.norms == {"Водитель": 40, "Начальник караула": 36},
          f"сбор норм из spinbox-ов: {dlg.norms}")

    dlg2 = PositionNormsDialog({"Пожарный": 0})
    # Ввод цифр с клавиатуры в состояние «— без нормы» (даже без выделения текста).
    spin_zero = dlg2.table.cellWidget(0, 1)
    from PyQt6.QtTest import QTest
    dlg2.show()
    get_app().processEvents()
    spin_zero.setFocus()
    spin_zero.lineEdit().deselect()
    QTest.keyClicks(spin_zero.lineEdit(), "40")
    check(spin_zero.value() == 40, f"ввод цифр поверх «— без нормы»: {spin_zero.value()}")
    dlg2.accept()
    check(dlg2.norms.get("Начальник части") == 40,
          f"введённая с клавиатуры норма попала в результат: {dlg2.norms}")
    check("Пожарный" not in dlg2.norms, "нулевая норма не попадает в результат")


def test_month_norm_and_deviation():
    from app.schedule.schedule_page import ShiftSchedulePage

    get_app()
    tmpdir = tempfile.mkdtemp()
    db_path = os.path.join(tmpdir, "norms_ui.db")
    db = DatabaseManager(db_path)
    pid_driver = db.add_person("Азбукин", "Иван")
    pid_free = db.add_person("Безников", "Пётр")
    _set_position(db, pid_driver, "Водитель")
    db.set_position_norms({"Водитель": 40})

    page = ShiftSchedulePage(None, db_path=db_path)
    page._set_period(3, 2026)   # март 2026 по производственному календарю:
                                # 21 раб. день, норма 40 ч/нед = 168 ч
    check(page._month_work_days() == 21, f"раб. дней марта: {page._month_work_days()}")
    check(page._month_norm(40) == 168.0, f"норма 40 ч/нед: {page._month_norm(40)}")
    check(page._month_norm(36) == 151.2, f"норма 36 ч/нед: {page._month_norm(36)}")
    check(page._month_norm(0) is None and page._month_norm(None) is None,
          "без недельной нормы — None")

    # Ручной праздник 10 марта 2026 (вторник, рабочий день календаря) —
    # минус один рабочий день и минус 8 ч нормы.
    db.set_holidays(["03-10"])
    page._holidays_cache = None
    check(page._month_work_days() == 20, "ручной праздник в будний день уменьшает норму")
    check(page._month_norm(40) == 160.0, "норма 40 ч при 20 раб. дне")
    db.set_holidays([])
    page._holidays_cache = None

    check(page._fmt_hours(176.0) == "176" and page._fmt_hours(158.4) == "158.4",
          "формат часов без лишних нулей")

    # Отклонение: + переработка (оранжевый), − недоработка (красный), 0 — без цвета.
    over = QTableWidgetItem()
    page._apply_deviation(over, 192, 176.0)
    check(over.text() == "+16", f"переработка: {over.text()!r}")
    check(over.background().color().getRgb()[:3] == ShiftSchedulePage.DEV_OVER_COLOR,
          "цвет переработки — оранжевый")
    under = QTableWidgetItem()
    page._apply_deviation(under, 158.4, 168.0)
    check(under.text() == "-9.6", f"недоработка: {under.text()!r}")
    check(under.background().color().getRgb()[:3] == ShiftSchedulePage.DEV_UNDER_COLOR,
          "цвет недоработки — красный")
    zero = QTableWidgetItem()
    page._apply_deviation(zero, 176.0, 176.0)
    check(zero.text() == "0"
          and zero.background().style() == Qt.BrushStyle.NoBrush,
          "нулевое отклонение без знака и цвета")

    page.load_schedule()
    check(page.table.columnCount() == 31 + 6, f"колонок: {page.table.columnCount()}")
    norm_col = page.table.columnCount() - 2
    dev_col = page.table.columnCount() - 1
    headers = [page.table.horizontalHeaderItem(c).text() for c in (norm_col, dev_col)]
    check(headers == ["Норма", "Откл."], f"новые колонки: {headers}")
    check(page.table.horizontalHeaderItem(norm_col).toolTip()
          == ShiftSchedulePage.NORM_COLUMN_TOOLTIP, "тултип заголовка «Норма»")

    check(page.table.item(0, norm_col).text() == "168",
          f"норма водителя: {page.table.item(0, norm_col).text()}")
    check(page.table.item(0, norm_col).data(Qt.ItemDataRole.UserRole) == 168.0,
          "норма в UserRole для пересчёта строки")
    check(page.table.item(0, dev_col).text() == "-168",
          f"водитель без смен: {page.table.item(0, dev_col).text()!r}")
    check(page.table.item(1, norm_col).text() == "—"
          and page.table.item(1, dev_col).text() == "—", "без нормы — прочерки")

    # Изменение смены пересчитывает «Откл.» (сотрудник вне караулов: 8 ч за
    # каждый рабочий день производственного календаря).
    from app.core.calendar_provider import is_workday
    workdays = [d for d in range(1, 32) if is_workday(date(2026, 3, d), frozenset())]
    for d in workdays:
        page.table.item(1, d + 1).setText("Я")
    page._recount_row(1)
    check(page.table.item(1, page.table.columnCount() - 4).text() == "21", "Раб. дней = 21")
    check(page.table.item(1, page.table.columnCount() - 3).text() == "168", "Часы = 168")
    check(page.table.item(1, dev_col).text() == "—", "без нормы «Откл.» остаётся прочерком")

    # У водителя норма есть: убираем смены — отклонение пересчитывается.
    before = page.table.item(0, dev_col).text()
    page.table.item(0, 5).setText("Я")   # 5 марта 2026 — четверг, раб. день
    page._recount_row(0)
    check(page.table.item(0, page.table.columnCount() - 3).text() == "8",
          "факт водителя после смены — 8 ч")
    check(page.table.item(0, dev_col).text() == "-160", "«Откл.» пересчитано после смены")
    check(before != page.table.item(0, dev_col).text(), "отклонение изменилось")

    # Клик по сводным колонкам ничего не циклит.
    page.cycle_cell(0, norm_col)
    page.cycle_cell(0, dev_col)
    check(page.table.item(0, norm_col).text() == "168",
          "клик по «Норма»/«Откл.» не меняет значение")


def test_positions_db():
    """Справочник должностей: стартовый список, добавление, переименование, удаление."""
    tmpdir = tempfile.mkdtemp()
    db = DatabaseManager(os.path.join(tmpdir, "pos.db"))

    check(db.get_positions()[:1] == ["Начальник части"], "стартовый список должностей")
    check("Водитель" in db.get_positions() and "Диспетчер" in db.get_positions(),
          "в стартовом списке есть Водитель и Диспетчер")

    # Добавление
    db.add_position("Радиотелефонист")
    check("Радиотелефонист" in db.get_positions(), "добавлена новая должность")
    try:
        db.add_position("Радиотелефонист")
        check(False, "дубликат должности должен быть запрещён")
    except ValueError:
        pass

    # Переименование обновляет людей и нормы
    pid = db.add_person("Иванов", "Иван")
    _set_position(db, pid, "Водитель")
    db.set_position_norms({"Водитель": 40})
    db.rename_position("Водитель", "Старший водитель")
    check(db.get_positions_map() == {pid: "Старший водитель"},
          "должность переименована у человека")
    check(db.get_position_norms() == {"Старший водитель": 40},
          "должность переименована в нормах")
    check("Водитель" not in db.get_positions() and "Старший водитель" in db.get_positions(),
          "должность переименована в справочнике")

    # Удаление занятой должности запрещено
    try:
        db.delete_position("Старший водитель")
        check(False, "удаление занятой должности должно быть запрещено")
    except ValueError:
        pass
    _set_position(db, pid, "")
    db.delete_position("Старший водитель")
    check("Старший водитель" not in db.get_positions(), "свободная должность удалена")
    check(db.get_position_norms() == {}, "норма удалённой должности убрана")


def test_update_person_position_scoped():
    """Смена должности у одного сотрудника не трогает остальных."""
    tmpdir = tempfile.mkdtemp()
    db = DatabaseManager(os.path.join(tmpdir, "scope.db"))
    a = db.add_person("Иванов", "Иван", position="Водитель")
    b = db.add_person("Петров", "Пётр", position="Водитель")
    c = db.add_person("Сидоров", "Сидор", position="Пожарный")

    # Редактирование карточки одного человека (update_person).
    db.update_person(b, surname="Петров", name="Пётр", position="Механик")
    pos_map = db.get_positions_map()
    check(pos_map == {a: "Водитель", b: "Механик", c: "Пожарный"},
          f"update_person меняет только одного: {pos_map}")

    # Вписанная в карточке должность не появляется в справочнике автоматически,
    # но видна в списке должностей сотрудников.
    check("Механик" not in db.get_positions(), "введённая в карточке должность не в справочнике")
    check(sorted(set(db.get_positions_map().values())) == ["Водитель", "Механик", "Пожарный"],
          "должности сотрудников собраны из карточек")


def test_positions_dialog():
    """Диалог «Должности»: список заполнен, добавление через БД видно в списке."""
    get_app()
    tmpdir = tempfile.mkdtemp()
    db = DatabaseManager(os.path.join(tmpdir, "pos_ui.db"))
    from app.people.positions_dialog import PositionsDialog

    dlg = PositionsDialog(db)
    check(dlg.list.count() >= 7, f"список должностей заполнен: {dlg.list.count()}")
    db.add_position("Стажёр")
    dlg._reload(select="Стажёр")
    check(dlg.list.currentItem() is not None and dlg.list.currentItem().text() == "Стажёр",
          "после _reload выделяется добавленная должность")
    dlg.close()


def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"OK   {name}")
    print("Все проверки пройдены.")


if __name__ == "__main__":
    main()