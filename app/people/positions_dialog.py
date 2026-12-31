"""Диалог «Должности»: добавление, переименование и удаление должностей.

Список хранится в таблице positions (DatabaseManager.get_positions и др.).
Переименование обновляет должность у людей и в нормах часов (position_norms);
удаление запрещено, пока должность присвоена хотя бы одному сотруднику.
Открывается из карточки человека и из диалога «Нормы должностей».
"""
import logging

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QListWidget, QLabel,
    QAbstractItemView,
)
from qfluentwidgets import (
    PushButton, PrimaryPushButton, InfoBar, InfoBarPosition,
)

from app.core.database import DatabaseManager
from app.dialogs import InputMessageBox
from app.theme import apply_dark_titlebar

logger = logging.getLogger(__name__)


class PositionsDialog(QDialog):
    """Редактор справочника должностей (список + Добавить/Переименовать/Удалить)."""

    def __init__(self, db: DatabaseManager, parent=None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("Должности")
        self.setMinimumSize(380, 380)

        layout = QVBoxLayout(self)
        hint = QLabel(
            "Список должностей общий для всех сотрудников (справочник).\n"
            "Переименование изменит должность у ВСЕХ, у кого она указана, и в нормах.\n"
            "Чтобы поменять должность только одному сотруднику — впишите её в карточке "
            "(поле «Должность»).")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray; font-size: 10pt;")
        layout.addWidget(hint)

        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.itemDoubleClicked.connect(lambda _item: self._rename())
        self._reload()
        layout.addWidget(self.list, 1)

        btns = QHBoxLayout()
        btn_add = PushButton("Добавить")
        btn_add.clicked.connect(self._add)
        btn_rename = PushButton("Переименовать")
        btn_rename.clicked.connect(self._rename)
        btn_delete = PushButton("Удалить")
        btn_delete.clicked.connect(self._delete)
        btn_close = PrimaryPushButton("Закрыть")
        btn_close.clicked.connect(self.accept)
        for btn in (btn_add, btn_rename, btn_delete):
            btns.addWidget(btn)
        btns.addStretch(1)
        btns.addWidget(btn_close)
        layout.addLayout(btns)
        self.resize(400, 460)

    def showEvent(self, event):
        super().showEvent(event)
        apply_dark_titlebar(self)

    def _reload(self, select: str = ""):
        """Перечитывает список должностей из БД; select — имя для выделения."""
        self.list.clear()
        self.list.addItems(self.db.get_positions())
        if select:
            for i in range(self.list.count()):
                if self.list.item(i).text() == select:
                    self.list.setCurrentRow(i)
                    break

    def _selected(self) -> str:
        item = self.list.currentItem()
        return item.text().strip() if item else ""

    def _warn(self, message: str):
        InfoBar.warning(
            title="Внимание", content=message,
            orient=Qt.Orientation.Horizontal, isClosable=True,
            position=InfoBarPosition.TOP, duration=3500, parent=self)

    def _add(self):
        box = InputMessageBox("Новая должность", "Название должности:", self)
        if not box.exec():
            return
        name = box.line_edit.text().strip()
        if not name:
            self._warn("Введите название должности.")
            return
        try:
            self.db.add_position(name)
        except ValueError as error:
            self._warn(str(error))
            return
        logger.info("Должность добавлена: %s", name)
        self._reload(select=name)

    def _rename(self):
        old = self._selected()
        if not old:
            self._warn("Выберите должность в списке.")
            return
        box = InputMessageBox("Переименовать должность",
                              f"«{old}» → новое название:", self)
        box.line_edit.setText(old)
        if not box.exec():
            return
        new = box.line_edit.text().strip()
        if not new:
            self._warn("Введите название должности.")
            return
        if new == old:
            return
        count = self.db.position_usage(old)
        if count:
            from qfluentwidgets import MessageBox
            confirm = MessageBox(
                "Переименовать должность?",
                f"Должность «{old}» изменится на «{new}» у {count} "
                f"сотрудник{'а' if count == 1 else 'ов'}, у которых она указана, "
                "и в нормах часов.\n\nЭто не то, что нужно? Тогда поменяйте "
                "должность у конкретного сотрудника в его карточке — там можно "
                "вписать своё значение.",
                self)
            confirm.yesButton.setText("Переименовать у всех")
            confirm.cancelButton.setText("Отмена")
            if not confirm.exec():
                return
        try:
            self.db.rename_position(old, new)
        except ValueError as error:
            self._warn(str(error))
            return
        logger.info("Должность переименована: %s → %s", old, new)
        self._reload(select=new)

    def _delete(self):
        name = self._selected()
        if not name:
            self._warn("Выберите должность в списке.")
            return
        from qfluentwidgets import MessageBox
        box = MessageBox(
            "Удалить должность?",
            f"Удалить «{name}» из списка? Нормы часов для неё тоже будут убраны.",
            self)
        box.yesButton.setText("Удалить")
        box.cancelButton.setText("Отмена")
        if not box.exec():
            return
        try:
            self.db.delete_position(name)
        except ValueError as error:
            self._warn(str(error))
            return
        logger.info("Должность удалена: %s", name)
        self._reload()
