"""Диалог добавления и редактирования периода отпуска сотрудника."""
import re
from datetime import date

from PyQt6.QtCore import Qt, QDate
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QFormLayout, QHBoxLayout, QDateEdit, QSpinBox, QLabel,
    QAbstractSpinBox
)
from qfluentwidgets import LineEdit, PrimaryPushButton, PushButton, InfoBar, InfoBarPosition

from app.dialogs import guard_wheel
from app.theme import apply_dark_titlebar
from app.core.calendar_provider import workdays_in_period


VACATION_TYPES = ("Основной", "Вредность", "Дополнительный", "Ненормированный")

# Вид периода «командировка» (хранится в vacations.vacation_type, дни отпуска = 0):
# в «Графике отпусков» рисуется своим цветом и заносится в «График смен» кодом «К».
BUSINESS_TRIP_TYPE = "Командировка"

VACATION_COLORS = {
    "Основной": (46, 125, 50),          # зелёный
    "Вредность": (123, 31, 162),        # фиолетовый
    "Дополнительный": (21, 101, 192),   # синий
    "Ненормированный": (239, 108, 0),   # оранжевый
    "Учебный": (123, 31, 162),
    "Без сохранения": (239, 108, 0),
    BUSINESS_TRIP_TYPE: (0, 150, 136),  # бирюзовый — командировка
}


def parse_days_limit(value) -> int:
    """Извлекает число дней отпуска из числа или строки карточки («7 дн.» -> 7)."""
    if value is None or value == "":
        return 0
    if isinstance(value, (int, float)):
        return max(0, int(value))
    m = re.search(r"\d+", str(value))
    return max(0, int(m.group(0))) if m else 0


def days_between_iso(start_str: str, end_str: str) -> int:
    """Количество календарных дней в периоде [start_str, end_str] включительно."""
    try:
        d1 = date.fromisoformat(str(start_str)[:10])
        d2 = date.fromisoformat(str(end_str)[:10])
        return max(0, (d2 - d1).days + 1)
    except ValueError:
        return 0


def days_in_year_for_period(start_str: str, end_str: str, year: int) -> int:
    """Сколько календарных дней периода приходится на указанный год."""
    try:
        d1 = date.fromisoformat(str(start_str)[:10])
        d2 = date.fromisoformat(str(end_str)[:10])
    except ValueError:
        return 0
    y_start = date(year, 1, 1)
    y_end = date(year, 12, 31)
    s = max(d1, y_start)
    e = min(d2, y_end)
    return max(0, (e - s).days + 1) if e >= s else 0


def vacation_end_date(start: date, total_days: int) -> date:
    """Окончание отпуска: нерабочие праздничные дни (производственный
    календарь), попавшие в период, продлевают отпуск на 1 день каждый."""
    from datetime import timedelta
    from app.core.calendar_provider import is_holiday

    if total_days <= 0:
        return start
    end = start + timedelta(days=total_days - 1)
    # Праздники считаем в исходном периоде, затем — только в добавленном
    # «хвосте» (иначе один и тот же праздник продлевает бесконечно).
    seg_start = start
    guard = 0
    while guard < 40:
        extra = sum(1 for i in range((end - seg_start).days + 1)
                    if is_holiday(seg_start + timedelta(days=i), frozenset()))
        if extra == 0:
            break
        seg_start = end + timedelta(days=1)
        end += timedelta(days=extra)
        guard += 1
    return end


def dominant_vacation_type(main_days: int, harmful_days: int, extra_days: int, irregular_days: int) -> str:
    """Возвращает преобладающий вид отпуска (для цвета полосы на графике)."""
    pairs = (
        ("Основной", int(main_days or 0)),
        ("Вредность", int(harmful_days or 0)),
        ("Дополнительный", int(extra_days or 0)),
        ("Ненормированный", int(irregular_days or 0)),
    )
    best_name, best_val = max(pairs, key=lambda x: x[1])
    return best_name if best_val > 0 else "Основной"


