"""Модуль «График отпусков» в стиле вкладки «Люди»: верхняя панель действий,
панель «Поиск и фильтрация», слева две вкладки (график на год и личный состав),
справа — карточка сотрудника с его периодами отпуска, внизу — строка состояния."""
import calendar
import logging
import os
import sys
from datetime import date, timedelta

if __package__ in (None, ""):
    # Прямой запуск файла (python app/vacation/vacation_page.py): в sys.path
    # попадает папка модуля, а не корень проекта — добавляем корень вручную,
    # иначе пакет app не импортируется.
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__)))))

from PyQt6.QtCore import Qt, QRectF, QTimer
from PyQt6.QtGui import QColor, QPainter, QPen, QBrush, QPainterPath, QShowEvent
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTabWidget, QTableWidget, QTableWidgetItem,
    QLabel, QComboBox, QSpinBox, QSplitter, QHeaderView, QAbstractItemView,
    QGroupBox, QStyledItemDelegate, QScrollArea, QFrame, QSizePolicy, QStatusBar, QCheckBox,
    QFileDialog
)
from qfluentwidgets import (
    PushButton, PrimaryPushButton, SearchLineEdit, InfoBar, InfoBarPosition,
    MessageBox, FluentIcon as FIF
)

from app.core.database import DatabaseManager
from app.core.paths import DB_PATH
from app.core.calendar_provider import workdays_in_period
from app.dialogs import NumericTableWidgetItem, guard_wheel
from app.flow_layout import FlowLayout
from app.people.people_utils import format_date_display
from app.vacation.vacation_dialog import (
    BUSINESS_TRIP_TYPE, BusinessTripDialog, VACATION_COLORS, VacationPeriodDialog,
    days_between_iso, days_in_year_for_period, dominant_vacation_type,
    parse_days_limit, vacation_end_date,
)
from app.vacation.vacation_export import (
    VACATION_TEMPLATE_KEY, generate_vacation_report,
)

logger = logging.getLogger(__name__)

MONTH_SHORT = ("Янв", "Фев", "Мар", "Апр", "Май", "Июн",
               "Июл", "Авг", "Сен", "Окт", "Ноя", "Дек")
MONTH_FULL = ("Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
              "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь")
CREW_FILTERS = ("Все", "К1", "К2", "К3", "К4", "Вне караулов")
MONTH_COL_WIDTH = 104   # одинаковая ширина столбцов месяцев (полные названия не обрезаются)


def allocated_days(period) -> int:
    """Сумма распределённых дней отпуска в записи периода.

    Запись: (id, start, end, tipo, note, main_days, harmful_days, extra_days, irregular_days).
    """
    return sum(int(x or 0) for x in period[5:9])


def allowed_vacation_days(vac_d, extra_d, harm, irreg) -> int:
    """Положенные дни отпуска: основной + доп. дни + вредность + ненорм. день.

    Единый расчёт для таблицы «Личный состав», правой карточки и подсветки
    колонки «Дней» на графике — значения везде должны совпадать.
    """
    return (
        int(vac_d or 28)
        + int(extra_d or 0)
        + parse_days_limit(harm)
        + parse_days_limit(irreg)
    )


def is_business_trip(period) -> bool:
    """True, если запись периода — командировка (вид «Командировка»)."""
    return len(period) > 3 and str(period[3] or "") == BUSINESS_TRIP_TYPE


def period_type_of(period) -> str:
    """Вид периода для цвета полосы на графике: у командировки свой цвет."""
    if is_business_trip(period):
        return BUSINESS_TRIP_TYPE
    return dominant_vacation_type(period[5], period[6], period[7], period[8])


def workdays_between_iso(start_str: str, end_str: str) -> int:
    """Рабочих дней в периоде [start, end] по производственному календарю."""
    try:
        d1 = date.fromisoformat(str(start_str)[:10])
        d2 = date.fromisoformat(str(end_str)[:10])
        return workdays_in_period(d1, d2)
    except ValueError:
        return 0


class VacationTimelineDelegate(QStyledItemDelegate):
    """Рисует в ячейке месяца полосы отпусков пропорционально дням месяца.

    Перекрывающиеся периоды разносятся по отдельным «дорожкам» внутри ячейки,
    поэтому полосы не наслаиваются друг на друга и остаются читаемыми.
    """

    BAR_DATA_ROLE = Qt.ItemDataRole.UserRole + 10

    def paint(self, painter: QPainter, option, index):
        super().paint(painter, option, index)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Разделитель ячейки рисуется ПЕРВЫМ: полосы отпусков его перекрывают,
        # поэтому на стыке месяцев полоса выглядит непрерывной.
        painter.setPen(QPen(QColor(128, 128, 128, 70), 1))
        painter.drawLine(option.rect.right(), option.rect.top(),
                         option.rect.right(), option.rect.bottom())

        bars = index.data(self.BAR_DATA_ROLE)
        if not bars:
            painter.restore()
            return

        rect = option.rect.adjusted(2, 5, -3, -5)
        width = max(1.0, rect.width())
        height = max(8.0, rect.height())

        # Раскладка по «дорожкам»: новый период попадает в первую свободную
        # дорожку (не пересекающуюся по дням с уже занятой).
        lanes = []
        for bar in sorted(bars, key=lambda b: (b[0], b[1])):
            start_day, end_day = bar[0], bar[1]
            for lane in lanes:
                if start_day > lane["end"]:
                    lane["bars"].append(bar)
                    lane["end"] = max(lane["end"], end_day)
                    break
            else:
                lanes.append({"bars": [bar], "end": end_day})

        lane_h = height / max(1, len(lanes))

        for li, lane in enumerate(lanes):
            bar_h = max(4.0, lane_h - 3.0)
            bar_top = rect.top() + li * lane_h + (lane_h - bar_h) / 2.0
            for bar in lane["bars"]:
                start_day, end_day, days_in_month, v_type = bar[:4]
                x1 = rect.left() + (start_day - 1) / days_in_month * width
                x2 = rect.left() + end_day / days_in_month * width
                # Период, продолжающийся в соседнем месяце, тянем до края ячейки,
                # чтобы на стыке месяцев не было визуального разрыва.
                continues_left = start_day <= 1
                continues_right = end_day >= days_in_month
                if continues_left:
                    x1 = option.rect.left()
                if continues_right:
                    x2 = option.rect.right() + 1
                bar_w = max(4.0, x2 - x1)
                r, g, b = VACATION_COLORS.get(v_type, (46, 125, 50))
                radius = 3.0
                rl = 0.0 if continues_left else radius
                rr = 0.0 if continues_right else radius
                path = QPainterPath()
                path.moveTo(x1 + rl, bar_top)
                path.lineTo(x2 - rr, bar_top)
                if rr:
                    path.quadTo(x2, bar_top, x2, bar_top + rr)
                path.lineTo(x2, bar_top + bar_h - rr)
                if rr:
                    path.quadTo(x2, bar_top + bar_h, x2 - rr, bar_top + bar_h)
                path.lineTo(x1 + rl, bar_top + bar_h)
                if rl:
                    path.quadTo(x1, bar_top + bar_h, x1, bar_top + bar_h - rl)
                path.lineTo(x1, bar_top + rl)
                if rl:
                    path.quadTo(x1, bar_top, x1 + rl, bar_top)
                path.closeSubpath()
                painter.setPen(Qt.PenStyle.NoPen)
                painter.fillPath(path, QColor(r, g, b, 235))
                # Окантовка: сверху/снизу всегда, по бокам — только на концах
                # периода (на стыке месяцев боковая линия не рисуется).
                painter.setPen(QPen(QColor(0, 0, 0, 70), 1))
                painter.drawLine(QRectF(x1, bar_top, bar_w, 0).topLeft(),
                                 QRectF(x2, bar_top, 0, 0).topLeft())
                painter.drawLine(QRectF(x1, bar_top + bar_h - 1, bar_w, 0).topLeft(),
                                 QRectF(x2, bar_top + bar_h - 1, 0, 0).topLeft())
                if not continues_left:
                    painter.drawLine(QRectF(x1 + 0.5, bar_top, 0, bar_h - 1).topLeft(),
                                     QRectF(x1 + 0.5, bar_top + bar_h - 1, 0, 0).topLeft())
                if not continues_right:
                    painter.drawLine(QRectF(x2 - 0.5, bar_top, 0, bar_h - 1).topLeft(),
                                     QRectF(x2 - 0.5, bar_top + bar_h - 1, 0, 0).topLeft())

                # Пересечение с коллегами: выделяется только пересекающаяся часть полосы
                ov_ranges = bar[6] if len(bar) > 6 else None
                if ov_ranges:
                    for (rs, re_) in ov_ranges:
                        rx1 = rect.left() + (rs - 1) / days_in_month * width
                        rx2 = rect.left() + re_ / days_in_month * width
                        if continues_left and rs <= 1:
                            rx1 = option.rect.left()
                        if continues_right and re_ >= days_in_month:
                            rx2 = option.rect.right() + 1
                        ov_rect = QRectF(rx1, bar_top, max(3.0, rx2 - rx1), bar_h)
                        # заливка пересекающейся части (обрезана формой полосы)
                        painter.save()
                        painter.setClipPath(path)
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.setBrush(QColor(211, 47, 47, 210))
                        painter.drawRect(ov_rect)
                        # штриховка ТОЛЬКО внутри пересекающейся части
                        painter.setClipRect(ov_rect, Qt.ClipOperation.IntersectClip)
                        painter.setPen(QPen(QColor(255, 255, 255, 170), 2))
                        x = rx1 - bar_h
                        # Фаза штриховки привязана к абсолютной координате окна:
                        # иначе на стыке месяцев соседние ячейки начинают штриховку
                        # от своего края и диагонали сдвигаются (виден «излом»).
                        x -= x % 7.0
                        while x < rx2 + bar_h:
                            painter.drawLine(QRectF(x, bar_top, 0, 0).topLeft(),
                                             QRectF(x + bar_h, bar_top + bar_h, 0, 0).topLeft())
                            x += 7.0
                        painter.restore()
                        # красная окантовка пересекающейся части: сверху/снизу всегда,
                        # по бокам — только на концах пересечения. На стыке месяцев
                        # соседние ячейки рисуют общую границу, поэтому вертикальная
                        # сторона там не рисуется (иначе поверх штриховки появлялась
                        # двойная вертикальная полоса).
                        ov_cont_left = continues_left and rs <= 1
                        ov_cont_right = continues_right and re_ >= days_in_month
                        painter.setPen(QPen(QColor(211, 47, 47), 2))
                        painter.setBrush(Qt.BrushStyle.NoBrush)
                        painter.drawLine(QRectF(ov_rect.left(), ov_rect.top(), 0, 0).topLeft(),
                                         QRectF(ov_rect.right(), ov_rect.top(), 0, 0).topLeft())
                        painter.drawLine(QRectF(ov_rect.left(), ov_rect.bottom(), 0, 0).topLeft(),
                                         QRectF(ov_rect.right(), ov_rect.bottom(), 0, 0).topLeft())
                        if not ov_cont_left:
                            painter.drawLine(QRectF(ov_rect.left(), ov_rect.top(), 0, 0).topLeft(),
                                             QRectF(ov_rect.left(), ov_rect.bottom(), 0, 0).topLeft())
                        if not ov_cont_right:
                            painter.drawLine(QRectF(ov_rect.right(), ov_rect.top(), 0, 0).topLeft(),
                                             QRectF(ov_rect.right(), ov_rect.bottom(), 0, 0).topLeft())

        painter.restore()


