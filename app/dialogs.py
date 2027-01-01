"""Небольшие диалоги и элементы таблиц, используемые в интерфейсе."""
from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtWidgets import (
    QAbstractScrollArea, QApplication, QCheckBox, QComboBox, QDateEdit, QDateTimeEdit,
    QDialog, QDoubleSpinBox, QFileDialog, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QSpinBox,
    QTableWidget, QTableWidgetItem, QTimeEdit, QVBoxLayout, QAbstractItemView
)
from qfluentwidgets import (
    FluentIcon as FIF, InfoBar, InfoBarPosition, LineEdit, MessageBoxBase, PrimaryPushButton, PushButton, TitleLabel
)

from app.theme import apply_dark_titlebar


class _WheelGuard(QObject):
    """Запрещает колесу мыши менять значение поля ввода значений.

    Работает для выпадающих списков, дат и числовых полей: даже если поле в фокусе
    или под курсором (в том числе при наведении), прокрутка не сбивает значение.
    Само колесо перенаправляется ближайшей прокручиваемой области, поэтому
    пролистывание формы/списка вниз продолжает работать.
    """

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Wheel:
            parent = obj.parentWidget()
            while parent is not None:
                if isinstance(parent, QAbstractScrollArea):
                    QApplication.sendEvent(parent.viewport(), event)
                    return True
                parent = parent.parentWidget()
            return True
        return False


_WHEEL_GUARD = _WheelGuard()

_WHEEL_GUARD_TYPES = (QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QDateTimeEdit, QTimeEdit)


def guard_wheel(root):
    """Поля со значениями внутри root не меняются от колеса мыши (только клавиатурой/выбором)."""
    if root is None:
        return
    for widget in root.findChildren(_WHEEL_GUARD_TYPES):
        widget.installEventFilter(_WHEEL_GUARD)
        # Внутренний редактор спинбокса/поля даты может получить колесо первым
        editor = getattr(widget, "lineEdit", None)
        if callable(editor):
            edit = editor()
            if edit is not None and hasattr(edit, "installEventFilter"):
                edit.installEventFilter(_WHEEL_GUARD)


class NumericTableWidgetItem(QTableWidgetItem):
    """Ячейка таблицы с числовой сортировкой по данным UserRole."""
    def __lt__(self, other):
        try:
            return float(self.data(Qt.ItemDataRole.UserRole)) < float(other.data(Qt.ItemDataRole.UserRole))
        except (ValueError, TypeError):
            return super().__lt__(other)


class InputMessageBox(MessageBoxBase):
    """Диалог ввода текста в стиле Fluent."""
    def __init__(self, title, label_text, parent=None):
        super().__init__(parent)
        self.titleLabel = TitleLabel(title, self)
        self.viewLayout.addWidget(self.titleLabel)
        self.line_edit = LineEdit(self)
        self.line_edit.setClearButtonEnabled(True)
        self.viewLayout.addWidget(self.line_edit)
        self.yesButton.setText("ОК")
        self.cancelButton.setText("Отмена")


