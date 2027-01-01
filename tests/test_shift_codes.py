"""Проверка табельных кодов смен: реестр, миграция Р→Я/О→ОТ, подсчёт часов, экспорт.

Запуск: python tests/test_shift_codes.py (код возврата 0 — успех; без pytest).
"""
import os
import sys
import tempfile
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Qt-платформа должна быть задана ДО импорта PyQt6: после первого импорта
# плагин уже выбран и offscreen-режим не применится.
os.environ.setdefault("PRO_HEADLESS", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QDate, Qt

from app.schedule.shift_codes import (
    CODES, PROTECTED_CODES, SHIFT_CODES, WORK_CODES, DEFAULT_WORK_CODE,
    color_of, day_hours_for_month, is_protected, is_work, label_of,
    month_hours, tooltip_of,
)
from app.core.database import DatabaseManager
from app.schedule.crew_schedule import ScheduleCrewMixin


def check(cond, message):
    if not cond:
        raise AssertionError(message)


def merged_at(ws, row, col):
    """Объединённый диапазон (min_row, min_col, max_row, max_col), накрывающий
    ячейку, или None, если ячейка не входит ни в одно слияние."""
    for rng in ws.merged_cells.ranges:
        if rng.min_row <= row <= rng.max_row and rng.min_col <= col <= rng.max_col:
            return (rng.min_row, rng.min_col, rng.max_row, rng.max_col)
    return None


def test_registry():
    check(len(CODES) == 16, f"в реестре 16 кодов, есть {len(CODES)}")
    check(len(set(CODES)) == len(CODES), "буквенные коды уникальны")
    nums = [row[1] for row in SHIFT_CODES]
    check(len(set(nums)) == len(nums), "цифровые коды уникальны")
    check(WORK_CODES == frozenset({"Я", "Н", "РВ", "НС"}), f"WORK_CODES: {sorted(WORK_CODES)}")
    check(PROTECTED_CODES == frozenset({"ОТ", "ОД", "У", "ДО", "Б", "Т", "Г", "ПР", "В", "ОВ", "К", "НН"}),
          f"PROTECTED_CODES: {sorted(PROTECTED_CODES)}")
    check(is_work("Я") and is_work("РВ") and not is_work("В") and not is_work("ОТ"), "is_work")
    check(is_protected("ОТ") and is_protected("НН") and not is_protected("Я"), "is_protected")
    check(color_of("Я") == (46, 125, 50), f"color_of(Я): {color_of('Я')}")
    check(label_of("Б") == "Временная нетрудоспособность с назначением пособия", "label_of(Б)")
    check(tooltip_of("В") == "В (26) — Выходные дни", f"tooltip_of(В): {tooltip_of('В')}")
    check(DEFAULT_WORK_CODE == "Я", "DEFAULT_WORK_CODE")
    # Код «Дополнительные выходные дни (оплачиваемые)» — ОВ/27, нерабочий.
    check(("ОВ", "27", "Дополнительные выходные дни (оплачиваемые)", False, (150, 100, 200))
          in SHIFT_CODES, "ОВ/27 в реестре")
    check(not is_work("ОВ") and is_protected("ОВ"), "ОВ — нерабочий защищённый код")
    # Код «Служебная командировка» — К/06, нерабочий (не смена).
    check(("К", "06", "Служебная командировка", False, (0, 105, 148)) in SHIFT_CODES,
          "К/06 в реестре")
    check(not is_work("К") and is_protected("К"), "К — не смена, защищён от перезаписи")


def test_hours():
    # Караульный: смена 15-го → 16 ч на 15-е, 8 ч на 16-е.
    hours = day_hours_for_month({15: "Я"}, True, 30)
    check(hours == {15: 16, 16: 8}, f"караул 15-е: {hours}")
    # 31-е: 8 ч «следующего дня» остаются в месяце (итог 24 ч за смену).
    hours = day_hours_for_month({31: "Я"}, True, 31)
    check(hours == {31: 24}, f"спилловер 31-е: {hours}")
    # Февраль 28 дней: смена 28-го → 24 ч.
    hours = day_hours_for_month({28: "Я"}, True, 28)
    check(hours == {28: 24}, f"февраль 28: {hours}")
    # 4 смены подряд → 96 ч, месячный итог = 24 × 4.
    hours = day_hours_for_month({d: "Я" for d in range(1, 5)}, True, 31)
    check(sum(hours.values()) == 96, f"96 ч за 4 смены: {sum(hours.values())}")
    check(month_hours(True, 4) == 96 and month_hours(False, 4) == 32, "month_hours")
    # Нерабочие коды часов не дают; вне караулов — 8 ч за рабочий код.
    check(day_hours_for_month({1: "В", 2: "ОТ"}, True, 28) == {}, "нерабочие коды")
    check(day_hours_for_month({3: "РВ"}, False, 28) == {3: 8}, "вне караулов РВ")
    # Сокращённый предпраздничный день (номер дня в short_days):
    # вне караулов — 7 ч вместо 8; караульных сокращённые дни не касаются.
    hours = day_hours_for_month({3: "Я"}, False, 28, short_days={3})
    check(hours == {3: 7}, f"сокращённый день вне караулов: {hours}")
    hours = day_hours_for_month({3: "РВ"}, False, 28, short_days={3})
    check(hours == {3: 7}, f"сокращённый день РВ: {hours}")
    hours = day_hours_for_month({3: "Я"}, True, 28, short_days={3})
    check(hours == {3: 16, 4: 8}, f"караульный в сокращённый день: {hours}")
    check(month_hours(False, 4, short_days=1) == 31,
          "месячный итог вне караулов: 8×4 − 1")
    check(month_hours(True, 4, short_days=3) == 96,
          "караульные не теряют часы на сокращённых днях")


class CrewStub(ScheduleCrewMixin):
    """Заглушка: только ротация, без БД и Qt-UI."""

    CREW_CYCLE = ["К1", "К2", "К3", "К4"]


def test_rotation():
    crew = CrewStub()
    anchor = date(2026, 3, 15)  # дата дежурства 1 караула
    check(crew._active_crew_for_day(anchor, anchor) == "К1", "в дату дежурства — К1")
    check(crew._crew_for_day("К1", anchor, anchor_date=anchor) == DEFAULT_WORK_CODE,
          "К1 дежурит в дату дежурства")
    check(crew._crew_for_day("К2", anchor, anchor_date=anchor) == "",
          "К2 в этот день не работает")
    check(crew._crew_for_day("К2", date(2026, 3, 16), anchor_date=anchor) == DEFAULT_WORK_CODE,
          "на следующий день смена переходит к К2")
    check(crew._crew_for_day("К3", date(2026, 3, 17), anchor_date=anchor) == DEFAULT_WORK_CODE,
          "через 2 дня — К3")
    check(crew._crew_for_day("К4", date(2026, 3, 18), anchor_date=anchor) == DEFAULT_WORK_CODE,
          "через 3 дня — К4")
    check(crew._crew_for_day("К1", date(2026, 3, 19), anchor_date=anchor) == DEFAULT_WORK_CODE,
          "цикл замыкается через 4 дня")
    check(crew._crew_for_day("К4", date(2026, 3, 14), anchor_date=anchor) == DEFAULT_WORK_CODE,
          "день до даты дежурства — К4")
    check(crew._crew_for_day("", anchor, anchor_date=anchor) == "", "без караула смен нет")


class DictDB:
    """Заглушка schedule_settings: настройки в обычном словаре key → value."""

    def __init__(self, data=None):
        self.data = dict(data or {})

    def get_schedule_setting(self, key, default=None):
        return self.data.get(key, default)

    def set_schedule_setting(self, key, value):
        self.data[key] = value


class CrewSettingsStub(ScheduleCrewMixin):
    """Заглушка с настройками в памяти (без реальной БД)."""

    CREW_CYCLE = ["К1", "К2", "К3", "К4"]

    def __init__(self, db):
        self.db = db


def test_first_crew_date_setting():
    db = DictDB()
    stub = CrewSettingsStub(db)
    check(stub._get_first_crew_date_setting() == ScheduleCrewMixin.ANCHOR_DATE,
          "по умолчанию дата дежурства К1 — якорь 01.01.2025")
    stub._set_first_crew_date_setting(date(2026, 3, 15))
    check(db.data.get("first_crew_date") == "2026-03-15", f"сохранено: {db.data}")
    check(stub._crew_for_day("К2", date(2026, 3, 16)) == DEFAULT_WORK_CODE,
          "ротация считается от сохранённой даты")

    # Дата читается из БД новым экземпляром (перезапуск приложения).
    stub2 = CrewSettingsStub(db)
    check(stub2._get_first_crew_date_setting() == date(2026, 3, 15), "дата читается из БД")

    # Совместимость: старая настройка first_crew (кто дежурит в якоре) без даты.
    legacy = CrewSettingsStub(DictDB({"first_crew": "К2"}))
    check(legacy._get_first_crew_date_setting() == date(2024, 12, 31),
          f"К2 в якоре → К1 дежурил 31.12.2024: {legacy._get_first_crew_date_setting()}")
    check(legacy._crew_for_day("К2", date(2025, 1, 1)) == DEFAULT_WORK_CODE,
          "старое поведение сохранено: К2 дежурит в якорь")

    # Явно заданная дата важнее старой настройки.
    both = CrewSettingsStub(DictDB({"first_crew": "К2", "first_crew_date": "2026-03-15"}))
    check(both._get_first_crew_date_setting() == date(2026, 3, 15),
          "дата приоритетнее first_crew")

    # Битая дата в БД не ломает расчёт — откат к якорю.
    broken = CrewSettingsStub(DictDB({"first_crew_date": "не дата"}))
    check(broken._get_first_crew_date_setting() == ScheduleCrewMixin.ANCHOR_DATE,
          "битая дата игнорируется")


# Держим QApplication живым: глобальный фильтр колеса (_WHEEL_GUARD) удаляется
# вместе с уничтоженным приложением.
_APP = None


def get_app():
    global _APP
    if _APP is None:
        from PyQt6.QtWidgets import QApplication
        _APP = QApplication.instance() or QApplication(sys.argv)
    return _APP


def test_first_crew_date_ui():
    from app.schedule.schedule_page import ShiftSchedulePage

    get_app()
    db_path = os.path.join(tempfile.mkdtemp(), "first_crew_ui.db")
    db = DatabaseManager(db_path)
    pid1 = db.add_person("Иванов", "Иван")
    pid2 = db.add_person("Петров", "Пётр")
    db.save_crews_bulk({pid1: "К1", pid2: "К2"})

    page = ShiftSchedulePage(None, db_path=db_path)
    check(page.first_crew_date_edit.date() == QDate(2025, 1, 1),
          f"по умолчанию 01.01.2025: "
          f"{page.first_crew_date_edit.date().toString('yyyy-MM-dd')}")

    # Меняем дату дежурства 1 караула на 15.03.2026 — она сохраняется в БД.
    page.first_crew_date_edit.setDate(QDate(2026, 3, 15))
    check(page.db.get_schedule_setting("first_crew_date") == "2026-03-15",
          "дата сохранена в schedule_settings")

    page._set_period(3, 2026)
    page.fill_month()
    shifts = page.db.get_shifts_for_month(2026, 3)
    check(shifts.get((pid1, "2026-03-15")) == "Я", "К1 дежурит в дату дежурства")
    check(shifts.get((pid2, "2026-03-15")) == "В", "К2 в дату дежурства К1 — «В» (выходной)")
    check(shifts.get((pid2, "2026-03-16")) == "Я", "К2 — на следующий день")
    check(shifts.get((pid1, "2026-03-16")) is None,
          "К1 на следующий день — сдача смены (8 ч), «В» не ставится")
    check(shifts.get((pid1, "2026-03-11")) == "Я", "цикл: К1 и за 4 дня до даты (11.03)")
    check(shifts.get((pid1, "2026-03-03")) == "Я", "первая смена К1 в марте — 03.03")
    check(shifts.get((pid1, "2026-03-01")) == "В", "01.03 К1 не дежурит — «В»")

    # Перезапуск страницы: дата берётся из БД, а не сбрасывается на якорь.
    page2 = ShiftSchedulePage(None, db_path=db_path)
    check(page2.first_crew_date_edit.date() == QDate(2026, 3, 15),
          "дата дежурства сохраняется между запусками")


def test_migration():
    tmpdir = tempfile.mkdtemp()
    db_path = os.path.join(tmpdir, "test_shift_codes.db")
    db = DatabaseManager(db_path)
    with db.session() as conn:
        conn.executemany(
            "INSERT INTO shifts (person_id, day, shift) VALUES (?, ?, ?)",
            [(1, "2026-01-01", "Р"), (1, "2026-01-02", "Р"),
             (2, "2026-01-01", "О"), (3, "2026-01-01", "В"), (3, "2026-01-02", "Б")],
        )
        # Имитация БД до v4: старая user_version, флага миграции нет.
        conn.execute("PRAGMA user_version = 3")
        conn.execute("DELETE FROM schedule_settings WHERE key = 'shift_codes_migrated'")

    db2 = DatabaseManager(db_path)
    check(db2.shift_migration_count == 3,
          f"мигрировано 3 записи, фактически {db2.shift_migration_count}")
    with db2.session() as conn:
        rows = dict(conn.execute(
            "SELECT day, shift FROM shifts WHERE person_id = 1").fetchall())
        check(rows["2026-01-01"] == "Я" and rows["2026-01-02"] == "Я",
              f"Р → Я: {rows}")
        ot = conn.execute(
            "SELECT shift FROM shifts WHERE person_id = 2 AND day = '2026-01-01'").fetchone()[0]
        check(ot == "ОТ", f"О → ОТ: {ot}")
        kept = dict(conn.execute(
            "SELECT day, shift FROM shifts WHERE person_id = 3").fetchall())
        check(kept["2026-01-01"] == "В" and kept["2026-01-02"] == "Б",
              f"В и Б не меняются: {kept}")
        ver = conn.execute("PRAGMA user_version").fetchone()[0]
        check(ver == DatabaseManager.SCHEMA_VERSION,
              f"user_version = {DatabaseManager.SCHEMA_VERSION}, фактически {ver}")
        check(db2.get_schedule_setting("shift_codes_migrated") == "1",
              "флаг миграции установлен")

    # Повторный запуск миграцию не повторяет.
    db3 = DatabaseManager(db_path)
    check(db3.shift_migration_count == 0, "повторная миграция не выполняется")


class FakeDB:
    """Заглушка для сборки табеля без реальной БД."""

    def __init__(self, people, shifts, crews, positions=None, norms=None,
                 holidays=None, settings=None, vacations=None):
        self._people, self._shifts, self._crews = people, shifts, crews
        self._positions = positions or {}
        self._norms = norms or {}
        self._holidays = holidays or []
        self._settings = dict(settings or {})
        # vacations: {(person_id, 'YYYY-MM-DD'): ...} — как периоды не храним,
        # дни отпуска передаём списком кортежей (id, person_id, start, end).
        self._vacations = vacations or []

    def get_all_people_brief(self):
        return self._people

    def get_shifts_for_month(self, year, month):
        prefix = f"{year:04d}-{month:02d}-"
        return {k: v for k, v in self._shifts.items()
                if len(k) == 2 and k[1].startswith(prefix)}

    def get_all_crews(self):
        return self._crews

    def get_positions_map(self):
        return self._positions

    def get_position_norms(self):
        return self._norms

    def get_holidays(self):
        return list(self._holidays)

    def get_shift_hours(self, year, month):
        return {}

    def get_schedule_setting(self, key, default=None):
        return self._settings.get(key, default)

    def get_vacations_for_year(self, year):
        return list(self._vacations)


def test_workbook():
    from app.schedule.timesheet_export import build_t12_workbook

    fake = FakeDB(
        people=[(7, "Иванов", "Иван", "Иванович")],
        shifts={(7, "2026-11-15"): "Я", (7, "2026-11-16"): "Я", (7, "2026-11-17"): "В"},
        crews={7: "К2"},
    )
    wb = build_t12_workbook(fake, 2026, 11)
    check(len(wb.sheetnames) == 2, f"два листа: {wb.sheetnames}")
    info = wb["Условные обозначения"]
    check(info.cell(row=10, column=1).value == "Я", "реестр начинается с Я")
    check(info.cell(row=10, column=2).value == "01", "цифровой код Я = 01")
    ws = wb["Табель Т-12 Ноябрь 2026"]
    # Геометрия: №(1) ФИО(2) Должность(3), одна колонка на день с колонки 4,
    # далее итоги: I половина, II половина, всего, раб. дней, ночные,
    # выходные/праздничные, сверх нормы, неявки.
    day_first = 4
    total1 = day_first + 30
    total2, total_all = total1 + 1, total1 + 2
    worked, night = total_all + 1, total_all + 2
    weekend, overtime = night + 1, night + 2
    absence = overtime + 1
    top = 7  # каждый сотрудник — две строки: часы сверху, буквенные коды снизу
    bot = 8
    check(ws.cell(row=5, column=day_first).value == 1, "первый день в шапке")
    check(ws.cell(row=5, column=day_first + 29).value == 30, "последний день в шапке")
    check(merged_at(ws, 5, day_first) == (5, day_first, 6, day_first),
          "число месяца объединено по вертикали на строки 5–6")
    check(merged_at(ws, top, day_first + 14) is None,
          "ячейки дня в данных по вертикали НЕ объединены (обычная граница)")
    check(ws.cell(row=top, column=1).value == 1, "номер по порядку")
    check(ws.cell(row=bot, column=1).value is None, "№ — в ячейке, объединённой на две строки")
    check(merged_at(ws, top, 1) == (top, 1, bot, 1), "№ объединён по вертикали на две строки")
    check(ws.cell(row=top, column=2).value == "Иванов И.И.",
          f"ФИО: {ws.cell(row=top, column=2).value}")
    check(ws.cell(row=bot, column=2).value is None, "ФИО объединено на две строки")
    check(merged_at(ws, top, 2) == (top, 2, bot, 2), "ФИО объединено по вертикали")
    check(ws.cell(row=top, column=3).value == "", "должность пустая (нет в FakeDB)")
    # Дни: верхняя строка — только часы, нижняя — только код.
    check(ws.cell(row=top, column=day_first + 14).value == "16/2",
          f"15-е часы: {ws.cell(row=top, column=day_first + 14).value!r}")
    check(ws.cell(row=bot, column=day_first + 14).value == "Я/Н",
          f"15-е код: {ws.cell(row=bot, column=day_first + 14).value!r}")
    check(not ws.cell(row=top, column=day_first + 14).alignment.wrap_text,
          "в ячейках часов дней перенос текста выключен (16/2 в одну строку)")
    check(not ws.cell(row=bot, column=day_first + 14).alignment.wrap_text,
          "в ячейках кодов дней перенос текста выключен")
    check(ws.cell(row=top, column=day_first + 15).value == "16/2",
          f"16-е часы: {ws.cell(row=top, column=day_first + 15).value!r}")
    check(ws.cell(row=bot, column=day_first + 15).value == "Я/Н",
          f"16-е код: {ws.cell(row=bot, column=day_first + 15).value!r}")
    check(ws.cell(row=top, column=day_first + 16).value == "8/6",
          f"17-е часы: {ws.cell(row=top, column=day_first + 16).value!r}")
    check(ws.cell(row=bot, column=day_first + 16).value == "Я/Н",
          f"17-е код: {ws.cell(row=bot, column=day_first + 16).value!r}")
    check(ws.cell(row=top, column=day_first + 17).value is None,
          "в день без смены часы пустые")
    check(ws.cell(row=bot, column=day_first + 17).value is None,
          "в день без смены код пустой")
    check(merged_at(ws, bot, day_first + 14) is None,
          "нижняя ячейка дня тоже не объединена по вертикали")
    check(ws.cell(row=top, column=total1).value == 16, "итого I половина = 16")
    check(ws.cell(row=bot, column=total1).value is None,
          "итог — в ячейке, объединённой на две строки")
    check(ws.cell(row=top, column=total2).value == 32, "итого II половина = 32")
    check(ws.cell(row=top, column=total_all).value == 48, "всего часов = 24 × 2 смены")
    check(ws.cell(row=top, column=worked).value == 2, "рабочих дней = 2")
    check(ws.cell(row=top, column=night).value == 16,
          f"ночных часов караульного = 8 × 2 смены = 16: {ws.cell(row=top, column=night).value}")
    check(ws.cell(row=top, column=weekend).value == 0,
          f"15.11 (вс) — обычный выходной, в колонке «в выходные и нерабочие "
          f"праздничные дни» не считается: {ws.cell(row=top, column=weekend).value}")
    check(ws.cell(row=top, column=overtime).value == "—", "нормы нет — прочерк")
    check(ws.cell(row=top, column=absence).value == 0, "В — не неявка")

    out = os.path.join(tempfile.mkdtemp(), "test_tab.xlsx")
    wb.save(out)
    check(os.path.getsize(out) > 0, "файл табеля записан")


def test_t12_night_weekend_absences_and_norm():
    from app.schedule.timesheet_export import build_t12_workbook

    # Вне караулов, должность «Водитель» — норма 40 ч/нед. Ноябрь 2026:
    # 21 рабочий день (Пн–Пт без праздников) → норма 40/5 × 21 = 168 ч.
    fake = FakeDB(
        people=[(1, "Сидоров", "Сидор", "Сидорович")],
        shifts={(1, "2026-11-02"): "Н", (1, "2026-11-03"): "РВ",
                (1, "2026-11-05"): "Б", (1, "2026-11-06"): "В",
                (1, "2026-11-09"): "ОТ"},
        crews={},
        positions={1: "Водитель"},
        norms={"Водитель": 40},
    )
    wb = build_t12_workbook(fake, 2026, 11)
    ws = wb["Табель Т-12 Ноябрь 2026"]
    total1 = 4 + 30
    total2, total_all = total1 + 1, total1 + 2
    worked, night = total_all + 1, total_all + 2
    weekend, overtime = night + 1, night + 2
    absence = overtime + 1
    top, bot = 7, 8
    check(ws.cell(row=top, column=total1).value == 31,
          f"итого I половина = 31 (8 Н + 7 РВ + 8 Б + 8 ОТ — оплачиваемые нерабочие "
          f"дни по норме дня): {ws.cell(row=top, column=total1).value}")
    check(ws.cell(row=top, column=total2).value == 0, "итого II половина = 0")
    check(ws.cell(row=top, column=total_all).value == 31,
          "всего = 31 (8 Н 02-го + 7 РВ 03-го — 03.11 сокращённый день; "
          "Б 05-го и ОТ 09-го — по 8 ч нормы)")
    check(ws.cell(row=top, column=worked).value == 2, "рабочих дней = 2 (Н и РВ)")
    check(ws.cell(row=top, column=night).value == 8, "ночные = 8 (Н 02-го)")
    check(ws.cell(row=top, column=weekend).value == 0,
          "03.11 — сокращённый рабочий день (не праздник): РВ не попадает "
          "в колонку «в выходные и нерабочие праздничные дни»")
    check(ws.cell(row=top, column=overtime).value == 0,
          f"переработки нет: факт 31 < норма 159: {ws.cell(row=top, column=overtime).value}")
    check(ws.cell(row=top, column=absence).value == 2, "неявки = 2 (ОТ и Б)")
    # Дни: 02-е Н → 8 ч сверху, код снизу; 03-е РВ → 7 ч (сокращённый день);
    # 05-е Б и 09-е ОТ — часы по норме дня сверху, код снизу.
    check(ws.cell(row=top, column=4 + 1).value == "8", f"02-е часы: {ws.cell(row=top, column=5).value!r}")
    check(ws.cell(row=bot, column=4 + 1).value == "Н", f"02-е код: {ws.cell(row=bot, column=5).value!r}")
    check(ws.cell(row=top, column=4 + 2).value == "7", f"03-е часы: {ws.cell(row=top, column=6).value!r}")
    check(ws.cell(row=bot, column=4 + 2).value == "РВ", f"03-е код: {ws.cell(row=bot, column=6).value!r}")
    check(ws.cell(row=top, column=4 + 4).value == "8", f"05-е часы (Б): {ws.cell(row=top, column=8).value!r}")
    check(ws.cell(row=bot, column=4 + 4).value == "Б", f"05-е код: {ws.cell(row=bot, column=8).value!r}")
    check(ws.cell(row=top, column=4 + 8).value == "8", f"09-е часы (ОТ): {ws.cell(row=top, column=12).value!r}")
    check(ws.cell(row=bot, column=4 + 8).value == "ОТ", f"09-е код: {ws.cell(row=bot, column=12).value!r}")


def test_t12_crew_night_and_weekend_hours():
    from app.schedule.timesheet_export import build_t12_workbook

    # Караульный и внекараульный в декабре 2026 с праздником:
    # 2026-12-05 (сб) — заступление 16 ч (обычный выходной);
    # 2026-12-06 (вс) — сдача смены 8 ч (обычный выходной);
    # 2026-12-09 (ср) — заступление 16 ч в праздник 12-09;
    # 2026-12-10 (чт) — сдача смены 8 ч в рабочий день.
    # Колонка «в выходные и нерабочие праздничные дни» считает ТОЛЬКО
    # официальные/ручные праздники (обычные сб/вс — нет):
    # караульный = 16 (09.12 праздник); вне караулов = 8 (09.12).
    fake = FakeDB(
        people=[(1, "Калаев", "Дмитрий", "Васильевич"),
                (2, "Барашко", "Александр", "Петрович")],
        shifts={
            (1, "2026-12-05"): "Я",
            (1, "2026-12-09"): "Я",
            (2, "2026-12-05"): "Я",
            (2, "2026-12-09"): "Я",
            (2, "2026-12-10"): "Я",
        },
        crews={1: "К1"},
        holidays=["12-09"],
    )
    wb = build_t12_workbook(fake, 2026, 12)
    ws = wb["Табель Т-12 Декабрь 2026"]
    total1 = 4 + 31
    night = total1 + 4
    weekend = night + 1
    # Порядок сортировки: сначала вне караулов (Барашко, строки 7–8), затем К1 (Калаев, строки 9–10).
    check(ws.cell(row=7, column=night).value == 0,
          f"вне караулов без кода Н: ночных 0, получено {ws.cell(row=7, column=night).value}")
    check(ws.cell(row=7, column=weekend).value == 8,
          f"вне караулов Я только в праздник 09.12 = 8 ч (сб 05.12 не входит), "
          f"получено {ws.cell(row=7, column=weekend).value}")
    check(ws.cell(row=9, column=night).value == 16,
          f"караульный 2 смены = 16 ч ночных, получено {ws.cell(row=9, column=night).value}")
    check(ws.cell(row=9, column=weekend).value == 16,
          f"караульный только праздник 09.12 = 16 ч (сб 05.12/вс 06.12 не входят), "
          f"получено {ws.cell(row=9, column=weekend).value}")


def test_crew_weekend_hours_start_and_handover():
    """Колонка «в выходные и нерабочие праздничные дни (часов)» у караульных:
    заступающий (смена начинается в праздник) — 16 ч, сменяющийся (сдача
    смены в праздник) — 8 ч. 04.11.2026 — «День народного единства» (среда)."""
    from app.schedule.timesheet_export import build_t12_workbook

    fake = FakeDB(
        people=[(1, "Заступающий", "Иван", "Иванович"),
                (2, "Сменяющийся", "Пётр", "Петрович")],
        shifts={
            (1, "2026-11-04"): "Я",   # смена начинается в праздник 04.11
            (2, "2026-11-03"): "Я",   # смена началась 03.11, сдача — 04.11
        },
        crews={1: "К1", 2: "К4"},
    )
    wb = build_t12_workbook(fake, 2026, 11)
    ws = wb["Табель Т-12 Ноябрь 2026"]
    # Геометрия ноября (30 дней): день 1 — колонка 4; итоги после дней:
    # I половина, II половина, всего, раб. дней, ночные, выходные/праздничные.
    day_first = 4
    weekend = day_first + 35
    day4 = day_first + 3   # 04.11
    check(ws.cell(row=7, column=weekend).value == 16,
          f"заступающий в праздник (К1): {ws.cell(row=7, column=weekend).value}")
    check(ws.cell(row=9, column=weekend).value == 8,
          f"сменяющийся в праздник (К4): {ws.cell(row=9, column=weekend).value}")
    # В самом дне: у заступающего «16/2», у сменяющегося «8/6», код «Я/Н».
    check(ws.cell(row=7, column=day4).value == "16/2",
          f"04.11 часы заступающего: {ws.cell(row=7, column=day4).value!r}")
    check(ws.cell(row=8, column=day4).value == "Я/Н",
          f"04.11 код заступающего: {ws.cell(row=8, column=day4).value!r}")
    check(ws.cell(row=9, column=day4).value == "8/6",
          f"04.11 часы сменяющегося: {ws.cell(row=9, column=day4).value!r}")
    check(ws.cell(row=10, column=day4).value == "Я/Н",
          f"04.11 код сменяющегося: {ws.cell(row=10, column=day4).value!r}")

def test_prev_month_handover():
    """Караульный, заступивший 31 декабря, сдаёт смену 1 января: в январе
    день 1 — «8/6»/«Я/Н», 8 ч входят в итоги месяца."""
    from app.schedule.timesheet_export import build_t12_workbook

    fake = FakeDB(
        people=[(1, "Караулов", "Иван", "Иванович")],
        shifts={(1, "2026-12-31"): "Я"},
        crews={1: "К1"},
    )
    wb = build_t12_workbook(fake, 2027, 1)
    ws = wb["Табель Т-12 Январь 2027"]
    top, bot = 7, 8
    day_first = 4
    check(ws.cell(row=top, column=day_first).value == "8/6",
          f"01.01 часы (сдача смены, начатой 31.12): "
          f"{ws.cell(row=top, column=day_first).value!r}")
    check(ws.cell(row=bot, column=day_first).value == "Я/Н",
          f"01.01 код: {ws.cell(row=bot, column=day_first).value!r}")
    total1 = day_first + 31
    total_all = total1 + 2
    check(ws.cell(row=top, column=total1).value == 8, "I половина января = 8")
    check(ws.cell(row=top, column=total_all).value == 8,
          f"всего за январь = 8 ч (сдача смены): "
          f"{ws.cell(row=top, column=total_all).value}")





def test_t12_template_fill():
    from app.schedule.timesheet_export import build_t12_workbook, fill_template

    # Сгенерированная форма используется как шаблон: структура определяется
    # по заголовкам (колонка «Фамилия», строка с номерами дней, колонки итогов).
    src = FakeDB(
        people=[(7, "Иванов", "Иван", "Иванович")],
        shifts={(7, "2026-11-15"): "Я", (7, "2026-11-16"): "Я", (7, "2026-11-17"): "В"},
        crews={7: "К2"},
    )
    wb = build_t12_workbook(src, 2026, 11)
    template_path = os.path.join(tempfile.mkdtemp(), "tpl.xlsx")
    wb.save(template_path)

    dst = FakeDB(
        people=[(9, "Петров", "Пётр", "Петрович")],
        shifts={(9, "2026-11-01"): "Я", (9, "2026-11-30"): "Я"},
        crews={},
    )
    filled = fill_template(dst, 2026, 11, template_path)
    ws = filled["Табель Т-12 Ноябрь 2026"]
    top, bot = 7, 8
    total1 = 4 + 30
    check(ws.cell(row=top, column=1).value == 1, "номер по порядку в шаблоне")
    check(ws.cell(row=bot, column=1).value is None, "№ объединён на две строки")
    check(ws.cell(row=top, column=2).value == "Петров П.П.",
          f"ФИО в шаблоне: {ws.cell(row=top, column=2).value}")
    check(ws.cell(row=bot, column=2).value is None, "ФИО объединено на две строки")
    check(merged_at(ws, top, 2) == (top, 2, bot, 2), "ФИО в шаблоне объединено")
    check(merged_at(ws, top, 4) is None, "день в шаблоне не объединён по вертикали")
    check(ws.cell(row=top, column=4).value == "8", f"1-е часы: {ws.cell(row=top, column=4).value!r}")
    check(ws.cell(row=bot, column=4).value == "Я", f"1-е код: {ws.cell(row=bot, column=4).value!r}")
    check(ws.cell(row=top, column=4 + 29).value == "8",
          f"30-е часы: {ws.cell(row=top, column=4 + 29).value!r}")
    check(ws.cell(row=bot, column=4 + 29).value == "Я",
          f"30-е код: {ws.cell(row=bot, column=4 + 29).value!r}")
    check(ws.cell(row=top, column=total1).value == 8, "итого I половина = 8")
    check(ws.cell(row=top, column=total1 + 1).value == 8, "итого II половина = 8")
    check(ws.cell(row=top, column=total1 + 2).value == 16, "всего за месяц = 16")


def test_first_half_export():
    """Табель за первую половину месяца: в программной форме 15 колонок дней,
    итог II половины = 0; в шаблоне на 31 день колонки 16+ скрываются."""
    from app.schedule.timesheet_export import build_t12_workbook, fill_template

    fake = FakeDB(
        people=[(7, "Иванов", "Иван", "Иванович")],
        shifts={(7, "2026-03-01"): "Я", (7, "2026-03-20"): "Я"},
        crews={},
    )
    wb = build_t12_workbook(fake, 2026, 3, days_limit=15)
    ws = wb["Табель Т-12 Март 2026"]
    day_first = 4
    check(ws.cell(row=5, column=day_first + 14).value == 15,
          "в шапке ровно 15 колонок дней")
    total1 = day_first + 15
    total2, total_all = total1 + 1, total1 + 2
    worked = total_all + 1
    check(ws.cell(row=7, column=day_first).value == "8", "1-е заполнено")
    check(ws.cell(row=7, column=day_first + 1).value is None, "2-е пусто")
    check(ws.cell(row=7, column=total1).value == 8, "I половина = 8")
    check(ws.cell(row=7, column=total2).value == 0, "II половина = 0")
    check(ws.cell(row=7, column=total_all).value == 8,
          f"всего = 8 (смена 20-го не входит в 1–15): {ws.cell(row=7, column=total_all).value}")
    check(ws.cell(row=7, column=worked).value == 1, "раб. дней = 1")

    # Шаблон на 31 день, табель за 1–15: дни 16+ скрываются.
    src = FakeDB(people=[(7, "Иванов", "Иван", "Иванович")],
                 shifts={(7, "2026-12-31"): "Я"}, crews={7: "К1"})
    tpl_wb = build_t12_workbook(src, 2026, 12)
    tpl_path = os.path.join(tempfile.mkdtemp(), "tpl31_first_half.xlsx")
    tpl_wb.save(tpl_path)
    from openpyxl.utils import get_column_letter
    filled = fill_template(fake, 2026, 3, tpl_path, days_limit=15)
    fws = filled["Табель Т-12 Декабрь 2026"]
    check(fws.column_dimensions[get_column_letter(day_first + 15)].hidden,
          "16-е скрыто при экспорте 1–15")
    check(not fws.column_dimensions[get_column_letter(day_first + 14)].hidden,
          "15-е видимо")


def test_fill_weekends_for_noncrew():
    """Кнопка «В в выходные» (по умолчанию включена): «Заполнить месяц» ставит
    «В» (выходной) в субботы/воскресенья/праздники сотрудникам вне караулов,
    караулы и будни не трогает; при выключенной настройке выходные пустые.
    «Заполнить 1–15» отмечает «В» только в первой половине месяца."""
    from app.schedule.schedule_page import ShiftSchedulePage

    get_app()
    # --- «В в выходные» включено (по умолчанию) ---
    db_path = os.path.join(tempfile.mkdtemp(), "weekend_fill.db")
    db = DatabaseManager(db_path)
    pid_office = db.add_person("Офисов", "Олег")   # вне караулов
    pid_crew = db.add_person("Караулов", "Кирилл")  # К1
    db.save_crews_bulk({pid_crew: "К1"})
    db.set_holidays(["03-09"])   # понедельник 9 марта 2026 — праздник
    page = ShiftSchedulePage(None, db_path=db_path)
    page.first_crew_date_edit.setDate(QDate(2026, 3, 15))
    page._set_period(3, 2026)
    check(page._get_weekend_fill_enabled(), "по умолчанию «В в выходные» включено")

    page.fill_month()
    shifts = page.db.get_shifts_for_month(2026, 3)
    # Март 2026: 01.03 — вс, 07.03 — сб, 08.03 — вс, 09.03 — праздник (пн),
    # 14.03 — сб, 15.03 — вс — у офисного сотрудника «В».
    for d in (1, 7, 8, 9, 14, 15):
        check(shifts.get((pid_office, f"2026-03-{d:02d}")) == "В",
              f"офис {d}-е — выходной «В»")
    for d in (2, 3, 4, 5, 6):
        check(shifts.get((pid_office, f"2026-03-{d:02d}")) == "Я",
              f"офис {d}-е — рабочий «Я»")
    # Караульный (К1): «В» ставится в дни между сменами; день сдачи смены
    # (после дежурства) «В» не отмечается; ротация не меняется.
    # Смены К1 (якорь 15.03): 03, 07, 11, 15, 19, 23, 27, 31; сдача: 04, 08, 12…
    check(shifts.get((pid_crew, "2026-03-01")) == "В",
          "караульный в воскресенье без смены — «В»")
    check(shifts.get((pid_crew, "2026-03-09")) == "В",
          "караульный в праздник без смены — «В»")
    check(shifts.get((pid_crew, "2026-03-08")) is None,
          "день сдачи смены (после 07.03) «В» не отмечается")
    check(shifts.get((pid_crew, "2026-03-07")) == "Я",
          "К1 дежурит 07.03 — «Я», а не «В»")
    check(shifts.get((pid_crew, "2026-03-15")) == "Я",
          "К1 дежурит 15.03 — «Я», а не «В»")
    # Раб. дней и часы не меняются: «В» — не рабочий код.
    check(shifts.get((pid_office, "2026-03-02")) == "Я", "будни вне караулов — Я")

    # Экспорт Т-12: «В» попадает в нижнюю строку (коды), часы пустые,
    # «Раб. дней» и «Всего часов» не учитывают «В».
    from app.schedule.timesheet_export import build_t12_workbook
    ws = build_t12_workbook(page.db, 2026, 3)["Табель Т-12 Март 2026"]
    top, bot = 7, 8   # офисный сотрудник — первым (вне караулов)
    day_first = 4
    check(ws.cell(row=bot, column=day_first).value == "В",
          "1-е (вс) в экспорте — «В»")
    check(ws.cell(row=top, column=day_first).value is None,
          "часы выходного в экспорте пустые")
    check(ws.cell(row=bot, column=day_first + 8).value == "В",
          "9-е (праздник) в экспорте — «В»")
    check(ws.cell(row=bot, column=day_first + 1).value == "Я",
          "2-е (пн) в экспорте — «Я»")
    all_col = day_first + 33       # «Всего за месяц (часов)»
    worked_col = all_col + 1       # «Раб. дней»
    absence_col = worked_col + 4   # «Неявки (дней)»
    check(ws.cell(row=top, column=worked_col).value == 21,
          f"март: 21 раб. день без «В»: {ws.cell(row=top, column=worked_col).value}")
    check(ws.cell(row=top, column=all_col).value == 168,
          f"21 × 8 ч = 168: {ws.cell(row=top, column=all_col).value}")
    check(ws.cell(row=top, column=absence_col).value == 0,
          "«В» не считается неявкой")


    # --- Выключенная настройка: выходные снова пустые ---
    db_off = os.path.join(tempfile.mkdtemp(), "weekend_fill_off.db")
    db2 = DatabaseManager(db_off)
    pid2 = db2.add_person("Офисов", "Олег")
    db2.set_holidays(["03-09"])
    page2 = ShiftSchedulePage(None, db_path=db_off)
    page2._set_period(3, 2026)
    page2.btn_weekend_fill.setChecked(False)
    check(not page2._get_weekend_fill_enabled(), "настройка «В в выходные» сохранена")
    page2.fill_month()
    shifts2 = page2.db.get_shifts_for_month(2026, 3)
    check(shifts2.get((pid2, "2026-03-01")) is None,
          "при выключенной настройке выходные пустые")
    check(shifts2.get((pid2, "2026-03-09")) is None,
          "при выключенной настройке праздник пустой")
    check(shifts2.get((pid2, "2026-03-02")) == "Я",
          "будни заполняются как раньше")




def test_manual_holiday_override_workday():
    """Ручной праздник делает выходным даже рабочий по производственному
    календарю день: «Заполнить месяц» ставит «В», норма и «Раб. дней»
    уменьшаются (10 марта 2026 — вторник, обычный рабочий день)."""
    from app.schedule.schedule_page import ShiftSchedulePage
    from app.schedule.timesheet_export import build_t12_workbook

    get_app()
    db_path = os.path.join(tempfile.mkdtemp(), "manual_holiday.db")
    db = DatabaseManager(db_path)
    pid = db.add_person("Офисов", "Олег")
    db.set_holidays(["03-10"])
    page = ShiftSchedulePage(None, db_path=db_path)
    page._set_period(3, 2026)
    page.fill_month()
    shifts = page.db.get_shifts_for_month(2026, 3)
    check(shifts.get((pid, "2026-03-10")) == "В",
          "ручной праздник в рабочий день календаря — «В»")
    check(shifts.get((pid, "2026-03-11")) == "Я",
          "соседний рабочий день не тронут")

    ws = build_t12_workbook(page.db, 2026, 3)["Табель Т-12 Март 2026"]
    top, bot, day_first = 7, 8, 4
    check(ws.cell(row=bot, column=day_first + 9).value == "В",
          "10-е в экспорте — «В»")
    all_col = day_first + 33
    worked_col = all_col + 1
    check(ws.cell(row=top, column=worked_col).value == 20,
          f"март с ручным праздником: 20 раб. дней, "
          f"получено {ws.cell(row=top, column=worked_col).value}")
    check(ws.cell(row=top, column=all_col).value == 160,
          f"20 × 8 ч = 160, получено {ws.cell(row=top, column=all_col).value}")


def test_short_day_hours_noncrew():
    """30.04.2026 — сокращённый предпраздничный день: у сотрудника вне
    караулов 7 ч вместо 8; часы дня и итоги сходятся."""
    from app.schedule.timesheet_export import build_t12_workbook

    fake = FakeDB(
        people=[(1, "Сидоров", "Сидор", "Сидорович")],
        shifts={(1, "2026-04-30"): "Я"},
        crews={},
    )
    wb = build_t12_workbook(fake, 2026, 4)
    ws = wb["Табель Т-12 Апрель 2026"]
    top, bot = 7, 8
    day_first = 4
    check(ws.cell(row=top, column=day_first + 29).value == "7",
          f"30-е часы (сокращённый день): "
          f"{ws.cell(row=top, column=day_first + 29).value!r}")
    check(ws.cell(row=bot, column=day_first + 29).value == "Я",
          "30-е код — Я")
    total1 = day_first + 30
    total2, total_all = total1 + 1, total1 + 2
    worked = total_all + 1
    check(ws.cell(row=top, column=total1).value == 0, "I половина = 0")
    check(ws.cell(row=top, column=total2).value == 7, "II половина = 7")
    check(ws.cell(row=top, column=total_all).value == 7, "всего = 7")
    check(ws.cell(row=top, column=worked).value == 1, "раб. дней = 1")


def test_short_day_fill_april():
    """«Заполнить месяц» апреля 2026: 30.04 — сокращённый день, часы за него 7,
    итог 21 × 8 + 7 = 175 при 22 рабочих днях; ручная правка пересчитывает часы."""
    from app.schedule.schedule_page import ShiftSchedulePage

    get_app()
    db_path = os.path.join(tempfile.mkdtemp(), "short_day_fill.db")
    db = DatabaseManager(db_path)
    pid = db.add_person("Офисов", "Олег")
    page = ShiftSchedulePage(None, db_path=db_path)
    page._set_period(4, 2026)
    page.fill_month()
    shifts = page.db.get_shifts_for_month(2026, 4)
    check(shifts.get((pid, "2026-04-30")) == "Я", "30.04 — рабочий (сокращённый) день")
    wd_col = page.table.columnCount() - 4
    hrs_col = page.table.columnCount() - 3
    check(page.table.item(0, wd_col).text() == "22",
          f"раб. дней апреля = 22: {page.table.item(0, wd_col).text()}")
    check(page.table.item(0, hrs_col).text() == "175",
          f"часы апреля = 21×8 + 7 = 175: {page.table.item(0, hrs_col).text()}")

    # Ручная правка: убираем смену 30.04 (колонка дня = d + 1 = 31) —
    # часы пересчитываются на 21 × 8 = 168.
    page.table.item(0, 31).setText("")
    page._recount_row(0)
    check(page.table.item(0, wd_col).text() == "21", "после правки раб. дней = 21")
    check(page.table.item(0, hrs_col).text() == "168", "после правки часы = 168")



def test_noncrew_hours_by_week_norm():
    """Часы внекараульных зависят от недельной нормы должности:
    36 ч/нед — 7,2 ч за рабочий день; 40 ч/нед — 8 ч."""
    from app.schedule.timesheet_export import build_t12_workbook

    fake = FakeDB(
        people=[(1, "Сидоров", "Сидор", "Сидорович")],
        shifts={(1, "2026-11-02"): "Я"},
        crews={},
        positions={1: "Начальник караула"},
        norms={"Начальник караула": 36},
    )
    wb = build_t12_workbook(fake, 2026, 11)
    ws = wb["Табель Т-12 Ноябрь 2026"]
    day_first, top = 4, 7
    total_all = day_first + 30 + 2
    check(ws.cell(row=top, column=day_first + 1).value == "7.2",
          f"02.11 (36 ч/нед) часы: {ws.cell(row=top, column=day_first + 1).value!r}")
    check(ws.cell(row=top, column=total_all).value == 7.2,
          f"всего = 7,2: {ws.cell(row=top, column=total_all).value}")

    # 40 ч/нед — по-прежнему 8 ч за рабочий день.
    fake40 = FakeDB(
        people=[(1, "Сидоров", "Сидор", "Сидорович")],
        shifts={(1, "2026-11-02"): "Я"},
        crews={},
        positions={1: "Водитель"},
        norms={"Водитель": 40},
    )
    wb40 = build_t12_workbook(fake40, 2026, 11)
    ws40 = wb40["Табель Т-12 Ноябрь 2026"]
    check(ws40.cell(row=7, column=day_first + 1).value == "8",
          f"02.11 (40 ч/нед) часы: {ws40.cell(row=7, column=day_first + 1).value!r}")


def test_shift_hours_override():
    """Введённые вручную часы за день (выход в свой выходной): заменяют норму
    дня, учитываются в табеле и сохраняются при смене кода."""
    from app.schedule.timesheet_export import build_t12_workbook

    db = DatabaseManager(os.path.join(tempfile.mkdtemp(), "hours_ovr.db"))
    pid = db.add_person("Офисов", "Олег")
    db.set_shift(pid, "2026-03-01", "Я", hours=6)
    check(db.get_shift_hours(2026, 3) == {(pid, "2026-03-01"): 6.0},
          "часы сохранены в БД")

    wb = build_t12_workbook(db, 2026, 3)
    ws = wb["Табель Т-12 Март 2026"]
    day_first, top = 4, 7
    total_all = day_first + 33
    check(ws.cell(row=top, column=day_first).value == "6",
          f"01.03 часы из ввода: {ws.cell(row=top, column=day_first).value!r}")
    check(ws.cell(row=top + 1, column=day_first).value == "Я",
          f"01.03 код (нижняя ячейка) = «Я»: {ws.cell(row=top + 1, column=day_first).value!r}")
    check(ws.cell(row=top, column=total_all).value == 6,
          f"всего = 6: {ws.cell(row=top, column=total_all).value}")
    check(ws.cell(row=top, column=day_first + 36).value == 0,
          "01.03 — обычное воскресенье: в «выходные и праздничные дни» не входит")

    # Смена кода не стирает часы; явная очистка — стирает.
    db.set_shift(pid, "2026-03-01", "РВ")
    check(db.get_shift_hours(2026, 3).get((pid, "2026-03-01")) == 6.0,
          "часы сохраняются при смене кода")
    db.clear_shift_hours(pid, "2026-03-01")
    check(db.get_shift_hours(2026, 3) == {}, "явная очистка часов")


def test_ov_crew_subtracted():
    """ОВ (доп. выходные, оплачиваемые) у караульного: в табеле «16/2»+«8/6»
    с кодом ОВ, но из отработанных часов вычитается 24 ч за каждый ОВ."""
    from app.schedule.timesheet_export import build_t12_workbook

    fake = FakeDB(
        people=[(1, "Караулов", "Иван", "Иванович")],
        shifts={(1, "2026-11-01"): "Я", (1, "2026-11-04"): "ОВ"},
        crews={1: "К1"},
    )
    wb = build_t12_workbook(fake, 2026, 11)
    ws = wb["Табель Т-12 Ноябрь 2026"]
    top, bot = 7, 8
    day_first = 4
    total_all = day_first + 32
    worked = total_all + 1
    absence = worked + 4
    check(ws.cell(row=top, column=day_first).value == "16/2", "01.11 — смена")
    check(ws.cell(row=top, column=day_first + 3).value == "16/2",
          f"04.11 ОВ часы: {ws.cell(row=top, column=day_first + 3).value!r}")
    check(ws.cell(row=bot, column=day_first + 3).value == "ОВ",
          f"04.11 ОВ код: {ws.cell(row=bot, column=day_first + 3).value!r}")
    check(ws.cell(row=top, column=day_first + 4).value == "8/6",
          f"05.11 ОВ (сдача): {ws.cell(row=top, column=day_first + 4).value!r}")
    check(ws.cell(row=bot, column=day_first + 4).value == "ОВ", "05.11 код ОВ")
    # Отработано: смена 24 ч минус ОВ 24 ч = 0; ОВ не считается неявкой.
    check(ws.cell(row=top, column=total_all).value == 0,
          f"всего = 24 − 24 = 0: {ws.cell(row=top, column=total_all).value}")
    check(ws.cell(row=top, column=worked).value == 1, "раб. дней = 1 (только Я)")
    check(ws.cell(row=top, column=absence).value == 0, "ОВ — не неявка у караульного")


def test_app_settings_fields():
    """Настройки приложения: поля «Подразделение» и «Часть» сохраняются в БД."""
    from app.dialogs import AppSettingsDialog

    get_app()
    db = DatabaseManager(os.path.join(tempfile.mkdtemp(), "appset.db"))
    dlg = AppSettingsDialog(False, db=db, modules=[])
    check(hasattr(dlg, "subdivision_edit") and hasattr(dlg, "part_edit"),
          "в настройках есть «Подразделение» и «Часть»")
    dlg.subdivision_edit.setText("12 ПСЧ")
    dlg.part_edit.setText("50 ПСЧ")
    dlg.accept()
    check(db.get_schedule_setting("subdivision") == "12 ПСЧ", "подразделение сохранено")
    check(db.get_schedule_setting("part") == "50 ПСЧ", "часть сохранена")


def test_dark_theme_checkbox_readable():
    """В тёмной теме текст QCheckBox светлый: в «Настройках приложения» →
    «Интерфейс» читаются «Тёмная тема» и «Показывать кнопку …»."""
    from PyQt6.QtGui import QImage, QPainter
    from app.dialogs import AppSettingsDialog
    from app.theme import DARK_QSS, LIGHT_QSS, theme_qss

    check("QCheckBox" in DARK_QSS and "color: #f5f6fa" in DARK_QSS,
          "DARK_QSS задаёт светлый цвет текста для QCheckBox")
    check("QCheckBox" in LIGHT_QSS, "LIGHT_QSS задаёт цвет текста для QCheckBox")

    app = get_app()
    old_qss = app.styleSheet()
    try:
        app.setStyleSheet(theme_qss("dark"))
        dlg = AppSettingsDialog(False, db=None, modules=[])
        dlg.resize(540, 420)
        dlg.show()
        app.processEvents()
        img = QImage(dlg.size(), QImage.Format.Format_ARGB32)
        img.fill(0)
        painter = QPainter(img)
        dlg.render(painter)
        painter.end()
        for chk in (dlg.chk_dark_theme, dlg.chk_reload_mail_btn):
            tl = chk.mapTo(dlg, chk.rect().topLeft())
            bright = 0
            for x in range(tl.x() + 34, min(tl.x() + chk.width(), img.width())):
                for y in range(tl.y() + 2, min(tl.y() + chk.height(), img.height())):
                    c = img.pixelColor(x, y)
                    if c.red() > 150 and c.green() > 150 and c.blue() > 150:
                        bright += 1
            check(bright > 20,
                  f"текст чекбокса «{chk.text()}» читаем в тёмной теме: "
                  f"светлых пикселей {bright}")
        dlg.close()
    finally:
        app.setStyleSheet(old_qss)


def test_timesheet_filename():
    """Имя файла табеля: «{Часть} табель учета рабочего времени на 2 листа
    с 1 по {день} {Месяц} {год} года.xlsx»; первая половина — «по 15»."""
    from app.schedule.timesheet_export import timesheet_filename, PART_SETTING_KEY

    db = DatabaseManager(os.path.join(tempfile.mkdtemp(), "fname.db"))
    db.set_schedule_setting(PART_SETTING_KEY, "50 ПСЧ")
    check(timesheet_filename(db, 2026, 9)
          == "50 ПСЧ табель учета рабочего времени на 2 листа с 1 по 30 Сентября 2026 года.xlsx",
          timesheet_filename(db, 2026, 9))
    check(timesheet_filename(db, 2026, 9, first_half=True)
          == "50 ПСЧ табель учета рабочего времени на 2 листа с 1 по 15 Сентября 2026 года.xlsx",
          timesheet_filename(db, 2026, 9, first_half=True))
    check(timesheet_filename(db, 2026, 2)
          == "50 ПСЧ табель учета рабочего времени на 2 листа с 1 по 28 Февраля 2026 года.xlsx",
          timesheet_filename(db, 2026, 2))
    # Часть приоритетнее подразделения; без обеих — прежний формат.
    db.set_schedule_setting("subdivision", "12 ПСЧ")
    check(timesheet_filename(db, 2026, 9).startswith("50 ПСЧ "),
          "часть важнее подразделения в имени файла")
    db2 = DatabaseManager(os.path.join(tempfile.mkdtemp(), "fname2.db"))
    check(timesheet_filename(db2, 2026, 12) == "Табель_Т-12_2026_12.xlsx",
          timesheet_filename(db2, 2026, 12))



def test_ov_code_in_export():
    """Код ОВ/27 попадает в лист «Условные обозначения» табеля."""
    from app.schedule.timesheet_export import build_t12_workbook

    fake = FakeDB(people=[(1, "Иванов", "Иван", "Иванович")], shifts={}, crews={})
    info = build_t12_workbook(fake, 2026, 11)["Условные обозначения"]
    rows = {info.cell(row=r, column=1).value: info.cell(row=r, column=2).value
            for r in range(10, 10 + len(SHIFT_CODES))}
    check(rows.get("ОВ") == "27", f"ОВ/27 в условных обозначениях: {rows.get('ОВ')}")



def test_subdivision_in_programmatic_form():
    """Настройка «Подразделение» попадает в шапку программной формы Т-12."""
    from app.schedule.timesheet_export import build_t12_workbook

    fake = FakeDB(people=[(1, "Иванов", "Иван", "Иванович")], shifts={}, crews={},
                  settings={"subdivision": "50 ПСЧ"})
    info = build_t12_workbook(fake, 2026, 4)["Условные обозначения"]
    check(info.cell(row=5, column=1).value == "50 ПСЧ",
          f"подразделение в шапке: {info.cell(row=5, column=1).value!r}")

    fake2 = FakeDB(people=[(1, "Иванов", "Иван", "Иванович")], shifts={}, crews={})
    info2 = build_t12_workbook(fake2, 2026, 4)["Условные обозначения"]
    check(info2.cell(row=5, column=1).value
          == "(наименование структурного подразделения)",
          "без настройки — заглушка")


def test_subdivision_and_period_tags():
    """Теги {{Подразделение}} и {{Период}} заменяются в шаблоне; маска
    «Структурное подразделение: ___» заполняется значением настройки."""
    from app.schedule.timesheet_export import (
        build_t12_workbook, fill_template, period_text)

    check(period_text(date(2026, 9, 1), date(2026, 9, 30))
          == "за период с 01 по 30 Сентябрь 2026 г.",
          f"period_text: {period_text(date(2026, 9, 1), date(2026, 9, 30))!r}")

    # Шаблон: программная форма апреля (30 дней) + теги и маска в шапке.
    src = FakeDB(people=[(7, "Иванов", "Иван", "Иванович")],
                 shifts={(7, "2026-04-30"): "Я"}, crews={})
    wb = build_t12_workbook(src, 2026, 4)
    info = wb["Условные обозначения"]
    info["A5"] = "Структурное подразделение: ________________"
    ws = wb["Табель Т-12 Апрель 2026"]
    ws.cell(row=3, column=1,
            value="Период: {{Период}}; Подразделение: {{Подразделение}}")
    template_path = os.path.join(tempfile.mkdtemp(), "tpl_tags.xlsx")
    wb.save(template_path)

    dst = FakeDB(people=[(9, "Петров", "Пётр", "Петрович")],
                 shifts={(9, "2026-04-30"): "Я"}, crews={},
                 settings={"subdivision": "50 ПСЧ"})
    filled = fill_template(dst, 2026, 4, template_path)
    fws = filled["Табель Т-12 Апрель 2026"]
    tag_row = fws.cell(row=3, column=1).value
    check("за период с 01 по 30 Апрель 2026 г." in tag_row,
          f"тег {{Период}} в шаблоне: {tag_row!r}")
    check("Подразделение: 50 ПСЧ" in tag_row,
          f"тег {{Подразделение}} в шаблоне: {tag_row!r}")
    finfo = filled["Условные обозначения"]
    check(finfo.cell(row=5, column=1).value == "Структурное подразделение: 50 ПСЧ",
          f"маска подразделения: {finfo.cell(row=5, column=1).value!r}")


def test_template_hides_missing_days():
    """Шаблон на 31 день, месяц — 30 дней: колонка 31-го числа скрывается."""
    from app.schedule.timesheet_export import build_t12_workbook, fill_template
    from openpyxl.utils import get_column_letter

    src = FakeDB(people=[(7, "Иванов", "Иван", "Иванович")],
                 shifts={(7, "2026-12-31"): "Я"}, crews={7: "К1"})
    wb = build_t12_workbook(src, 2026, 12)   # шаблон на 31 день
    template_path = os.path.join(tempfile.mkdtemp(), "tpl31.xlsx")
    wb.save(template_path)

    dst = FakeDB(people=[(9, "Петров", "Пётр", "Петрович")],
                 shifts={(9, "2026-04-29"): "Я"}, crews={})
    filled = fill_template(dst, 2026, 4, template_path)
    ws = filled["Табель Т-12 Декабрь 2026"]   # лист назван по шаблону
    col29, col31 = 4 + 28, 4 + 30
    check(ws.cell(row=7, column=col29).value == "8",
          f"29-е заполнено: {ws.cell(row=7, column=col29).value!r}")
    check(ws.cell(row=7, column=col31).value is None, "31-е очищено")
    check(ws.column_dimensions[get_column_letter(col31)].hidden,
          "31-е скрыто в 30-дневном месяце")
    check(not ws.column_dimensions[get_column_letter(col29)].hidden,
          "29-е не скрыто")



def test_template_hides_merged_day_columns():
    """Форма как 50 ПСЧ: ячейка дня объединена на 4 колонки. В месяце короче
    31 дня скрываются ВСЕ колонки неиспользуемых дней (а не только первая),
    иначе остаются пустые столбцы."""
    from openpyxl import Workbook
    from openpyxl.utils import get_column_letter
    from app.schedule.timesheet_export import fill_template

    span = 4
    day_first = 4
    wb = Workbook()
    ws = wb.active
    ws.title = "Табель"
    ws.cell(row=11, column=2, value="Фамилия, инициалы")
    ws.cell(row=11, column=3, value="Должность")
    for d in range(1, 32):
        col = day_first + (d - 1) * span
        ws.cell(row=12, column=col, value=d)
        ws.merge_cells(start_row=12, start_column=col,
                       end_row=12, end_column=col + span - 1)
    ws.cell(row=16, column=2, value="Иванов И.И.")
    ws.merge_cells(start_row=16, start_column=2, end_row=17, end_column=2)
    tpl_path = os.path.join(tempfile.mkdtemp(), "tpl_span.xlsx")
    wb.save(tpl_path)

    dst = FakeDB(people=[(9, "Петров", "Пётр", "Петрович")],
                 shifts={(9, "2026-02-27"): "Я"}, crews={})
    filled = fill_template(dst, 2026, 2, tpl_path)   # февраль — 28 дней
    fws = filled["Табель"]
    hidden = {k for k, dim in fws.column_dimensions.items() if dim.hidden}
    for d in (29, 30, 31):
        c0 = day_first + (d - 1) * span
        for c in range(c0, c0 + span):
            letter = get_column_letter(c)
            check(letter in hidden,
                  f"день {d}: колонка {letter} скрыта (скрыты: {sorted(hidden)})")
    for d in (1, 27, 28):
        c0 = day_first + (d - 1) * span
        check(get_column_letter(c0) not in hidden, f"день {d} не скрыт")
    # 27-е (рабочая пятница) заполнено, 28-е (суббота) — выходной без часов.
    c27 = day_first + 26 * span
    check(fws.cell(row=16, column=c27).value == "8",
          f"27.02 часы: {fws.cell(row=16, column=c27).value!r}")
    check(fws.cell(row=17, column=c27).value == "Я",
          f"27.02 код: {fws.cell(row=17, column=c27).value!r}")


def test_t12_template_day_capacity():
    """Ёмкость шаблона = числу подряд идущих дней 1..N. Если месяц длиннее
    шаблона (например, 31 день декабря в шаблоне на 30 дней), в шаблон данные
    не помещаются — табель строится программной формой с числом колонок дней,
    совпадающим с месяцем."""
    from app.schedule.timesheet_export import (
        build_t12_workbook, fill_template, template_day_capacity, template_fits)

    src = FakeDB(people=[(7, "Иванов", "Иван", "Иванович")], shifts={}, crews={})
    wb = build_t12_workbook(src, 2026, 11)  # ноябрь — 30 дней
    template_path = os.path.join(tempfile.mkdtemp(), "tpl30.xlsx")
    wb.save(template_path)

    check(template_day_capacity(template_path) == 30, "ёмкость ноябрьского шаблона = 30")
    check(template_fits(template_path, 30), "30 дней в шаблоне на 30 помещаются")
    check(not template_fits(template_path, 31), "31 день в шаблоне на 30 не помещается")

    dst = FakeDB(people=[(9, "Петров", "Пётр", "Петрович")],
                 shifts={(9, "2026-12-01"): "Я"}, crews={})
    try:
        fill_template(dst, 2026, 12, template_path)
        raise AssertionError("fill_template не упал: 31 день в шаблоне на 30")
    except ValueError:
        pass

    # Программная форма декабря содержит ровно 31 день месяца.
    wb12 = build_t12_workbook(dst, 2026, 12)
    ws = wb12["Табель Т-12 Декабрь 2026"]
    check(ws.cell(row=5, column=4 + 29).value == 30, "30-е в шапке")
    check(ws.cell(row=5, column=4 + 30).value == 31, "в программной форме 31 день")


def test_t12_template_month_shorter_than_template():
    """Месяц короче шаблона (февраль — 28 дней в шаблоне на 31): лишние
    колонки дней после последнего дня месяца очищаются — в табеле остаётся
    ровно столько дней, сколько в месяце."""
    from app.schedule.timesheet_export import build_t12_workbook, fill_template

    src = FakeDB(people=[(7, "Иванов", "Иван", "Иванович")],
                 shifts={(7, "2026-12-31"): "Я"}, crews={7: "К1"})
    wb = build_t12_workbook(src, 2026, 12)  # шаблон на 31 день
    template_path = os.path.join(tempfile.mkdtemp(), "tpl31.xlsx")
    wb.save(template_path)

    dst = FakeDB(people=[(9, "Петров", "Пётр", "Петрович")],
                 shifts={(9, "2026-02-28"): "Я"}, crews={})
    filled = fill_template(dst, 2026, 2, template_path)
    ws = filled["Табель Т-12 Декабрь 2026"]  # лист назван по шаблону
    top, bot = 7, 8
    check(ws.cell(row=top, column=4 + 27).value == "8",
          f"28-е часы: {ws.cell(row=top, column=4 + 27).value!r}")
    check(ws.cell(row=bot, column=4 + 27).value == "Я",
          f"28-е код: {ws.cell(row=bot, column=4 + 27).value!r}")
    for d in (29, 30, 31):
        check(ws.cell(row=top, column=4 + d - 1).value is None, f"{d}-е часы пусты")
        check(ws.cell(row=bot, column=4 + d - 1).value is None, f"{d}-е код пуст")


def test_paid_absence_hours_in_export():
    """К, Б, ОТ — оплачиваемые нерабочие дни: в табеле часы по норме дня
    (40 ч/нед — 8, 36 ч/нед — 7,2), в «Раб. дней» не входят, в неявки — входят."""
    from app.schedule.timesheet_export import build_t12_workbook

    fake = FakeDB(
        people=[(1, "Сидоров", "Сидор", "Сидорович"),
                (2, "Петров", "Пётр", "Петрович")],
        shifts={(1, "2026-11-02"): "Б", (1, "2026-11-03"): "К",
                (2, "2026-11-02"): "ОТ", (2, "2026-11-03"): "Б"},
        crews={},
        positions={1: "Водитель", 2: "Диспетчер"},
        norms={"Водитель": 40, "Диспетчер": 36},
    )
    wb = build_t12_workbook(fake, 2026, 11)
    ws = wb["Табель Т-12 Ноябрь 2026"]
    day_first = 4
    total1 = day_first + 30
    total_all = total1 + 2
    worked, night = total_all + 1, total_all + 2
    weekend, overtime = night + 1, night + 2
    absence = overtime + 1
    check(ws.cell(row=7, column=total_all).value == 16,
          f"40 ч/нед: Б+К = 8+8 = 16, получено {ws.cell(row=7, column=total_all).value}")
    check(ws.cell(row=7, column=worked).value == 0, "Б и К не входят в «Раб. дней»")
    check(ws.cell(row=7, column=absence).value == 2, "Б и К — неявки")
    check(ws.cell(row=9, column=total_all).value == 14.4,
          f"36 ч/нед: ОТ+Б = 7,2+7,2 = 14,4, получено {ws.cell(row=9, column=total_all).value}")
    check(ws.cell(row=9, column=worked).value == 0, "ОТ и Б не входят в «Раб. дней»")
    check(ws.cell(row=9, column=absence).value == 2, "ОТ и Б — неявки")
    # Дни: часы сверху, код снизу.
    check(ws.cell(row=7, column=day_first + 1).value == "8",
          f"02-е часы (Б, 40 ч/нед): {ws.cell(row=7, column=5).value!r}")
    check(ws.cell(row=8, column=day_first + 1).value == "Б",
          f"02-е код: {ws.cell(row=8, column=5).value!r}")
    check(ws.cell(row=7, column=day_first + 2).value == "8",
          f"03-е часы (К, 40 ч/нед): {ws.cell(row=7, column=6).value!r}")
    check(ws.cell(row=8, column=day_first + 2).value == "К",
          f"03-е код: {ws.cell(row=8, column=6).value!r}")
    check(ws.cell(row=9, column=day_first + 2).value == "7.2",
          f"03-е часы (Б, 36 ч/нед): {ws.cell(row=9, column=6).value!r}")


def test_vacations_autofill_in_export():
    """Дни отпуска автоматически заполняются «ОТ» в пустых днях месяца
    (8 ч по норме дня, в «Раб. дней» не входят); проставленные смены не трогаются.
    В выходные и нерабочие праздничные дни (04.11.2026 — День народного
    единства) код «ОТ» ставится, а часы не начисляются и в итоги не входят."""
    from app.schedule.timesheet_export import build_t12_workbook

    fake = FakeDB(
        people=[(1, "Сидоров", "Сидор", "Сидорович")],
        shifts={(1, "2026-11-02"): "Я"},
        crews={},
        positions={1: "Водитель"},
        norms={"Водитель": 40},
        vacations=[(1, 1, "2026-11-03", "2026-11-06")],
    )
    wb = build_t12_workbook(fake, 2026, 11)
    ws = wb["Табель Т-12 Ноябрь 2026"]
    top, bot = 7, 8
    day_first = 4
    check(ws.cell(row=top, column=day_first + 1).value == "8", "02-е — смена Я")
    check(ws.cell(row=bot, column=day_first + 1).value == "Я", "02-е код Я")
    for d in (3, 4, 5, 6):
        check(ws.cell(row=bot, column=day_first + d - 1).value == "ОТ",
              f"{d}-е код ОТ, получено {ws.cell(row=bot, column=day_first + d - 1).value!r}")
    for d in (3, 5, 6):
        check(ws.cell(row=top, column=day_first + d - 1).value == "8",
              f"{d}-е часы по норме 8 ч: {ws.cell(row=top, column=day_first + d - 1).value!r}")
    check(ws.cell(row=top, column=day_first + 3).value is None,
          f"04.11 — праздник: код ОТ без часов, получено "
          f"{ws.cell(row=top, column=day_first + 3).value!r}")
    check(ws.cell(row=bot, column=day_first + 6).value is None,
          "07-е — после отпуска пусто")
    total1 = day_first + 30
    total_all = total1 + 2
    check(ws.cell(row=top, column=total_all).value == 32,
          f"итого = 8 (Я) + 3×8 (ОТ, без 04.11) = 32, получено "
          f"{ws.cell(row=top, column=total_all).value}")
    check(ws.cell(row=top, column=total_all + 1).value == 1,
          f"«Раб. дней» = 1 (только Я), получено {ws.cell(row=top, column=total_all + 1).value}")


def test_vacation_weekend_and_holiday_no_hours():
    """Отпуск 02–08.11.2026 (пн–вс, внутри 04.11 — праздник): код «ОТ» ставится
    каждый день, а часы — только за рабочие дни (02, 03, 05, 06); выходные
    (07, 08) и праздник (04) — без часов и в итоги не входят. То же правило —
    в «Графике смен» (колонка «Часы» строки)."""
    from app.schedule.timesheet_export import build_t12_workbook

    fake = FakeDB(
        people=[(1, "Сидоров", "Сидор", "Сидорович")],
        shifts={},
        crews={},
        positions={1: "Водитель"},
        norms={"Водитель": 40},
        vacations=[(1, 1, "2026-11-02", "2026-11-08")],
    )
    wb = build_t12_workbook(fake, 2026, 11)
    ws = wb["Табель Т-12 Ноябрь 2026"]
    top, bot, day_first = 7, 8, 4
    for d in range(2, 9):
        check(ws.cell(row=bot, column=day_first + d - 1).value == "ОТ",
              f"{d}-е код ОТ: {ws.cell(row=bot, column=day_first + d - 1).value!r}")
    for d in (2, 3, 5, 6):
        check(ws.cell(row=top, column=day_first + d - 1).value == "8",
              f"{d}-е — рабочий день отпуска, 8 ч: "
              f"{ws.cell(row=top, column=day_first + d - 1).value!r}")
    for d in (4, 7, 8):
        check(ws.cell(row=top, column=day_first + d - 1).value is None,
              f"{d}-е — праздник/выходной, часов нет: "
              f"{ws.cell(row=top, column=day_first + d - 1).value!r}")
    total1 = day_first + 30
    total_all = total1 + 2
    worked = total_all + 1
    absence = worked + 4
    check(ws.cell(row=top, column=total_all).value == 32,
          f"итого = 4×8 = 32 (без 04, 07, 08): {ws.cell(row=top, column=total_all).value}")
    check(ws.cell(row=top, column=worked).value == 0, "отпуск не входит в «Раб. дней»")
    check(ws.cell(row=top, column=absence).value == 7, "все 7 дней отпуска — неявки")

    # «График смен»: та же арифметика в колонке «Часы» строки.
    from app.schedule.schedule_page import ShiftSchedulePage

    get_app()
    db_path = os.path.join(tempfile.mkdtemp(), "vac_weekend.db")
    db = DatabaseManager(db_path)
    pid = db.add_person("Офисов", "Олег")
    db.add_vacation(pid, "2026-11-02", "2026-11-08", "Основной", "", main_days=7)
    page = ShiftSchedulePage(None, db_path=db_path)
    page._set_period(11, 2026)
    for d in range(2, 9):
        it = page.table.item(0, d + 1)
        check(it is not None and it.text() == "ОТ",
              f"{d}.11 в сетке ОТ, получено {None if it is None else it.text()!r}")
    wd_col = page.table.columnCount() - 4
    hrs_col = page.table.columnCount() - 3
    check(page.table.item(0, wd_col).text() == "0", "отпуск не «Раб. дней»")
    check(page.table.item(0, hrs_col).text() == "32",
          f"часы строки = 4 × 8 = 32 (выходные и праздник без часов): "
          f"{page.table.item(0, hrs_col).text()}")
    # Заголовок помечает выходные и праздничные числа (жёлтый фон рисует сам
    # заголовок: QSS QHeaderView::section перекрывает стили ячеек).
    header = page.table.horizontalHeader()
    marks = header.marks()
    for d in (1, 4, 7, 8):
        check(marks.get(d + 1) == "weekend",
              f"{d}.11 — метка «выходной» в заголовке: {marks.get(d + 1)!r}")
    check(3 not in marks, f"2.11 (рабочий) без метки: {marks.get(3)!r}")
    page.close()


def test_schedule_header_weekend_highlight():
    """В шапке «Графика смен» числа выходных и праздников реально видны:
    жёлтый фон и жирный красный текст. QSS QHeaderView::section перекрывает
    setBackground() у ячеек заголовка, поэтому секции рисует ScheduleHeaderView."""
    from PyQt6.QtGui import QImage, QPainter
    from app.schedule.schedule_page import ScheduleHeaderView, ShiftSchedulePage
    from app.theme import theme_qss

    app = get_app()
    old_qss = app.styleSheet()
    try:
        app.setStyleSheet(theme_qss("dark"))
        page = ShiftSchedulePage(None, db_path=os.path.join(tempfile.mkdtemp(), "hdr.db"))
        page._set_period(11, 2026)     # 1 вс, 4 праздник, 7 сб, 8 вс
        page.resize(1600, 600)
        page.show()
        app.processEvents()
        header = page.table.horizontalHeader()
        check(isinstance(header, ScheduleHeaderView),
              f"заголовок — ScheduleHeaderView: {type(header).__name__}")
        img = QImage(header.size(), QImage.Format.Format_ARGB32)
        img.fill(0)
        painter = QPainter(img)
        header.render(painter)
        painter.end()

        def yellow_px(day):
            col = day + 1
            x0 = header.sectionViewportPosition(col)
            w = header.sectionSize(col)
            n = 0
            for x in range(x0, min(x0 + w, img.width())):
                for y in range(img.height()):
                    c = img.pixelColor(x, y)
                    if c.red() > 200 and c.green() > 180 and c.blue() < 190:
                        n += 1
            return n

        for d in (1, 4, 7, 8):
            check(yellow_px(d) > 50,
                  f"{d}.11 — жёлтый фон числа в шапке: пикселей {yellow_px(d)}")
        for d in (2, 3, 5, 6):
            check(yellow_px(d) == 0,
                  f"{d}.11 (рабочий) — без жёлтого фона: пикселей {yellow_px(d)}")
        page.close()
    finally:
        app.setStyleSheet(old_qss)


def test_weekend_fill_in_timesheet():
    """Выходные и нерабочие праздничные дни месяца заливаются жёлтым: число
    в шапке и ячейки дня у сотрудников (часы и код) — и в программной форме,
    и в режиме шаблона. Ноябрь 2026: 01 (вс), 04 (праздник), 07 (сб), 08 (вс)."""
    from app.schedule.timesheet_export import build_t12_workbook, fill_template

    def yellow(cell):
        fill = cell.fill
        return (fill is not None and fill.fill_type == "solid"
                and str(fill.start_color.rgb)[-6:].upper() == "FFFF00")

    fake = FakeDB(
        people=[(1, "Сидоров", "Сидор", "Сидорович")],
        shifts={(1, "2026-11-02"): "Я"},
        crews={},
        positions={1: "Водитель"},
        norms={"Водитель": 40},
    )
    wb = build_t12_workbook(fake, 2026, 11)
    ws = wb["Табель Т-12 Ноябрь 2026"]
    day_first, top, bot = 4, 7, 8
    for d in (1, 4, 7, 8):
        col = day_first + d - 1
        check(yellow(ws.cell(row=5, column=col)),
              f"{d}-е число в шапке — жёлтым: "
              f"{ws.cell(row=5, column=col).fill.start_color.rgb!r}")
        check(yellow(ws.cell(row=top, column=col)),
              f"{d}-е часы сотрудника — жёлтым")
        check(yellow(ws.cell(row=bot, column=col)),
              f"{d}-е код сотрудника — жёлтым")
    for d in (2, 3, 5, 6):
        col = day_first + d - 1
        check(not yellow(ws.cell(row=5, column=col)),
              f"{d}-е — рабочий день, без жёлтой заливки в шапке")
        check(not yellow(ws.cell(row=top, column=col)),
              f"{d}-е — рабочий день, ячейка без жёлтой заливки")

    # Режим шаблона: заливка сохраняется и после заполнения шаблона.
    tpl_path = os.path.join(tempfile.mkdtemp(), "tpl_fill.xlsx")
    wb.save(tpl_path)
    filled = fill_template(fake, 2026, 11, tpl_path)
    fws = filled["Табель Т-12 Ноябрь 2026"]
    for d in (1, 4, 7, 8):
        col = day_first + d - 1
        check(yellow(fws.cell(row=5, column=col)),
              f"шаблон: {d}-е число в шапке — жёлтым")
        check(yellow(fws.cell(row=top, column=col)),
              f"шаблон: {d}-е часы — жёлтым")
        check(yellow(fws.cell(row=bot, column=col)),
              f"шаблон: {d}-е код — жёлтым")
    check(not yellow(fws.cell(row=top, column=day_first + 1)),
          "шаблон: 02-е (рабочий день) без жёлтой заливки")


def test_vacations_autofill_in_schedule_grid():
    """Дни отпуска в «Графике смен» автоматически показываются «ОТ», не
    перезаписываются «Заполнить месяц» и считаются по норме дня в часах."""
    from app.schedule.schedule_page import ShiftSchedulePage

    get_app()
    db_path = os.path.join(tempfile.mkdtemp(), "vac_sched.db")
    db = DatabaseManager(db_path)
    pid = db.add_person("Офисов", "Олег")
    db.add_vacation(pid, "2026-04-13", "2026-04-17", "Основной", "", main_days=5)
    page = ShiftSchedulePage(None, db_path=db_path)
    page._set_period(4, 2026)
    # Отпуск 13–17 апреля показан «ОТ» в сетке.
    for d in (13, 14, 15, 16, 17):
        it = page.table.item(0, d + 1)
        check(it is not None and it.text() == "ОТ",
              f"{d}.04 в сетке ОТ, получено {None if it is None else it.text()!r}")
    # Часы строки: 5 дней ОТ × 8 ч = 40 (в «Раб. дней» не входят).
    wd_col = page.table.columnCount() - 4
    hrs_col = page.table.columnCount() - 3
    check(page.table.item(0, wd_col).text() == "0", "отпуск не «Раб. дней»")
    check(page.table.item(0, hrs_col).text() == "40",
          f"часы строки = 5 × 8 = 40: {page.table.item(0, hrs_col).text()}")
    # «Заполнить месяц» не ставит смены в дни отпуска.
    page.fill_month()
    shifts = page.db.get_shifts_for_month(2026, 4)
    for d in (13, 14, 15, 16, 17):
        check((pid, f"2026-04-{d:02d}") not in shifts,
              f"{d}.04 не перезаписан сменой: {shifts.get((pid, f'2026-04-{d:02d}'))}")
    check(shifts.get((pid, "2026-04-10")) == "Я", "10.04 — рабочий день заполнен")
    page.close()


def test_crew_paid_absence_hours_in_export():
    """У караульного «К» и «Б» считаются в «Всего часов» по норме дня
    должности (5.4.0): день вне смены — код «К»/«Б» с часами нормы, в
    «Раб. дней» не входят, в «Неявки» — входят. Код показывается и в день
    сдачи смены: «15.2» = 8 ч сдачи + 7,2 ч нормы, код «К»/«Б» вместо
    «8/6»/«Я/Н». В выходные и нерабочие праздничные дни норма дня не
    начисляется: 06.12.2026 — воскресенье, поэтому «Б» в день сдачи даёт
    только 8 ч сдачи."""
    from app.schedule.timesheet_export import build_t12_workbook

    fake = FakeDB(
        people=[(1, "Калаев", "Кирилл", "Кирилович")],
        shifts={
            (1, "2026-12-01"): "Я",
            (1, "2026-12-02"): "К",   # день сдачи смены 01.12 — командировка
            (1, "2026-12-04"): "К",   # свободный день — командировка
            (1, "2026-12-05"): "Я",
            (1, "2026-12-06"): "Б",   # день сдачи смены 05.12 — больничный
            (1, "2026-12-08"): "Б",   # свободный день — больничный
        },
        crews={1: "К1"},
        positions={1: "Начальник караула"},
        norms={"Начальник караула": 36},
    )
    wb = build_t12_workbook(fake, 2026, 12)
    ws = wb["Табель Т-12 Декабрь 2026"]
    day_first = 4
    top, bot = 7, 8
    # Смена 01.12: «16/2» в день заступления, код «Я/Н».
    check(ws.cell(row=top, column=day_first).value == "16/2", "1-е часы смены")
    check(ws.cell(row=bot, column=day_first).value == "Я/Н", "1-е код смены")
    # 02.12 — день сдачи смены, но стоит «К»: код и часы 8 + 7,2 = 15,2.
    check(ws.cell(row=bot, column=day_first + 1).value == "К",
          f"02-е код К (день сдачи): {ws.cell(row=bot, column=day_first + 1).value!r}")
    check(ws.cell(row=top, column=day_first + 1).value == "15.2",
          f"02-е часы К (8 ч сдачи + 7,2 нормы): "
          f"{ws.cell(row=top, column=day_first + 1).value!r}")
    # 04.12 (не рядом со сменой): код «К», часы по норме 7,2 (36 ч/нед).
    check(ws.cell(row=bot, column=day_first + 3).value == "К",
          f"04-е код К: {ws.cell(row=bot, column=day_first + 3).value!r}")
    check(ws.cell(row=top, column=day_first + 3).value == "7.2",
          f"04-е часы К по норме: {ws.cell(row=top, column=day_first + 3).value!r}")
    # 05.12 — смена, 06.12 (воскресенье) — день сдачи с «Б»: код «Б»,
    # часы — только 8 ч сдачи (норма дня за выходной не начисляется).
    check(ws.cell(row=top, column=day_first + 4).value == "16/2", "5-е часы смены")
    check(ws.cell(row=bot, column=day_first + 5).value == "Б",
          f"06-е код Б (день сдачи): {ws.cell(row=bot, column=day_first + 5).value!r}")
    check(ws.cell(row=top, column=day_first + 5).value == "8",
          f"06-е часы Б (выходной: только 8 ч сдачи): "
          f"{ws.cell(row=top, column=day_first + 5).value!r}")
    # 08.12: код «Б», часы по норме 7,2.
    check(ws.cell(row=bot, column=day_first + 7).value == "Б",
          f"08-е код Б: {ws.cell(row=bot, column=day_first + 7).value!r}")
    check(ws.cell(row=top, column=day_first + 7).value == "7.2",
          f"08-е часы Б по норме: {ws.cell(row=top, column=day_first + 7).value!r}")
    # Итоги: 2 смены × 24 + 3 неявки × 7,2 (К 02, К 04, Б 08) = 48 + 21,6 = 69,6;
    # 06.12 (вс) — без нормы дня; «Раб. дней» = 2, «Неявки» = 4, ночные = 16.
    total1 = day_first + 31          # декабрь — 31 день
    total2, total_all = total1 + 1, total1 + 2
    worked, night = total_all + 1, total_all + 2
    absence = night + 3
    check(round(ws.cell(row=top, column=total_all).value, 1) == 69.6,
          f"всего = 48 + 3×7,2 = 69,6: {ws.cell(row=top, column=total_all).value}")
    check(round(ws.cell(row=top, column=total1).value, 1) == 69.6,
          f"I половина = 69,6: {ws.cell(row=top, column=total1).value}")
    check(ws.cell(row=top, column=worked).value == 2, "«Раб. дней» = 2 (только смены)")
    check(ws.cell(row=top, column=absence).value == 4, "К×2 и Б×2 — 4 неявки")
    check(ws.cell(row=top, column=night).value == 16, "ночные = 8 ч × 2 смены")


def test_absence_weekend_and_holiday_no_hours():
    """К и Б в выходные и нерабочие праздничные дни — как ОТ: код ставится,
    часы не начисляются и в итоги не входят. Ноябрь 2026: 04.11 (праздник) — К,
    07.11 (сб) — Б, 08.11 (вс) — К; рабочие дни 02.11 — Б и 09.11 — К
    считаются по 8 ч. То же — в «Графике смен» (колонка «Часы» строки)."""
    from app.schedule.timesheet_export import build_t12_workbook

    fake = FakeDB(
        people=[(1, "Сидоров", "Сидор", "Сидорович")],
        shifts={(1, "2026-11-02"): "Б", (1, "2026-11-04"): "К",
                (1, "2026-11-07"): "Б", (1, "2026-11-08"): "К",
                (1, "2026-11-09"): "К"},
        crews={},
        positions={1: "Водитель"},
        norms={"Водитель": 40},
    )
    wb = build_t12_workbook(fake, 2026, 11)
    ws = wb["Табель Т-12 Ноябрь 2026"]
    top, bot, day_first = 7, 8, 4
    for d, code in ((2, "Б"), (4, "К"), (7, "Б"), (8, "К"), (9, "К")):
        check(ws.cell(row=bot, column=day_first + d - 1).value == code,
              f"{d}-е код {code}: "
              f"{ws.cell(row=bot, column=day_first + d - 1).value!r}")
    for d in (2, 9):
        check(ws.cell(row=top, column=day_first + d - 1).value == "8",
              f"{d}-е — рабочий день, 8 ч: "
              f"{ws.cell(row=top, column=day_first + d - 1).value!r}")
    for d in (4, 7, 8):
        check(ws.cell(row=top, column=day_first + d - 1).value is None,
              f"{d}-е — праздник/выходной, часов нет: "
              f"{ws.cell(row=top, column=day_first + d - 1).value!r}")
    total1 = day_first + 30
    total_all = total1 + 2
    worked = total_all + 1
    absence = worked + 4
    check(ws.cell(row=top, column=total_all).value == 16,
          f"итого = 2×8 = 16 (без 04, 07, 08): "
          f"{ws.cell(row=top, column=total_all).value}")
    check(ws.cell(row=top, column=worked).value == 0, "К и Б не входят в «Раб. дней»")
    check(ws.cell(row=top, column=absence).value == 5, "5 неявок (К×3, Б×2)")

    # «График смен»: та же арифметика в колонке «Часы» строки.
    from app.schedule.schedule_page import ShiftSchedulePage

    get_app()
    db_path = os.path.join(tempfile.mkdtemp(), "abs_weekend.db")
    db = DatabaseManager(db_path)
    pid = db.add_person("Офисов", "Олег")
    for day, code in ((2, "Б"), (4, "К"), (7, "Б"), (8, "К"), (9, "К")):
        db.set_shift(pid, f"2026-11-{day:02d}", code)
    page = ShiftSchedulePage(None, db_path=db_path)
    page._set_period(11, 2026)
    wd_col = page.table.columnCount() - 4
    hrs_col = page.table.columnCount() - 3
    check(page.table.item(0, wd_col).text() == "0", "К и Б не «Раб. дней»")
    check(page.table.item(0, hrs_col).text() == "16",
          f"часы строки = 2 × 8 = 16 (04, 07, 08 — без часов): "
          f"{page.table.item(0, hrs_col).text()}")
    page.close()


def test_fill_month_preserves_absence_codes():
    """«Заполнить месяц» не перезаписывает больничный (Б) и командировку (К):
    ручные нерабочие коды защищены от перезаписи, остальные дни заполняются
    как раньше (у караульного — и в день смены, и в день сдачи)."""
    from app.schedule.schedule_page import ShiftSchedulePage

    get_app()
    db_path = os.path.join(tempfile.mkdtemp(), "absence_protect.db")
    db = DatabaseManager(db_path)
    pid_office = db.add_person("Офисов", "Олег")
    pid_crew = db.add_person("Караулов", "Кирилл")
    db.save_crews_bulk({pid_crew: "К1"})
    db.set_shift(pid_office, "2026-03-04", "К")   # четверг — рабочий день
    db.set_shift(pid_office, "2026-03-05", "Б")   # пятница — рабочий день
    db.set_shift(pid_crew, "2026-03-05", "Б")     # день смены К1 (якорь 01.03.2026)
    db.set_shift(pid_crew, "2026-03-06", "К")     # день сдачи смены

    page = ShiftSchedulePage(None, db_path=db_path)
    page.first_crew_date_edit.setDate(QDate(2026, 3, 1))
    page._set_period(3, 2026)
    page.fill_month()
    shifts = page.db.get_shifts_for_month(2026, 3)
    # Ручные «К»/«Б» сохранены — не перезаписаны сменами и выходными.
    check(shifts.get((pid_office, "2026-03-04")) == "К",
          f"04.03 (офис) командировка сохранена: {shifts.get((pid_office, '2026-03-04'))}")
    check(shifts.get((pid_office, "2026-03-05")) == "Б",
          f"05.03 (офис) больничный сохранён: {shifts.get((pid_office, '2026-03-05'))}")
    check(shifts.get((pid_crew, "2026-03-05")) == "Б",
          f"05.03 (караул) больничный в день смены сохранён: "
          f"{shifts.get((pid_crew, '2026-03-05'))}")
    check(shifts.get((pid_crew, "2026-03-06")) == "К",
          f"06.03 (караул) командировка в день сдачи сохранена: "
          f"{shifts.get((pid_crew, '2026-03-06'))}")
    # Остальные дни заполняются как раньше.
    check(shifts.get((pid_office, "2026-03-02")) == "Я", "02.03 (офис) — рабочий «Я»")
    check(shifts.get((pid_office, "2026-03-01")) == "В", "01.03 (офис, воскресенье) — «В»")
    check(shifts.get((pid_crew, "2026-03-09")) == "Я", "09.03 (К1) — смена «Я»")
    check(shifts.get((pid_crew, "2026-03-02")) is None,
          "02.03 (К1) — день сдачи смены, «В» не ставится")
    page.close()


def test_schedule_double_click_opens_person_card():
    """Двойной клик по ФИО открывает карточку сотрудника, по другим столбцам — нет."""
    from app.schedule.schedule_page import ShiftSchedulePage
    import app.people.person_card_dialog as person_card_module

    get_app()
    db_path = os.path.join(tempfile.mkdtemp(), "double_click.db")
    db = DatabaseManager(db_path)
    pid = db.add_person("Иванов", "Иван", "Иванович", position="Пожарный")

    page = ShiftSchedulePage(None, db_path=db_path)
    page._set_period(3, 2026)
    fio_item = page.table.item(0, 0)
    check(fio_item is not None and "Иванов" in fio_item.text(),
          "строка сотрудника в графике смен")
    check(fio_item.toolTip() == "Двойной клик — открыть карточку сотрудника",
          f"подсказка в столбце ФИО: {fio_item.toolTip()!r}")

    opened = []

    class FakePersonCardDialog:
        """Заглушка карточки: запоминает открытого человека, диалог «Отмена»."""

        def __init__(self, db_, parent=None, person_data=None):
            opened.append(person_data[0] if person_data else None)

        def exec(self):
            return 0

    original = person_card_module.PersonCardDialog
    person_card_module.PersonCardDialog = FakePersonCardDialog
    try:
        page._on_cell_double_clicked(0, 1)      # «Караул» — не ФИО
        check(opened == [], f"клик по столбцу караула карточку не открывает: {opened}")
        page._on_cell_double_clicked(0, 5)      # день месяца
        check(opened == [], f"клик по дню месяца карточку не открывает: {opened}")
        # Двойной клик по ФИО: person_id берётся из UserRole строки.
        check(int(fio_item.data(Qt.ItemDataRole.UserRole)) == pid,
              "в строке графика сохранён person_id")
        page._on_cell_double_clicked(0, 0)
        check(opened == [pid], f"клик по ФИО открывает карточку человека {pid}: {opened}")
    finally:
        person_card_module.PersonCardDialog = original
    page.close()


def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"OK   {name}")
    print("Все проверки пройдены.")


if __name__ == "__main__":
    main()

