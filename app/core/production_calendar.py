"""
production_calendar.py
Производственный календарь РФ на основе данных xmlcalendar.ru.

Использование:
    from app.core.production_calendar import ProductionCalendar
    cal = ProductionCalendar()
    cal.load([2026, 2027])              # скачать (или взять из кэша) календари
    cal.day_type(date(2026, 5, 8))      # -> "short" (сокращённый день)
    cal.month_norm(2026, 5)             # -> 144.0 (норма часов за месяц, 40-час. неделя)

XML-кэш хранится в папке calendar_data рядом с приложением (для сборки exe —
рядом с исполняемым файлом). Если год ещё не скачан и сети нет, методы не
падают: для неизвестных дат применяется правило «сб/вс — выходной».

Формат XML (см. github.com/xmlcalendar/data):
    <day d="MM.DD" t="..." h="..." f="..." />
    t=1 - выходной/праздник, t=2 - рабочий сокращённый день, t=3 - рабочий сб/вс,
    f="MM.DD" - дата, с которой перенесён выходной.
    Суббота и воскресенье считаются выходными, если для них нет тега с t=2 или t=3.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

BASE_URL = "https://xmlcalendar.ru/data/ru/{year}/calendar.xml"

# Часов в рабочем дне в зависимости от недельной нормы
DAY_HOURS = {40: 8.0, 36: 7.2, 24: 4.8}

# Типы дней в табеле Т-13
T13_WORK = "Я"
T13_OFF = "В"

DAY_OFF = "dayoff"      # праздник или перенесённый выходной
DAY_WORK = "work"       # обычный рабочий день
DAY_SHORT = "short"     # предпраздничный сокращённый рабочий день
DAY_WORKED = "worked"   # рабочий выходной (суббота/воскресенье, на которые выпала работа)


def _project_dir() -> Path:
    """Корень данных приложения: рядом с main.py (исходники) или с exe (сборка)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    # app/core/production_calendar.py -> app/core -> app -> корень проекта
    return Path(__file__).resolve().parents[2]