class VacationPeriodDialog(QDialog):
    """Диалог ввода/редактирования периода отпуска с разбивкой дней и лимитами из карточки."""

    def __init__(self, person_fio: str, year: int, period_data=None,
                 existing_periods=(), limits: dict = None, used_other: dict = None,
                 parent=None):
        super().__init__(parent)
        self.period_data = period_data
        self.existing_periods = list(existing_periods or [])
        self.limits = dict(limits or {"main": 28, "harmful": 0, "extra": 0, "irregular": 0})
        self.used_other = dict(used_other or {"main": 0, "harmful": 0, "extra": 0, "irregular": 0})
        self.setWindowTitle(
            f"Отпуск: {person_fio}" if period_data is None else f"Редактировать отпуск: {person_fio}"
        )
        self.setMinimumWidth(500)
        self._default_year = year
        self._init_ui()
        if period_data is not None:
            self._load_period(period_data)
        else:
            avail_main = self._avail("main")
            self.main_spin.setValue(min(14, avail_main))
        self._update_days_label()

    def showEvent(self, event):
        super().showEvent(event)
        apply_dark_titlebar(self)

    def _avail(self, key: str) -> int:
        return max(0, int(self.limits.get(key, 0)) - int(self.used_other.get(key, 0)))

    def _make_limit_spin(self, key: str):
        """Спинбокс дней с максимумом = остаток лимита из карточки; справа — подсказка."""
        avail = self._avail(key)
        spin = QSpinBox()
        spin.setRange(0, max(0, avail))
        spin.setSuffix(" дн.")
        spin.valueChanged.connect(self._update_days_label)
        hint = QLabel(f"из {self.limits.get(key, 0)} дн.")
        hint.setStyleSheet("color: gray; font-size: 10pt;")
        row = QHBoxLayout()
        row.addWidget(spin)
        row.addWidget(hint)
        row.addStretch(1)
        return spin, row

    def _init_ui(self):
        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.start_edit = QDateEdit(calendarPopup=True)
        self.start_edit.setDisplayFormat("dd.MM.yyyy")
        self.start_edit.setDate(QDate(self._default_year, 6, 1))
        self.start_edit.dateChanged.connect(self._on_start_changed)

        self.end_edit = QDateEdit(calendarPopup=False)
        self.end_edit.setDisplayFormat("dd.MM.yyyy")
        self.end_edit.setDate(QDate(self._default_year, 6, 14))
        self.end_edit.setReadOnly(True)
        self.end_edit.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.end_edit.setToolTip(
            "Рассчитывается автоматически: дата начала + количество дней − 1")

        self.days_label = QLabel("Длительность периода: 14 дн.")
        self.days_label.setStyleSheet("font-weight: bold;")

        form.addRow("Дата начала:", self.start_edit)
        form.addRow("Дата окончания:", self.end_edit)
        form.addRow("", self.days_label)

        self.main_spin, main_row = self._make_limit_spin("main")
        self.harmful_spin, harmful_row = self._make_limit_spin("harmful")
        self.extra_spin, extra_row = self._make_limit_spin("extra")
        self.irregular_spin, irregular_row = self._make_limit_spin("irregular")

        form.addRow("Основной отпуск:", main_row)
        form.addRow("Вредность:", harmful_row)
        form.addRow("Дополнительный:", extra_row)
        form.addRow("Ненормированный:", irregular_row)

        self.note_edit = LineEdit()
        self.note_edit.setPlaceholderText("Примечание (необязательно)")
        form.addRow("Примечание:", self.note_edit)
        layout.addLayout(form)

        full_row = QHBoxLayout()
        self.btn_full_vacation = PushButton("Весь отпуск (28 + вредность + доп. + ненорм.)")
        self.btn_full_vacation.setToolTip(
            "Заполнить все строки максимально доступным количеством дней из карточки")
        self.btn_full_vacation.clicked.connect(self._fill_full_vacation)
        full_row.addWidget(self.btn_full_vacation)
        full_row.addStretch(1)
        layout.addLayout(full_row)

        btns = QHBoxLayout()
        btn_save = PrimaryPushButton("Сохранить")
        btn_cancel = PushButton("Отмена")
        btn_save.clicked.connect(self.accept)
        btn_cancel.clicked.connect(self.reject)
        btns.addStretch(1)
        btns.addWidget(btn_save)
        btns.addWidget(btn_cancel)
        layout.addLayout(btns)
        guard_wheel(self)

    def _load_period(self, period_data):
        # period_data: (id, start, end, type, note, main, harmful, extra, irregular)
        p = list(period_data)
        while len(p) < 9:
            p.append(0 if len(p) >= 5 else "")
        _pid, s_str, e_str, v_type, note, m_d, h_d, x_d, i_d = p[:9]
        s_dt = QDate.fromString(str(s_str)[:10], "yyyy-MM-dd")
        if s_dt.isValid():
            self.start_edit.setDate(s_dt)
        self.main_spin.setValue(min(int(m_d or 0), self.main_spin.maximum()))
        self.harmful_spin.setValue(min(int(h_d or 0), self.harmful_spin.maximum()))
        self.extra_spin.setValue(min(int(x_d or 0), self.extra_spin.maximum()))
        self.irregular_spin.setValue(min(int(i_d or 0), self.irregular_spin.maximum()))
        self.note_edit.setText(str(note or ""))

    def _on_start_changed(self, new_start: QDate):
        self._update_days_label()

    def _total_days(self) -> int:
        return (self.main_spin.value() + self.harmful_spin.value()
                + self.extra_spin.value() + self.irregular_spin.value())

    def _fill_full_vacation(self):
        """Один отпуск может быть «полным»: основной + вредность + доп. + ненормированный."""
        self.main_spin.setValue(self.main_spin.maximum())
        self.harmful_spin.setValue(self.harmful_spin.maximum())
        self.extra_spin.setValue(self.extra_spin.maximum())
        self.irregular_spin.setValue(self.irregular_spin.maximum())
        self._update_days_label()

    def _sync_end_date(self):
        """Дата окончания = дата начала + (всего дней − 1) + праздничные дни,
        попавшие в период (отпуск продлевается на нерабочие праздники)."""
        total = self._total_days()
        if total > 0:
            start = self.start_edit.date().toPyDate()
            end = vacation_end_date(start, total)
            self.end_edit.blockSignals(True)
            self.end_edit.setDate(QDate(end.year, end.month, end.day))
            self.end_edit.blockSignals(False)

    def _update_days_label(self):
        total = self._total_days()
        if total <= 0:
            self.days_label.setText("Укажите количество дней отпуска")
            self.days_label.setStyleSheet("color: #c62828; font-weight: bold;")
            return
        self._sync_end_date()
        start = self.start_edit.date().toPyDate()
        end = self.end_edit.date().toPyDate()
        # Сколько из дней периода — рабочие по производственному календарю
        # (праздники, переносы и сокращённые дни учтены автоматически).
        workdays = workdays_in_period(start, end)
        extended = (end - start).days + 1 - total
        note = f"; продлён на {extended} праздничн. дн." if extended > 0 else ""
        self.days_label.setText(
            f"Длительность периода: {total} дн. "
            f"(окончание {self.end_edit.date().toString('dd.MM.yyyy')} — рассчитано "
            f"автоматически{note}; рабочих дней по производственному календарю: {workdays})"
        )
        self.days_label.setStyleSheet("color: #2e7d32; font-weight: bold;")

    def accept(self):
        if self._total_days() <= 0:
            InfoBar.warning(
                title="Нет дней отпуска",
                content="Укажите количество дней хотя бы по одной строке.",
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP, duration=3000, parent=self
            )
            return

        self._sync_end_date()
        s_dt = self.start_edit.date()
        e_dt = self.end_edit.date()
        s_iso = s_dt.toString("yyyy-MM-dd")
        e_iso = e_dt.toString("yyyy-MM-dd")
        cur_id = self.period_data[0] if self.period_data is not None else None
        for period in self.existing_periods:
            pid, es, ee = period[0], period[1], period[2]
            if cur_id is not None and pid == cur_id:
                continue
            if s_iso <= ee and e_iso >= es:
                InfoBar.warning(
                    title="Пересечение периодов",
                    content=f"Период пересекается с уже существующим отпуском ({es} — {ee}).",
                    orient=Qt.Orientation.Horizontal, isClosable=True,
                    position=InfoBarPosition.TOP, duration=3500, parent=self
                )
                return

        super().accept()

    def get_values(self):
        """(start, end, main_days, harmful_days, extra_days, irregular_days, note)."""
        return (
            self.start_edit.date().toString("yyyy-MM-dd"),
            self.end_edit.date().toString("yyyy-MM-dd"),
            self.main_spin.value(),
            self.harmful_spin.value(),
            self.extra_spin.value(),
            self.irregular_spin.value(),
            self.note_edit.text().strip(),
        )


