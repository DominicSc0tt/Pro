"""Единая точка доступа к производственному календарю РФ.

Интеграция xmlcalendar.ru в приложение («График смен», «График отпусков»,
экспорт табеля Т-12):
- один экземпляр ProductionCalendar на всё приложение: XML-кэш лежит в папке
  calendar_data рядом с приложением, после первого скачивания сеть не нужна;
- официальные праздники, переносы выходных и сокращённые предпраздничные дни
  считаются по производственному календарю;
- ручные праздники из БД ('MM-DD', диалог «Праздники») работают как
  дополнительные нерабочие дни: они могут сделать выходным даже рабочий
  по календарю день.
"""
from __future__ import annotations

import datetime as dt

from app.core.production_calendar import ProductionCalendar

_calendar: ProductionCalendar | None = None


def get_calendar() -> ProductionCalendar:
    """Единственный экземпляр календаря (память + файловый кэш XML)."""
    global _calendar
    if _calendar is None:
        _calendar = ProductionCalendar()
    return _calendar


def ensure_years(years) -> None:
    """Предзагружает календари за годы (при наличии кэша — без сети)."""
    get_calendar().load(years)


def is_workday(day: dt.date, manual_holidays=frozenset()) -> bool:
    """Рабочий ли день по производственному календарю.

    manual_holidays — ручные праздники 'MM-DD' (из БД): такой день всегда
    считается нерабочим, даже если по календарю он рабочий.
    """
    if manual_holidays and f"{day.month:02d}-{day.day:02d}" in manual_holidays:
        return False
    return get_calendar().is_workday(day)


def is_dayoff(day: dt.date, manual_holidays=frozenset()) -> bool:
    """Нерабочий день (выходной, праздник, перенос, ручной праздник)."""
    return not is_workday(day, manual_holidays)


def is_holiday(day: dt.date, manual_holidays=frozenset()) -> bool:
    """Только нерабочие праздничные дни (официальные из календаря или
    ручные из БД). Обычные субботы/воскресенья и перенесённые выходные
    сюда НЕ входят — используется для итога табеля «в выходные и
    нерабочие праздничные дни (часов)»."""
    if manual_holidays and f"{day.month:02d}-{day.day:02d}" in manual_holidays:
        return True
    return bool(holiday_name(day))


def is_short(day: dt.date) -> bool:
    """Сокращённый предпраздничный рабочий день."""
    return get_calendar().is_short(day)


def holiday_name(day: dt.date):
    """Название праздника дня (если день — официальный праздник)."""
    return get_calendar().holiday_name(day)


def transfer_from(day: dt.date):
    """Дата, с которой перенесён выходной (для перенесённых дней)."""
    return get_calendar().transfer_from(day)


def month_norm(year: int, month: int, weekly_hours: int,
               manual_holidays=frozenset()) -> float:
    """Норма часов месяца по производственному календарю.

    Ручные праздники, попавшие на рабочие дни календаря, вычитаются из нормы.
    """
    cal = get_calendar()
    norm = cal.month_norm(year, month, weekly_hours)
    if manual_holidays:
        first = dt.date(year, month, 1)
        last = dt.date(year + month // 12, month % 12 + 1, 1) - dt.timedelta(days=1)
        d = first
        while d <= last:
            if f"{d.month:02d}-{d.day:02d}" in manual_holidays and cal.is_workday(d):
                norm -= cal.hours_for_date(d, weekly_hours)
            d += dt.timedelta(days=1)
    return norm


def workdays_in_month(year: int, month: int, manual_holidays=frozenset()) -> int:
    """Число рабочих дней месяца по производственному календарю."""
    first = dt.date(year, month, 1)
    last = dt.date(year + month // 12, month % 12 + 1, 1) - dt.timedelta(days=1)
    return workdays_in_period(first, last, manual_holidays)


def workdays_in_period(start: dt.date, end: dt.date,
                       manual_holidays=frozenset()) -> int:
    """Число рабочих дней в периоде [start, end] включительно."""
    count = 0
    d = start
    while d <= end:
        if is_workday(d, manual_holidays):
            count += 1
        d += dt.timedelta(days=1)
    return count