class AppSettingsDialog(QDialog):
    """Настройки приложения: модули главного окна, тема, интерфейс почты.

    modules     — список пар (key, title) всех доступных модулей;
    added_keys  — ключи модулей, добавленных в главное окно;
    hidden_keys — ключи добавленных модулей, скрытых из навигации.
    """

    def __init__(self, show_reload_mail_btn: bool, parent=None, modules=None,
                 added_keys=None, hidden_keys=None, dark_theme: bool = False, db=None):
        super().__init__(parent)
        self.db = db
        self._modules = [(m[0], m[1]) for m in (modules or [])]
        added = set(added_keys or [])
        hidden = set(hidden_keys or [])
        self.setWindowTitle("Настройки приложения")
        self.setMinimumWidth(540)
        layout = QVBoxLayout(self)

        # ---------- Модули главного окна ----------
        modules_group = QGroupBox("Модули главного окна")
        modules_layout = QVBoxLayout(modules_group)
        hint = QLabel(
            "«В окне» — модуль подключён к главному окну (снимите галочку, чтобы убрать его).\n"
            "«Скрыть из меню» — модуль остаётся работать (например, автопроверка почты), "
            "но его вкладка не показывается в навигации."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray; font-size: 10pt;")
        modules_layout.addWidget(hint)

        self.modules_table = QTableWidget(len(self._modules), 3)
        self.modules_table.setHorizontalHeaderLabels(["Модуль", "В окне", "Скрыть из меню"])
        self.modules_table.verticalHeader().setVisible(False)
        self.modules_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.modules_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.modules_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        header = self.modules_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.modules_table.setFixedHeight(34 + 30 * max(1, len(self._modules)))

        for row, (key, title) in enumerate(self._modules):
            name_item = QTableWidgetItem(title)
            name_item.setData(Qt.ItemDataRole.UserRole, key)
            self.modules_table.setItem(row, 0, name_item)

            in_window = QTableWidgetItem()
            in_window.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            in_window.setCheckState(Qt.CheckState.Checked if key in added else Qt.CheckState.Unchecked)
            self.modules_table.setItem(row, 1, in_window)

            hide_item = QTableWidgetItem()
            hide_item.setFlags(self._hide_item_flags(key in added))
            hide_item.setCheckState(
                Qt.CheckState.Checked if (key in added and key in hidden) else Qt.CheckState.Unchecked
            )
            self.modules_table.setItem(row, 2, hide_item)

        self.modules_table.itemChanged.connect(self._on_module_item_changed)
        modules_layout.addWidget(self.modules_table)

        # ---------- Резервное копирование БД ----------
        if self.db is not None:
            backup_group = QGroupBox("Резервное копирование базы данных")
            backup_layout = QHBoxLayout(backup_group)
            backup_layout.addWidget(QLabel("Создать копию database.db:"))
            self.btn_backup = PushButton(FIF.SAVE, "Создать резервную копию")
            self.btn_backup.clicked.connect(self._create_backup)
            backup_layout.addWidget(self.btn_backup)
            layout.addWidget(backup_group)

            # ---------- Шаблон табеля Т-12 ----------
            from app.schedule.timesheet_export import TEMPLATE_SETTING_KEY
            template_group = QGroupBox("Шаблон табеля Т-12")
            template_layout = QHBoxLayout(template_group)
            template_layout.addWidget(QLabel("Файл-шаблон (например, образец 50 ПСЧ):"))
            self.template_path_edit = LineEdit(self)
            self.template_path_edit.setPlaceholderText("Путь к .xlsx или пусто — программная форма")
            try:
                cur = self.db.get_schedule_setting(TEMPLATE_SETTING_KEY, "")
            except Exception:
                cur = ""
            self.template_path_edit.setText(cur or "")
            template_layout.addWidget(self.template_path_edit)
            btn_browse = PushButton(FIF.FOLDER, "Выбрать")
            btn_browse.clicked.connect(self._browse_template)
            template_layout.addWidget(btn_browse)
            layout.addWidget(template_group)

            # ---------- Шаблон рапорта на отпуск (Word) ----------
            from app.vacation.vacation_export import (
                VACATION_PLACEHOLDER_HELP, VACATION_TEMPLATE_KEY)
            vacation_group = QGroupBox("Шаблон рапорта на отпуск (.docx)")
            vacation_layout = QVBoxLayout(vacation_group)
            vacation_row = QHBoxLayout()
            vacation_row.addWidget(QLabel("Файл-шаблон рапорта:"))
            self.vacation_template_edit = LineEdit(self)
            self.vacation_template_edit.setPlaceholderText(
                "Путь к .docx шаблону рапорта (например, образец рапорта на отпуск)")
            try:
                cur_vacation = self.db.get_schedule_setting(VACATION_TEMPLATE_KEY, "")
            except Exception:
                cur_vacation = ""
            self.vacation_template_edit.setText(cur_vacation or "")
            vacation_row.addWidget(self.vacation_template_edit)
            btn_vacation_browse = PushButton(FIF.FOLDER, "Выбрать")
            btn_vacation_browse.clicked.connect(self._browse_vacation_template)
            vacation_row.addWidget(btn_vacation_browse)
            vacation_layout.addLayout(vacation_row)
            vacation_hint = QLabel(VACATION_PLACEHOLDER_HELP)
            vacation_hint.setWordWrap(True)
            vacation_hint.setStyleSheet("color: gray; font-size: 10pt;")
            vacation_layout.addWidget(vacation_hint)
            layout.addWidget(vacation_group)

            # ---------- Табель: подразделение и часть ----------
            from app.schedule.timesheet_export import (
                SUBDIVISION_SETTING_KEY, PART_SETTING_KEY)
            tabel_group = QGroupBox("Табель: подразделение и часть")
            tabel_layout = QVBoxLayout(tabel_group)
            tabel_layout.addWidget(QLabel("Подразделение (заполняется в табеле Т-12):"))
            self.subdivision_edit = LineEdit(self)
            self.subdivision_edit.setPlaceholderText("Например: 50 ПСЧ")
            try:
                self.subdivision_edit.setText(
                    self.db.get_schedule_setting(SUBDIVISION_SETTING_KEY, "") or "")
            except Exception:
                pass
            tabel_layout.addWidget(self.subdivision_edit)
            tabel_layout.addWidget(QLabel("Часть (номер части — в имени файла табеля):"))
            self.part_edit = LineEdit(self)
            self.part_edit.setPlaceholderText("Например: 50 ПСЧ")
            try:
                self.part_edit.setText(
                    self.db.get_schedule_setting(PART_SETTING_KEY, "") or "")
            except Exception:
                pass
            tabel_layout.addWidget(self.part_edit)
            layout.addWidget(tabel_group)
        layout.addWidget(modules_group)

        # ---------- Интерфейс ----------
        view_group = QGroupBox("Интерфейс")
        view_layout = QVBoxLayout(view_group)
        self.chk_dark_theme = QCheckBox("Тёмная тема")
        self.chk_dark_theme.setChecked(bool(dark_theme))
        view_layout.addWidget(self.chk_dark_theme)
        self.chk_reload_mail_btn = QCheckBox(
            "Показывать кнопку «Удалить (скачать при проверке)»"
        )
        self.chk_reload_mail_btn.setChecked(show_reload_mail_btn)
        view_layout.addWidget(self.chk_reload_mail_btn)
        layout.addWidget(view_group)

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

    @staticmethod
    def _hide_item_flags(enabled: bool):
        return Qt.ItemFlag.ItemIsUserCheckable | (Qt.ItemFlag.ItemIsEnabled if enabled else Qt.ItemFlag.NoItemFlags)

    def showEvent(self, event):
        super().showEvent(event)
        apply_dark_titlebar(self)

    def _on_module_item_changed(self, item):
        if item.column() != 1:
            return
        row = item.row()
        hide_item = self.modules_table.item(row, 2)
        if hide_item is None:
            return
        checked = item.checkState() == Qt.CheckState.Checked
        hide_item.setFlags(self._hide_item_flags(checked))
        if not checked:
            hide_item.setCheckState(Qt.CheckState.Unchecked)

    def get_show_reload_mail_btn(self) -> bool:
        return self.chk_reload_mail_btn.isChecked()

    def get_dark_theme(self) -> bool:
        return self.chk_dark_theme.isChecked()

    def _create_backup(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Сохранить резервную копию", "database_backup.db", "SQLite DB (*.db)"
        )
        if not path:
            return
        if self.db.backup_database(path):
            InfoBar.success(
                title="Резервная копия",
                content=f"Сохранено: {path}",
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=3000,
                parent=self
            )
        else:
            InfoBar.error(
                title="Ошибка",
                content="Не удалось создать резервную копию",
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=3000,
                parent=self
            )

    def _browse_template(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Выбрать шаблон табеля", "", "Книга Excel (*.xlsx)"
        )
        if path:
            self.template_path_edit.setText(path)

    def _browse_vacation_template(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Выбрать шаблон рапорта на отпуск", "", "Документ Word (*.docx)"
        )
        if path:
            self.vacation_template_edit.setText(path)

    def accept(self):
        added, _hidden = self.get_modules_config()
        if self._modules and not added:
            InfoBar.warning(
                title="Модули", content="Должен остаться хотя бы один модуль в главном окне.",
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP, duration=3000, parent=self
            )
            return
        if self.db is not None and hasattr(self, "template_path_edit"):
            try:
                from app.schedule.timesheet_export import (
                    TEMPLATE_SETTING_KEY, SUBDIVISION_SETTING_KEY, PART_SETTING_KEY)
                self.db.set_schedule_setting(TEMPLATE_SETTING_KEY, self.template_path_edit.text().strip())
                if hasattr(self, "subdivision_edit"):
                    self.db.set_schedule_setting(
                        SUBDIVISION_SETTING_KEY, self.subdivision_edit.text().strip())
                if hasattr(self, "part_edit"):
                    self.db.set_schedule_setting(
                        PART_SETTING_KEY, self.part_edit.text().strip())
                if hasattr(self, "vacation_template_edit"):
                    from app.vacation.vacation_export import VACATION_TEMPLATE_KEY
                    self.db.set_schedule_setting(
                        VACATION_TEMPLATE_KEY, self.vacation_template_edit.text().strip())
            except Exception:
                pass
        super().accept()

    def get_modules_config(self):
        """Возвращает (added_keys, hidden_keys) по состоянию таблицы модулей."""
        added, hidden = [], []
        for row in range(self.modules_table.rowCount()):
            key = self.modules_table.item(row, 0).data(Qt.ItemDataRole.UserRole)
            in_window = self.modules_table.item(row, 1).checkState() == Qt.CheckState.Checked
            is_hidden = self.modules_table.item(row, 2).checkState() == Qt.CheckState.Checked
            if in_window:
                added.append(key)
                if is_hidden:
                    hidden.append(key)
        return added, hidden