class BusinessTripDialog(QDialog):
    """Диалог добавления/редактирования командировки (код «К»).

    Командировка — не отпуск: дни не списываются с лимитов, дата окончания
    задаётся вручную (календарные дни, без продления на праздники).
    """

    def __init__(self, person_fio: str, year: int, period_data=None,
                 existing_periods=(), parent=None):
        super().__init__(parent)
        self.period_data = period_data
        self.existing_periods = list(existing_periods or [])
        self.setWindowTitle(
            f"Командировка: {person_fio}" if period_data is None
            else f"Редактировать командировку: {person_fio}"
        )
        self.setMinimumWidth(420)
        self._default_year = year
        self._init_ui()
        if period_data is not None:
            self._load_period(period_data)

    def showEvent(self, event):
        super().showEvent(event)
        apply_dark_titlebar(self)

    def _init_ui(self):
        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.start_edit = QDateEdit(calendarPopup=True)
        self.start_edit.setDisplayFormat("dd.MM.yyyy")
        self.start_edit.setDate(QDate(self._default_year, 6, 1))
        self.start_edit.dateChanged.connect(self._update_days_label)

        self.end_edit = QDateEdit(calendarPopup=True)
        self.end_edit.setDisplayFormat("dd.MM.yyyy")
        self.end_edit.setDate(QDate(self._default_year, 6, 3))
        self.end_edit.dateChanged.connect(self._update_days_label)

        self.days_label = QLabel("Длительность командировки: 3 дн.")
        self.days_label.setStyleSheet("font-weight: bold;")

        form.addRow("Дата начала:", self.start_edit)
        form.addRow("Дата окончания:", self.end_edit)
        form.addRow("", self.days_label)

        self.note_edit = LineEdit()
        self.note_edit.setPlaceholderText("Куда / основание (необязательно)")
        form.addRow("Примечание:", self.note_edit)
        layout.addLayout(form)

        btns = QHBoxLayout()
        btn_save = PrimaryPushButton("Сохранить")
        btn_cancel = PushButton("Отмена")
        btn_save.clicked.connect(self.accept)
        btn_cancel.clicked.connect(self.reject)
        btns.addStretch(1)
        btns.addWidget(btn_save)
        btns.addWidget(btn_cancel)
        layout.addLayout(btns)
        guard_wheel(self)
        self._update_days_label()

    def _load_period(self, period_data):
        # period_data: (id, start, end, type, note, main, harmful, extra, irregular)
        p = list(period_data)
        while len(p) < 9:
            p.append(0 if len(p) >= 5 else "")
        _pid, s_str, e_str, _v_type, note = p[0], p[1], p[2], p[3], p[4]
        s_dt = QDate.fromString(str(s_str)[:10], "yyyy-MM-dd")
        if s_dt.isValid():
            self.start_edit.setDate(s_dt)
        e_dt = QDate.fromString(str(e_str)[:10], "yyyy-MM-dd")
        if e_dt.isValid():
            self.end_edit.setDate(e_dt)
        self.note_edit.setText(str(note or ""))
        self._update_days_label()

    def _days(self) -> int:
        return self.start_edit.date().daysTo(self.end_edit.date()) + 1

    def _update_days_label(self):
        days = self._days()
        if days <= 0:
            self.days_label.setText("Дата окончания раньше даты начала")
            self.days_label.setStyleSheet("color: #c62828; font-weight: bold;")
            return
        workdays = workdays_in_period(
            self.start_edit.date().toPyDate(), self.end_edit.date().toPyDate())
        self.days_label.setText(
            f"Длительность командировки: {days} дн. "
            f"(рабочих дней по производственному календарю: {workdays})")
        self.days_label.setStyleSheet("color: #2e7d32; font-weight: bold;")

    def accept(self):
        if self._days() <= 0:
            InfoBar.warning(
                title="Неверные даты",
                content="Дата окончания командировки не может быть раньше даты начала.",
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP, duration=3000, parent=self
            )
            return
        s_iso = self.start_edit.date().toString("yyyy-MM-dd")
        e_iso = self.end_edit.date().toString("yyyy-MM-dd")
        cur_id = self.period_data[0] if self.period_data is not None else None
        for period in self.existing_periods:
            pid, es, ee = period[0], period[1], period[2]
            if cur_id is not None and pid == cur_id:
                continue
            if s_iso <= str(ee)[:10] and e_iso >= str(es)[:10]:
                InfoBar.warning(
                    title="Пересечение периодов",
                    content=f"Командировка пересекается с периодом {es} — {ee}.",
                    orient=Qt.Orientation.Horizontal, isClosable=True,
                    position=InfoBarPosition.TOP, duration=3500, parent=self
                )
                return
        super().accept()

    def get_values(self):
        """(start_iso, end_iso, note)."""
        return (
            self.start_edit.date().toString("yyyy-MM-dd"),
            self.end_edit.date().toString("yyyy-MM-dd"),
            self.note_edit.text().strip(),
        )
