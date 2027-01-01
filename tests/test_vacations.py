"""Проверка модуля «График отпусков»: БД v9, расчёт дней, визуальный график и вкладка ЛС.

Запуск: python tests/test_vacations.py (код возврата 0 — успех; без pytest).
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Qt-платформа должна быть задана ДО импорта PyQt6: после первого импорта
# плагин уже выбран и offscreen-режим не применится.
os.environ.setdefault("PRO_HEADLESS", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QDate
from PyQt6.QtGui import QImage, QPainter
from PyQt6.QtWidgets import QApplication

from app.core.database import DatabaseManager
from app.main_window import MainWindow
from app.vacation.vacation_dialog import (
    VacationPeriodDialog, days_between_iso, days_in_year_for_period,
    vacation_end_date,
)
from app.vacation.vacation_page import VacationSchedulePage, VacationTimelineDelegate
from app.vacation.vacation_export import (
    VACATION_PLACEHOLDER_HELP, VACATION_TEMPLATE_KEY, collect_vacation_values,
    generate_vacation_report,
)


def check(cond, message):
    if not cond:
        raise AssertionError(message)


# Держим QApplication живым между тестами: глобальные QObject-фильтры
# (например, _WHEEL_GUARD) удаляются вместе с уничтоженным приложением.
_APP = None


def get_app():
    global _APP
    if _APP is None:
        _APP = QApplication.instance() or QApplication(sys.argv)
    return _APP

def test_vacation_extended_by_holidays():
    """Праздничные дни, попавшие в период отпуска, продлевают его."""
    from datetime import date

    # Ноябрь 2026: 04.11 — праздник → отпуск 14 дней с 01.11 заканчивается 15.11.
    check(vacation_end_date(date(2026, 11, 1), 14) == date(2026, 11, 15),
          f"01.11 + 14 дн. + праздник: {vacation_end_date(date(2026, 11, 1), 14)}")
    # Праздник в первый день: 1 день с 04.11 → окончание 05.11.
    check(vacation_end_date(date(2026, 11, 4), 1) == date(2026, 11, 5),
          f"04.11 + 1 дн.: {vacation_end_date(date(2026, 11, 4), 1)}")
    # Праздник 12.06 (День России) в июне: отпуск 14 дней с 01.06 → 15.06.
    check(vacation_end_date(date(2026, 6, 1), 14) == date(2026, 6, 15),
          f"июнь с праздником 12.06: {vacation_end_date(date(2026, 6, 1), 14)}")
    # Без праздников — обычный расчёт (июль 2026, 14 дней).
    check(vacation_end_date(date(2026, 7, 1), 14) == date(2026, 7, 14),
          f"июль без праздников: {vacation_end_date(date(2026, 7, 1), 14)}")




def test_days_calc():
    check(days_between_iso("2026-06-01", "2026-06-14") == 14, "14 дней")
    # Переход через новый год: 25.12.2026 — 05.01.2027 (7 дней в 2026, 5 в 2027)
    check(days_in_year_for_period("2026-12-25", "2027-01-05", 2026) == 7, "7 дней в 2026")
    check(days_in_year_for_period("2026-12-25", "2027-01-05", 2027) == 5, "5 дней в 2027")


def test_db_migration_and_crud():
    tmp_db = os.path.join(tempfile.mkdtemp(), "vac.db")
    db = DatabaseManager(tmp_db)
    with db.session() as conn:
        ver = conn.execute("PRAGMA user_version").fetchone()[0]
        tbls = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    check(ver >= 9 and "vacations" in tbls, f"версия {ver}, таблицы {tbls}")

    pid = db.add_person("Иванов", "Иван", position="Пожарный")
    db.update_vacation_info(pid, 28, 7, "класс 3.2", "3 дн.")
    vid = db.add_vacation(pid, "2026-06-05", "2026-06-18", "Основной", "Часть 1", main_days=14)
    vacs = db.get_vacations_for_year(2026)
    check(len(vacs) == 1 and vacs[0][1] == pid, f"vacs={vacs}")

    db.update_vacation(vid, "2026-06-05", "2026-06-20", "Дополнительный", "Продлено",
                       extra_days=16)
    p_vacs = db.get_person_vacations(pid, 2026)
    check(p_vacs[0][2] == "2026-06-20" and p_vacs[0][3] == "Дополнительный", p_vacs)
    check(p_vacs[0][7] == 16, f"доп. дни: {p_vacs[0]}")

    db.delete_person(pid)
    check(db.get_person_vacations(pid) == [], "delete_person очищает отпуска")


def test_ui_tabs_and_main_window():
    app = get_app()
    tmp_db = os.path.join(tempfile.mkdtemp(), "vac_ui.db")
    db = DatabaseManager(tmp_db)
    pid = db.add_person("Петров", "Пётр", position="Командир отделения")
    db.update_vacation_info(pid, 28, 7, "класс 3.2", "")
    db.add_vacation(pid, "2026-06-05", "2026-06-18", "Основной", "", main_days=14)
    pid2 = db.add_person("Сидоров", "Сидор", position="Командир отделения")
    db.add_vacation(pid2, "2026-06-10", "2026-06-24", "Основной", "", main_days=15)

    page = VacationSchedulePage(None, db_path=tmp_db)
    page._set_year(2026)
    check(page.tabs.count() == 3, "должно быть 3 вкладки (график, ЛС, пересечения)")
    check(page.visual_table.rowCount() == 4, "2 человека + 2 строки итогов (в т.ч. пересечения)")

    # Июнь = 6-й месяц -> колонка 1 + 6 = 7
    bars = page.visual_table.item(0, 7).data(VacationTimelineDelegate.BAR_DATA_ROLE)
    check(bars and bars[0][:2] == (5, 18), f"bars={bars}")
    check(bars[0][5] == 9, f"9 дней пересечения: {bars[0]}")
    check(bars[0][6] == [(10, 18)], f"выделяется только пересекающаяся часть: {bars[0][6]}")
    check(page.visual_table.horizontalHeaderItem(7).text() == "Июнь", "полное название месяца")
    widths = [page.visual_table.columnWidth(c) for c in range(2, 14)]
    check(len(set(widths)) == 1, f"одинаковая ширина месяцев: {widths}")
    check(page.visual_table.item(2, 7).text() == "2", "итог за июнь = 2")
    check(page.visual_table.item(3, 7).text() == "9", "дней пересечений в июне = 9")
    check(page.visual_table.item(0, 14).text() == "14", "всего дней за год = 14")

    # Пересечения: 10–18 июня оба в отпуске
    check(page.overlap_table.rowCount() == 1, f"одно пересечение: {page.overlap_table.rowCount()}")
    check(page.overlap_table.item(0, 2).text().startswith("2"), page.overlap_table.item(0, 2).text())
    check(page.overlap_table.item(0, 1).text() == "9", "дней пересечения = 9 (10–18 июня)")

    # «Только пересечения» — оба сотрудника участвуют, ничего не отфильтровано
    page.only_overlaps_check.setChecked(True)
    page._apply_filters()
    check(page.visual_table.rowCount() == 4, "оба участника + 2 строки итогов")
    page.only_overlaps_check.setChecked(False)

    # Фильтр по должности: другой должности нет -> группа пуста
    page.position_combo.setCurrentText("Пожарный")
    page._apply_filters()
    check(page.overlap_table.rowCount() == 0, "в группе «Пожарный» пересечений нет")
    page.position_combo.setCurrentIndex(0)
    page._apply_filters()

    check(page.staff_table.rowCount() == 2, "2 строки в таблице ЛС")
    check(page.staff_table.item(0, 4).text() == "38", "положено 38")
    check(page.staff_table.item(0, 5).text() == "14", "запланировано 14")
    check(page.staff_table.item(0, 6).text() == "24", "остаток 24")

    page.staff_table.selectRow(0)
    page._on_staff_selected()
    check(page.periods_table.rowCount() == 1, "1 период у выбранного человека")

    dlg = VacationPeriodDialog("Петров Пётр", 2026, None, db.get_person_vacations(pid))
    dlg.start_edit.setDate(QDate(2026, 8, 1))
    dlg.main_spin.setValue(21)
    check(dlg.end_edit.date() == QDate(2026, 8, 21), dlg.end_edit.date().toString("yyyy-MM-dd"))
    check("21" in dlg.days_label.text(), dlg.days_label.text())

    win = MainWindow()
    check("vacationInterface" in win.module_keys(), "модуль подключён к MainWindow")
    vpage = win._create_module_page("vacationInterface")
    vpage.ensure_loaded()
    win.show()
    app.processEvents()


def test_right_card_allowed_days_with_harm_and_irregular():
    """Правая карточка считает «Всего положено» и «Остаток» с учётом дней за
    вредность и ненормированный день — так же, как таблица «Личный состав»."""
    get_app()
    tmp_db = os.path.join(tempfile.mkdtemp(), "vac_card.db")
    db = DatabaseManager(tmp_db)
    pid = db.add_person("Петров", "Пётр", position="Командир отделения")
    db.update_vacation_info(pid, 28, 7, "7 дн.", "5 дн.")
    db.add_vacation(pid, "2026-06-05", "2026-06-18", "Основной", "", main_days=14)

    page = VacationSchedulePage(None, db_path=tmp_db)
    page._set_year(2026)
    # 28 основных + 7 доп. + 7 за вредность + 5 за ненормированный день = 47.
    check(page.staff_table.rowCount() == 1,
          f"строк в таблице ЛС: {page.staff_table.rowCount()}")
    check(page.staff_table.item(0, 4).text() == "47",
          f"ЛС: положено 47: {page.staff_table.item(0, 4).text()}")
    check(page.staff_table.item(0, 6).text() == "33",
          f"ЛС: остаток 47 − 14 = 33: {page.staff_table.item(0, 6).text()}")

    page.staff_table.selectRow(0)
    page._on_staff_selected()
    text = page.person_info_label.text()
    check("Всего положено: 47 дн." in text,
          f"карточка: «Всего положено» с вредностью и ненорм. днём: {text!r}")
    check("Остаток: 33 дн." in text,
          f"карточка: «Остаток» совпадает с таблицей ЛС: {text!r}")
    page.close()


def test_overlap_seam_no_vertical_stripe():
    """Пересечение, переходящее через стык месяцев, не должно давать
    вертикальную полосу из наложенных рамок соседних ячеек."""
    app = get_app()
    tmp_db = os.path.join(tempfile.mkdtemp(), "vac_seam.db")
    db = DatabaseManager(tmp_db)
    pid = db.add_person("Петров", "Пётр", position="Командир отделения")
    db.add_vacation(pid, "2026-06-20", "2026-07-10", "Основной", "", main_days=21)
    pid2 = db.add_person("Сидоров", "Сидор", position="Командир отделения")
    db.add_vacation(pid2, "2026-06-25", "2026-07-05", "Основной", "", main_days=11)

    page = VacationSchedulePage(None, db_path=tmp_db)
    page._set_year(2026)
    page.resize(1500, 700)
    page.show()
    app.processEvents()

    tbl = page.visual_table
    june = tbl.item(0, 7).data(VacationTimelineDelegate.BAR_DATA_ROLE)
    july = tbl.item(0, 8).data(VacationTimelineDelegate.BAR_DATA_ROLE)
    check(june and june[0][6] == [(25, 30)], f"июнь: {june}")
    check(july and july[0][6] == [(1, 5)], f"июль: {july}")

    vp = tbl.viewport()
    img = QImage(vp.size(), QImage.Format.Format_ARGB32)
    img.fill(0)
    painter = QPainter(img)
    vp.render(painter)
    painter.end()

    seam_x = tbl.columnViewportPosition(8)  # первая колонка июля = стык месяцев
    y = tbl.rowViewportPosition(0) + tbl.rowHeight(0) // 2
    for x in (seam_x - 1, seam_x):
        c = img.pixelColor(x, y)
        rgb = (c.red(), c.green(), c.blue())
        check(rgb != (211, 47, 47),
              f"на стыке месяцев видна полоса рамки пересечения: x={x} rgb={rgb}")
        check(c.red() > c.green() and c.red() > c.blue(),
              f"в точке стыка ожидается зона пересечения (красная): x={x} rgb={rgb}")

    # Штриховка пересечения периодична с шагом 7 px и должна продолжаться
    # через стык месяцев без сдвига фазы (иначе виден «излом» диагоналей).
    row_y = tbl.rowViewportPosition(0)
    row_h = tbl.rowHeight(0)
    for x in range(seam_x - 7, seam_x):
        for yy in range(row_y + 10, row_y + row_h - 10):
            c1 = img.pixelColor(x, yy)
            c2 = img.pixelColor(x + 7, yy)
            diff = max(abs(c1.red() - c2.red()),
                       abs(c1.green() - c2.green()),
                       abs(c1.blue() - c2.blue()))
            check(diff <= 12,
                  f"штриховка сдвинута на стыке месяцев: x={x}, y={yy}, diff={diff}")
    page.close()


def test_vacation_drag_move_recomputes_end():
    """Перетаскивание отпуска мышью пересчитывает окончание с учётом праздников:
    период сдвигается, а end_date продлевается (12.06 — День России)."""
    app = get_app()
    tmp_db = os.path.join(tempfile.mkdtemp(), "vac_move.db")
    db = DatabaseManager(tmp_db)
    pid = db.add_person("Петров", "Пётр", position="Командир отделения")
    db.update_vacation_info(pid, 28, 7, "класс 3.2", "")
    db.add_vacation(pid, "2026-05-01", "2026-05-14", "Основной", "", main_days=14)

    page = VacationSchedulePage(None, db_path=tmp_db)
    page._set_year(2026)
    periods = page._vacations_by_person[pid]
    idx = 0
    # Перетаскиваем к 01.06: 14 дней + праздник 12.06 → окончание 15.06.
    page._preview_period_move(pid, idx, "2026-06-01", "2026-06-14")
    check(periods[idx][2] == "2026-06-15",
          f"предпросмотр продлевает окончание: {periods[idx]}")
    page._commit_period_move(pid, idx, "2026-06-01", "2026-06-15")
    saved = db.get_person_vacations(pid, 2026)
    check(saved[0][1] == "2026-06-01" and saved[0][2] == "2026-06-15",
          f"сохранено с продлением: {saved[0]}")
    page.close()


def test_vacation_dialog_shows_extended_end():
    """Диалог отпуска отображает окончание с учётом праздничных дней:
    отпуск 14 дней с 01.06.2026 (в периоде праздник 12.06) заканчивается 15.06,
    в подписи видна пометка о продлении."""
    app = get_app()
    tmp_db = os.path.join(tempfile.mkdtemp(), "vac_dlg_end.db")
    db = DatabaseManager(tmp_db)
    pid = db.add_person("Петров", "Пётр", position="Командир отделения")
    db.update_vacation_info(pid, 28, 7, "класс 3.2", "")

    dlg = VacationPeriodDialog("Петров Пётр", 2026, None, db.get_person_vacations(pid))
    dlg.start_edit.setDate(QDate(2026, 6, 1))
    dlg.main_spin.setValue(14)
    check(dlg.end_edit.date() == QDate(2026, 6, 15),
          f"окончание 01.06 + 14 дн. + праздник 12.06 = 15.06, "
          f"получено {dlg.end_edit.date().toString('yyyy-MM-dd')}")
    check("продлён на 1 праздничн. дн." in dlg.days_label.text(),
          f"в подписи видно продление: {dlg.days_label.text()}")
    dlg.close()


def test_business_trip_in_vacation_schedule():
    """Командировка в «Графике отпусков»: свой цвет (бирюзовый, отличный от
    отпусков), дни отпуска не расходуются, пересечения отпусков не считает,
    заносится в «График смен» кодом «К» и попадает в табель Т-12."""
    app = get_app()
    tmp_db = os.path.join(tempfile.mkdtemp(), "vac_trip.db")
    db = DatabaseManager(tmp_db)
    pid = db.add_person("Петров", "Пётр", position="Командир отделения")
    db.update_vacation_info(pid, 28, 7, "класс 3.2", "")
    db.add_vacation(pid, "2026-06-05", "2026-06-18", "Основной", "", main_days=14)
    pid2 = db.add_person("Сидоров", "Сидор", position="Командир отделения")
    db.add_vacation(pid2, "2026-06-10", "2026-06-24", "Основной", "", main_days=15)

    page = VacationSchedulePage(None, db_path=tmp_db)
    page._set_year(2026)
    # Командировка Петрова 10–12 июня (пересекается с отпуском Сидорова —
    # пересечением отпусков не считается).
    page._save_business_trip(pid, "2026-06-10", "2026-06-12", "Учебный сбор")

    from app.vacation.vacation_dialog import BUSINESS_TRIP_TYPE, VACATION_COLORS
    from app.vacation.vacation_page import period_type_of

    periods = page._vacations_by_person[pid]
    trips = [p for p in periods if p[3] == BUSINESS_TRIP_TYPE]
    check(len(trips) == 1, f"командировка сохранена в БД: {periods}")
    check(tuple(trips[0][5:9]) == (0, 0, 0, 0),
          f"дни отпуска у командировки = 0: {trips[0]}")
    check(period_type_of(trips[0]) == BUSINESS_TRIP_TYPE,
          f"вид периода для цвета: {period_type_of(trips[0])}")
    vac_colors = [VACATION_COLORS[t] for t in
                  ("Основной", "Вредность", "Дополнительный", "Ненормированный")]
    check(VACATION_COLORS[BUSINESS_TRIP_TYPE] not in vac_colors,
          "у командировки свой цвет, отличный от цветов отпусков")

    # Полоса командировки на графике (июнь — колонка 1 + 6 = 7).
    bars = page.visual_table.item(0, 7).data(VacationTimelineDelegate.BAR_DATA_ROLE)
    check(bars and BUSINESS_TRIP_TYPE in [b[3] for b in bars],
          f"полоса командировки в июне: {bars}")
    # Пересечения отпусков не изменились: 10–18 июня, 9 дней.
    check(page.overlap_table.rowCount() == 1,
          f"одно пересечение отпусков: {page.overlap_table.rowCount()}")
    check(page.overlap_table.item(0, 1).text() == "9",
          f"дней пересечения = 9: {page.overlap_table.item(0, 1).text()}")
    # «В отпуске (чел.)» за июнь = 2 (командировка отпуском не считается),
    # «Дней» у Петрова = 14 (командировка дни отпуска не добавляет).
    check(page.visual_table.item(2, 7).text() == "2",
          f"итог за июнь = 2: {page.visual_table.item(2, 7).text()}")
    check(page.visual_table.item(0, 14).text() == "14",
          f"дней отпуска за год = 14: {page.visual_table.item(0, 14).text()}")

    # «График смен»: дни командировки — код «К».
    shifts = db.get_shifts_for_month(2026, 6)
    for d in (10, 11, 12):
        check(shifts.get((pid, f"2026-06-{d:02d}")) == "К",
              f"{d}.06 — «К» в графике смен: {shifts.get((pid, f'2026-06-{d:02d}'))}")

    from app.schedule.schedule_page import ShiftSchedulePage
    spage = ShiftSchedulePage(None, db_path=tmp_db)
    spage._set_period(6, 2026)
    row = None
    for r in range(spage.table.rowCount()):
        it = spage.table.item(r, 0)
        if it is not None and "Петров" in it.text():
            row = r
            break
    check(row is not None, "строка Петрова в «Графике смен»")
    for d in (10, 11, 12):
        cell = spage.table.item(row, d + 1)
        check(cell is not None and cell.text() == "К",
              f"{d}.06 в сетке «График смен» — «К»: "
              f"{None if cell is None else cell.text()!r}")
    spage.close()

    # Табель Т-12: 10–11.06 (будни) — «К» с нормой 8 ч, 12.06 (праздник) — «К» без часов.
    from app.schedule.timesheet_export import build_t12_workbook
    wb = build_t12_workbook(db, 2026, 6)
    ws = wb["Табель Т-12 Июнь 2026"]
    day_first = 4
    trow = None
    for r in range(7, ws.max_row + 1, 2):
        v = ws.cell(row=r, column=2).value
        if isinstance(v, str) and v.startswith("Петров"):
            trow = r
            break
    check(trow is not None, "строка Петрова в табеле")
    for d in (10, 11):
        check(ws.cell(row=trow + 1, column=day_first + d - 1).value == "К",
              f"{d}.06 код «К» в табеле: "
              f"{ws.cell(row=trow + 1, column=day_first + d - 1).value!r}")
        check(ws.cell(row=trow, column=day_first + d - 1).value == "8",
              f"{d}.06 часы по норме 8 ч: "
              f"{ws.cell(row=trow, column=day_first + d - 1).value!r}")
    check(ws.cell(row=trow + 1, column=day_first + 11).value == "К",
          f"12.06 — код «К»: {ws.cell(row=trow + 1, column=day_first + 11).value!r}")
    check(ws.cell(row=trow, column=day_first + 11).value is None,
          f"12.06 (праздник) — «К» без часов: "
          f"{ws.cell(row=trow, column=day_first + 11).value!r}")
    page.close()


def test_vacation_report_export():
    """Рапорт на отпуск по шаблону Word: метки периода + метки карточки
    сотрудника подставляются, для командировки формирование запрещено."""
    get_app()
    tmp_dir = tempfile.mkdtemp()
    db = DatabaseManager(os.path.join(tmp_dir, "vac_report.db"))
    pid = db.add_person("Петров", "Пётр", "Петрович", position="Командир отделения")
    db.update_vacation_info(pid, 28, 3, "3 дн.", "")
    vid = db.add_vacation(pid, "2026-06-01", "2026-06-18", "Основной", "Часть 1",
                          main_days=14, harmful_days=3)
    db.set_schedule_setting("subdivision", "50 ПСЧ")
    period = next(p for p in db.get_person_vacations(pid, 2026) if p[0] == vid)

    # Значения меток: карточка сотрудника + выбранный период отпуска.
    values = collect_vacation_values(db, pid, period)
    check(values["отпускначало"] == "01.06.2026", f"начало: {values.get('отпускначало')}")
    check(values["отпускокончание"] == "18.06.2026", f"окончание: {values.get('отпускокончание')}")
    check(values["отпускдней"] == "17",
          f"всего дней 14 + 3 = 17: {values.get('отпускдней')}")
    check(values["отпусккалендарныхдней"] == "18",
          f"календарных дней: {values.get('отпусккалендарныхдней')}")
    check(values["отпускосновнойдней"] == "14" and values["отпусквредностьдней"] == "3",
          f"дни по видам: {values.get('отпускосновнойдней')} / {values.get('отпусквредностьдней')}")
    check(values["отпусквид"] == "Основной" and values["отпускгод"] == "2026",
          f"вид/год: {values.get('отпусквид')} / {values.get('отпускгод')}")
    check(values["отпускпримечание"] == "Часть 1",
          f"примечание: {values.get('отпускпримечание')}")
    check(values["подразделение"] == "50 ПСЧ", f"подразделение: {values.get('подразделение')}")
    check(values["фиородительный"] == "Петрова Петра Петровича",
          f"ФИО в родительном падеже: {values.get('фиородительный')}")
    check(values["должность"] == "Командир отделения",
          f"должность: {values.get('должность')}")
    check("{{ОтпускНачало}}" in VACATION_PLACEHOLDER_HELP, "подсказка: ОтпускНачало")

    # Временный шаблон .docx с метками рапорта.
    from docx import Document
    template = os.path.join(tmp_dir, "report_template.docx")
    tpl = Document()
    tpl.add_paragraph("Начальнику {{Подразделение}}")
    tpl.add_paragraph("от {{ФИОродительный}}, {{Должность}}")
    tpl.add_paragraph("Прошу предоставить отпуск с {{ОтпускНачало}} по {{ОтпускОкончание}}")
    tpl.add_paragraph("на {{ОтпускДней}} дней (осн. {{ОтпускОсновнойДней}}, "
                      "вредн. {{ОтпускВредностьДней}})")
    tpl.save(template)

    output = os.path.join(tmp_dir, "Рапорт_отпуск_Петров_2026-06-01.docx")
    unknown = generate_vacation_report(db, pid, period, template, output)
    check(unknown == set(), f"неизвестные метки: {unknown}")
    check(os.path.isfile(output) and os.path.getsize(output) > 0, "файл рапорта создан")

    text = "\n".join(p.text for p in Document(output).paragraphs)
    check("{{" not in text, f"все метки заменены: {text!r}")
    check("Начальнику 50 ПСЧ" in text, f"подразделение в рапорте: {text!r}")
    check("от Петрова Петра Петровича, Командир отделения" in text,
          f"ФИО и должность в рапорте: {text!r}")
    check("с 01.06.2026 по 18.06.2026" in text, f"даты отпуска: {text!r}")
    check("на 17 дней (осн. 14, вредн. 3)" in text, f"дни отпуска: {text!r}")

    # Командировка: рапорт на отпуск не формируется.
    trip_id = db.add_vacation(pid, "2026-07-01", "2026-07-03", "Командировка", "",
                              main_days=0, harmful_days=0, extra_days=0, irregular_days=0)
    trip = next(p for p in db.get_person_vacations(pid, 2026) if p[0] == trip_id)
    trip_output = os.path.join(tmp_dir, "trip_report.docx")
    raised = False
    try:
        generate_vacation_report(db, pid, trip, template, trip_output)
    except ValueError:
        raised = True
    check(raised, "для командировки generate_vacation_report выбрасывает ValueError")
    check(not os.path.exists(trip_output), "файл рапорта для командировки не создаётся")

    # Секция шаблона рапорта есть в «Настройках приложения» и сохраняется.
    from app.dialogs import AppSettingsDialog
    dlg = AppSettingsDialog(True, None, modules=[], added_keys=[], hidden_keys=[], db=db)
    check(hasattr(dlg, "vacation_template_edit"), "в настройках есть шаблон рапорта")
    check(dlg.vacation_template_edit.text() == "", "по умолчанию путь к шаблону пуст")
    dlg.vacation_template_edit.setText(template)
    dlg.accept()
    check(db.get_schedule_setting(VACATION_TEMPLATE_KEY, "") == template,
          "путь к шаблону рапорта сохранён в настройках")


def test_action_buttons_flow_layout():
    """Панели действий модулей — FlowLayout: в узком (неразвёрнутом) окне
    кнопки переносятся на новую строку и не сжимаются с обрезанным текстом."""
    app = get_app()
    from app.flow_layout import FlowLayout
    from app.people.people_page import PeoplePage
    from app.schedule.schedule_page import ShiftSchedulePage

    tmp_db = os.path.join(tempfile.mkdtemp(), "flow_btns.db")
    page = ShiftSchedulePage(None, db_path=tmp_db)
    page.resize(720, 600)
    page.show()
    app.processEvents()
    check(isinstance(page.btn_fill.parentWidget().layout(), FlowLayout),
          "панель «Графика смен» — FlowLayout")
    for b in (page.btn_today, page.btn_holidays, page.btn_norms, page.btn_fill,
              page.btn_weekend_fill, page.btn_export, page.btn_export_half,
              page.btn_clear):
        check(b.width() >= b.sizeHint().width(),
              f"кнопка «{b.text()}» не обрезана: {b.width()} < {b.sizeHint().width()}")
    page.close()

    db = DatabaseManager(tmp_db)
    ppage = PeoplePage(db, None)
    check(isinstance(ppage.btn_add_person.parentWidget().layout(), FlowLayout),
          "панель «Люди» — FlowLayout")
    ppage.resize(720, 600)
    ppage.show()
    app.processEvents()
    for b in (ppage.btn_add_person, ppage.btn_edit_top, ppage.btn_delete_top,
              ppage.btn_export, ppage.btn_app_settings):
        check(b.width() >= b.sizeHint().width(),
              f"«Люди»: кнопка «{b.text()}» не обрезана: "
              f"{b.width()} < {b.sizeHint().width()}")
    ppage.close()

    vpage = VacationSchedulePage(None, db_path=tmp_db)
    check(isinstance(vpage.btn_add_period.parentWidget().layout(), FlowLayout),
          "панель «Графика отпусков» — FlowLayout")
    vpage.resize(720, 600)
    vpage.show()
    app.processEvents()
    for b in (vpage.btn_add_period, vpage.btn_add_trip, vpage.btn_edit_top,
              vpage.btn_delete_top, vpage.btn_refresh):
        check(b.width() >= b.sizeHint().width(),
              f"«График отпусков»: кнопка «{b.text()}» не обрезана: "
              f"{b.width()} < {b.sizeHint().width()}")
    vpage.close()


def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"OK   {name}")
    print("Все проверки пройдены.")


if __name__ == "__main__":
    main()
