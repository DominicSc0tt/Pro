from datetime import date, timedelta
from PyQt6.QtCore import QDate
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QDateEdit
from qfluentwidgets import InfoBar, InfoBarPosition

from app.core.calendar_provider import is_workday
from app.schedule.shift_codes import DEFAULT_WORK_CODE


class ScheduleCrewMixin:
    """Логика ротации караулов «сутки через трое» (К1 -> К2 -> К3 -> К4).

    Точка отсчёта ротации — настраиваемая дата дежурства 1 караула
    (schedule_settings['first_crew_date'], 'YYYY-MM-DD'): в этот день
    дежурит К1, на следующий — К2, затем К3, К4 и снова К1; от неё
    считаются все караулы месяца. Значение кэшируется в памяти: раньше
    настройка читалась из БД на каждый день месяца (≈930 открытий
    соединения при заполнении графика).

    Совместимость: старая настройка 'first_crew' задавала, кто дежурит в
    ANCHOR_DATE; она переводится в дату дежурства К1 сдвигом якоря назад
    на номер караула (К1 — без сдвига, К2 — на 1 день и т.д.).

    Сотрудники «вне караулов» работают по производственному календарю РФ
    (рабочие дни Пн–Пт с учётом праздников, переносов и сокращённых дней;
    данные xmlcalendar.ru, кэш в calendar_data). Ручные праздничные дни
    (задаются в диалоге «Праздники») — дополнительные выходные.
    """

    # Дата дежурства 1 караула по умолчанию: 1 января 2025.
    ANCHOR_DATE = date(2025, 1, 1)
    FIRST_CREW_DATE_KEY = "first_crew_date"

    def _get_first_crew_date_setting(self) -> date:
        cached = getattr(self, "_first_crew_date_cache", None)
        if cached is not None:
            return cached
        result = None
        raw = self.db.get_schedule_setting(self.FIRST_CREW_DATE_KEY, "")
        if raw:
            try:
                result = date.fromisoformat(raw)
            except ValueError:
                result = None
        if result is None:
            # Старая настройка «первый караул»: кто дежурит в ANCHOR_DATE.
            # К1 дежурил на столько дней раньше, каков номер этого караула.
            legacy = self.db.get_schedule_setting("first_crew", "К1")
            offset = self.CREW_CYCLE.index(legacy) if legacy in self.CREW_CYCLE else 0
            result = self.ANCHOR_DATE - timedelta(days=offset)
        self._first_crew_date_cache = result
        return result

    def _set_first_crew_date_setting(self, value: date):
        self.db.set_schedule_setting(self.FIRST_CREW_DATE_KEY, value.isoformat())
        self._first_crew_date_cache = value

    def _active_crew_for_day(self, target_date: date, anchor_date=None) -> str:
        """Караул, дежурящий в target_date (в anchor_date — К1, далее по дням)."""
        if anchor_date is None:
            anchor_date = self._get_first_crew_date_setting()
        return self.CREW_CYCLE[(target_date - anchor_date).days % len(self.CREW_CYCLE)]

    def _crew_for_day(self, person_crew: str, target_date: date, anchor_date=None) -> str:
        if person_crew not in self.CREW_CYCLE:
            return ""
        if self._active_crew_for_day(target_date, anchor_date) == person_crew:
            return DEFAULT_WORK_CODE
        return ""

    def _get_holidays(self) -> set:
        """Набор праздничных дней 'MM-DD' (ежегодно); кэшируется как и дата дежурства К1."""
        cached = getattr(self, "_holidays_cache", None)
        if cached is None:
            cached = set(self.db.get_holidays())
            self._holidays_cache = cached
        return cached

    def _noncrew_shift_for_day(self, day_date: date, holidays=None) -> str:
        """Смена сотрудника вне караулов: рабочие дни производственного
        календаря — «Я»; выходные, праздники, перенесённые выходные и ручные
        праздники — пусто (не работает)."""
        if holidays is None:
            holidays = self._get_holidays()
        if not is_workday(day_date, holidays):
            return ""
        return DEFAULT_WORK_CODE

    def _add_first_crew_date_edit(self, layout):
        """Строка настройки: дата дежурства 1 караула (точка отсчёта ротации)."""
        row = QHBoxLayout()
        row.addWidget(QLabel("Дата дежурства 1 караула:"))
        self.first_crew_date_edit = QDateEdit()
        self.first_crew_date_edit.setCalendarPopup(True)
        self.first_crew_date_edit.setDisplayFormat("dd.MM.yyyy")
        anchor = self._get_first_crew_date_setting()
        self.first_crew_date_edit.setDate(QDate(anchor.year, anchor.month, anchor.day))
        self.first_crew_date_edit.setToolTip(
            "В этот день дежурит 1 караул (К1); на следующий день — К2, затем К3, К4 "
            "и снова К1. Все караулы месяца считаются от этой даты.")
        self.first_crew_date_edit.dateChanged.connect(self._on_first_crew_date_changed)
        row.addWidget(self.first_crew_date_edit)
        row.addWidget(QLabel("В этот день дежурит К1, далее по дням: К2 → К3 → К4 → К1…"))
        row.addStretch(1)
        layout.addLayout(row)

    def _on_first_crew_date_changed(self, qdate: QDate):
        value = date(qdate.year(), qdate.month(), qdate.day())
        self._set_first_crew_date_setting(value)
        InfoBar.info(
            title="Ротация обновлена",
            content=f"Дата дежурства 1 караула: {value:%d.%m.%Y}. "
                    "Нажмите «Заполнить месяц» для пересчёта.",
            isClosable=True, position=InfoBarPosition.TOP, duration=3000, parent=self.window()
        )
