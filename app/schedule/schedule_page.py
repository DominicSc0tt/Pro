"""Вкладка «График смен»: строки — люди, колонки — дни месяца, назначение караулов."""
from __future__ import annotations
import calendar
import logging
from datetime import date, timedelta
from functools import partial

from PyQt6.QtCore import Qt, QPoint, QThread, pyqtSignal
from PyQt6.QtGui import QColor, QBrush, QFontMetrics, QShowEvent
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QComboBox, QSpinBox, QHeaderView,
    QTableWidget, QTableWidgetItem, QLabel, QAbstractItemView, QMenu,
    QInputDialog
)
from qfluentwidgets import PushButton, MessageBox, InfoBar, InfoBarPosition, FluentIcon as FIF

from app.schedule.crew_schedule import ScheduleCrewMixin
from app.schedule.holidays_dialog import HolidaysDialog, MONTH_NAMES
from app.schedule.position_norms_dialog import PositionNormsDialog
from app.flow_layout import FlowLayout
from app.vacation.vacation_dialog import BUSINESS_TRIP_TYPE
from app.schedule.shift_codes import (
    SHIFT_CODES, WORK_CODES, DEFAULT_WORK_CODE, WEEKEND_CODE,
    PAID_ABSENCE_CODES, is_protected, color_of, tooltip_of,
    day_hours_for_month, month_hours, noncrew_day_hours,
)
from app.core.calendar_provider import (
    holiday_name, is_dayoff, is_short, month_norm, transfer_from,
    workdays_in_month,
)
from app.core.database import DatabaseManager
from app.core.paths import DB_PATH
from app.dialogs import guard_wheel

logger = logging.getLogger(__name__)


class _TimesheetExportWorker(QThread):
    """Формирование табеля Т-12 в фоновом потоке: окно не зависает
    на время построения и сохранения книги Excel."""

    done = pyqtSignal(object)     # (path, fell_back)
    failed = pyqtSignal(str)

    def __init__(self, db, year, month, path, first_half=False, parent=None):
        super().__init__(parent)
        self._db, self._year, self._month = db, year, month
        self._path, self._first_half = path, first_half

    def run(self):
        try:
            from app.schedule.timesheet_export import save_timesheet
            self.done.emit(save_timesheet(self._db, self._year, self._month,
                                          self._path, first_half=self._first_half))
        except Exception as exc:  # noqa: BLE001
            logger.exception("Ошибка формирования табеля")
            self.failed.emit(str(exc))


class ScheduleHeaderView(QHeaderView):
    """Горизонтальный заголовок «Графика смен».

    Числа выходных и нерабочих праздничных дней выделяются жёлтым фоном и
    красным жирным шрифтом, сегодняшний день — синим фоном. QSS-правило
    QHeaderView::section (фон и цвет текста) перекрывает setBackground() и
    setForeground() у QTableWidgetItem, поэтому помеченные секции
    дорисовываются поверх штатной отрисовки.
    """

    WEEKEND_BG = (255, 235, 130)   # жёлтый фон чисел выходных/праздников
    WEEKEND_FG = (150, 24, 24)     # тёмно-красный текст
    TODAY_BG = (21, 101, 192)      # синий фон сегодняшнего дня
    TODAY_FG = (255, 255, 255)     # белый текст на синем

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self._marks = {}           # номер колонки -> 'weekend' | 'today'
        self.setDefaultAlignment(Qt.AlignmentFlag.AlignCenter)

    def set_marks(self, marks: dict) -> None:
        """Пометить колонки-дни: {номер колонки: 'weekend' | 'today'}."""
        self._marks = dict(marks)
        self.viewport().update()

    def marks(self) -> dict:
        return dict(self._marks)

    def paintSection(self, painter, rect, logicalIndex):
        super().paintSection(painter, rect, logicalIndex)
        mark = self._marks.get(logicalIndex)
        if not mark:
            return
        if mark == "weekend":
            bg, fg = self.WEEKEND_BG, self.WEEKEND_FG
        else:
            bg, fg = self.TODAY_BG, self.TODAY_FG
        painter.save()
        painter.fillRect(rect, QColor(*bg))
        text = self.model().headerData(
            logicalIndex, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole)
        font = painter.font()
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(*fg))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(text or ""))
        painter.restore()