class VacationVisualTable(QTableWidget):
    """Таблица графика с перетаскиванием полос отпусков (сдвиг дат мышью)."""

    def __init__(self, page, parent=None):
        super().__init__(parent)
        self._page = page
        self._drag = None
        self.viewport().setMouseTracking(True)

    def _year(self) -> int:
        return self._page.current_year

    def _days_before_month(self, month: int) -> int:
        return sum(calendar.monthrange(self._year(), m)[1] for m in range(1, month))

    def _year_days(self) -> int:
        return sum(calendar.monthrange(self._year(), m)[1] for m in range(1, 13))

    def _abs_day_for(self, x, col):
        col = max(2, min(13, col))
        month = col - 1
        days = calendar.monthrange(self._year(), month)[1]
        left = self.columnViewportPosition(col)
        width = max(1, self.columnWidth(col))
        rel = (x - left - 2) / max(1, width - 5)
        day = int(rel * days) + 1
        day = max(1, min(days, day))
        return self._days_before_month(month) + day

    def _bar_under_cursor(self, row, col, x):
        pid_item = self.item(row, 0)
        cell = self.item(row, col)
        if pid_item is None or cell is None:
            return None, None
        pid = pid_item.data(Qt.ItemDataRole.UserRole)
        if pid is None:
            return None, None
        bars = cell.data(VacationTimelineDelegate.BAR_DATA_ROLE) or []
        month = col - 1
        day_in_month = self._abs_day_for(x, col) - self._days_before_month(month)
        for bar in bars:
            if len(bar) >= 5 and bar[0] <= day_in_month <= bar[1]:
                return int(pid), int(bar[4])
        return None, None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            row = self.rowAt(event.pos().y())
            col = self.columnAt(event.pos().x())
            if row >= 0 and 2 <= col <= 13:
                pid, idx = self._bar_under_cursor(row, col, event.pos().x())
                if pid is not None:
                    periods = self._page._vacations_by_person.get(pid, [])
                    if 0 <= idx < len(periods):
                        super().mousePressEvent(event)
                        self._drag = {
                            "pid": pid, "idx": idx,
                            "press_abs": self._abs_day_for(event.pos().x(), col),
                            "orig_start": periods[idx][1],
                            "orig_end": periods[idx][2],
                            "delta": 0,
                        }
                        self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
                        event.accept()
                        return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag and (event.buttons() & Qt.MouseButton.LeftButton):
            col = self.columnAt(event.pos().x())
            if col < 0:
                col = 2 if event.pos().x() < 0 else 13
            cur_abs = self._abs_day_for(event.pos().x(), col)
            delta = cur_abs - self._drag["press_abs"]
            year = self._year()
            orig_start = date.fromisoformat(str(self._drag["orig_start"])[:10])
            orig_end = date.fromisoformat(str(self._drag["orig_end"])[:10])
            # Период не должен выходить за пределы отображаемого года
            delta = max((date(year, 1, 1) - orig_start).days,
                        min((date(year, 12, 31) - orig_end).days, delta))
            if delta != self._drag["delta"]:
                self._drag["delta"] = delta
                new_start = (orig_start + timedelta(days=delta)).isoformat()
                new_end = (orig_end + timedelta(days=delta)).isoformat()
                self._page._preview_period_move(
                    self._drag["pid"], self._drag["idx"], new_start, new_end)
            event.accept()
            return
        row = self.rowAt(event.pos().y())
        col = self.columnAt(event.pos().x())
        if row >= 0 and 2 <= col <= 13:
            pid, _idx = self._bar_under_cursor(row, col, event.pos().x())
            self.viewport().setCursor(
                Qt.CursorShape.OpenHandCursor if pid is not None else Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._drag:
            drag = self._drag
            self._drag = None
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
            if drag["delta"] != 0:
                periods = self._page._vacations_by_person.get(drag["pid"], [])
                if 0 <= drag["idx"] < len(periods):
                    p = periods[drag["idx"]]
                    self._page._commit_period_move(drag["pid"], drag["idx"], p[1], p[2])
            event.accept()
            return
        super().mouseReleaseEvent(event)


class VacationSchedulePage(QWidget):
    """Страница «График отпусков» в стиле вкладки «Люди»."""

    def __init__(self, parent: QWidget | None = None, db_path: str = DB_PATH):
        super().__init__(parent)
        self.db = DatabaseManager(db_path)
        self.current_year = date.today().year
        self._selected_person_id = None
        self._people_rows = []
        self._vacations_by_person = {}
        self._overlap_day_map = {}
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(200)
        self._filter_timer.timeout.connect(self._apply_filters)
        self._init_ui()
        self.reload_all()

    def _init_ui(self) -> None:
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(24, 12, 24, 8)
        main_layout.setSpacing(10)

        # Панель действий — FlowLayout: при узком (неразвёрнутом) окне кнопки
        # переносятся на следующую строку, а не сжимаются с обрезанным текстом.
        actions_widget = QWidget()
        actions = FlowLayout(actions_widget, h_spacing=6, v_spacing=6)
        self.btn_add_period = PushButton(FIF.ADD, "Добавить период")
        self.btn_add_trip = PushButton(FIF.SEND, "Командировка")
        self.btn_add_trip.setToolTip(
            "Добавить командировку (код «К»): рисуется на графике бирюзовым и "
            "автоматически заносится в «График смен» на дни командировки.")
        self.btn_edit_top = PushButton(FIF.EDIT, "Редактировать")
        self.btn_delete_top = PushButton(FIF.DELETE, "Удалить")
        self.btn_refresh = PushButton(FIF.SYNC, "Обновить")
        for b in (self.btn_add_period, self.btn_add_trip, self.btn_edit_top, self.btn_delete_top):
            b.setEnabled(False)
        self.btn_add_period.clicked.connect(lambda: self.add_period())
        self.btn_add_trip.clicked.connect(self.add_business_trip)
        self.btn_edit_top.clicked.connect(self.edit_period)
        self.btn_delete_top.clicked.connect(self.delete_period)
        self.btn_refresh.clicked.connect(self.reload_all)
        for w in (self.btn_add_period, self.btn_add_trip, self.btn_edit_top,
                  self.btn_delete_top, self.btn_refresh):
            actions.addWidget(w)
        main_layout.addWidget(actions_widget)
        main_layout.addWidget(self.create_filter_panel(), 0, Qt.AlignmentFlag.AlignTop)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.tabs = QTabWidget()
        self.visual_tab = self._build_visual_tab()
        self.staff_tab = self._build_staff_tab()
        self.tabs.addTab(self.visual_tab, "Визуальный график (год)")
        self.tabs.addTab(self.staff_tab, "Личный состав")
        self.overlap_tab = self._build_overlap_tab()
        self.tabs.addTab(self.overlap_tab, "Пересечения")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        splitter.addWidget(self.tabs)

        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)
        self.right_scroll = QScrollArea()
        self.right_scroll.setWidgetResizable(True)
        self.right_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.right_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.right_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        right_content = QWidget()
        card_layout = QVBoxLayout(right_content)
        card_layout.setContentsMargins(0, 0, 0, 0)

        self.right_splitter = QSplitter(Qt.Orientation.Vertical)
        self.right_splitter.setChildrenCollapsible(False)
        self.right_splitter.setHandleWidth(6)

        info_group = QGroupBox("Карточка сотрудника")
        info_group.setMinimumHeight(150)
        info_layout = QVBoxLayout(info_group)
        self.person_info_scroll = QScrollArea()
        self.person_info_scroll.setWidgetResizable(True)
        self.person_info_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.person_info_scroll.setMinimumHeight(80)
        self.person_info_label = QLabel("Выберите человека в таблице слева,\nчтобы управлять его отпусками.")
        self.person_info_label.setWordWrap(True)
        self.person_info_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.person_info_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.person_info_scroll.setWidget(self.person_info_label)
        info_layout.addWidget(self.person_info_scroll, 1)

        self.card_btns_widget = QWidget()
        card_btns = FlowLayout(self.card_btns_widget, h_spacing=6, v_spacing=6)
        self.btn_add_card = PushButton(FIF.ADD, "Добавить период")
        self.btn_add_card.setEnabled(False)
        self.btn_add_card.clicked.connect(lambda: self.add_period())
        self.btn_add_trip_card = PushButton(FIF.SEND, "Командировка")
        self.btn_add_trip_card.setEnabled(False)
        self.btn_add_trip_card.setToolTip(
            "Добавить командировку (код «К») — попадёт в «График смен»")
        self.btn_add_trip_card.clicked.connect(self.add_business_trip)
        card_btns.addWidget(self.btn_add_card)
        card_btns.addWidget(self.btn_add_trip_card)
        info_layout.addWidget(self.card_btns_widget)

        periods_group = QGroupBox("Периоды отпуска и командировки")
        periods_group.setMinimumHeight(160)
        periods_layout = QVBoxLayout(periods_group)
        self.periods_table = QTableWidget()
        self.periods_table.setToolTip("Двойной клик — редактировать период")
        self.periods_table.setColumnCount(8)
        self.periods_table.setHorizontalHeaderLabels(
            ["ID", "Начало", "Окончание", "Осн.", "Вредн.", "Доп.", "Ненорм.", "Примечание"])
        self.periods_table.setColumnHidden(0, True)
        self.periods_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.periods_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.periods_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.periods_table.setAlternatingRowColors(True)
        self.periods_table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        phdr = self.periods_table.horizontalHeader()
        phdr.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        phdr.setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
        self.periods_table.cellDoubleClicked.connect(lambda _r, _c: self.edit_period())
        self.periods_table.itemSelectionChanged.connect(self._update_period_buttons)
        periods_layout.addWidget(self.periods_table, 1)

        self.doc_btns_widget = QWidget()
        doc_btns = FlowLayout(self.doc_btns_widget, h_spacing=6, v_spacing=6)
        self.btn_edit_card = PushButton(FIF.EDIT, "Редактировать период")
        self.btn_del_card = PushButton(FIF.DELETE, "Удалить период")
        self.btn_print_report = PushButton(FIF.DOCUMENT, "Рапорт (Word)")
        self.btn_print_report.setToolTip(
            "Сформировать рапорт/заявление на отпуск по шаблону Word (.docx) "
            "для выбранного периода (командировки не печатаются)")
        self.btn_edit_card.setEnabled(False)
        self.btn_del_card.setEnabled(False)
        self.btn_print_report.setEnabled(False)
        self.btn_edit_card.clicked.connect(self.edit_period)
        self.btn_del_card.clicked.connect(self.delete_period)
        self.btn_print_report.clicked.connect(self.export_vacation_report)
        doc_btns.addWidget(self.btn_edit_card)
        doc_btns.addWidget(self.btn_del_card)
        doc_btns.addWidget(self.btn_print_report)
        periods_layout.addWidget(self.doc_btns_widget)

        self.right_splitter.addWidget(info_group)
        self.right_splitter.addWidget(periods_group)
        self.right_splitter.setStretchFactor(0, 0)
        self.right_splitter.setStretchFactor(1, 1)
        self.right_splitter.setSizes([240, 380])
        card_layout.addWidget(self.right_splitter)
        self.right_scroll.setWidget(right_content)
        right_layout.addWidget(self.right_scroll)

        splitter.addWidget(right_panel)
        splitter.setChildrenCollapsible(False)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([760, 460])
        right_panel.setMinimumWidth(300)
        main_layout.addWidget(splitter, 1)

        self.status_label = QLabel("Готово")
        self.status_bar = QStatusBar()
        self.status_bar.addWidget(self.status_label)
        main_layout.addWidget(self.status_bar)
        guard_wheel(self)

    def create_filter_panel(self) -> QWidget:
        box = QGroupBox("Поиск и фильтрация")
        box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout = QHBoxLayout(box)
        self.btn_prev_year = PushButton("◀")
        self.btn_prev_year.setFixedWidth(40)
        self.btn_prev_year.clicked.connect(lambda: self._set_year(self.current_year - 1))
        self.year_spin = QSpinBox()
        self.year_spin.setRange(2000, 2100)
        self.year_spin.setValue(self.current_year)
        self.year_spin.valueChanged.connect(self._on_year_changed)
        self.btn_next_year = PushButton("▶")
        self.btn_next_year.setFixedWidth(40)
        self.btn_next_year.clicked.connect(lambda: self._set_year(self.current_year + 1))
        self.search_line = SearchLineEdit()
        self.search_line.setPlaceholderText("Поиск по ФИО или должности...")
        self.search_line.textChanged.connect(self._schedule_filter_refresh)
        self.crew_combo = QComboBox()
        self.crew_combo.addItems(list(CREW_FILTERS))
        self.crew_combo.currentIndexChanged.connect(self._schedule_filter_refresh)
        self.position_combo = QComboBox()
        self._refresh_position_filter()
        self.position_combo.currentIndexChanged.connect(self._schedule_filter_refresh)
        self.only_overlaps_check = QCheckBox("Только пересечения")
        self.only_overlaps_check.setToolTip(
            "Показать только сотрудников, чей отпуск пересекается с отпуском коллеги "
            "в выбранной группе (должность/караул)")
        self.only_overlaps_check.stateChanged.connect(self._schedule_filter_refresh)
        reset_btn = PushButton("Сбросить")
        reset_btn.clicked.connect(self.reset_filters)
        layout.addWidget(QLabel("Год:"))
        layout.addWidget(self.btn_prev_year)
        layout.addWidget(self.year_spin)
        layout.addWidget(self.btn_next_year)
        layout.addWidget(QLabel("Поиск:"))
        layout.addWidget(self.search_line, 2)
        layout.addWidget(QLabel("Караул:"))
        layout.addWidget(self.crew_combo)
        layout.addWidget(QLabel("Должность:"))
        layout.addWidget(self.position_combo)
        layout.addWidget(self.only_overlaps_check)
        layout.addWidget(reset_btn)
        return box

    def _refresh_position_filter(self) -> None:
        """Фильтр «Должность»: справочник БД + должности, указанные у людей."""
        positions = list(dict.fromkeys(
            [p for p in self.db.get_positions() if p]
            + [p for p in self.db.get_positions_map().values() if p]))
        self.position_combo.clear()
        self.position_combo.addItems(("Все",) + tuple(positions))
        self.position_combo.setCurrentText("Все")

    def _schedule_filter_refresh(self) -> None:
        """Дебаунс: не пересобираем таблицы на каждый символ — ждём паузу 200 мс."""
        self._filter_timer.start()

    def reset_filters(self) -> None:
        self.search_line.clear()
        self.crew_combo.setCurrentIndex(0)
        self.position_combo.setCurrentIndex(0)
        self.only_overlaps_check.setChecked(False)
        self._apply_filters()

    def _build_visual_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(6, 10, 6, 6)
        layout.setSpacing(8)

        self.visual_table = VacationVisualTable(self)
        self.visual_table.setColumnCount(15)
        self.visual_table.setHorizontalHeaderLabels(
            ["ФИО", "Караул"] + list(MONTH_FULL) + ["Дней"])
        self.visual_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.visual_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.visual_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.visual_table.setAlternatingRowColors(True)
        self.visual_table.setShowGrid(False)
        self.visual_table.verticalHeader().setVisible(False)
        self.visual_table.verticalHeader().setDefaultSectionSize(40)
        self.visual_table.setItemDelegate(VacationTimelineDelegate(self.visual_table))

        hdr = self.visual_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        hdr.setMinimumSectionSize(MONTH_COL_WIDTH)
        # Одинаковая ширина всех месяцев + полные названия, чтобы заголовки не обрезались
        for col in range(2, 14):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            self.visual_table.setColumnWidth(col, MONTH_COL_WIDTH)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.visual_table.setColumnWidth(1, 74)
        hdr.setSectionResizeMode(14, QHeaderView.ResizeMode.Fixed)
        self.visual_table.setColumnWidth(14, 74)
        hdr.setFixedHeight(36)
        self.visual_table.setColumnWidth(0, 230)
        self.visual_table.itemSelectionChanged.connect(self._on_visual_selected)
        layout.addWidget(self.visual_table, 1)

        legend_row = QHBoxLayout()
        legend_row.setSpacing(8)
        for v_type in ("Основной", "Дополнительный", "Учебный", "Без сохранения"):
            r, g, b = VACATION_COLORS[v_type]
            chip = QLabel(v_type)
            chip.setStyleSheet(
                f"background-color: rgb({r}, {g}, {b}); color: white; "
                "border-radius: 4px; padding: 2px 10px; font-size: 9pt; font-weight: bold;")
            legend_row.addWidget(chip)
        legend_row.addStretch(1)
        layout.addLayout(legend_row)

        legend = QLabel(
            "Полосы показывают периоды отпуска по дням месяца; наведите курсор — подсказка с деталями. "
            "Перетащите цветную полосу мышью влево/вправо — даты отпуска сдвинутся и сохранятся "
            "автоматически. Красным со штриховкой выделены только те дни периода, когда отпуск "
            "пересекается с коллегой в выбранной группе (должность/караул); строка «Дней пересечений» "
            "внизу — по дням месяца.")
        legend.setWordWrap(True)
        legend.setStyleSheet("color: gray; font-size: 10pt;")
        layout.addWidget(legend)
        return w

    def _build_overlap_tab(self) -> QWidget:
        """Вкладка «Пересечения»: интервалы, когда одновременно в отпуске ≥ 2 сотрудника."""
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(6, 10, 6, 6)
        layout.setSpacing(8)

        self.overlap_info_label = QLabel("Выберите группу (должность / караул) в панели фильтров.")
        self.overlap_info_label.setWordWrap(True)
        self.overlap_info_label.setStyleSheet("font-weight: 600;")
        layout.addWidget(self.overlap_info_label)

        self.overlap_table = QTableWidget()
        self.overlap_table.setColumnCount(4)
        self.overlap_table.setHorizontalHeaderLabels(
            ["Период", "Дней", "Человек", "Состав (ФИО — должность, караул)"])
        self.overlap_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.overlap_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.overlap_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.overlap_table.setAlternatingRowColors(True)
        self.overlap_table.verticalHeader().setVisible(False)
        ohdr = self.overlap_table.horizontalHeader()
        ohdr.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        ohdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.overlap_table, 1)

        hint = QLabel(
            "«Общие» — все сотрудники вместе (должность и караул = «Все»). "
            "Выберите должность и/или караул, чтобы увидеть пересечения только внутри этой группы. "
            "Галочка «Только пересечения» оставляет в списках графика и личного состава лишь тех, "
            "кто пересекается с коллегами.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray; font-size: 10pt;")
        layout.addWidget(hint)
        return w

    def _build_staff_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(6, 10, 6, 6)

        self.staff_table = QTableWidget()
        self.staff_table.setColumnCount(7)
        self.staff_table.setHorizontalHeaderLabels([
            "ID", "ФИО", "Должность", "Караул", "Положено", "Запланировано", "Остаток"
        ])
        self.staff_table.setColumnHidden(0, True)
        self.staff_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.staff_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.staff_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.staff_table.setAlternatingRowColors(True)
        self.staff_table.setSortingEnabled(True)
        self.staff_table.verticalHeader().setVisible(False)
        hdr = self.staff_table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.staff_table.itemSelectionChanged.connect(self._on_staff_selected)
        self.staff_table.cellDoubleClicked.connect(lambda _r, _c: self.add_period())
        layout.addWidget(self.staff_table, 1)
        return w

    # ---------- Год и загрузка данных ----------

    def _set_year(self, year: int) -> None:
        year = max(2000, min(2100, int(year)))
        if year == self.current_year:
            return
        self.current_year = year
        self.year_spin.blockSignals(True)
        self.year_spin.setValue(year)
        self.year_spin.blockSignals(False)
        self.reload_all()

    def _on_year_changed(self, year: int) -> None:
        self.current_year = year
        self.reload_all()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.reload_all()

    def reload_all(self) -> None:
        self._people_rows = self.db.get_people_for_vacation()
        self._vacations_by_person = {}
        for row in self.db.get_vacations_for_year(self.current_year):
            # get_vacations_for_year: (id, person_id, start, end, type, note, main, harmful, extra, irregular)
            # В памяти храним тот же формат, что и get_person_vacations (9 полей, без person_id).
            self._vacations_by_person.setdefault(row[1], []).append((row[0],) + tuple(row[2:]))
        self._apply_filters()

    def _filtered_people(self) -> list[tuple]:
        """Группа по фильтрам поиска, караула и должности (без учёта «только пересечения»)."""
        search = self.search_line.text().strip().lower()
        crew_filter = self.crew_combo.currentText()
        position_filter = self.position_combo.currentText()
        result = []
        for row in self._people_rows:
            pid, sur, nm, pat, pos, crew, vac_d, extra_d, harm, irreg = row
            if crew_filter == "Вне караулов" and crew:
                continue
            if crew_filter in ("К1", "К2", "К3", "К4") and crew != crew_filter:
                continue
            if position_filter != "Все" and (pos or "") != position_filter:
                continue
            if search:
                hay = f"{sur} {nm} {pat or ''} {pos or ''} {crew}".lower()
                if search not in hay:
                    continue
            result.append(row)
        return result

    def _apply_filters(self) -> None:
        base = self._filtered_people()
        participants, intervals, row_by_pid, day_map = self._overlap_data(base)
        self._overlap_day_map = day_map
        filtered = base
        if self.only_overlaps_check.isChecked():
            filtered = [r for r in base if r[0] in participants]
        self._populate_visual_table(filtered)
        self._populate_staff_table(filtered)
        self._populate_overlap_table(base, intervals, row_by_pid)
        total_periods = sum(len(self._vacations_by_person.get(r[0], ())) for r in filtered)
        self.status_label.setText(
            f"Группа: должность — {self.position_combo.currentText()}, "
            f"караул — {self.crew_combo.currentText()} | "
            f"Показано: {len(filtered)} из {len(self._people_rows)} чел. | "
            f"Периодов пересечения: {len(intervals)} | Периодов отпуска: {total_periods}"
        )

    def _overlap_data(self, people: list[tuple]) -> tuple:
        """Пересечения отпусков внутри группы.

        Возвращает (участники: set[pid], интервалы, строка_по_pid).
        Интервал — непрерывный диапазон дат, в котором одновременно в отпуске ≥ 2 чел.
        """
        year = self.current_year
        first = date(year, 1, 1)
        last = date(year, 12, 31)
        day_map = {}
        row_by_pid = {}
        for r in people:
            pid = r[0]
            row_by_pid[pid] = r
            for period in self._vacations_by_person.get(pid, []):
                if is_business_trip(period):
                    # Командировка — не отпуск: пересечения отпусков не считает.
                    continue
                try:
                    s = max(date.fromisoformat(str(period[1])[:10]), first)
                    e = min(date.fromisoformat(str(period[2])[:10]), last)
                except ValueError:
                    continue
                d = s
                while d <= e:
                    day_map.setdefault(d, set()).add(pid)
                    d += timedelta(days=1)

        participants = set()
        intervals = []
        cur = None
        d = first
        while d <= last:
            pids = day_map.get(d, ())
            if len(pids) >= 2:
                participants.update(pids)
                if cur is None:
                    cur = {"start": d, "end": d, "pids": set(pids), "max": len(pids)}
                else:
                    cur["end"] = d
                    cur["pids"].update(pids)
                    cur["max"] = max(cur["max"], len(pids))
            elif cur is not None:
                intervals.append(cur)
                cur = None
            d += timedelta(days=1)
        if cur is not None:
            intervals.append(cur)
        return participants, intervals, row_by_pid, day_map

    # ---------- Вкладка 3: Пересечения ----------

    def _populate_overlap_table(self, people: list[tuple], intervals: list, row_by_pid: dict) -> None:
        group = (f"должность — {self.position_combo.currentText()}, "
                 f"караул — {self.crew_combo.currentText()}")
        if not people:
            self.overlap_info_label.setText(f"Группа: {group}. Сотрудников нет.")
        elif not intervals:
            self.overlap_info_label.setText(
                f"Группа: {group}. Пересечений нет (у {len(people)} чел. отпуска не накладываются).")
        else:
            busy = set()
            for it in intervals:
                busy.update(it["pids"])
            self.overlap_info_label.setText(
                f"Группа: {group}. Пересечений: {len(intervals)}, "
                f"задействовано сотрудников: {len(busy)}.")

        tbl = self.overlap_table
        tbl.setRowCount(len(intervals))
        for i, it in enumerate(intervals):
            period = (f"{format_date_display(it['start'].isoformat())} — "
                      f"{format_date_display(it['end'].isoformat())}")
            days = (it["end"] - it["start"]).days + 1
            tbl.setItem(i, 0, QTableWidgetItem(period))
            it_days = NumericTableWidgetItem(str(days))
            it_days.setData(Qt.ItemDataRole.UserRole, days)
            it_days.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            tbl.setItem(i, 1, it_days)
            it_cnt = NumericTableWidgetItem(str(it["max"]) + f" (всего {len(it['pids'])})")
            it_cnt.setData(Qt.ItemDataRole.UserRole, it["max"])
            it_cnt.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            tbl.setItem(i, 2, it_cnt)

            comp = []
            for pid in sorted(it["pids"]):
                r = row_by_pid.get(pid)
                if not r:
                    continue
                fio = " ".join(x for x in (r[1], r[2], r[3]) if x)
                tail = ", ".join(x for x in (r[4], r[5]) if x)
                comp.append(f"{fio}" + (f" ({tail})" if tail else ""))
            it_comp = QTableWidgetItem("; ".join(comp))
            if it["max"] >= 3:
                it_comp.setBackground(QColor(198, 40, 40, 90))
                for c in (0, 1, 2):
                    item = tbl.item(i, c)
                    if item:
                        item.setBackground(QColor(198, 40, 40, 90))
            else:
                it_comp.setBackground(QColor(239, 108, 0, 70))
                for c in (0, 1, 2):
                    item = tbl.item(i, c)
                    if item:
                        item.setBackground(QColor(239, 108, 0, 70))
            tbl.setItem(i, 3, it_comp)

    # ---------- Вкладка 1: Визуальный график (год) ----------

    def _populate_visual_table(self, people: list[tuple]) -> None:
        year = self.current_year
        tbl = self.visual_table
        tbl.setUpdatesEnabled(False)
        try:
            tbl.setRowCount(len(people) + 2)
            month_counts = [0] * 12
            month_overlaps = []
            for m in range(1, 13):
                days_in_m = calendar.monthrange(year, m)[1]
                cnt = 0
                for day in range(1, days_in_m + 1):
                    if len(self._overlap_day_map.get(date(year, m, day), ())) >= 2:
                        cnt += 1
                month_overlaps.append(cnt)

            for i, row in enumerate(people):
                pid, sur, nm, pat, pos, crew, vac_d, extra_d, harm, irreg = row
                fio = " ".join(x for x in (sur, nm, pat) if x)
                periods = self._vacations_by_person.get(pid, [])
                total_days = sum(allocated_days(p) for p in periods)
                # Сколько дней каждого периода сотрудник в отпуске одновременно с коллегой
                period_overlap = {}
                first_day = date(year, 1, 1)
                last_day = date(year, 12, 31)
                for idx, period in enumerate(periods):
                    oc = 0
                    try:
                        d = max(date.fromisoformat(str(period[1])[:10]), first_day)
                        e = min(date.fromisoformat(str(period[2])[:10]), last_day)
                    except ValueError:
                        period_overlap[idx] = 0
                        continue
                    while d <= e:
                        if len(self._overlap_day_map.get(d, ())) >= 2:
                            oc += 1
                        d += timedelta(days=1)
                    period_overlap[idx] = oc

                it_fio = QTableWidgetItem(fio)
                it_fio.setData(Qt.ItemDataRole.UserRole, pid)
                if periods:
                    parts = [
                        f"{format_date_display(p[1])} — {format_date_display(p[2])} "
                        f"({allocated_days(p)} дн. из {days_between_iso(p[1], p[2])}, "
                        f"раб. {workdays_between_iso(p[1], p[2])})"
                        + (f" ⚠ пересечение {period_overlap.get(j, 0)} дн."
                           if period_overlap.get(j, 0) else "")
                        for j, p in enumerate(periods)
                    ]
                    it_fio.setToolTip(
                        f"{fio}\nДолжность: {pos or '—'}\n"
                        f"Отпуск за {year} г.: {total_days} дн. (периодов: {len(periods)})\n"
                        + "\n".join(parts)
                    )
                else:
                    it_fio.setToolTip(f"{fio}\nДолжность: {pos or '—'}\nОтпусков за {year} г. нет")
                tbl.setItem(i, 0, it_fio)

                it_crew = QTableWidgetItem(crew or "—")
                it_crew.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                tbl.setItem(i, 1, it_crew)

                for m in range(1, 13):
                    days_in_m = calendar.monthrange(year, m)[1]
                    m_start = date(year, m, 1)
                    m_end = date(year, m, days_in_m)
                    bars, tips = [], []
                    for idx, period in enumerate(periods):
                        s_str, e_str = period[1], period[2]
                        v_type = period_type_of(period)
                        try:
                            d1 = date.fromisoformat(str(s_str)[:10])
                            d2 = date.fromisoformat(str(e_str)[:10])
                        except ValueError:
                            continue
                        if d1 <= m_end and d2 >= m_start:
                            # Диапазоны пересечения внутри этого месяца (только эти дни
                            # будут выделены на полосе)
                            ov_ranges = []
                            dd = max(d1, m_start)
                            ov_end = min(d2, m_end)
                            while dd <= ov_end:
                                if len(self._overlap_day_map.get(dd, ())) >= 2:
                                    s_day = dd.day
                                    e_day = dd.day
                                    nxt = dd + timedelta(days=1)
                                    while nxt <= ov_end and len(self._overlap_day_map.get(nxt, ())) >= 2:
                                        e_day = nxt.day
                                        nxt += timedelta(days=1)
                                    ov_ranges.append((s_day, e_day))
                                    dd = nxt
                                else:
                                    dd += timedelta(days=1)
                            bars.append((max(d1, m_start).day, min(d2, m_end).day,
                                         days_in_m, v_type, idx,
                                         period_overlap.get(idx, 0), ov_ranges))
                            in_year = days_in_year_for_period(s_str, e_str, year)
                            if v_type == BUSINESS_TRIP_TYPE:
                                tip = (f"Командировка: {format_date_display(s_str)} — "
                                       f"{format_date_display(e_str)} (в году: {in_year} дн.)")
                            else:
                                tip = (f"{format_date_display(s_str)} — {format_date_display(e_str)} "
                                       f"(в году: {in_year} дн.)")
                            p_main, p_harm, p_extra, p_irr = period[5:9]
                            parts = []
                            if p_main:
                                parts.append(f"осн. {p_main}")
                            if p_harm:
                                parts.append(f"вредн. {p_harm}")
                            if p_extra:
                                parts.append(f"доп. {p_extra}")
                            if p_irr:
                                parts.append(f"ненорм. {p_irr}")
                            if parts:
                                tip += "\n" + ", ".join(parts)
                            if period[4]:
                                tip += f"\n{period[4]}"
                            if period_overlap.get(idx, 0):
                                tip += f"\n⚠ пересечение с коллегами: {period_overlap[idx]} дн."
                            tips.append(tip)

                    cell = QTableWidgetItem()
                    if bars:
                        if any(b[3] != BUSINESS_TRIP_TYPE for b in bars):
                            # «В отпуске (чел.)»: командировки не считаются отпуском.
                            month_counts[m - 1] += 1
                        cell.setData(VacationTimelineDelegate.BAR_DATA_ROLE, bars)
                        cell.setToolTip("\n".join(tips))
                    if month_overlaps[m - 1]:
                        cell.setToolTip(
                            "\n".join(tips) +
                            f"\n— пересечения в {MONTH_FULL[m - 1]}: {month_overlaps[m - 1]} дн.")
                    tbl.setItem(i, 1 + m, cell)

                it_days = NumericTableWidgetItem(str(total_days))
                it_days.setData(Qt.ItemDataRole.UserRole, total_days)
                it_days.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                allowed = allowed_vacation_days(vac_d, extra_d, harm, irreg)
                if allowed and total_days > allowed:
                    it_days.setBackground(QColor(198, 40, 40, 90))
                elif allowed and total_days == allowed:
                    it_days.setBackground(QColor(46, 125, 50, 90))
                else:
                    it_days.setBackground(QBrush())
                tbl.setItem(i, 14, it_days)

            total_row = len(people)
            it_lbl = QTableWidgetItem("В отпуске (чел.):")
            f_bold = it_lbl.font()
            f_bold.setBold(True)
            it_lbl.setFont(f_bold)
            it_lbl.setBackground(QColor(21, 101, 192, 55))
            tbl.setItem(total_row, 0, it_lbl)
            it_sp = QTableWidgetItem("")
            it_sp.setBackground(QColor(21, 101, 192, 55))
            tbl.setItem(total_row, 1, it_sp)
            for m in range(1, 13):
                cnt = month_counts[m - 1]
                it_cnt = QTableWidgetItem(str(cnt) if cnt else "—")
                it_cnt.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                it_cnt.setFont(f_bold)
                it_cnt.setBackground(QColor(21, 101, 192, 55))
                tbl.setItem(total_row, 1 + m, it_cnt)
            it_tail = QTableWidgetItem("")
            it_tail.setBackground(QColor(21, 101, 192, 55))
            tbl.setItem(total_row, 14, it_tail)

            # Вторая строка итогов: сколько дней месяца в группе пересекается (≥2 чел.)
            ov_row = total_row + 1
            ov_bg = QColor(198, 40, 40, 70)
            it_ov_lbl = QTableWidgetItem("Дней пересечений (≥2 чел.):")
            f_ov = it_ov_lbl.font()
            f_ov.setBold(True)
            it_ov_lbl.setFont(f_ov)
            it_ov_lbl.setBackground(ov_bg)
            tbl.setItem(ov_row, 0, it_ov_lbl)
            it_ov_blank = QTableWidgetItem("")
            it_ov_blank.setBackground(ov_bg)
            tbl.setItem(ov_row, 1, it_ov_blank)
            it_ov_tail = QTableWidgetItem("")
            it_ov_tail.setBackground(ov_bg)
            tbl.setItem(ov_row, 14, it_ov_tail)
            for m in range(1, 13):
                cnt = month_overlaps[m - 1]
                it_ov = NumericTableWidgetItem(str(cnt) if cnt else "—")
                it_ov.setData(Qt.ItemDataRole.UserRole, cnt)
                it_ov.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                it_ov.setFont(f_ov)
                it_ov.setBackground(ov_bg if cnt else QBrush())
                tbl.setItem(ov_row, 1 + m, it_ov)

            today = date.today()
            for m in range(1, 13):
                h_item = tbl.horizontalHeaderItem(1 + m)
                if h_item is None:
                    continue
                h_item.setToolTip(f"{MONTH_FULL[m - 1]} {year} — {calendar.monthrange(year, m)[1]} дн.")
                f_h = h_item.font()
                f_h.setBold(year == today.year and m == today.month)
                h_item.setFont(f_h)
                h_item.setBackground(
                    QColor(21, 101, 192, 80) if year == today.year and m == today.month else QBrush()
                )
        finally:
            tbl.setUpdatesEnabled(True)

    # ---------- Вкладка 2: Личный состав ----------

    def _populate_staff_table(self, people: list[tuple]) -> None:
        year = self.current_year
        prev_pid = self._selected_person_id
        tbl = self.staff_table
        tbl.setUpdatesEnabled(False)
        tbl.setSortingEnabled(False)
        try:
            tbl.setRowCount(len(people))
            for i, row in enumerate(people):
                pid, sur, nm, pat, pos, crew, vac_d, extra_d, harm, irreg = row
                fio = " ".join(x for x in (sur, nm, pat) if x)
                allowed = allowed_vacation_days(vac_d, extra_d, harm, irreg)
                periods = self._vacations_by_person.get(pid, [])
                planned = sum(allocated_days(p) for p in periods)
                left = allowed - planned

                it_id = NumericTableWidgetItem(str(pid))
                it_id.setData(Qt.ItemDataRole.UserRole, pid)
                tbl.setItem(i, 0, it_id)
                tbl.setItem(i, 1, QTableWidgetItem(fio))
                tbl.setItem(i, 2, QTableWidgetItem(str(pos or "—")))

                it_crew = QTableWidgetItem(crew or "—")
                it_crew.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                tbl.setItem(i, 3, it_crew)

                it_allowed = NumericTableWidgetItem(str(allowed))
                it_allowed.setData(Qt.ItemDataRole.UserRole, allowed)
                it_allowed.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                tbl.setItem(i, 4, it_allowed)

                it_planned = NumericTableWidgetItem(str(planned))
                it_planned.setData(Qt.ItemDataRole.UserRole, planned)
                it_planned.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                tbl.setItem(i, 5, it_planned)

                it_left = NumericTableWidgetItem(str(left))
                it_left.setData(Qt.ItemDataRole.UserRole, left)
                it_left.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if left < 0:
                    it_left.setBackground(QColor(198, 40, 40, 80))
                elif left == 0:
                    it_left.setBackground(QColor(46, 125, 50, 80))
                else:
                    it_left.setBackground(QColor(239, 108, 0, 50))
                tbl.setItem(i, 6, it_left)
        finally:
            tbl.setSortingEnabled(True)
            tbl.setUpdatesEnabled(True)

        if prev_pid is not None:
            self._select_person_by_id(prev_pid)
        else:
            self._refresh_right_panel(None)

    def _select_person_by_id(self, person_id: int) -> None:
        for tbl in (self.staff_table, self.visual_table):
            tbl.blockSignals(True)
            for row in range(tbl.rowCount()):
                item = tbl.item(row, 0)
                if item is not None and item.data(Qt.ItemDataRole.UserRole) == person_id:
                    tbl.selectRow(row)
                    break
            tbl.blockSignals(False)
        self._refresh_right_panel(person_id)

    def _on_tab_changed(self, _index: int) -> None:
        if self._selected_person_id is not None:
            self._select_person_by_id(self._selected_person_id)

    def _on_visual_selected(self) -> None:
        row = self.visual_table.currentRow()
        item = self.visual_table.item(row, 0) if row >= 0 else None
        pid = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if pid is None or not self.visual_table.selectedItems():
            self._refresh_right_panel(None)
            return
        pid = int(pid)
        self._selected_person_id = pid
        self.staff_table.blockSignals(True)
        for r in range(self.staff_table.rowCount()):
            it = self.staff_table.item(r, 0)
            if it is not None and int(it.data(Qt.ItemDataRole.UserRole)) == pid:
                self.staff_table.selectRow(r)
                break
        self.staff_table.blockSignals(False)
        self._refresh_right_panel(pid)

    def _on_staff_selected(self) -> None:
        row = self.staff_table.currentRow()
        item = self.staff_table.item(row, 0) if row >= 0 else None
        if item is None or not self.staff_table.selectedItems():
            self._refresh_right_panel(None)
            return
        pid = int(item.data(Qt.ItemDataRole.UserRole))
        self._selected_person_id = pid
        self.visual_table.blockSignals(True)
        for r in range(self.visual_table.rowCount()):
            it = self.visual_table.item(r, 0)
            if it is not None and it.data(Qt.ItemDataRole.UserRole) == pid:
                self.visual_table.selectRow(r)
                break
        self.visual_table.blockSignals(False)
        self._refresh_right_panel(pid)

    def _preview_period_move(self, pid: int, idx: int, start_iso: str, end_iso: str) -> None:
        """Живой предпросмотр перетаскивания: даты меняются, в БД пока не пишутся.
        Окончание пересчитывается с учётом продления на праздничные дни."""
        periods = self._vacations_by_person.get(pid)
        if not periods or idx >= len(periods):
            return
        p = periods[idx]
        try:
            new_start = date.fromisoformat(str(start_iso)[:10])
        except ValueError:
            new_start = date.fromisoformat(str(end_iso)[:10])
        if is_business_trip(p):
            # Командировка: календарные дни, без продления на праздники.
            total = days_between_iso(p[1], p[2])
            end = new_start + timedelta(days=max(0, total - 1))
        else:
            total = allocated_days(p)
            end = vacation_end_date(new_start, total)
        end_iso = end.isoformat()
        periods[idx] = (p[0], start_iso, end_iso) + tuple(p[3:])
        self.visual_table.blockSignals(True)
        self._populate_visual_table(self._filtered_people())
        self.visual_table.blockSignals(False)
        self.status_label.setText(
            f"Перемещение отпуска: {format_date_display(start_iso)} — "
            f"{format_date_display(end_iso)} (отпустите мышь, чтобы сохранить)"
        )

    def _commit_period_move(self, pid: int, idx: int, start_iso: str, end_iso: str) -> None:
        """Сохранение сдвинутого периода в БД (даты меняются, дни категорий сохраняются);
        окончание продлевается на праздничные дни, попавшие в период."""
        periods = self._vacations_by_person.get(pid) or []
        if idx >= len(periods):
            return
        p = periods[idx]
        try:
            new_start = date.fromisoformat(str(start_iso)[:10])
        except ValueError:
            new_start = date.fromisoformat(str(end_iso)[:10])
        if is_business_trip(p):
            # Командировка: календарные дни, без продления на праздники.
            total = days_between_iso(p[1], p[2])
            end = new_start + timedelta(days=max(0, total - 1))
        else:
            total = allocated_days(p)
            end = vacation_end_date(new_start, total)
        start_iso = new_start.isoformat()
        end_iso = end.isoformat()
        try:
            self.db.update_vacation(p[0], start_iso, end_iso, p[3], p[4],
                                    main_days=p[5], harmful_days=p[6],
                                    extra_days=p[7], irregular_days=p[8])
            if is_business_trip(p):
                # Сдвинутая командировка: «К» переезжает на новые дни.
                self._sync_business_trip_shifts(pid, start_iso, end_iso,
                                                old_start=p[1], old_end=p[2])
        except Exception as error:
            logger.exception("Не удалось переместить период отпуска")
            InfoBar.error(title="Ошибка", content=str(error), isClosable=True,
                          position=InfoBarPosition.TOP, duration=4000, parent=self.window())
            self.reload_all()
            return
        self.reload_all()
        InfoBar.success(
            title="Отпуск перемещён",
            content=f"Новые даты: {format_date_display(start_iso)} — {format_date_display(end_iso)}",
            orient=Qt.Orientation.Horizontal, isClosable=True,
            position=InfoBarPosition.TOP, duration=3000, parent=self.window()
        )

    # ---------- Правая панель: карточка и периоды ----------

    def _person_row_by_id(self, person_id: int) -> int | None:
        for row in self._people_rows:
            if row[0] == person_id:
                return row
        return None

    def _refresh_right_panel(self, person_id: int) -> None:
        if person_id is None:
            self._selected_person_id = None
            self.btn_add_period.setEnabled(False)
            self.btn_add_card.setEnabled(False)
            self.btn_add_trip.setEnabled(False)
            self.btn_add_trip_card.setEnabled(False)
            self.btn_edit_top.setEnabled(False)
            self.btn_delete_top.setEnabled(False)
            self.btn_edit_card.setEnabled(False)
            self.btn_del_card.setEnabled(False)
            self.btn_print_report.setEnabled(False)
            self.periods_table.setRowCount(0)
            self.person_info_label.setText("Выберите человека в таблице слева,\nчтобы управлять его отпусками.")
            return

        prow = self._person_row_by_id(person_id)
        if prow is None:
            self._refresh_right_panel(None)
            return

        self.btn_add_period.setEnabled(True)
        self.btn_add_card.setEnabled(True)
        self.btn_add_trip.setEnabled(True)
        self.btn_add_trip_card.setEnabled(True)

        _pid, sur, nm, pat, pos, crew, vac_d, extra_d, harm, irreg = prow
        fio = " ".join(x for x in (sur, nm, pat) if x)
        vac_d = int(vac_d or 28)
        extra_d = int(extra_d or 0)
        allowed = allowed_vacation_days(vac_d, extra_d, harm, irreg)
        periods = self.db.get_person_vacations(person_id, self.current_year)
        planned = sum(allocated_days(p) for p in periods)
        left = allowed - planned

        self.person_info_label.setText(
            f"ФИО: {fio}\n"
            f"Должность: {pos or '—'}\n"
            f"Караул: {crew or 'Вне караулов'}\n"
            f"Основной отпуск: {vac_d} дн.\n"
            f"Дополнительные дни: {extra_d} дн.\n"
            f"Всего положено: {allowed} дн.\n"
            f"Вредность: {harm or '—'}\n"
            f"Ненормированный день: {irreg or '—'}\n"
            f"Запланировано за {self.current_year} г.: {planned} дн.\n"
            f"Остаток: {left} дн."
        )

        tbl = self.periods_table
        tbl.setRowCount(len(periods))
        trip_bg = QColor(*VACATION_COLORS[BUSINESS_TRIP_TYPE], 45)
        for i, period in enumerate(periods):
            vid, s_str, e_str = period[0], period[1], period[2]
            p_main, p_harm, p_extra, p_irr, note = (
                period[5], period[6], period[7], period[8], period[4])
            trip = is_business_trip(period)
            it_id = QTableWidgetItem(str(vid))
            it_id.setData(Qt.ItemDataRole.UserRole, tuple(period))
            tbl.setItem(i, 0, it_id)
            tbl.setItem(i, 1, QTableWidgetItem(format_date_display(s_str)))
            tbl.setItem(i, 2, QTableWidgetItem(format_date_display(e_str)))
            for col, val in ((3, p_main), (4, p_harm), (5, p_extra), (6, p_irr)):
                it_val = NumericTableWidgetItem(str(int(val or 0)))
                it_val.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                tbl.setItem(i, col, it_val)
            note_text = (("Командировка" + (f" — {note}" if note else ""))
                         if trip else note)
            tbl.setItem(i, 7, QTableWidgetItem(note_text))
            if trip:
                for c in range(tbl.columnCount()):
                    item = tbl.item(i, c)
                    if item is not None:
                        item.setBackground(trip_bg)
        self._update_period_buttons()

    def _update_period_buttons(self) -> None:
        has_row = self.periods_table.currentRow() >= 0 and bool(self.periods_table.selectedItems())
        for b in (self.btn_edit_top, self.btn_delete_top, self.btn_edit_card, self.btn_del_card):
            b.setEnabled(has_row)
        period = self._selected_period_data()
        # Рапорт печатается только для отпуска: для командировки кнопка недоступна.
        self.btn_print_report.setEnabled(
            has_row and period is not None and not is_business_trip(period))

    def _selected_period_data(self) -> tuple | None:
        """Запись периода из выбранной строки таблицы периодов (или None)."""
        row = self.periods_table.currentRow()
        if row < 0 or not self.periods_table.selectedItems():
            return None
        item = self.periods_table.item(row, 0)
        if item is None:
            return None
        data = item.data(Qt.ItemDataRole.UserRole)
        return tuple(data) if data else None

    def _selected_person_fio(self) -> str:
        prow = self._person_row_by_id(self._selected_person_id)
        if not prow:
            return ""
        return " ".join(x for x in (prow[1], prow[2], prow[3]) if x)

    def _vacation_limits(self, person_id: int, exclude_vacation_id: int | None = None) -> tuple[int, int]:
        """Лимиты дней из карточки человека и уже распределённые по другим периодам."""
        prow = self._person_row_by_id(person_id)
        limits = {"main": 28, "harmful": 0, "extra": 0, "irregular": 0}
        if prow:
            limits = {
                "main": int(prow[6] or 28),
                "harmful": parse_days_limit(prow[8]),
                "extra": int(prow[7] or 0),
                "irregular": parse_days_limit(prow[9]),
            }
        used = {"main": 0, "harmful": 0, "extra": 0, "irregular": 0}
        for p in self.db.get_person_vacations(person_id, self.current_year):
            if exclude_vacation_id is not None and p[0] == exclude_vacation_id:
                continue
            used["main"] += int(p[5] or 0)
            used["harmful"] += int(p[6] or 0)
            used["extra"] += int(p[7] or 0)
            used["irregular"] += int(p[8] or 0)
        return limits, used

    # ---------- Командировки ----------

    @staticmethod
    def _iter_days(start_iso: str, end_iso: str):
        """Даты периода ('YYYY-MM-DD', ...) включительно."""
        try:
            d = date.fromisoformat(str(start_iso)[:10])
            e = date.fromisoformat(str(end_iso)[:10])
        except ValueError:
            return
        while d <= e:
            yield d.isoformat()
            d += timedelta(days=1)

    def _clear_business_trip_shifts(self, person_id: int, start_iso: str,
                                    end_iso: str) -> None:
        """Снимает «К» с дней периода (остальные отметки не трогаются)."""
        for day_iso in self._iter_days(start_iso, end_iso):
            if self.db.get_shift(person_id, day_iso) == "К":
                self.db.set_shift(person_id, day_iso, "")

    def _sync_business_trip_shifts(self, person_id: int, start_iso: str, end_iso: str,
                                   old_start: str | None = None,
                                   old_end: str | None = None) -> None:
        """Заносит командировку в «График смен»: дни периода получают код «К».

        Со старых дней (old_start..old_end) снимается только «К».
        """
        if old_start and old_end:
            self._clear_business_trip_shifts(person_id, old_start, old_end)
        for day_iso in self._iter_days(start_iso, end_iso):
            self.db.set_shift(person_id, day_iso, "К")

    def add_business_trip(self) -> None:
        """Командировка (код «К») для выбранного сотрудника: на графике
        отпусков — свой цвет, в «Графике смен» — код «К» на дни периода."""
        if self._selected_person_id is None:
            return
        existing = self.db.get_person_vacations(self._selected_person_id)
        dlg = BusinessTripDialog(
            self._selected_person_fio(), self.current_year,
            period_data=None, existing_periods=existing, parent=self.window())
        if not dlg.exec():
            return
        s_iso, e_iso, note = dlg.get_values()
        self._save_business_trip(self._selected_person_id, s_iso, e_iso, note)
        InfoBar.success(
            title="Командировка добавлена",
            content=f"{format_date_display(s_iso)} — {format_date_display(e_iso)}: "
                    "занесена в «График смен» кодом «К».",
            orient=Qt.Orientation.Horizontal, isClosable=True,
            position=InfoBarPosition.TOP, duration=3000, parent=self.window())

    def _save_business_trip(self, person_id: int, start_iso: str, end_iso: str,
                            note: str = "", trip_id: int | None = None,
                            old_period=None) -> int:
        """Сохраняет командировку в БД (vacations, тип «Командировка», дни 0)
        и заносит её в «График смен» кодом «К». Возвращает id записи."""
        if trip_id is None:
            trip_id = self.db.add_vacation(
                person_id, start_iso, end_iso, BUSINESS_TRIP_TYPE, note,
                main_days=0, harmful_days=0, extra_days=0, irregular_days=0)
        else:
            self.db.update_vacation(
                trip_id, start_iso, end_iso, BUSINESS_TRIP_TYPE, note,
                main_days=0, harmful_days=0, extra_days=0, irregular_days=0)
        self._sync_business_trip_shifts(
            person_id, start_iso, end_iso,
            old_start=old_period[1] if old_period else None,
            old_end=old_period[2] if old_period else None)
        self.reload_all()
        return trip_id

    def add_period(self, default_month: int | None = None) -> None:
        if self._selected_person_id is None:
            return
        limits, used = self._vacation_limits(self._selected_person_id)
        existing = self.db.get_person_vacations(self._selected_person_id)
        dlg = VacationPeriodDialog(
            self._selected_person_fio(), self.current_year,
            period_data=None, existing_periods=existing,
            limits=limits, used_other=used, parent=self.window()
        )
        if default_month is not None and 1 <= default_month <= 12:
            from PyQt6.QtCore import QDate
            dlg.start_edit.setDate(QDate(self.current_year, default_month, 1))
        if not dlg.exec():
            return
        s_iso, e_iso, main_d, harm_d, extra_d, irr_d, note = dlg.get_values()
        v_type = dominant_vacation_type(main_d, harm_d, extra_d, irr_d)
        self.db.add_vacation(self._selected_person_id, s_iso, e_iso, v_type, note,
                             main_days=main_d, harmful_days=harm_d,
                             extra_days=extra_d, irregular_days=irr_d)
        self.reload_all()
        InfoBar.success(
            title="Добавлено", content="Период отпуска сохранён.",
            orient=Qt.Orientation.Horizontal, isClosable=True,
            position=InfoBarPosition.TOP, duration=2500, parent=self.window()
        )

    def edit_period(self) -> None:
        if self._selected_person_id is None:
            return
        row = self.periods_table.currentRow()
        if row < 0:
            return
        pdata = self.periods_table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        if is_business_trip(pdata):
            existing = self.db.get_person_vacations(self._selected_person_id)
            dlg = BusinessTripDialog(
                self._selected_person_fio(), self.current_year,
                period_data=pdata, existing_periods=existing, parent=self.window())
            if not dlg.exec():
                return
            s_iso, e_iso, note = dlg.get_values()
            self._save_business_trip(self._selected_person_id, s_iso, e_iso, note,
                                     trip_id=pdata[0], old_period=pdata)
            InfoBar.success(
                title="Сохранено", content="Командировка обновлена, «К» в «Графике смен» переставлен.",
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP, duration=2500, parent=self.window()
            )
            return
        limits, used = self._vacation_limits(self._selected_person_id, exclude_vacation_id=pdata[0])
        existing = self.db.get_person_vacations(self._selected_person_id)
        dlg = VacationPeriodDialog(
            self._selected_person_fio(), self.current_year,
            period_data=pdata, existing_periods=existing,
            limits=limits, used_other=used, parent=self.window()
        )
        if not dlg.exec():
            return
        s_iso, e_iso, main_d, harm_d, extra_d, irr_d, note = dlg.get_values()
        v_type = dominant_vacation_type(main_d, harm_d, extra_d, irr_d)
        self.db.update_vacation(pdata[0], s_iso, e_iso, v_type, note,
                                main_days=main_d, harmful_days=harm_d,
                                extra_days=extra_d, irregular_days=irr_d)
        self.reload_all()
        InfoBar.success(
            title="Сохранено", content="Период отпуска обновлён.",
            orient=Qt.Orientation.Horizontal, isClosable=True,
            position=InfoBarPosition.TOP, duration=2500, parent=self.window()
        )

    def delete_period(self) -> None:
        if self._selected_person_id is None:
            return
        row = self.periods_table.currentRow()
        if row < 0:
            return
        pdata = self.periods_table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        trip = is_business_trip(pdata)
        confirm = MessageBox(
            "Удалить командировку?" if trip else "Удалить период отпуска?",
            (f"Удалить командировку {format_date_display(pdata[1])} — "
             f"{format_date_display(pdata[2])}?\n"
             "Отметки «К» в «Графике смен» за эти дни будут сняты."
             if trip else
             f"Удалить отпуск {format_date_display(pdata[1])} — {format_date_display(pdata[2])}?"),
            self.window()
        )
        confirm.yesButton.setText("Удалить")
        confirm.cancelButton.setText("Отмена")
        if not confirm.exec():
            return
        self.db.delete_vacation(pdata[0])
        if trip:
            self._clear_business_trip_shifts(self._selected_person_id, pdata[1], pdata[2])
        self.reload_all()

    # ---------- Рапорт/заявление на отпуск (Word) ----------

    def export_vacation_report(self) -> None:
        """Рапорт на отпуск по шаблону Word (.docx) для выбранного периода.

        Если шаблон не задан в настройках — предлагается выбрать файл разово
        (путь сохраняется в настройки). Результат можно сразу открыть.
        """
        period = self._selected_period_data()
        if period is None or self._selected_person_id is None or is_business_trip(period):
            return

        try:
            template_path = (self.db.get_schedule_setting(VACATION_TEMPLATE_KEY, "") or "").strip()
        except Exception:
            template_path = ""
        if not template_path or not os.path.isfile(template_path):
            InfoBar.warning(
                title="Шаблон рапорта",
                content="Шаблон рапорта на отпуск не задан — выберите файл .docx. "
                        "Метки шаблона перечислены в «Настройках приложения».",
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP, duration=5000, parent=self.window())
            template_path, _ = QFileDialog.getOpenFileName(
                self, "Выберите шаблон рапорта на отпуск",
                os.path.dirname(template_path) if template_path else "",
                "Документ Word (*.docx)")
            if not template_path:
                return
            if not (self.db.get_schedule_setting(VACATION_TEMPLATE_KEY, "") or "").strip():
                self.db.set_schedule_setting(VACATION_TEMPLATE_KEY, template_path)
                InfoBar.success(
                    title="Шаблон сохранён",
                    content="Путь к шаблону рапорта записан в настройки приложения.",
                    orient=Qt.Orientation.Horizontal, isClosable=True,
                    position=InfoBarPosition.TOP, duration=3000, parent=self.window())

        prow = self._person_row_by_id(self._selected_person_id)
        surname = (prow[1] if prow else "") or "сотрудник"
        default_name = f"Рапорт_отпуск_{surname}_{str(period[1])[:10]}.docx"
        start_dir = os.path.dirname(template_path) or os.path.expanduser("~")
        output_path, _ = QFileDialog.getSaveFileName(
            self, "Сохранить рапорт на отпуск",
            os.path.join(start_dir, default_name), "Документ Word (*.docx)")
        if not output_path:
            return
        if not os.path.splitext(output_path)[1]:
            output_path += ".docx"

        try:
            unknown = generate_vacation_report(
                self.db, self._selected_person_id, period, template_path, output_path)
        except Exception as error:
            logger.exception("Не удалось сформировать рапорт на отпуск")
            InfoBar.error(
                title="Ошибка", content=str(error) or "не удалось сформировать рапорт",
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP, duration=5000, parent=self.window())
            return

        self.status_label.setText(f"Рапорт сохранён: {output_path}")
        InfoBar.success(
            title="Рапорт сформирован",
            content=f"Файл: {output_path}",
            orient=Qt.Orientation.Horizontal, isClosable=True,
            position=InfoBarPosition.TOP, duration=4000, parent=self.window())
        if unknown:
            InfoBar.warning(
                title="Неизвестные метки шаблона",
                content="Не найдены значения для меток: " + ", ".join(sorted(unknown)),
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP, duration=5000, parent=self.window())

        confirm = MessageBox(
            "Рапорт на отпуск",
            f"Файл сформирован:\n{output_path}\n\nОткрыть документ?",
            self.window())
        confirm.yesButton.setText("Открыть")
        confirm.cancelButton.setText("Закрыть")
        if not confirm.exec():
            return
        try:
            os.startfile(os.path.normpath(output_path))
        except Exception as error:
            InfoBar.error(
                title="Ошибка", content=f"Не удалось открыть файл: {error}",
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP, duration=4000, parent=self.window())
