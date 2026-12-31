"""Проверка интеграции производственного календаря (xmlcalendar.ru).

Запуск: python tests/test_production_calendar.py (код возврата 0 — успех; без pytest).
Календарные данные берутся из кэша calendar_data/ (без сети).
"""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.production_calendar import (
    DAY_OFF, DAY_SHORT, DAY_WORK, DAY_WORKED, ProductionCalendar,
)
from app.core.calendar_provider import (
    is_dayoff, is_workday, month_norm, workdays_in_month, workdays_in_period,
)


def check(cond, message):
    if not cond:
        raise AssertionError(message)


def test_cache_and_day_types():
    """Календарь 2026 года читается из кэша; типы дней — по данным РФ."""
    cal = ProductionCalendar()          # data_dir по умолчанию = calendar_data рядом с проектом
    check(cal.data_dir.exists(), f"папка кэша есть: {cal.data_dir}")
    check((cal.data_dir / "ru_2026.xml").exists(), "кэш 2026 года на месте")
    cal.load([2026])

    check(cal.day_type(date(2026, 3, 2)) == DAY_WORK, "02.03.2026 — рабочий понедельник")
    check(cal.day_type(date(2026, 3, 7)) == DAY_OFF, "07.03.2026 — суббота, выходной")
    check(cal.day_type(date(2026, 3, 8)) == DAY_OFF, "08.03.2026 — праздник")
    check(cal.holiday_name(date(2026, 3, 8)) == "Международный женский день",
          f"название праздника: {cal.holiday_name(date(2026, 3, 8))!r}")
    # Перенос: 09.03.2026 (понедельник) — выходной, перенесён с 08.03.
    check(cal.day_type(date(2026, 3, 9)) == DAY_OFF, "09.03.2026 — перенесённый выходной")
    check(cal.transfer_from(date(2026, 3, 9)) == date(2026, 3, 8),
          f"перенос с 08.03: {cal.transfer_from(date(2026, 3, 9))}")
    # Сокращённый предпраздничный день.
    check(cal.day_type(date(2026, 4, 30)) == DAY_SHORT, "30.04.2026 — сокращённый день")
    check(cal.holiday_name(date(2026, 5, 1)) == "Праздник Весны и Труда",
          f"название 01.05: {cal.holiday_name(date(2026, 5, 1))!r}")
    check(cal.day_type(date(2026, 5, 11)) == DAY_OFF
          and cal.transfer_from(date(2026, 5, 11)) == date(2026, 5, 9),
          "11.05.2026 — выходной (перенос с 09.05)")
    check(cal.is_workday(date(2026, 3, 2)) and not cal.is_workday(date(2026, 3, 9)),
          "is_workday по календарю")


def test_hours_and_norm():
    """Часы сокращённого дня и нормы месяца по производственному календарю."""
    cal = ProductionCalendar()
    cal.load([2026])
    check(cal.hours_for_date(date(2026, 3, 2)) == 8.0, "обычный день — 8 ч")
    check(cal.hours_for_date(date(2026, 4, 30)) == 7.0, "сокращённый день — 7 ч")
    check(cal.hours_for_date(date(2026, 3, 8)) == 0.0, "праздник — 0 ч")
    check(cal.hours_for_date(date(2026, 4, 30), weekly_hours=36) == 6.2,
          f"сокращённый день при 36 ч/нед: {cal.hours_for_date(date(2026, 4, 30), 36)}")

    # Март 2026: 21 раб. день, без сокращённых → 168 ч (40 ч/нед).
    check(cal.month_norm(2026, 3, 40) == 168.0, f"март 40 ч: {cal.month_norm(2026, 3, 40)}")
    check(round(cal.month_norm(2026, 3, 36), 1) == 151.2,
          f"март 36 ч: {cal.month_norm(2026, 3, 36)}")
    # Апрель 2026: 22 раб. дня, один сокращённый (30.04) → 175 ч.
    check(cal.month_norm(2026, 4, 40) == 175.0, f"апрель 40 ч: {cal.month_norm(2026, 4, 40)}")
    check(cal.workdays(date(2026, 3, 1), date(2026, 3, 31)) == 21,
          f"рабочих дней марта: {cal.workdays(date(2026, 3, 1), date(2026, 3, 31))}")


def test_t13_mark():
    cal = ProductionCalendar()
    cal.load([2026])
    check(cal.t13_mark(date(2026, 3, 2)) == "Я", "рабочий день — Я")
    check(cal.t13_mark(date(2026, 3, 8)) == "В", "праздник — В")
    check(cal.t13_mark(date(2026, 3, 9)) == "В", "перенесённый выходной — В")


def test_provider_manual_holidays():
    """Провайдер учитывает ручные праздники как дополнительные выходные."""
    check(is_workday(date(2026, 3, 10), frozenset()), "10.03.2026 — рабочий день календаря")
    check(not is_workday(date(2026, 3, 10), frozenset({"03-10"})),
          "ручной праздник делает день выходным")
    check(is_dayoff(date(2026, 3, 8), frozenset()), "08.03 — выходной по календарю")
    check(workdays_in_month(2026, 3, frozenset()) == 21,
          f"рабочих дней марта: {workdays_in_month(2026, 3, frozenset())}")
    check(workdays_in_month(2026, 3, frozenset({"03-10"})) == 20,
          "ручной праздник уменьшает рабочие дни")
    # Норма: ручной праздник в рабочий день вычитает 8 ч.
    check(month_norm(2026, 3, 40, frozenset()) == 168.0, "норма марта 168 ч")
    check(month_norm(2026, 3, 40, frozenset({"03-10"})) == 160.0,
          "норма с ручным праздником 160 ч")
    check(workdays_in_period(date(2026, 5, 1), date(2026, 5, 11)) == 5,
          f"рабочих дней 01–11 мая 2026: "
          f"{workdays_in_period(date(2026, 5, 1), date(2026, 5, 11))}")


def main():
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            func()
            print(f"OK   {name}")
    print("Все проверки пройдены.")


if __name__ == "__main__":
    main()