class ShiftSchedulePage(ScheduleCrewMixin, QWidget):
    """Вкладка «График смен»: строки — люди, колонки — дни месяца."""

    # Частые коды по левому клику; весь реестр табельных кодов — по правому клику.
    SHIFT_CYCLE = ["", DEFAULT_WORK_CODE, "В", "ОТ", "Б"]
    CREW_CYCLE = ["К1", "К2", "К3", "К4"]
    # В этой роли в ячейке дня хранится фактически отработанные часы за день
    # (вводятся вручную, например, при выходе в свой выходной).
    HOURS_DATA_ROLE = Qt.ItemDataRole.UserRole + 1
    # Ключ настройки: ставить ли «В» (выходной) в субботы/воскресенья/праздники
    # сотрудникам вне караулов при «Заполнить месяц» (schedule_settings).
    WEEKEND_FILL_KEY = "fill_weekends"
    # Клик по ячейке «Караул»: пустое значение снимает караул с сотрудника.
    CREW_CLICK_CYCLE = [""] + CREW_CYCLE
    CREW_COLORS = {"К1": (21, 101, 192), "К2": (67, 160, 71), "К3": (245, 124, 0), "К4": (142, 36, 170)}
    WD_NAMES = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
    TODAY_COLOR = (21, 101, 192)      # синий фон колонки сегодняшнего дня
    WEEKEND_COLOR = (127, 127, 127)   # серый фон выходных
    WEEKEND_HEADER_COLOR = (255, 235, 130)  # жёлтый фон чисел выходных/праздников
    # Правила подсчёта «Часов» (караульные 16+8, остальные 8 ч за рабочий день,
    # 7 ч в сокращённые предпраздничные дни).
    SHIFT_HOURS_TOOLTIP = (
        "Караульные: 16 ч в день смены + 8 ч на следующий день (итог = 24 ч × смены месяца; "
        "8 ч смены, начатой в последний день месяца, относятся к этому месяцу). "
        "Вне караулов: 8 ч за рабочий день (Я/Н/РВ/НС), 7 ч в сокращённые "
        "предпраздничные дни производственного календаря.")
    # Месячная норма по должности и отклонение от неё (кнопка «Нормы должностей»).
    NORM_COLUMN_TOOLTIP = (
        "Месячная норма часов по должности — по производственному календарю "
        "(праздники, переносы и сокращённые предпраздничные дни учитываются "
        "автоматически). Задаётся кнопкой «Нормы должностей».")
    DEV_COLUMN_TOOLTIP = (
        "Отклонение фактических «Часов» от нормы: переработка — оранжевый фон, "
        "недоработка — красный, «—» — должность без нормы.")
    DEV_OVER_COLOR = (230, 126, 34)    # переработка (факт больше нормы)
    DEV_UNDER_COLOR = (198, 40, 40)    # недоработка (факт меньше нормы)

    def __init__(self, parent: QWidget | None = None, db_path: str = DB_PATH):
        super().__init__(parent)
        self.db = DatabaseManager(db_path)
        self._first_crew_date_cache = None
        self._holidays_cache = None
        self._norms_cache = None
        # Номера сокращённых предпраздничных дней показанного месяца
        # (пересчитываются в load_schedule).
        self._short_days = frozenset()
        # Записи, переведённые миграцией Р→Я / О→ОТ при запуске (InfoBar при показе).
        self._migration_notice = getattr(self.db, "shift_migration_count", 0)
        self.current_year = date.today().year
        self.current_month = date.today().month
        self._init_ui()

    def _load_crews(self) -> dict[int, str]:
        return self.db.get_all_crews()

    def _save_crew(self, person_id: int, crew: str) -> None:
        self.db.save_crew(person_id, crew)

    def _save_shift(self, person_id: int, day_str: str, shift: str,
                    hours: float | None = None) -> None:
        self.db.set_shift(person_id, day_str, shift, hours=hours)

    def _get_weekend_fill_enabled(self) -> bool:
        """Ставить ли «В» (выходной) в субботы/воскресенья/праздники
        сотрудникам вне караулов при «Заполнить месяц» (по умолчанию — да)."""
        return self.db.get_schedule_setting(self.WEEKEND_FILL_KEY, "1") != "0"

    def _set_weekend_fill_enabled(self, enabled: bool) -> None:
        self.db.set_schedule_setting(self.WEEKEND_FILL_KEY, "1" if enabled else "0")

    def _on_weekend_fill_toggled(self, enabled: bool) -> None:
        """Кнопка «В в выходные»: сохраняет настройку и подсказывает пересчёт."""
        self._set_weekend_fill_enabled(enabled)
        InfoBar.info(
            title="Выходные дни",
            content=("«Заполнить месяц» будет ставить «В» всем сотрудникам: вне "
                     "караулов — в субботы/воскресенья/праздники, караульным — "
                     "в дни между сменами."
                     if enabled else
                     "«Заполнить месяц» оставит нерабочие дни пустыми."),
            isClosable=True, position=InfoBarPosition.TOP, duration=3000,
            parent=self.window())

    def _clear_month(self) -> None:
        self.db.clear_month(self.current_year, self.current_month)

    def fill_month(self, last_day: int | None = None) -> None:
        """Расставляет смены: караулы — по ротации «сутки через трое»
        от даты дежурства 1 караула, вне караулов — «Я» по рабочим дням
        производственного календаря. Выходной «В» ставится всем сотрудникам:
        вне караулов — в субботы/воскресенья и праздники, караульным — в дни
        между сменами (кроме дня сдачи смены, 8 ч). Кнопка «В в выходные»
        выключает эту отметку. last_day — до какого числа заполнять:
        None — весь месяц, 15 — только первую половину (1–15-е);
        дни после last_day не изменяются. Расчёт в памяти + одна транзакция записи."""
        year, month = self.current_year, self.current_month
        days_in_month = calendar.monthrange(year, month)[1]
        last_day = min(last_day, days_in_month) if last_day else days_in_month
        day_range = None if last_day >= days_in_month else (1, last_day)
        people = [r[0] for r in self.db.get_all_people_brief()]
        crews = self._load_crews()
        anchor_date = self._get_first_crew_date_setting()
        holidays = self._get_holidays()
        existing = self.db.get_shifts_for_month(year, month)
        vacation_days = self._vacation_days_map(year, month)
        protected_rows = []
        new_rows = []
        for d in range(1, last_day + 1):
            day_date = date(year, month, d)
            day_str = f"{year:04d}-{month:02d}-{d:02d}"
            for pid in people:
                cur = existing.get((pid, day_str))
                if is_protected(cur):
                    # Ручные нерабочие коды (ОТ, К, Б, В, …) сохраняются как есть.
                    protected_rows.append((pid, day_str, cur))
                    continue
                if (pid, day_str) in vacation_days:
                    # День отпуска/командировки: смену не ставим — код «ОТ»/«К»
                    # появится при загрузке графика.
                    continue
                crew = crews.get(pid, "")
                if crew:
                    shift = self._crew_for_day(crew, day_date, anchor_date)
                    if not shift and self._get_weekend_fill_enabled():
                        # День после смены — рабочий (сдача, 8 ч): «В» не ставим.
                        prev_date = day_date - timedelta(days=1)
                        if not self._crew_for_day(crew, prev_date, anchor_date):
                            shift = WEEKEND_CODE
                else:
                    shift = self._noncrew_shift_for_day(day_date, holidays)
                    if not shift and self._get_weekend_fill_enabled():
                        # Суббота/воскресенье или праздник — выходной «В» (26),
                        # чтобы не заполнять их в табеле вручную.
                        shift = WEEKEND_CODE
                if shift:
                    new_rows.append((pid, day_str, shift))

        self.db.replace_month_shifts(year, month, new_rows, protected_rows,
                                     day_range=day_range)
        self.load_schedule()

    def _init_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 12, 24, 8)
        layout.setSpacing(10)

        # Панель навигации и действий — FlowLayout: при узком (неразвёрнутом)
        # окне кнопки переносятся на следующую строку, а не сжимаются с
        # обрезанным текстом («Праздники», «Заполнить месяц», «Экспорт табеля»…).
        nav_widget = QWidget()
        nav = FlowLayout(nav_widget, h_spacing=6, v_spacing=6)
        self.btn_prev = PushButton("◀")
        self.btn_prev.setFixedWidth(40)
        self.btn_prev.clicked.connect(self.prev_month)
        self.btn_next = PushButton("▶")
        self.btn_next.setFixedWidth(40)
        self.btn_next.clicked.connect(self.next_month)
        self.month_combo = QComboBox()
        self.month_combo.addItems(MONTH_NAMES)
        self.month_combo.setCurrentIndex(self.current_month - 1)
        self.month_combo.currentIndexChanged.connect(self.on_month_changed)
        self.year_spin = QSpinBox()
        self.year_spin.setRange(2000, 2100)
        self.year_spin.setValue(self.current_year)
        self.year_spin.valueChanged.connect(self.on_month_changed)
        self.btn_today = PushButton("Сегодня")
        self.btn_today.clicked.connect(self.go_today)
        self.btn_holidays = PushButton(FIF.CALENDAR, "Праздники")
        self.btn_holidays.clicked.connect(self.open_holidays)
        self.btn_holidays.setToolTip("Праздничные дни: в них сотрудники вне караулов не работают")
        self.btn_norms = PushButton(FIF.TILES, "Нормы должностей")
        self.btn_norms.clicked.connect(self.open_position_norms)
        self.btn_norms.setToolTip(
            "Норма рабочих часов в неделю по должностям: месячная норма и "
            "отклонение от фактических часов в графике")
        self.btn_fill = PushButton(FIF.PLAY, "Заполнить месяц")
        self.btn_fill.setToolTip(
            "Расставить смены на весь месяц: караулы — «сутки через трое» "
            "от даты дежурства 1 караула, вне караулов — Я по рабочим дням "
            "производственного календаря, выходные/праздники — «В».")
        self.btn_fill.clicked.connect(self.fill_month)
        self.btn_weekend_fill = PushButton(FIF.CHECKBOX, "В в выходные")
        self.btn_weekend_fill.setCheckable(True)
        self.btn_weekend_fill.setChecked(self._get_weekend_fill_enabled())
        self.btn_weekend_fill.setToolTip(
            "«Заполнить месяц» ставит «В» (26, выходной) всем сотрудникам: "
            "вне караулов — в субботы/воскресенья/праздники, караульным — "
            "в дни между сменами (день сдачи смены не отмечается).")
        self.btn_weekend_fill.toggled.connect(self._on_weekend_fill_toggled)
        self.btn_export = PushButton(FIF.SAVE, "Экспорт табеля")
        self.btn_export.setToolTip("Сохранить табель в Excel: условные обозначения + коды и часы по дням")
        self.btn_export.clicked.connect(self.export_timesheet)
        self.btn_export_half = PushButton(FIF.SAVE, "Экспорт 1–15")
        self.btn_export_half.setToolTip(
            "Сохранить табель только за первую половину месяца (1–15-е): "
            "в шаблоне дни 16+ скрываются, в программной форме — 15 колонок дней.")
        self.btn_export_half.clicked.connect(lambda: self.export_timesheet(first_half=True))
        self.btn_clear = PushButton(FIF.DELETE, "Очистить месяц")
        self.btn_clear.clicked.connect(self.clear_month)
        nav.addWidget(self.btn_prev)
        nav.addWidget(self.month_combo)
        nav.addWidget(self.year_spin)
        nav.addWidget(self.btn_next)
        nav.addWidget(self.btn_today)
        nav.addWidget(self.btn_holidays)
        nav.addWidget(self.btn_norms)
        nav.addWidget(self.btn_fill)
        nav.addWidget(self.btn_weekend_fill)
        nav.addWidget(self.btn_export)
        nav.addWidget(self.btn_export_half)
        nav.addWidget(self.btn_clear)
        layout.addWidget(nav_widget)

        self.table = QTableWidget()
        # Заголовок с выделением выходных/праздничных чисел и сегодняшнего дня
        # (QSS перекрывает фон/цвет ячеек заголовка, поэтому рисует он сам).
        self.table.setHorizontalHeader(ScheduleHeaderView(self.table))
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.cellClicked.connect(self.cycle_cell)
        self.table.cellDoubleClicked.connect(self._on_cell_double_clicked)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_shift_menu)
        layout.addWidget(self.table, 1)

        self.legend_label = QLabel(
            "Я (01) — работа в дневное время (зелёный)    В (26) — выходной (серый)    "
            "ОТ (09) — отпуск (оранжевый)    Б (19) — больничный (красный)    "
            "ОВ (27) — дополнительные выходные (оплачиваемые).\n"
            "Левый клик циклит частые коды (пусто → Я → В → ОТ → Б), правый клик — весь реестр "
            "табельных кодов Госкомстата и пункт «Задать часы за день…» (например, при выходе "
            "в свой выходной — часы учтутся в табеле). Колонка сегодняшнего дня выделена синим.\n"
            "Клик по столбцу «Караул» — К1/К2/К3/К4, пустое значение снимает караул. "
            "«Заполнить месяц»: караулы — «сутки через трое» от даты дежурства 1 караула "
            "(К1 → К2 → К3 → К4), вне караулов — Я по рабочим дням производственного календаря; "
            "выходной «В» ставится всем — вне караулов в субботы/воскресенья/праздники, "
            "караульным в дни между сменами (кроме дня сдачи смены). Кнопка «В в выходные» "
            "выключает эту отметку.\n"
            "«Экспорт табеля» — весь месяц, «Экспорт 1–15» — только первая половина.\n"
            "«Норма» — месячная норма часов по должности (кнопка «Нормы должностей»): "
            "по производственному календарю; «Откл.» — разница фактических часов с ней: "
            "переработка (оранжевый), недоработка (красный).")
        layout.addWidget(self.legend_label)
        self._add_first_crew_date_edit(layout)
        guard_wheel(self)

    def _set_period(self, month: int, year: int) -> None:
        self.current_month, self.current_year = month, year
        self.month_combo.blockSignals(True)
        self.month_combo.setCurrentIndex(month - 1)
        self.month_combo.blockSignals(False)
        self.year_spin.blockSignals(True)
        self.year_spin.setValue(year)
        self.year_spin.blockSignals(False)
        self.load_schedule()

    def prev_month(self) -> None:
        m, y = self.current_month - 1, self.current_year
        if m == 0:
            m, y = 12, y - 1
        self._set_period(m, y)

    def next_month(self) -> None:
        m, y = self.current_month + 1, self.current_year
        if m == 13:
            m, y = 1, y + 1
        self._set_period(m, y)

    def go_today(self) -> None:
        today = date.today()
        self._set_period(today.month, today.year)

    def on_month_changed(self) -> None:
        self.current_month = self.month_combo.currentIndex() + 1
        self.current_year = self.year_spin.value()
        self.load_schedule()

    def clear_month(self) -> None:
        confirm = MessageBox(
            "Очистить месяц?",
            f"Удалить все отметки смен за {self.month_combo.currentText().lower()} {self.current_year}?\n"
            "Назначения караулов сохранятся.",
            self.window())
        confirm.yesButton.setText("Удалить")
        confirm.cancelButton.setText("Отмена")
        if confirm.exec():
            self._clear_month()
            self.load_schedule()

    def open_holidays(self) -> None:
        """Настройка праздничных дней; после сохранения обновляет заголовок графика."""
        dlg = HolidaysDialog(sorted(self._get_holidays()), self.window())
        if not dlg.exec():
            return
        self.db.set_holidays(dlg.holidays)
        self._holidays_cache = set(dlg.holidays)
        self.load_schedule()
        InfoBar.info(
            title="Праздники сохранены",
            content="Нажмите «Заполнить месяц», чтобы пересчитать смены сотрудников вне караулов.",
            isClosable=True, position=InfoBarPosition.TOP, duration=4000, parent=self.window())

    def open_position_norms(self) -> None:
        """Настройка норм часов в неделю по должностям; пересчитывает график."""
        dlg = PositionNormsDialog(
            self._get_position_norms(), self.db.get_positions_map().values(), self.window())
        if not dlg.exec():
            return
        self.db.set_position_norms(dlg.norms)
        self._norms_cache = None
        self.load_schedule()
        InfoBar.info(
            title="Нормы должностей сохранены",
            content="Колонки «Норма» и «Откл.» пересчитаны по новым значениям.",
            isClosable=True, position=InfoBarPosition.TOP, duration=3000, parent=self.window())

    def _get_position_norms(self) -> dict[str, int]:
        """Нормы ч/нед по должностям; кэшируется, как праздники и дата дежурства К1."""
        if self._norms_cache is None:
            self._norms_cache = self.db.get_position_norms()
        return self._norms_cache

    def _vacation_days_map(self, year: int, month: int) -> dict:
        """{(person_id, 'YYYY-MM-DD'): 'ОТ'|'К'} — дни отпусков и командировок.

        Отпуск показывается кодом «ОТ», командировка (vacations.vacation_type
        = «Командировка», добавленная в «Графике отпусков») — кодом «К».
        """
        result = {}
        m_start = date(year, month, 1)
        m_end = date(year, month, calendar.monthrange(year, month)[1])
        years = {year}
        if month == 1:
            years.add(year - 1)
        for y in years:
            for row in self.db.get_vacations_for_year(y):
                pid = row[1]
                vtype = str(row[4]) if len(row) > 4 else ""
                code = "К" if vtype == BUSINESS_TRIP_TYPE else "ОТ"
                try:
                    s = date.fromisoformat(str(row[2])[:10])
                    e = date.fromisoformat(str(row[3])[:10])
                except ValueError:
                    continue
                d = max(s, m_start)
                e2 = min(e, m_end)
                while d <= e2:
                    result[(pid, d.isoformat())] = code
                    d += timedelta(days=1)
        return result

    def _short_days_in_month(self) -> set:
        """Номера сокращённых предпраздничных дней месяца (по календарю)."""
        days_in_month = calendar.monthrange(self.current_year, self.current_month)[1]
        return {
            d for d in range(1, days_in_month + 1)
            if is_short(date(self.current_year, self.current_month, d))
        }

    def _month_work_days(self) -> int:
        """Рабочих дней месяца по производственному календарю (минус ручные праздники)."""
        return workdays_in_month(self.current_year, self.current_month,
                                 self._get_holidays())

    def _month_norm(self, week_hours: int | None) -> float | None:
        """Норма часов месяца по производственному календарю (до 0.1 ч)."""
        if not week_hours or week_hours <= 0:
            return None
        return round(month_norm(self.current_year, self.current_month, week_hours,
                                self._get_holidays()), 1)

    @staticmethod
    def _fmt_hours(value: float | int) -> str:
        """Часы с одним знаком после запятой без лишних нулей: 168.0 → «168»."""
        text = f"{float(value):.1f}".rstrip("0").rstrip(".")
        return "0" if text in ("", "-", "-0") else text

    def _apply_deviation(self, dev_item: QTableWidgetItem, fact_hours: float, norm_value: float) -> None:
        """Заполняет ячейку «Откл.»: факт − норма, цвет по знаку."""
        dev = round(fact_hours - norm_value, 1)
        if dev > 0:
            dev_item.setText("+" + self._fmt_hours(dev))
            dev_item.setBackground(QColor(*self.DEV_OVER_COLOR, 80))
        elif dev < 0:
            dev_item.setText("-" + self._fmt_hours(-dev))
            dev_item.setBackground(QColor(*self.DEV_UNDER_COLOR, 80))
        else:
            dev_item.setText("0")
            dev_item.setBackground(QBrush())
        dev_item.setToolTip(
            f"Факт − норма: {self._fmt_hours(fact_hours)} − "
            f"{self._fmt_hours(norm_value)} = {self._fmt_hours(dev)} ч")

    def _set_norm_cells(self, row: int, norm_col: int, dev_col: int, position: str, fact_hours: float) -> None:
        """Создаёт ячейки «Норма» и «Откл.» строки по должности сотрудника."""
        week_hours = self._get_position_norms().get(position or "")
        norm_value = self._month_norm(week_hours)
        norm_item = QTableWidgetItem(
            "—" if norm_value is None else self._fmt_hours(norm_value))
        norm_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        if norm_value is None:
            norm_item.setToolTip(
                f"Должность: {position or 'не указана'}. Норма не задана "
                "(кнопка «Нормы должностей»).")
        else:
            norm_item.setData(Qt.ItemDataRole.UserRole, norm_value)
            norm_item.setToolTip(
                f"Должность: {position}. Норма по производственному календарю "
                f"({week_hours} ч/нед, {self._month_work_days()} раб. дн.) = "
                f"{self._fmt_hours(norm_value)} ч")
        self.table.setItem(row, norm_col, norm_item)

        dev_item = QTableWidgetItem("—")
        dev_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        if norm_value is not None:
            self._apply_deviation(dev_item, fact_hours, norm_value)
        else:
            dev_item.setToolTip(f"Должность «{position or '—'}» без нормы часов")
        self.table.setItem(row, dev_col, dev_item)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.load_schedule()
        if self._migration_notice:
            count, self._migration_notice = self._migration_notice, 0
            InfoBar.info(
                title="Коды смен обновлены",
                content=f"Старые коды переведены в табельные (Р → Я, О → ОТ): {count} записей.",
                isClosable=True, position=InfoBarPosition.TOP, duration=5000, parent=self.window())

    def _is_today(self, day: int) -> bool:
        """True, если число day попадает на сегодняшнюю дату в показанном месяце."""
        today = date.today()
        return (today.year == self.current_year and today.month == self.current_month
                and today.day == day)

    def _day_background(self, day: int) -> QColor | None:
        """Фон ячейки дня: сегодня — синий, выходной — серый, будни — None."""
        if self._is_today(day):
            return QColor(*self.TODAY_COLOR, 40)
        if is_dayoff(date(self.current_year, self.current_month, day),
                     self._get_holidays()):
            return QColor(*self.WEEKEND_COLOR, 24)
        return None

    def _set_cell_font(self, item: QTableWidgetItem, emphasized: bool) -> None:
        """Жирный увеличенный шрифт для заполненной ячейки, обычный — для пустой."""
        f = item.font()
        f.setBold(emphasized)
        size = self.table.font().pointSize()
        f.setPointSize(12 if emphasized else (size if size > 0 else 12))
        item.setFont(f)

    # Отступы секции шапки задаёт тема: QHeaderView::section { padding: 8px 9px }.
    HEADER_H_PADDING = 26   # 9 px слева + 9 px справа + запас на жирный шрифт/рамку
    HEADER_V_PADDING = 24   # 8 px сверху + 8 px снизу + рамка
    DAY_COLUMN_WIDTH = 44
    MIN_COLUMN_WIDTH = 40

    def _fit_header(self, days_in_month: int) -> None:
        """Геометрия шапки по метрикам шрифта темы.

        Высота — две строки (число + день недели) плюс отступы QSS, иначе
        «Караул» и дни недели обрезаются снизу; ширины колонок — по тексту
        заголовка, иначе «Раб. дней» элидится в «…б. дней».
        """
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignCenter)
        header.setMinimumSectionSize(self.MIN_COLUMN_WIDTH)
        header.setStretchLastSection(False)
        fm = QFontMetrics(header.font())
        pad = self.HEADER_H_PADDING
        day_width = max(self.DAY_COLUMN_WIDTH, fm.horizontalAdvance("Сб") + pad)
        self.table.setColumnWidth(0, max(220, fm.horizontalAdvance("Фамилия Имя Отчество") + pad))
        self.table.setColumnWidth(1, max(70, fm.horizontalAdvance("Караул") + pad))
        total_col, hours_col = days_in_month + 2, days_in_month + 3
        norm_col, dev_col = days_in_month + 4, days_in_month + 5
        self.table.setColumnWidth(total_col, max(64, fm.horizontalAdvance("дней") + pad))
        self.table.setColumnWidth(hours_col, max(64, fm.horizontalAdvance("Часы") + pad))
        self.table.setColumnWidth(norm_col, max(64, fm.horizontalAdvance("Норма") + pad))
        self.table.setColumnWidth(dev_col, max(64, fm.horizontalAdvance("Откл.") + pad))
        for d in range(1, days_in_month + 1):
            self.table.setColumnWidth(d + 1, day_width)
        header.setFixedHeight(max(48, 2 * fm.lineSpacing() + self.HEADER_V_PADDING))

    def load_schedule(self) -> None:
        days_in_month = calendar.monthrange(self.current_year, self.current_month)[1]
        people = self.db.get_all_people_brief()
        shifts = self.db.get_shifts_for_month(self.current_year, self.current_month)
        crews = self._load_crews()

        # Сортировка: сначала сотрудники «на пятидневке» (без караула) —
        # по рангу должности (начальник → заместитель → …), затем караулы
        # К1, К2, К3, К4; внутри групп — по ФИО.
        from app.core.database import DEFAULT_POSITIONS

        # Ранг должности: ищем совпадение по ключевому слову (начало строки),
        # чтобы «Водитель автомобиля (пожарного)» попадал в группу Водителя,
        # а «Диспетчер пожарной связи» — в группу Диспетчера.
        def _rank(pos: str) -> int:
            pos = (pos or "").lower()
            for i, name in enumerate(DEFAULT_POSITIONS):
                if pos.startswith(name.lower()) or name.lower() in pos:
                    return i
            return len(DEFAULT_POSITIONS)

        positions_map = self.db.get_positions_map()
        crew_order = {c: i for i, c in enumerate(self.CREW_CYCLE)}

        def _crew_key(pid: int) -> int:
            crew = crews.get(pid, "")
            if not crew:
                return 0  # без караула — вверху
            return 1 + crew_order.get(crew, len(self.CREW_CYCLE))

        def _position_key(pid: int) -> int:
            return _rank(positions_map.get(pid, "") or "")

        # Сортировка: группа (пятидневка / караул), затем должность, затем ФИО.
        people = sorted(
            people,
            key=lambda p: (
                _crew_key(p[0]),
                _position_key(p[0]),
                " ".join(x for x in p[1:] if x),
            ),
        )
        holidays = self._get_holidays()
        self._short_days = self._short_days_in_month()
        self.table.setUpdatesEnabled(False)

        headers = ["ФИО", "Караул"] + [
            f"{d}\n{self.WD_NAMES[calendar.weekday(self.current_year, self.current_month, d)]}"
            for d in range(1, days_in_month + 1)
        ] + ["Раб.\nдней", "Часы", "Норма", "Откл."]
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.setRowCount(len(people))
        self._fit_header(days_in_month)
        total_col, hours_col = days_in_month + 2, days_in_month + 3
        norm_col, dev_col = days_in_month + 4, days_in_month + 5
        hours_header = self.table.horizontalHeaderItem(hours_col)
        if hours_header is not None:
            hours_header.setToolTip(self.SHIFT_HOURS_TOOLTIP)
        norm_header = self.table.horizontalHeaderItem(norm_col)
        if norm_header is not None:
            norm_header.setToolTip(self.NORM_COLUMN_TOOLTIP)
        dev_header = self.table.horizontalHeaderItem(dev_col)
        if dev_header is not None:
            dev_header.setToolTip(self.DEV_COLUMN_TOOLTIP)
        marks = {}
        for d in range(1, days_in_month + 1):
            h_item = self.table.horizontalHeaderItem(d + 1)
            day_date = date(self.current_year, self.current_month, d)
            if is_dayoff(day_date, holidays):
                # Выходной/праздник: число месяца — красным жирным на жёлтом фоне.
                h_item.setForeground(QColor(198, 40, 40))
                h_item.setBackground(QColor(*self.WEEKEND_HEADER_COLOR))
                hf = h_item.font()
                hf.setBold(True)
                h_item.setFont(hf)
                marks[d + 1] = "weekend"
            elif is_short(day_date):
                h_item.setForeground(QColor(230, 126, 34))
            tips = []
            name = holiday_name(day_date)
            if name:
                tips.append(f"Праздник: {name}")
            tf = transfer_from(day_date)
            if tf is not None:
                tips.append(f"Выходной — перенос с {tf:%d.%m.%Y}")
            if is_short(day_date):
                tips.append("Сокращённый предпраздничный рабочий день")
            if f"{self.current_month:02d}-{d:02d}" in holidays:
                tips.append("Дополнительный выходной (настроен вручную)")
            if tips:
                h_item.setToolTip("; ".join(tips))
            if self._is_today(d):
                # Сегодняшний день: синий фон и жирный шрифт в заголовке
                h_item.setBackground(QColor(*self.TODAY_COLOR, 60))
                h_item.setToolTip("Сегодня")
                hf = h_item.font()
                hf.setBold(True)
                h_item.setFont(hf)
                marks[d + 1] = "today"
        # QSS-стиль QHeaderView::section перекрывает фон и цвет ячеек заголовка —
        # помеченные дни (выходные/праздники, сегодня) дорисовывает сам заголовок.
        header = self.table.horizontalHeader()
        if isinstance(header, ScheduleHeaderView):
            header.set_marks(marks)

        positions_map = self.db.get_positions_map()
        norms = self._get_position_norms()
        hours_map = self.db.get_shift_hours(self.current_year, self.current_month)
        vacation_days = self._vacation_days_map(self.current_year, self.current_month)
        for i, (pid, sur, nm, pat) in enumerate(people):
            fio = " ".join(x for x in (sur, nm, pat) if x)
            it = QTableWidgetItem(fio)
            it.setData(Qt.ItemDataRole.UserRole, pid)
            it.setToolTip("Двойной клик — открыть карточку сотрудника")
            self.table.setItem(i, 0, it)
            crew = crews.get(pid, "")
            crew_item = QTableWidgetItem(crew)
            crew_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if crew:
                self._set_cell_font(crew_item, True)
            if crew in self.CREW_COLORS:
                r, g, b = self.CREW_COLORS[crew]
                crew_item.setBackground(QColor(r, g, b, 90))
            self.table.setItem(i, 1, crew_item)
            for d in range(1, days_in_month + 1):
                day_str = f"{self.current_year:04d}-{self.current_month:02d}-{d:02d}"
                # Пустые дни, попадающие в отпуск, показываются как «ОТ».
                sh = (shifts.get((pid, day_str), "")
                      or vacation_days.get((pid, day_str), ""))
                cell = QTableWidgetItem(sh)
                cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                h = hours_map.get((pid, day_str))
                if h is not None:
                    cell.setData(self.HOURS_DATA_ROLE, h)
                self._style_shift_cell(cell, sh, d)
                self.table.setItem(i, d + 1, cell)
            # Часы за рабочий день по норме должности (40 ч/нед — 8, 36 — 7,2).
            day_hours = noncrew_day_hours(norms.get(positions_map.get(pid, "") or ""))
            fact_hours, work_count = self._compute_row_hours(i, day_hours, bool(crew))
            cnt = QTableWidgetItem(str(work_count))
            cnt.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(i, total_col, cnt)
            hrs = QTableWidgetItem(self._fmt_hours(fact_hours))
            hrs.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            hrs.setToolTip(self.SHIFT_HOURS_TOOLTIP)
            self.table.setItem(i, hours_col, hrs)
            self._set_norm_cells(i, norm_col, dev_col,
                                 positions_map.get(pid, ""), fact_hours)
        self.table.setUpdatesEnabled(True)

    def _on_cell_double_clicked(self, row: int, col: int) -> None:
        """Двойной клик по ФИО открывает карточку сотрудника.

        После сохранения карточки график перечитывается (ФИО, должность,
        караул, отпуск), а вкладка «Люди» — обновляется, если она загружена.
        """
        if col != 0:
            return
        item = self.table.item(row, 0)
        if item is None:
            return
        person_id = item.data(Qt.ItemDataRole.UserRole)
        if person_id is None:
            return
        person = self.db.get_person(int(person_id))
        if not person:
            return

        from app.people.person_card_dialog import PersonCardDialog
        dlg = PersonCardDialog(self.db, self.window(), person)
        if not dlg.exec():
            return

        self.load_schedule()
        people_page = getattr(self.window(), "people_interface", None)
        if people_page is not None and hasattr(people_page, "load_people"):
            people_page.load_people()

    def cycle_cell(self, row: int, col: int) -> None:
        if col == 0 or col >= self.table.columnCount() - 4:
            return
        fio_item = self.table.item(row, 0)
        if not fio_item:
            return
        person_id = fio_item.data(Qt.ItemDataRole.UserRole)
        cell = self.table.item(row, col)
        if cell is None:
            return
        if col == 1:
            cur = cell.text()
            if cur in self.CREW_CLICK_CYCLE:
                nxt = self.CREW_CLICK_CYCLE[
                    (self.CREW_CLICK_CYCLE.index(cur) + 1) % len(self.CREW_CLICK_CYCLE)
                ]
            else:
                nxt = self.CREW_CYCLE[0]
            cell.setText(nxt)
            self._set_cell_font(cell, bool(nxt))
            if nxt in self.CREW_COLORS:
                r, g, b = self.CREW_COLORS[nxt]
                cell.setBackground(QColor(r, g, b, 90))
            else:
                cell.setBackground(QBrush())
            self._save_crew(person_id, nxt)
            self._recount_row(row)
            return
        d = col - 1
        cur = cell.text()
        if cur in self.SHIFT_CYCLE:
            nxt = self.SHIFT_CYCLE[(self.SHIFT_CYCLE.index(cur) + 1) % len(self.SHIFT_CYCLE)]
        else:
            nxt = self.SHIFT_CYCLE[1]
        day_str = f"{self.current_year:04d}-{self.current_month:02d}-{d:02d}"
        cell.setText(nxt)
        self._style_shift_cell(cell, nxt, d)
        self._save_shift(person_id, day_str, nxt)
        self._recount_row(row)

    def _style_shift_cell(self, cell: QTableWidgetItem, code: str, day: int) -> None:
        """Шрифт, фон и тултип ячейки дня по табельному коду (реестр shift_codes).

        Пустая ячейка: фон дня (сегодня — синий, выходной — серый), тултип «Сегодня».
        Заполненная: цвет из реестра и тултип «Я (01) — наименование»; если вручную
        заданы часы за день — «…; отработано X ч».
        """
        self._set_cell_font(cell, bool(code))
        if code:
            r, g, b = color_of(code)
            cell.setBackground(QColor(r, g, b, 80))
            tip = tooltip_of(code)
            h = cell.data(self.HOURS_DATA_ROLE)
            if h is not None:
                tip += f"; отработано {h:g} ч"
            if self._is_today(day):
                tip += " (сегодня)"
            cell.setToolTip(tip)
        else:
            bg = self._day_background(day)
            cell.setBackground(bg if bg is not None else QBrush())
            cell.setToolTip("Сегодня" if self._is_today(day) else "")

    def _compute_row_hours(self, row: int, day_hours: float, crew: bool):
        """(факт_часы, раб_дней) строки по ячейкам таблицы.

        Учитывает норму должности (day_hours), сокращённые дни, введённые вручную
        часы (HOURS_DATA_ROLE) и оплачиваемые нерабочие дни (К/Б/ОТ — по норме
        дня, кроме выходных и нерабочих праздничных дней — там только код);
        для караульного день с ручными часами не порождает «следующий день».
        """
        stored = {}
        base_codes = {}
        paid_hours = 0.0
        work_count = 0
        total_col = self.table.columnCount() - 4
        for col in range(2, total_col):
            it = self.table.item(row, col)
            if it is None:
                continue
            code = it.text()
            if not code:
                continue
            if code in WORK_CODES:
                work_count += 1
                d = col - 1
                h = it.data(self.HOURS_DATA_ROLE)
                if h is not None:
                    stored[d] = h
                else:
                    base_codes[d] = code
            elif code in PAID_ABSENCE_CODES:
                # К, Б, ОТ считаются по норме дня (8 / 7,2 ч), но в выходные
                # и нерабочие праздничные дни — только код, без часов.
                if is_dayoff(
                        date(self.current_year, self.current_month, col - 1),
                        self._get_holidays()):
                    continue
                paid_hours += day_hours
        days_in_month = calendar.monthrange(self.current_year, self.current_month)[1]
        hours = day_hours_for_month(base_codes, crew, days_in_month,
                                    self._short_days, day_hours)
        hours.update(stored)
        return sum(hours.values()) + paid_hours, work_count

    def _recount_row(self, row: int) -> None:
        """Пересчитывает «Раб. дней», «Часы» и «Откл.» строки после изменения смены/караула."""
        total_col, hours_col = self.table.columnCount() - 4, self.table.columnCount() - 3
        norm_col, dev_col = self.table.columnCount() - 2, self.table.columnCount() - 1
        crew = ""
        crew_item = self.table.item(row, 1)
        if crew_item:
            crew = crew_item.text()
        # Часы за рабочий день по норме должности (40 ч/нед — 8, 36 — 7,2).
        positions_map = self.db.get_positions_map()
        fio_item = self.table.item(row, 0)
        pid = fio_item.data(Qt.ItemDataRole.UserRole) if fio_item else None
        day_hours = noncrew_day_hours(
            self._get_position_norms().get(positions_map.get(pid, "") or ""))
        fact_hours, work_count = self._compute_row_hours(row, day_hours, bool(crew))
        cnt_item = self.table.item(row, total_col)
        if cnt_item is not None:
            cnt_item.setText(str(work_count))
        hours_item = self.table.item(row, hours_col)
        if hours_item is not None:
            hours_item.setText(self._fmt_hours(fact_hours))
        norm_item = self.table.item(row, norm_col)
        dev_item = self.table.item(row, dev_col)
        if dev_item is None:
            return
        norm_value = norm_item.data(Qt.ItemDataRole.UserRole) if norm_item else None
        if norm_value is None:
            dev_item.setText("—")
            dev_item.setToolTip("")
            dev_item.setBackground(QBrush())
        else:
            self._apply_deviation(dev_item, fact_hours, norm_value)

    def _show_shift_menu(self, pos: QPoint) -> None:
        """Контекстное меню по правому клику: весь реестр табельных кодов."""
        cell = self.table.itemAt(pos)
        if cell is None:
            return
        col = cell.column()
        if col < 2 or col >= self.table.columnCount() - 4:
            return  # только колонки дней
        row = cell.row()
        fio_item = self.table.item(row, 0)
        if not fio_item:
            return
        menu = QMenu(self)
        menu.addAction("— очистить").triggered.connect(
            partial(self._apply_shift_code, row, col, ""))
        menu.addSeparator()
        for code, num, name, _is_work, _color in SHIFT_CODES:
            act = menu.addAction(f"{code} ({num}) — {name}")
            act.setCheckable(True)
            act.setChecked(cell.text() == code)
            act.triggered.connect(partial(self._apply_shift_code, row, col, code))
        menu.addSeparator()
        menu.addAction("Задать часы за день…").triggered.connect(
            partial(self._ask_set_hours, row, col))
        menu.addAction("Сбросить часы за день").triggered.connect(
            partial(self._clear_hours, row, col))
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _ask_set_hours(self, row: int, col: int) -> None:
        """Ввод фактически отработанных часов за день (например, выход в свой
        выходной): часы сохраняются в БД и учитываются в табеле."""
        cell = self.table.item(row, col)
        if cell is None:
            return
        if cell.text() not in WORK_CODES:
            InfoBar.warning(
                title="Сначала укажите код",
                content="Задайте код дня (например, РВ — работа в выходной), "
                        "затем введите часы.",
                isClosable=True, position=InfoBarPosition.TOP, duration=3000,
                parent=self.window())
            return
        fio_item = self.table.item(row, 0)
        if not fio_item:
            return
        person_id = fio_item.data(Qt.ItemDataRole.UserRole)
        d = col - 1
        day_str = f"{self.current_year:04d}-{self.current_month:02d}-{d:02d}"
        current = cell.data(self.HOURS_DATA_ROLE) or 0.0
        value, ok = QInputDialog.getDouble(
            self, "Часы за день",
            f"Фактически отработанные часы {d} числа:",
            float(current), 0.0, 24.0, 1)
        if not ok:
            return
        self._save_shift(person_id, day_str, cell.text(), hours=value)
        cell.setData(self.HOURS_DATA_ROLE, value)
        self._style_shift_cell(cell, cell.text(), d)
        self._recount_row(row)

    def _clear_hours(self, row: int, col: int) -> None:
        """Сбрасывает введённые вручную часы за день (часы снова по норме)."""
        cell = self.table.item(row, col)
        if cell is None:
            return
        fio_item = self.table.item(row, 0)
        if not fio_item:
            return
        person_id = fio_item.data(Qt.ItemDataRole.UserRole)
        d = col - 1
        day_str = f"{self.current_year:04d}-{self.current_month:02d}-{d:02d}"
        self.db.clear_shift_hours(person_id, day_str)
        cell.setData(self.HOURS_DATA_ROLE, None)
        self._style_shift_cell(cell, cell.text(), d)
        self._recount_row(row)

    def _apply_shift_code(self, row: int, col: int, code: str) -> None:
        """Устанавливает код смены из контекстного меню и сохраняет его в БД."""
        if col < 2 or col >= self.table.columnCount() - 4:
            return
        fio_item = self.table.item(row, 0)
        if not fio_item:
            return
        person_id = fio_item.data(Qt.ItemDataRole.UserRole)
        cell = self.table.item(row, col)
        if cell is None:
            return
        d = col - 1
        day_str = f"{self.current_year:04d}-{self.current_month:02d}-{d:02d}"
        cell.setText(code)
        self._style_shift_cell(cell, code, d)
        self._save_shift(person_id, day_str, code)
        self._recount_row(row)

    def export_timesheet(self, first_half: bool = False) -> None:
        """Экспорт табеля за выбранный месяц в Excel.

        Формирование книги выполняется в фоновом потоке (_TimesheetExportWorker),
        чтобы окно не зависало. first_half=True — только первая половина (1–15).
        """
        from app.schedule.timesheet_export import get_export_path

        path = get_export_path(self.db, self.window(), self.current_year,
                               self.current_month, first_half=first_half)
        if not path:
            return
        InfoBar.info(
            title="Формирование табеля",
            content="Табель готовится в фоновом режиме…",
            isClosable=False, position=InfoBarPosition.TOP, duration=1500,
            parent=self.window())
        worker = _TimesheetExportWorker(self.db, self.current_year, self.current_month,
                                        path, first_half=first_half)
        worker.done.connect(self._on_timesheet_exported)
        worker.failed.connect(self._on_timesheet_export_failed)
        # Храним ссылку, чтобы поток не удалился сборщиком мусора.
        self._timesheet_worker = worker
        worker.start()

    def _on_timesheet_exported(self, result) -> None:
        path, fell_back = result
        if fell_back:
            # «Шаблон короче месяца» возможно только при экспорте полного месяца
            # (для 1–15 шаблон с ≥15 колонками дней всегда подходит).
            days = calendar.monthrange(self.current_year, self.current_month)[1]
            InfoBar.warning(
                title="Табель сохранён (программная форма)",
                content=(f"{path}\nВыбранный шаблон Т-12 короче месяца "
                         f"({MONTH_NAMES[self.current_month - 1].lower()} "
                         f"{self.current_year} — {days} дней). Сохранена программная "
                         "форма: колонок дней ровно столько, сколько в месяце."),
                isClosable=True, position=InfoBarPosition.TOP, duration=6000,
                parent=self.window())
        else:
            InfoBar.success(title="Табель сохранён", content=path, isClosable=True,
                            position=InfoBarPosition.TOP, duration=5000,
                            parent=self.window())

    def _on_timesheet_export_failed(self, message: str) -> None:
        InfoBar.error(title="Ошибка формирования табеля", content=message,
                      isClosable=True, position=InfoBarPosition.TOP, duration=6000,
                      parent=self.window())