class ProductionCalendar:
    """Календарь РФ по данным xmlcalendar.ru с локальным кэшем."""

    def __init__(self, data_dir: str | Path | None = None):
        if data_dir is None:
            data_dir = _project_dir() / "calendar_data"
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        # год -> {date: (t, holiday_title, transfer_from)}
        self._days: Dict[int, Dict[dt.date, Tuple[str, Optional[str], Optional[dt.date]]]] = {}

    # ---------- загрузка ----------

    def load(self, years: Iterable[int], force_refresh: bool = False) -> List[int]:
        """Загружает календари за годы. Возвращает список лет, которые удалось загрузить."""
        loaded = []
        for year in years:
            try:
                self._load_year(year, force_refresh)
                loaded.append(year)
            except Exception as exc:  # noqa: BLE001
                print(f"[календарь {year}] не загружен: {exc}")
        return loaded

    def _load_year(self, year: int, force_refresh: bool) -> None:
        cache = self.data_dir / f"ru_{year}.xml"
        if cache.exists() and not force_refresh:
            xml_text = cache.read_text(encoding="utf-8")
        else:
            url = BASE_URL.format(year=year)
            with urllib.request.urlopen(url, timeout=8) as resp:
                xml_text = resp.read().decode("utf-8")
            cache.write_text(xml_text, encoding="utf-8")
        self._parse(year, xml_text)

    def _parse(self, year: int, xml_text: str) -> None:
        root = ET.fromstring(xml_text)
        if root.get("year") != str(year):
            raise ValueError(f"XML для {year} содержит год {root.get('year')}")
        titles: Dict[str, str] = {}
        holidays = root.find("holidays")
        if holidays is not None:
            for h in holidays.findall("holiday"):
                titles[h.get("id")] = h.get("title") or ""
        days: Dict[dt.date, Tuple[str, Optional[str], Optional[dt.date]]] = {}
        for d in root.find("days").findall("day"):
            month, day = (int(x) for x in d.get("d").split("."))
            date = dt.date(year, month, day)
            from_attr = d.get("f")
            transfer_from = None
            if from_attr:
                m2, d2 = (int(x) for x in from_attr.split("."))
                transfer_from = dt.date(year, m2, d2)
            days[date] = (d.get("t") or "", titles.get(d.get("h")), transfer_from)
        self._days[year] = days

    # ---------- типы дней ----------


    def day_type(self, date: dt.date) -> str:
        """Тип дня: dayoff | work | short | worked.

        Если год ещё не загружен, пробует загрузить его (из кэша или сети);
        при неудаче — правило по умолчанию «сб/вс — выходной», остальное — работа.
        """
        info = None
        days = self._days.get(date.year)
        if days is None:
            self.load([date.year])
            days = self._days.get(date.year)
        if days:
            info = days.get(date)
        if info:
            t = info[0]
            if t == "1":
                return DAY_OFF
            if t == "2":
                return DAY_SHORT
            if t == "3":
                return DAY_WORKED
        # без записи в XML: сб/вс - выходной, остальное - рабочий день
        return DAY_OFF if date.isoweekday() >= 6 else DAY_WORK

    def is_workday(self, date: dt.date) -> bool:
        return self.day_type(date) in (DAY_WORK, DAY_SHORT, DAY_WORKED)

    def is_short(self, date: dt.date) -> bool:
        return self.day_type(date) == DAY_SHORT

    def is_dayoff(self, date: dt.date) -> bool:
        return self.day_type(date) == DAY_OFF

    def holiday_name(self, date: dt.date) -> Optional[str]:
        days = self._days.get(date.year)
        info = days.get(date) if days else None
        return info[1] if info else None

    def transfer_from(self, date: dt.date) -> Optional[dt.date]:
        days = self._days.get(date.year)
        info = days.get(date) if days else None
        return info[2] if info else None

    # ---------- часы и норма ----------

    def hours_for_date(self, date: dt.date, weekly_hours: int = 40) -> float:
        """Норма часов конкретного дня. Сокращённый день всегда минус 1 час."""
        per_day = DAY_HOURS[weekly_hours]
        kind = self.day_type(date)
        if kind == DAY_OFF:
            return 0.0
        if kind == DAY_SHORT:
            return per_day - 1.0
        return per_day

    def month_norm(self, year: int, month: int, weekly_hours: int = 40) -> float:
        """Норма часов за месяц по производственному календарю."""
        first = dt.date(year, month, 1)
        last = dt.date(year + month // 12, month % 12 + 1, 1) - dt.timedelta(days=1)
        return self.period_norm(first, last, weekly_hours)

    def period_norm(self, start: dt.date, end: dt.date, weekly_hours: int = 40) -> float:
        """Норма часов за произвольный период (включительно)."""
        return sum(self.hours_for_date(start + dt.timedelta(days=i), weekly_hours)
                   for i in range((end - start).days + 1))

    def workdays(self, start: dt.date, end: dt.date) -> int:
        """Количество рабочих дней в периоде."""
        return sum(1 for i in range((end - start).days + 1)
                   if self.is_workday(start + dt.timedelta(days=i)))

    # ---------- табель ----------

    def t13_mark(self, date: dt.date) -> str:
        """Буквенный код для табеля Т-13: Я (явка) или В (выходной)."""
        return T13_WORK if self.is_workday(date) else T13_OFF

    def norm_minus_absence(self, year: int, month: int,
                           absence_dates: Iterable[dt.date],
                           weekly_hours: int = 40) -> float:
        """Норма месяца с вычетом отсутствий (отпуск, больничный и т.п.).
        Вычет делается только за те дни отсутствия, которые были рабочими по графику."""
        absence = set(absence_dates)
        first = dt.date(year, month, 1)
        last = dt.date(year + month // 12, month % 12 + 1, 1) - dt.timedelta(days=1)
        norm = self.month_norm(year, month, weekly_hours)
        for i in range((last - first).days + 1):
            d = first + dt.timedelta(days=i)
            if d in absence and self.is_workday(d):
                norm -= self.hours_for_date(d, weekly_hours)
        return norm

    # ---------- служебное ----------

    def available_years(self) -> List[int]:
        return sorted(self._days.keys())

    def dump_cache_index(self) -> str:
        return json.dumps(self.available_years(), ensure_ascii=False)
