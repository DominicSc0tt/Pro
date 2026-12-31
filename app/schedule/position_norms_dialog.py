"""Диалог «Нормы должностей» для графика смен.

Норма рабочих часов в неделю задаётся по должности (например, Водитель — 40,
Начальник караула — 36) и хранится в schedule_settings ключом 'position_norms'
(см. DatabaseManager.get_position_norms / set_position_norms).

По норме в графике смен считается месячная норма (ч/нед × рабочие дни
Пн–Пт ÷ 5) и отклонение фактических «Часов» от неё (колонки «Норма» и
«Откл.»); нормы — справочные, на автозаполнение смен не влияют.
"""
from PyQt6.QtCore import Qt, QEvent, QTimer
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QSpinBox,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
)
from qfluentwidgets import PushButton, PrimaryPushButton, MessageBox

from app.dialogs import guard_wheel
from app.theme import apply_dark_titlebar
from app.people.person_card_dialog import POSITIONS

# Допустимая норма часов в неделю (0 — должность не нормируется).
MIN_WEEK_HOURS = 0
MAX_WEEK_HOURS = 60


class _NormSpinBox(QSpinBox):
    """QSpinBox, позволяющий сразу набирать цифры поверх «— без нормы».

    В стандартном QSpinBox текст specialValueText мешает валидатору принимать
    цифры с клавиатуры. Здесь при фокусе/клике текст выделяется целиком, а
    первая введённая цифра при значении 0 сразу очищает «— без нормы».
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lineEdit().installEventFilter(self)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        QTimer.singleShot(0, self.selectAll)

    def eventFilter(self, obj, event):
        if obj is self.lineEdit():
            etype = event.type()
            if etype == QEvent.Type.MouseButtonRelease and self.value() == self.minimum():
                if not self.lineEdit().hasSelectedText():
                    QTimer.singleShot(0, self.selectAll)
            elif etype == QEvent.Type.KeyPress:
                text = event.text()
                if text and text.isdigit() and self.lineEdit().text() == self.specialValueText():
                    self.lineEdit().clear()
        return super().eventFilter(obj, event)


class PositionNormsDialog(QDialog):
    """Редактор норм часов в неделю по должностям.

    Результат — атрибут ``norms``: {должность: ч/нед} без нулевых значений
    (заполняется в accept()); ``positions`` — порядок строк таблицы.
    """

    def __init__(self, norms=None, extra_positions=(), parent=None, db=None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Нормы должностей")
        self.setMinimumWidth(620)
        norms = dict(norms or {})
        self.norms = dict(norms)
        self.positions = self._collect_positions(extra_positions)

        layout = QVBoxLayout(self)
        hint = QLabel(
            "Норма рабочих часов в неделю по должности (например, Водитель — 40, "
            "Начальник караула — 36).\n"
            "Месячная норма = ч/нед × рабочие дни Пн–Пт ÷ 5; в графике смен она "
            "сравнивается с колонкой «Часы» (колонка «Откл.»).\n"
            "«— без нормы» — должность без нормы.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray; font-size: 10pt;")
        layout.addWidget(hint)

        self.table = QTableWidget(len(self.positions), 2, self)
        self.table.setHorizontalHeaderLabels(["Должность", "Часов в неделю"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        # ResizeToContents подстраивается под заголовок и ширину QSpinBox при любом DPI/теме.
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self._rebuild_table()
        self.table.cellClicked.connect(self._focus_row_spin)
        layout.addWidget(self.table, 1)
        guard_wheel(self)

        btns = QHBoxLayout()
        btn_positions = PushButton("Должности…")
        btn_positions.setToolTip("Добавить, переименовать или удалить должности")
        btn_positions.clicked.connect(self._open_positions)
        btn_reset = PushButton("Сбросить все")
        btn_reset.clicked.connect(self._reset_all)
        btn_done = PrimaryPushButton("Сохранить")
        btn_done.clicked.connect(self.accept)
        btns.addWidget(btn_positions)
        btns.addWidget(btn_reset)
        btns.addStretch(1)
        btns.addWidget(btn_done)
        layout.addLayout(btns)
        self.resize(640, min(640, 210 + len(self.positions) * 42))

    def showEvent(self, event):
        super().showEvent(event)
        apply_dark_titlebar(self)

    def _focus_row_spin(self, row, _col):
        spin = self.table.cellWidget(row, 1)
        if spin is not None:
            spin.setFocus(Qt.FocusReason.MouseFocusReason)
            spin.selectAll()

    def _reset_all(self):
        confirm = MessageBox(
            "Сбросить нормы?",
            "Обнулить нормы всех должностей из этого списка?",
            self)
        confirm.yesButton.setText("Сбросить")
        confirm.cancelButton.setText("Отмена")
        if not confirm.exec():
            return
        for row in range(self.table.rowCount()):
            spin = self.table.cellWidget(row, 1)
            if spin is not None:
                spin.setValue(MIN_WEEK_HOURS)

    def _collect_positions(self, extra_positions=()):
        """Должности таблицы: справочник БД (или список карточки) + из БД/норм."""
        if self.db is not None:
            base = [p for p in self.db.get_positions() if p]
        else:
            base = [p for p in POSITIONS if p]
        positions = list(dict.fromkeys(
            base + sorted(p for p in (extra_positions or ()) if p)))
        positions += sorted(p for p in self.norms if p and p not in positions)
        return positions

    def _rebuild_table(self):
        """Пересоздаёт строки таблицы из self.positions и self.norms."""
        self.table.setRowCount(len(self.positions))
        row_h = 42
        for row, pos in enumerate(self.positions):
            name_item = QTableWidgetItem(pos)
            name_item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.table.setItem(row, 0, name_item)
            spin = _NormSpinBox()
            spin.setRange(MIN_WEEK_HOURS, MAX_WEEK_HOURS)
            spin.setSpecialValueText("— без нормы")
            spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
            spin.setValue(int(self.norms.get(pos, MIN_WEEK_HOURS)))
            spin.setToolTip("Рабочих часов в неделю; 0 — должность не нормируется")
            row_h = max(row_h, spin.sizeHint().height() + 8)
            self.table.setCellWidget(row, 1, spin)
        self.table.verticalHeader().setDefaultSectionSize(row_h)

    def _reload_positions(self):
        """После изменения справочника: сохранить введённые нормы и пересобрать строки."""
        for row, pos in enumerate(self.positions):
            spin = self.table.cellWidget(row, 1)
            if spin is not None:
                self.norms[pos] = spin.value()
        self.positions = self._collect_positions()
        self._rebuild_table()
        self.resize(640, min(640, 210 + len(self.positions) * 42))

    def _open_positions(self):
        """Диалог «Должности»; после закрытия — пересобрать таблицу."""
        if self.db is None:
            return
        from app.people.positions_dialog import PositionsDialog
        dlg = PositionsDialog(self.db, self)
        dlg.exec()
        self._reload_positions()

    def accept(self):
        """Собирает ненулевые нормы в атрибут ``norms`` и закрывает диалог."""
        norms = {}
        for row, pos in enumerate(self.positions):
            spin = self.table.cellWidget(row, 1)
            if spin is not None and spin.value() > MIN_WEEK_HOURS:
                norms[pos] = spin.value()
        self.norms = norms
        super().accept()