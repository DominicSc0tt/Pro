"""Диалог «Праздничные дни» для графика смен.

Праздники задаются вручную (день + месяц) и повторяются каждый год.
В праздничные дни сотрудники вне караулов не работают («Р» по будням Пн–Пт,
кроме праздников); караулы работают по своей ротации независимо от праздников.
"""
import calendar

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QSpinBox, QComboBox, QLabel,
    QListWidget, QListWidgetItem, QAbstractItemView
)
from qfluentwidgets import PushButton, PrimaryPushButton, InfoBar, InfoBarPosition

from app.dialogs import guard_wheel
from app.theme import apply_dark_titlebar

MONTH_NAMES = ("Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
               "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь")
_GENITIVE_MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня",
                    "июля", "августа", "сентября", "октября", "ноября", "декабря")


def format_holiday(md: str) -> str:
    """'01-05' → '5 января'."""
    month, day = int(md[:2]), int(md[3:])
    return f"{day} {_GENITIVE_MONTHS[month - 1]}"


class HolidaysDialog(QDialog):
    """Редактор списка праздничных дней (день + месяц, ежегодно).

    Результат — атрибут ``holidays``: отсортированный список строк 'MM-DD'.
    """

    def __init__(self, holidays=(), parent=None):
        super().__init__(parent)
        self.setWindowTitle("Праздничные дни")
        self.setMinimumWidth(380)
        self.holidays = sorted(holidays)

        layout = QVBoxLayout(self)
        hint = QLabel(
            "Официальные праздники, переносы и сокращённые дни берутся из "
            "производственного календаря (xmlcalendar.ru). Здесь можно добавить "
            "дополнительные нерабочие дни (например, местные): день + месяц, "
            "повторяются каждый год.\nВ эти дни сотрудники вне караулов не работают.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray; font-size: 10pt;")
        layout.addWidget(hint)

        row = QHBoxLayout()
        self.day_spin = QSpinBox()
        self.day_spin.setRange(1, 31)
        self.month_combo = QComboBox()
        self.month_combo.addItems(MONTH_NAMES)
        self.month_combo.currentIndexChanged.connect(self._clamp_day)
        self._clamp_day()
        btn_add = PushButton("Добавить")
        btn_add.clicked.connect(self._add_holiday)
        row.addWidget(self.day_spin)
        row.addWidget(self.month_combo, 1)
        row.addWidget(btn_add)
        layout.addLayout(row)

        self.list_widget = QListWidget()
        self.list_widget.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._reload_list()
        layout.addWidget(self.list_widget, 1)
        guard_wheel(self)

        btns = QHBoxLayout()
        btn_del = PushButton("Удалить")
        btn_del.clicked.connect(self._remove_selected)
        btn_done = PrimaryPushButton("Готово")
        btn_done.clicked.connect(self.accept)
        btns.addWidget(btn_del)
        btns.addStretch(1)
        btns.addWidget(btn_done)
        layout.addLayout(btns)

    def showEvent(self, event):
        super().showEvent(event)
        apply_dark_titlebar(self)

    def _clamp_day(self):
        """Ограничивает день числом дней месяца (2000 — високосный год)."""
        max_day = calendar.monthrange(2000, self.month_combo.currentIndex() + 1)[1]
        self.day_spin.setRange(1, max_day)

    def _add_holiday(self):
        md = f"{self.month_combo.currentIndex() + 1:02d}-{self.day_spin.value():02d}"
        if md in self.holidays:
            InfoBar.warning(
                title="Праздничный день",
                content="Этот день уже добавлен в список.",
                isClosable=True, position=InfoBarPosition.TOP,
                duration=2000, parent=self)
            return
        self.holidays.append(md)
        self._reload_list(md)

    def _remove_selected(self):
        item = self.list_widget.currentItem()
        if item is None:
            return
        self.holidays.remove(item.data(Qt.ItemDataRole.UserRole))
        self._reload_list()

    def _reload_list(self, select=None):
        """Перезаполняет список праздников (сортировка по месяцу и дню)."""
        self.holidays.sort()
        self.list_widget.clear()
        for md in self.holidays:
            item = QListWidgetItem(format_holiday(md))
            item.setData(Qt.ItemDataRole.UserRole, md)
            self.list_widget.addItem(item)
            if md == select:
                self.list_widget.setCurrentItem(item)
