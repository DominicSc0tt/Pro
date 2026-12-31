"""Диалог карточки человека: личные данные, служебная информация (подразделение
— караул из графика смен), паспорт, ИНН, СНИЛС, образование, категории и
дополнительные поля. Документы можно прикрепить прямо из карточки."""
import os
import logging

from PyQt6.QtCore import Qt, QDate, QEvent, QObject, QRegularExpression, QPoint, QRect, QTimer
from PyQt6.QtGui import QAction, QColor, QPainter, QRegularExpressionValidator, QTextCharFormat
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QFormLayout, QListWidget, QListWidgetItem, QHBoxLayout, QGroupBox, QWidget,
    QDateEdit, QScrollArea, QFrame, QFileDialog, QComboBox, QLabel, QPushButton, QApplication,
    QLineEdit, QAbstractSpinBox, QCalendarWidget, QTableView, QTableWidget, QTableWidgetItem,
    QAbstractItemView, QHeaderView, QSpinBox
)
from qfluentwidgets import (
    LineEdit, TextEdit, PushButton, PrimaryPushButton, InfoBar, InfoBarPosition, MessageBox,
    FluentIcon as FIF, isDarkTheme
)

from app.dialogs import InputMessageBox, guard_wheel
from app.core.database import DatabaseManager, DEFAULT_POSITIONS
from app.core.file_manager import copy_file_to_storage, delete_file, open_file
from app.people.people_utils import calculate_age, format_date_display, format_phone, plural, check_snils
from app.theme import apply_dark_titlebar

logger = logging.getLogger(__name__)

EDUCATION_LEVELS = ("", "среднее", "среднее профессиональное", "высшее", "неоконченное высшее")

# Подразделение в разделе «Служебная информация» — это караул человека в
# графике смен (person_crews.crew): «1 Караул»…«4 Караул» хранятся как К1…К4,
# «Вне караулов» — без караула: работа по будням Пн–Пт, праздничные дни
# (настраиваются в «График смен» → «Праздники») — выходные.
SERVICE_UNITS = ("1 Караул", "2 Караул", "3 Караул", "4 Караул", "Вне караулов")
_UNIT_TO_CREW = {"1 Караул": "К1", "2 Караул": "К2", "3 Караул": "К3",
                 "4 Караул": "К4", "Вне караулов": ""}
_CREW_TO_UNIT = {crew: unit for unit, crew in _UNIT_TO_CREW.items() if crew}

# Должности сотрудников (раздел «Служебная информация» карточки человека).
# Стартовый список справочника БД; редактируется в диалоге «Должности».
POSITIONS = ("",) + DEFAULT_POSITIONS


class _DateTypingFilter(QObject):
    """Перехватывает клавиатурный ввод в поле даты (см. OptionalDateEdit)."""

    def __init__(self, edit):
        super().__init__(edit)
        self.edit = edit

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.KeyPress:
            return self.edit._handle_key_press(event)
        return False


class _CalendarHeaderOverlay(QWidget):
    """Подложка над сеткой всплывающего календаря.

    Подсвечивает строку дней недели («Пн…Вс») и колонку порядковых номеров
    недель, отделяя их от чисел месяца линиями. В Qt 6 имена дней — нулевой
    ряд модели, а номера недель — нулевой столбец (внутренний QHeaderView
    скрыт), поэтому QSS до них не дотягивается. Для мыши прозрачна: клики
    проходят в сетку.
    """

    def __init__(self, view):
        super().__init__(view)
        self._view = view
        self._tint = QColor(255, 255, 255, 22)
        self._line = QColor("#4a5378")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()

    def apply_theme(self, dark):
        self._tint = QColor(255, 255, 255, 22) if dark else QColor(43, 52, 64, 22)
        self._line = QColor("#4a5378") if dark else QColor("#c9d2e0")
        self.update()

    def sync(self):
        """Подгоняет геометрию под вид сетки и показывает подложку."""
        view = self._view
        self.setGeometry(0, 0, view.width(), view.height())
        self.raise_()
        self.show()

    def paintEvent(self, event):
        view = self._view
        model = view.model()
        if model is None or model.rowCount() < 1 or model.columnCount() < 2:
            return
        vp = view.viewport().geometry()
        row_y = vp.y() + view.rowViewportPosition(0)
        row_h = view.rowHeight(0)
        if row_h <= 0:
            return
        painter = QPainter(self)
        # колонка номеров недель (нулевой столбец) и линия справа от неё
        col_w = view.columnWidth(0)
        col1_x = vp.x() + view.columnViewportPosition(1)
        if col_w > 0 and col1_x > vp.x():
            painter.fillRect(QRect(vp.x(), vp.y(), col_w, vp.height()), self._tint)
            painter.fillRect(QRect(col1_x, vp.y(), 1, vp.height()), self._line)
        # строка дней недели и линия под ней (правее колонки недель)
        band_x = col1_x if col_w > 0 else vp.x()
        right = vp.x() + vp.width()
        if right > band_x:
            painter.fillRect(QRect(band_x, row_y, right - band_x, row_h), self._tint)
            painter.fillRect(QRect(band_x, row_y + row_h, right - band_x, 1), self._line)


class OptionalDateEdit(QDateEdit):
    """Поле даты с пустым значением «не указана».

    Дату можно выбрать в календаре — иконка справа внутри поля (а также F4 или
    Alt+Down) открывает всплывающий календарь на месяце выбранной даты, для
    пустого поля — на текущем месяце. Либо набрать дату с клавиатуры целиком
    («15.03.1990», «15031990») — набранное принимается по Enter (он же снимает
    фокус с поля), по Tab и при уходе фокуса. Штатный QDateEdit правит дату
    только по секциям, а с текстом-заглушкой «не указана» и вовсе отклоняет
    ввод, поэтому набор ведём сами: клавиши приходят в спинбокс (он
    focus-widget), их обрабатывает keyPressEvent, а фильтр на lineEdit страхует
    события, отправленные прямо в редактор. Пустое значение — минимальная дата
    1900-01-01.
    """

    EMPTY_TEXT = "не указана"
    _TYPED_FORMATS = ("dd.MM.yyyy", "d.M.yyyy", "ddMMyyyy")
    _SHORT_YEAR_FORMATS = ("dd.MM.yy", "ddMMyy")
    _CENTURY_PIVOT = 70  # 00–69 → 2000–2069, 70–99 → 1970–1999

    def __init__(self, parent=None):
        super().__init__(parent)
        # Поле без штатных кнопок спинбокса: справа — иконка календаря,
        # открывающая наш всплывающий календарь (см. _show_calendar_popup)
        self.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.setDisplayFormat("dd.MM.yyyy")
        self.setMinimumDate(QDate(1900, 1, 1))
        self.setSpecialValueText(self.EMPTY_TEXT)
        self.setDate(self.minimumDate())
        self._typed = ""
        self._typing = False
        self._calendar = None
        self._calendar_overlay = None
        self._editor = self.lineEdit()
        # Штатный валидатор спинбокса не пропускает набор даты строкой
        self._editor.setValidator(None)
        self._editor.installEventFilter(_DateTypingFilter(self))
        self.dateChanged.connect(self._reset_typing)
        # Иконка календаря внутри поля справа: клик открывает календарь
        self._calendar_action = QAction(FIF.CALENDAR.icon(), "Выбрать дату в календаре", self)
        self._calendar_action.setToolTip("Выбрать дату в календаре (F4)")
        self._calendar_action.triggered.connect(self._show_calendar_popup)
        self._editor.addAction(self._calendar_action, QLineEdit.ActionPosition.TrailingPosition)

    def _reset_typing(self, *_):
        self._typing = False
        self._typed = ""

    def _show_typed(self):
        """Показывает в поле набранную пользователем строку."""
        self._editor.blockSignals(True)
        self._editor.setText(self._typed)
        self._editor.setCursorPosition(len(self._typed))
        self._editor.deselect()
        self._editor.blockSignals(False)

    def _restore_display(self):
        """Возвращает штатное отображение текущего значения."""
        self._reset_typing()
        current = self.date()
        text = self.EMPTY_TEXT if current == self.minimumDate() else current.toString(self.displayFormat())
        self._editor.blockSignals(True)
        self._editor.setText(text)
        self._editor.setCursorPosition(len(text))
        self._editor.deselect()
        self._editor.blockSignals(False)

    def _parse_typed(self):
        text = self._typed.strip()
        if not text:
            return None
        for fmt in self._TYPED_FORMATS:
            parsed = QDate.fromString(text, fmt)
            if parsed.isValid() and parsed >= self.minimumDate():
                return parsed
        # QDate.fromString трактует «yy» как 19xx, поэтому век выбираем сами
        for fmt in self._SHORT_YEAR_FORMATS:
            parsed = QDate.fromString(text, fmt)
            if not parsed.isValid():
                continue
            yy = int(text[-2:])
            year = 2000 + yy if yy < self._CENTURY_PIVOT else 1900 + yy
            fixed = QDate(year, parsed.month(), parsed.day())
            if fixed.isValid() and fixed >= self.minimumDate():
                return fixed
        return None

    def focusOutEvent(self, event):
        # Фокус получает сам спинбокс (lineEdit — его focus-proxy), поэтому
        # фиксируем набранное здесь, до штатной обработки ухода фокуса.
        self._commit_typed()
        super().focusOutEvent(event)

    def _commit_typed(self):
        """Фиксирует набранную строку: дата меняется, только если она корректна."""
        if not self._typing:
            return
        parsed = self._parse_typed()
        self._reset_typing()
        if parsed is not None:
            self.setDate(parsed)
            self.editingFinished.emit()
        self._restore_display()

    def _handle_key_press(self, event) -> bool:
        key = event.key()
        text = event.text()
        # F4 или Alt+Down открывают календарь в любом режиме
        if key == Qt.Key.Key_F4 or (key == Qt.Key.Key_Down
                                    and event.modifiers() & Qt.KeyboardModifier.AltModifier):
            self._show_calendar_popup()
            return True
        # Ctrl+V: вставленный текст попадает в буфер набора и фиксируется
        # по Enter/Tab/уходу фокуса, как обычный набор
        if key == Qt.Key.Key_V and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            clip = QApplication.clipboard().text().strip()
            if clip:
                self._typed = (self._typed + clip) if self._typing else clip
                self._typing = True
                self._show_typed()
            return True
        # Tab/Shift+Tab: фиксируем набор и сами переносим фокус — штатный
        # QAbstractSpinBox проглатывает Tab, не передвигая фокус
        if key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            self._commit_typed()
            self._shift_focus(key == Qt.Key.Key_Tab)
            return True
        if self._typing:
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._commit_typed()
                # Enter завершает правку: снимаем фокус с поля
                self.clearFocus()
                return True
            if key == Qt.Key.Key_Escape:
                self._restore_display()
                return True
            if key == Qt.Key.Key_Backspace:
                self._typed = self._typed[:-1]
                if self._typed:
                    self._show_typed()
                else:
                    self._restore_display()
                return True
            if key == Qt.Key.Key_Delete:
                self._restore_display()
                return True
            if text and text in ".,/":
                if self._typed:
                    self._typed += "."
                    self._show_typed()
                return True
            if text and text.isdigit():
                self._typed += text
                self._show_typed()
                return True
            if text and text.isprintable():
                return True
            # Tab, стрелки и прочие служебные клавиши: фиксируем ввод и
            # пропускаем клавишу дальше в штатную обработку
            self._commit_typed()
            return False
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.interpretText()
            # Enter поглощаем сами: иначе он всплывает до диалога и «нажимает»
            # его кнопку по умолчанию (добавлял лишнюю строку доп. поля),
            # и заодно снимаем фокус: Enter завершает правку поля.
            self.clearFocus()
            return True
        if key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
            # Очистка даты: поле возвращается к «не указана»
            self.setDate(self.minimumDate())
            self._restore_display()
            return True
        if text and text.isdigit():
            self._typing = True
            self._typed = text
            self._show_typed()
            return True
        if text and text.isprintable():
            return True
        return False

    def keyPressEvent(self, event):
        # Клавиатурный ввод приходит в сам спинбокс (он focus-widget), а не в
        # lineEdit, поэтому обрабатываем его здесь; фильтр на lineEdit ловит
        # события, отправленные напрямую в редактор.
        if self._handle_key_press(event):
            event.accept()
            return
        super().keyPressEvent(event)

    def _shift_focus(self, forward=True):
        """Переносит фокус на следующий/предыдущий виджет в цепочке фокуса.

        Внутренний lineEdit — потомок этого спинбокса и его focus-proxy, поэтому
        обычный focusNextChild() возвращал бы фокус в это же поле; потомков
        пропускаем.
        """
        nxt = self.nextInFocusChain() if forward else self.previousInFocusChain()
        for _ in range(64):
            if nxt is None or nxt is self:
                break
            if not self.isAncestorOf(nxt):
                nxt.setFocus()
                return
            nxt = nxt.nextInFocusChain() if forward else nxt.previousInFocusChain()

    def _show_calendar_popup(self):
        """Открывает всплывающий календарь под полем: для заполненного поля —
        на месяце выбранной даты, для пустого — на текущем месяце."""
        if self._calendar is None:
            cal = QCalendarWidget(self)
            cal.setWindowFlags(Qt.WindowType.Popup)
            cal.setMinimumDate(self.minimumDate())
            cal.clicked.connect(self._on_calendar_picked)
            cal.activated.connect(self._on_calendar_picked)
            self._calendar = cal
        self._update_calendar_header_colors()
        start = QDate.currentDate() if self.date() == self.minimumDate() else self.date()
        self._calendar.setSelectedDate(start)
        self._calendar.setCurrentPage(start.year(), start.month())
        self._calendar.adjustSize()
        bottom_right = self.mapToGlobal(QPoint(self.width(), self.height()))
        x = bottom_right.x() - self._calendar.width()
        y = bottom_right.y()
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            x = max(geo.left() + 4, min(x, geo.right() + 1 - self._calendar.width()))
            if y + self._calendar.height() > geo.bottom():
                y = max(geo.top() + 4, self.mapToGlobal(QPoint(self.width(), 0)).y()
                        - self._calendar.height())
        self._calendar.move(x, y)
        self._calendar.show()
        self._calendar.raise_()
        self._sync_calendar_overlay()
        # геометрия сетки окончательно складывается после показа попапа
        QTimer.singleShot(0, self._sync_calendar_overlay)

    def _update_calendar_header_colors(self):
        """Читаемые имена дней недели в заголовке календаря.

        Модель календаря рисует их из ForegroundRole по палитре приложения
        (чёрный текст на тёмном фоне), QSS-цвет для них не действует, поэтому
        задаём форматом setWeekdayTextFormat по активной теме.
        """
        dark = isDarkTheme()
        day_fmt = QTextCharFormat()
        day_fmt.setForeground(QColor("#f5f6fa" if dark else "#2b3440"))
        weekend_fmt = QTextCharFormat()
        weekend_fmt.setForeground(QColor("#f28b82" if dark else "#c0392b"))
        weekend = (Qt.DayOfWeek.Saturday, Qt.DayOfWeek.Sunday)
        for day in Qt.DayOfWeek:
            self._calendar.setWeekdayTextFormat(day, weekend_fmt if day in weekend else day_fmt)

    def _sync_calendar_overlay(self):
        """Ставит подложку-разделитель строки дней недели поверх сетки календаря."""
        cal = self._calendar
        if cal is None or not cal.isVisible():
            return
        if self._calendar_overlay is None:
            view = cal.findChild(QTableView)
            if view is None:
                return
            self._calendar_overlay = _CalendarHeaderOverlay(view)
        self._calendar_overlay.apply_theme(isDarkTheme())
        self._calendar_overlay.sync()

    def _on_calendar_picked(self, date):
        """Выбор даты в календаре (клик или Enter): фиксируем значение и закрываем."""
        self.setDate(date)  # dateChanged сбрасывает режим набора
        self._calendar.close()
        self.setFocus()


class ChildDialog(QDialog):
    """Диалог данных ребёнка: ФИО, дата рождения (возраст считается автоматически), документы.

    Запись в БД выполняет метод apply_to_db() — его вызывает карточка человека:
    для ребёнка существующего человека — сразу после закрытия диалога, для ребёнка
    нового человека — после создания записи (документы копируются в хранилище
    уже с известным id ребёнка). При отмене диалога ничего не сохраняется.
    """

    def __init__(self, db, parent=None, child_data=None):
        super().__init__(parent)
        self.db = db
        self.child_data = child_data      # (id, person_id, surname, name, patronymic, birth_date)
        self.child_id = child_data[0] if child_data else None
        self.saved_child_id = None
        self.saved_docs_count = 0
        self._existing_docs = []          # (doc_id, title, file_path) — из БД (режим редактирования)
        self._pending_docs = []           # [{"title": str, "src": путь}] — копируются в apply_to_db
        self._removed_doc_ids = []        # id документов, отмеченных к удалению
        self.setWindowTitle(
            "Данные ребёнка" if self.child_data is None else "Редактирование данных ребёнка")
        self.setMinimumWidth(560)
        self._init_ui()
        if self.child_data is not None:
            self._load_child()

    def showEvent(self, event):
        super().showEvent(event)
        apply_dark_titlebar(self)

    def _init_ui(self):
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.surname_input = LineEdit()
        self.name_input = LineEdit()
        self.patronymic_input = LineEdit()
        self.birth_date_input = OptionalDateEdit()
        self.age_label = QLabel("Возраст: —")
        form.addRow("Фамилия *:", self.surname_input)
        form.addRow("Имя *:", self.name_input)
        form.addRow("Отчество:", self.patronymic_input)
        form.addRow("Дата рождения:", self.birth_date_input)
        form.addRow("", self.age_label)
        self.birth_date_input.dateChanged.connect(self._update_age)
        layout.addLayout(form)

        docs_group = QGroupBox("Документы ребёнка")
        docs_layout = QVBoxLayout(docs_group)
        self.docs_table = QTableWidget()
        self.docs_table.setColumnCount(3)
        self.docs_table.setHorizontalHeaderLabels(["ID", "Название / Тип", "Файл"])
        self.docs_table.setColumnHidden(0, True)
        self.docs_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.docs_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.docs_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.docs_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents)
        self.docs_table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch)
        self.docs_table.cellDoubleClicked.connect(self._open_selected_document)
        self.docs_table.setToolTip("Двойной клик — открыть файл")
        docs_layout.addWidget(self.docs_table, 1)

        doc_btns = QHBoxLayout()
        self.btn_add_doc = PushButton("+ Прикрепить файл")
        self.btn_del_doc = PushButton("Удалить документ")
        self.btn_open_doc = PushButton("Открыть файл")
        self.btn_add_doc.clicked.connect(self._attach_document)
        self.btn_del_doc.clicked.connect(self._delete_document)
        self.btn_open_doc.clicked.connect(self._open_selected_document)
        doc_btns.addWidget(self.btn_add_doc)
        doc_btns.addWidget(self.btn_del_doc)
        doc_btns.addWidget(self.btn_open_doc)
        doc_btns.addStretch(1)
        docs_layout.addLayout(doc_btns)
        layout.addWidget(docs_group, 1)

        btns = QHBoxLayout()
        btn_save = PrimaryPushButton("Сохранить")
        btn_cancel = PushButton("Отмена")
        btn_save.clicked.connect(self.accept)
        btn_cancel.clicked.connect(self.reject)
        btns.addStretch(1)
        btns.addWidget(btn_save)
        btns.addWidget(btn_cancel)
        layout.addLayout(btns)

        self._reload_docs()
        self._update_age()
        guard_wheel(self)

    def _load_child(self):
        """Режим редактирования: заполняет поля и список документов из БД."""
        self.surname_input.setText(str(self.child_data[2] or ""))
        self.name_input.setText(str(self.child_data[3] or ""))
        self.patronymic_input.setText(str(self.child_data[4] or ""))
        birth_date = self.child_data[5]
        if birth_date:
            dt = QDate.fromString(str(birth_date)[:10], "yyyy-MM-dd")
            if not dt.isValid():
                dt = QDate.fromString(str(birth_date)[:10], "dd.MM.yyyy")
            if dt.isValid():
                self.birth_date_input.setDate(dt)
        if self.db is not None and self.child_id is not None:
            self._existing_docs = list(self.db.get_child_documents(self.child_id))
        self._reload_docs()
        self._update_age()

    def _birth_date_str(self) -> str:
        if self.birth_date_input.date() == QDate(1900, 1, 1):
            return ""
        return self.birth_date_input.date().toString("yyyy-MM-dd")

    def _update_age(self, *_):
        """Возраст ребёнка считается автоматически по дате рождения."""
        bd = self._birth_date_str()
        if not bd:
            self.age_label.setText("Возраст: —")
            return
        age = calculate_age(bd)
        if age:
            self.age_label.setText(f"Возраст: {age} {plural(int(age), 'год', 'года', 'лет')}")
        else:
            self.age_label.setText("Возраст: —")

    def _reload_docs(self):
        """Перестраивает таблицу документов: сохранённые в БД + новые (несохранённые)."""
        rows = []
        for doc_id, title, path in self._existing_docs:
            if doc_id in self._removed_doc_ids:
                continue
            rows.append((doc_id, title, os.path.basename(path)))
        for index, doc in enumerate(self._pending_docs):
            rows.append((f"new{index}", doc["title"], os.path.basename(doc["src"])))
        self.docs_table.setRowCount(len(rows))
        for row, (key, title, fname) in enumerate(rows):
            id_item = QTableWidgetItem()
            id_item.setData(Qt.ItemDataRole.UserRole, key)
            self.docs_table.setItem(row, 0, id_item)
            self.docs_table.setItem(row, 1, QTableWidgetItem(title))
            self.docs_table.setItem(row, 2, QTableWidgetItem(fname))


    def _attach_document(self):
        file_path, _ = QFileDialog.getOpenFileName(self, "Выберите файл документа ребёнка")
        if not file_path:
            return
        dlg = InputMessageBox("Документ ребёнка", "Название/тип документа:", self)
        ok = bool(dlg.exec())
        title = dlg.line_edit.text() if ok else ""
        if not ok or not title.strip():
            title = "Документ"
        self._pending_docs.append({"title": title.strip(), "src": file_path})
        self._reload_docs()

    def _current_doc_key(self):
        row = self.docs_table.currentRow()
        if row < 0:
            return None
        item = self.docs_table.item(row, 0)
        if item is None:
            return None
        return item.data(Qt.ItemDataRole.UserRole)

    def _delete_document(self):
        key = self._current_doc_key()
        if key is None:
            return
        if isinstance(key, int):  # документ из БД — помечаем к удалению
            if key not in self._removed_doc_ids:
                self._removed_doc_ids.append(key)
        else:                     # новый несохранённый документ — просто убираем
            self._pending_docs.pop(int(key[3:]))
        self._reload_docs()

    def _open_selected_document(self, *args):
        key = self._current_doc_key()
        if key is None:
            return
        if isinstance(key, int):
            for doc_id, _title, path in self._existing_docs:
                if doc_id == key:
                    try:
                        open_file(path)
                    except Exception as error:
                        InfoBar.error(title="Ошибка", content=str(error),
                                      orient=Qt.Orientation.Horizontal, isClosable=True,
                                      position=InfoBarPosition.TOP, duration=3000, parent=self)
                    return
        else:
            src = self._pending_docs[int(key[3:])]["src"]
            if os.path.exists(src):
                os.startfile(os.path.normpath(src))

    def accept(self):
        if not self.surname_input.text().strip() or not self.name_input.text().strip():
            InfoBar.warning(
                title="Ошибка", content="Поля «Фамилия» и «Имя» ребёнка обязательны!",
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP, duration=3000, parent=self)
            return
        super().accept()

    def apply_to_db(self, db, person_id):
        """Сохраняет ребёнка и его документы в БД; копирует новые файлы в хранилище."""
        surname = self.surname_input.text().strip()
        name = self.name_input.text().strip()
        patronymic = self.patronymic_input.text().strip()
        birth_date = self._birth_date_str()
        if self.child_id:
            db.update_child(self.child_id, surname, name, patronymic, birth_date)
            child_id = self.child_id
        else:
            child_id = db.add_child(person_id, surname, name, patronymic, birth_date)
        self.saved_child_id = child_id

        path_by_id = {doc_id: path for doc_id, _title, path in self._existing_docs}
        for doc_id in self._removed_doc_ids:
            file_path = path_by_id.get(doc_id)
            if file_path:
                try:
                    delete_file(file_path)
                except Exception:
                    pass
            db.delete_child_document(doc_id)

        saved = 0
        for doc in self._pending_docs:
            try:
                stored_path = copy_file_to_storage(doc["src"])
                db.add_child_document(child_id, doc["title"], stored_path)
                saved += 1
            except Exception:
                logger.exception("Не удалось прикрепить документ ребёнка «%s» (%s)",
                                 doc["title"], doc["src"])
        self.saved_docs_count = saved


class PersonCardDialog(QDialog):
    def __init__(self, db: DatabaseManager, parent=None, person_data=None):
        super().__init__(parent)
        self.db = db
        self.person_data = person_data
        self.saved_person_id = None
        self.saved_fields_count = 0
        self.saved_docs_count = 0
        # Документы, выбранные в карточке: копируются в хранилище и привязываются
        # к человеку при сохранении (важно для нового человека, пока нет его id)
        self._pending_docs = []
        # Дети, добавленные для нового человека (ещё нет его id): применяются в save_person
        self._pending_children = []
        self.init_ui()
        self.load_all_categories()
        if self.person_data:
            self.set_person_data(self.person_data)

    def showEvent(self, event):
        super().showEvent(event)
        apply_dark_titlebar(self)

    def init_ui(self):
        self.setWindowTitle("Добавление человека")
        self.setMinimumWidth(600)
        self.resize(660, 760)

        root_layout = QVBoxLayout(self)

        # Содержимое прокручивается: паспорт, ИНН, СНИЛС и образование делают карточку высокой
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 8, 0)
        layout.setSpacing(10)
        self.scroll_area.setWidget(content)
        root_layout.addWidget(self.scroll_area, 1)

        self.extra_rows = []
        layout.addWidget(self._build_personal_group())
        layout.addWidget(self._build_children_group())
        layout.addLayout(self._build_extra_fields_row())
        layout.addWidget(self._build_service_group())
        layout.addWidget(self._build_vacation_group())
        layout.addWidget(self._build_passport_group())
        layout.addWidget(self._build_inn_group())
        layout.addWidget(self._build_snils_group())
        layout.addWidget(self._build_education_group())
        layout.addWidget(self._build_categories_group())
        layout.addStretch(1)

        # Кнопки сохранения — вне прокрутки, всегда видны
        root_layout.addLayout(self._build_dialog_buttons())

        # Enter в полях ввода не должен «нажимать» кнопку диалога по умолчанию
        # (ею оказывалась первая autoDefault-кнопка «+ Добавить поле» и добавляла строку)
        for btn in self.findChildren(QPushButton):
            btn.setAutoDefault(False)
            btn.setDefault(False)
        guard_wheel(self)

    def _build_personal_group(self) -> QGroupBox:
        group = QGroupBox("Личные данные")
        form = QFormLayout(group)
        self.form_layout = form
        self.surname_input = LineEdit()
        self.name_input = LineEdit()
        self.patronymic_input = LineEdit()

        self.birth_date_input = OptionalDateEdit()
        self.hire_date_input = OptionalDateEdit()
        self.position_date_input = OptionalDateEdit()

        self.email_input = LineEdit()
        self.notes_text = TextEdit()
        self.notes_text.setMaximumHeight(100)

        self.phones_list = QListWidget()
        self.phones_list.setMaximumHeight(104)
        self.phones_list.itemDoubleClicked.connect(lambda _item: self._edit_phone())

        phone_panel = QWidget()
        phone_row = QHBoxLayout(phone_panel)
        phone_row.setContentsMargins(0, 0, 0, 0)
        phone_row.addWidget(self.phones_list, 1)
        phone_btns = QVBoxLayout()
        phone_btns.setSpacing(4)
        btn_phone_add = PushButton("Добавить")
        btn_phone_add.clicked.connect(self._add_phone)
        btn_phone_edit = PushButton("Изменить")
        btn_phone_edit.clicked.connect(self._edit_phone)
        btn_phone_main = PushButton("Основной")
        btn_phone_main.setToolTip("Сделать выбранный номер основным (первым)")
        btn_phone_main.clicked.connect(self._make_main_phone)
        btn_phone_del = PushButton("Удалить")
        btn_phone_del.clicked.connect(self._remove_phone)
        for btn in (btn_phone_add, btn_phone_edit, btn_phone_main, btn_phone_del):
            phone_btns.addWidget(btn)
        phone_row.addLayout(phone_btns)

        form.addRow("Фамилия *:", self.surname_input)
        form.addRow("Имя *:", self.name_input)
        form.addRow("Отчество:", self.patronymic_input)
        form.addRow("Дата рождения:", self.birth_date_input)
        form.addRow("Дата устройства:", self.hire_date_input)
        form.addRow("Дата в должности:", self.position_date_input)
        form.addRow("Телефоны:", phone_panel)
        form.addRow("Email:", self.email_input)
        form.addRow("Заметки:", self.notes_text)
        return group

    def _build_children_group(self) -> QGroupBox:
        """Раздел «Дети» (в личных данных): список, добавление/редактирование/удаление."""
        group = QGroupBox("Дети")
        layout = QVBoxLayout(group)
        hint = QLabel(
            "Двойной клик по строке — редактирование. Документы ребёнка прикрепляются "
            "в его карточке (свидетельство о рождении, полис и т. п.).")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray; font-size: 10pt;")
        layout.addWidget(hint)
        self.children_list = QListWidget()
        self.children_list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.children_list.itemSelectionChanged.connect(self._update_children_buttons)
        self.children_list.itemDoubleClicked.connect(lambda _item: self.edit_child())
        layout.addWidget(self.children_list)
        btns = QHBoxLayout()
        self.btn_add_child = PushButton("+ Добавить ребенка")
        self.btn_edit_child = PushButton("Редактировать")
        self.btn_del_child = PushButton("Удалить")
        self.btn_add_child.clicked.connect(self.add_child)
        self.btn_edit_child.clicked.connect(self.edit_child)
        self.btn_del_child.clicked.connect(self.remove_child)
        btns.addWidget(self.btn_add_child)
        btns.addWidget(self.btn_edit_child)
        btns.addWidget(self.btn_del_child)
        btns.addStretch(1)
        layout.addLayout(btns)
        self._update_children_buttons()
        return group

    def _child_display(self, child):
        """Текст строки ребёнка из БД: «ФИО — 12.03.2015 (9 лет)»."""
        fio = " ".join(x for x in (child[1], child[2], child[3]) if x) or f"Ребёнок #{child[0]}"
        bd = format_date_display(child[4])
        age = calculate_age(child[4])
        age_part = f" ({age} {plural(int(age), 'год', 'года', 'лет')})" if age else ""
        return f"{fio} — {bd}{age_part}" if bd else f"{fio}{age_part}"

    def _child_display_from_dlg(self, dlg):
        fio = " ".join(x for x in (
            dlg.surname_input.text().strip(), dlg.name_input.text().strip(),
            dlg.patronymic_input.text().strip()) if x)
        bd = dlg._birth_date_str()
        age = calculate_age(bd)
        age_part = f" ({age} {plural(int(age), 'год', 'года', 'лет')})" if age else ""
        return f"{fio} — {format_date_display(bd)}{age_part}" if bd else f"{fio}{age_part}"

    def _reload_children(self):
        self.children_list.clear()
        if self.person_data is not None:
            for child in self.db.get_children(self.person_data[0]):
                item = QListWidgetItem(self._child_display(child))
                item.setData(Qt.ItemDataRole.UserRole, child[0])
                self.children_list.addItem(item)
        for index, child_dlg in enumerate(self._pending_children):
            item = QListWidgetItem(self._child_display_from_dlg(child_dlg))
            item.setData(Qt.ItemDataRole.UserRole, f"pend{index}")
            self.children_list.addItem(item)
        self._update_children_buttons()

    def _update_children_buttons(self):
        has_selection = self.children_list.currentItem() is not None
        self.btn_edit_child.setEnabled(has_selection)
        self.btn_del_child.setEnabled(has_selection)

    def add_child(self):
        dlg = ChildDialog(self.db, self)
        if dlg.exec():
            if self.person_data is not None:
                dlg.apply_to_db(self.db, self.person_data[0])
            else:
                self._pending_children.append(dlg)
            self._reload_children()

    def edit_child(self):
        item = self.children_list.currentItem()
        if item is None:
            return
        key = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(key, int) and self.person_data is not None:
            child = self.db.get_child(key)
            dlg = ChildDialog(self.db, self, child)
            if dlg.exec():
                dlg.apply_to_db(self.db, self.person_data[0])
                self._reload_children()
        elif isinstance(key, str):
            index = int(key[4:])
            old = self._pending_children[index]
            dlg = ChildDialog(self.db, self)
            dlg.surname_input.setText(old.surname_input.text())
            dlg.name_input.setText(old.name_input.text())
            dlg.patronymic_input.setText(old.patronymic_input.text())
            dlg.birth_date_input.setDate(old.birth_date_input.date())
            dlg._pending_docs = list(old._pending_docs)
            dlg._reload_docs()
            dlg._update_age()
            if dlg.exec():
                self._pending_children[index] = dlg
                self._reload_children()

    def remove_child(self):
        item = self.children_list.currentItem()
        if item is None:
            return
        key = item.data(Qt.ItemDataRole.UserRole)
        confirm = MessageBox("Удалить ребёнка?",
                             "Удалить запись о ребёнке и все его документы?", self)
        confirm.yesButton.setText("Удалить")
        confirm.cancelButton.setText("Отмена")
        if not confirm.exec():
            return
        if isinstance(key, int) and self.person_data is not None:
            for _doc_id, _title, file_path in self.db.get_child_documents(key):
                try:
                    delete_file(file_path)
                except Exception:
                    pass
            self.db.delete_child(key)
        elif isinstance(key, str):
            self._pending_children.pop(int(key[4:]))
        self._reload_children()

    def _save_pending_children(self, person_id):
        """Сохраняет детей, добавленных для нового человека (когда его id ещё не было)."""
        for child_dlg in self._pending_children:
            child_dlg.apply_to_db(self.db, person_id)
        self._pending_children = []

    def _build_extra_fields_row(self) -> QHBoxLayout:
        add_field_btn = PushButton("+ Добавить поле")
        add_field_btn.clicked.connect(lambda: self.add_field_row())
        row = QHBoxLayout()
        row.addWidget(add_field_btn)
        row.addStretch()
        return row

    def _refresh_position_combo(self):
        """Наполняет комбо должностей: справочник БД + должности у людей.

        Старые записи, которых нет в справочнике, тоже должны быть доступны,
        чтобы при открытии карточки не терялось текущее значение.
        """
        current = self.position_combo.currentText()
        self.position_combo.clear()
        self.position_combo.addItem("")
        seen = {""}
        for pos in self.db.get_positions():
            if pos not in seen:
                self.position_combo.addItem(pos)
                seen.add(pos)
        for pos in self.db.get_positions_map().values():
            if pos not in seen:
                self.position_combo.addItem(pos)
                seen.add(pos)
        if current:
            self.position_combo.setCurrentText(current)

    def _open_positions_dialog(self):
        """Диалог управления справочником должностей.

        После закрытия — обновить комбо; если из диалога добавлена ровно одна
        новая должность, сразу выбрать её для этого сотрудника (сохранится
        только у него при нажатии «Сохранить»).
        """
        from app.people.positions_dialog import PositionsDialog
        before = set(self.db.get_positions())
        dlg = PositionsDialog(self.db, self)
        dlg.exec()
        self._refresh_position_combo()
        added = set(self.db.get_positions()) - before
        if len(added) == 1:
            self.position_combo.setCurrentText(next(iter(added)))

    # ---------- Телефоны (несколько номеров) ----------

    def _reload_phones(self, person_id):
        """Заполняет список телефонов человека (основной — первый)."""
        self.phones_list.clear()
        for phone in self.db.get_phones(person_id):
            self.phones_list.addItem(format_phone(phone) or phone)

    def _phones_from_list(self) -> list:
        """Телефоны из списка карточки (без пустых)."""
        return [self.phones_list.item(i).text().strip()
                for i in range(self.phones_list.count())
                if self.phones_list.item(i).text().strip()]

    def _add_phone(self):
        box = InputMessageBox("Новый телефон",
                              "Телефон, например: +7 (999) 111-11-11:", self)
        if not box.exec():
            return
        phone = format_phone(box.line_edit.text())
        if not phone:
            InfoBar.warning(title="Телефон", content="Введите номер телефона.",
                            orient=Qt.Orientation.Horizontal, isClosable=True,
                            position=InfoBarPosition.TOP, duration=3000, parent=self)
            return
        if phone in self._phones_from_list():
            InfoBar.warning(title="Телефон", content="Такой номер уже есть в списке.",
                            orient=Qt.Orientation.Horizontal, isClosable=True,
                            position=InfoBarPosition.TOP, duration=3000, parent=self)
            return
        self.phones_list.addItem(phone)

    def _edit_phone(self):
        row = self.phones_list.currentRow()
        if row < 0:
            InfoBar.info(title="Подсказка", content="Выберите номер в списке телефонов.",
                         orient=Qt.Orientation.Horizontal, isClosable=True,
                         position=InfoBarPosition.TOP, duration=3000, parent=self)
            return
        box = InputMessageBox("Изменить телефон", "Телефон:", self)
        box.line_edit.setText(self.phones_list.item(row).text())
        if not box.exec():
            return
        phone = format_phone(box.line_edit.text())
        if not phone:
            return
        for i in range(self.phones_list.count()):
            if i != row and self.phones_list.item(i).text() == phone:
                InfoBar.warning(title="Телефон", content="Такой номер уже есть в списке.",
                                orient=Qt.Orientation.Horizontal, isClosable=True,
                                position=InfoBarPosition.TOP, duration=3000, parent=self)
                return
        self.phones_list.item(row).setText(phone)

    def _remove_phone(self):
        row = self.phones_list.currentRow()
        if row < 0:
            InfoBar.info(title="Подсказка", content="Выберите номер в списке телефонов.",
                         orient=Qt.Orientation.Horizontal, isClosable=True,
                         position=InfoBarPosition.TOP, duration=3000, parent=self)
            return
        self.phones_list.takeItem(row)

    def _make_main_phone(self):
        row = self.phones_list.currentRow()
        if row < 0:
            InfoBar.info(title="Подсказка", content="Выберите номер в списке телефонов.",
                         orient=Qt.Orientation.Horizontal, isClosable=True,
                         position=InfoBarPosition.TOP, duration=3000, parent=self)
            return
        item = self.phones_list.takeItem(row)
        self.phones_list.insertItem(0, item)
        self.phones_list.setCurrentRow(0)

    def _build_service_group(self) -> QGroupBox:
        """Раздел «Служебная информация»: подразделение (караул) и должность."""
        group = QGroupBox("Служебная информация")
        form = QFormLayout(group)
        self.unit_combo = QComboBox()
        self.unit_combo.addItems(list(SERVICE_UNITS))
        # По умолчанию человек считается вне караулов, пока не выбрано иначе
        self.unit_combo.setCurrentText("Вне караулов")
        self.unit_combo.setToolTip(
            "Подразделение совпадает с караулом в графике смен:\n"
            "«1 Караул»…«4 Караул» — это К1…К4, «Вне караулов» — работа\n"
            "по будням Пн–Пт (праздники настраиваются в «График смен»).")
        form.addRow("Подразделение:", self.unit_combo)

        self.position_combo = QComboBox()
        self.position_combo.setToolTip(
            "Должность сотрудника (пусто — не указана).\n"
            "Чтобы добавить новую должность, нажмите «…» — она появится в списке\n"
            "и её можно выбрать только для этого сотрудника.")
        self._refresh_position_combo()
        btn_positions = PushButton("…")
        btn_positions.setFixedWidth(36)
        btn_positions.setToolTip(
            "Добавить, переименовать или удалить должности в справочнике.\n"
            "Добавленная должность сразу выберется для этого сотрудника.")
        btn_positions.clicked.connect(self._open_positions_dialog)
        pos_row = QHBoxLayout()
        pos_row.addWidget(self.position_combo, 1)
        pos_row.addWidget(btn_positions)
        form.addRow("Должность:", pos_row)
        return group

    def _build_vacation_group(self) -> QGroupBox:
        """Раздел «Отпуск»: основной, дополнительные дни, вредность, ненормированный день."""
        group = QGroupBox("Отпуск")
        form = QFormLayout(group)
        self.vacation_days_spin = QSpinBox()
        self.vacation_days_spin.setRange(0, 365)
        self.vacation_days_spin.setValue(28)
        self.vacation_days_spin.setSuffix(" дн.")
        self.extra_vacation_days_spin = QSpinBox()
        self.extra_vacation_days_spin.setRange(0, 365)
        self.extra_vacation_days_spin.setValue(0)
        self.extra_vacation_days_spin.setSuffix(" дн.")
        self.harmful_work_input = LineEdit()
        self.harmful_work_input.setPlaceholderText("Например: 7 дн. или класс 3.2")
        self.harmful_work_input.setToolTip("Вредные условия труда — строка (количество дней или описание)")
        self.irregular_hours_input = LineEdit()
        self.irregular_hours_input.setPlaceholderText("Например: 3 дн. или да")
        self.irregular_hours_input.setToolTip("Ненормированный рабочий день — строка")
        form.addRow("Основной отпуск:", self.vacation_days_spin)
        form.addRow("Дополнительные дни отпуска:", self.extra_vacation_days_spin)
        form.addRow("Вредность:", self.harmful_work_input)
        form.addRow("Ненормированный рабочий день:", self.irregular_hours_input)
        return group

    def _build_passport_group(self) -> QGroupBox:
        group = QGroupBox("Паспорт")
        form = QFormLayout(group)
        self.passport_series_input = LineEdit()
        self.passport_series_input.setPlaceholderText("Серия (4 цифры)")
        self.passport_series_input.setMaximumWidth(140)
        self.passport_series_input.setMaxLength(4)
        self.passport_series_input.setValidator(self._digits_validator(4))
        self.passport_number_input = LineEdit()
        self.passport_number_input.setPlaceholderText("Номер (6 цифр)")
        self.passport_number_input.setMaximumWidth(160)
        self.passport_number_input.setMaxLength(6)
        self.passport_number_input.setValidator(self._digits_validator(6))
        self.passport_issued_by_input = TextEdit()
        self.passport_issued_by_input.setPlaceholderText("Кем выдан")
        self.passport_issued_by_input.setMaximumHeight(64)
        self.passport_date_input = OptionalDateEdit()
        self.passport_registration_input = TextEdit()
        self.passport_registration_input.setPlaceholderText("Место регистрации")
        self.passport_registration_input.setMaximumHeight(64)
        self.passport_residence_input = TextEdit()
        self.passport_residence_input.setPlaceholderText("Место проживания")
        self.passport_residence_input.setMaximumHeight(64)
        self.passport_department_code_input = LineEdit()
        self.passport_department_code_input.setPlaceholderText("XXX-XXX")
        self.passport_department_code_input.setMaximumWidth(140)
        self.passport_department_code_input.setMaxLength(7)
        self.passport_department_code_input.setValidator(QRegularExpressionValidator(
            QRegularExpression(r"\d{0,3}-?\d{0,3}"), self.passport_department_code_input))
        self.passport_department_code_input.textEdited.connect(self._on_department_code_edited)
        self.btn_passport_doc = PushButton("Прикрепить скан паспорта")
        self.passport_doc_label = QLabel("Файл не выбран")
        self.btn_passport_doc.clicked.connect(
            lambda: self._choose_document("Паспорт", self.passport_doc_label)
        )
        form.addRow("Серия:", self.passport_series_input)
        form.addRow("Номер:", self.passport_number_input)
        form.addRow("Кем выдан:", self.passport_issued_by_input)
        form.addRow("Дата выдачи:", self.passport_date_input)
        form.addRow("Код подразделения:", self.passport_department_code_input)
        form.addRow("Место регистрации:", self.passport_registration_input)
        form.addRow("Место проживания:", self.passport_residence_input)
        form.addRow(self.btn_passport_doc, self.passport_doc_label)
        return group

    def _build_inn_group(self) -> QGroupBox:
        group = QGroupBox("ИНН")
        form = QFormLayout(group)
        self.inn_input = LineEdit()
        self.inn_input.setPlaceholderText("12 цифр")
        self.inn_input.setMaximumWidth(220)
        self.inn_input.setMaxLength(12)
        self.inn_input.setValidator(self._digits_validator(12))
        self.btn_inn_doc = PushButton("Прикрепить документ (ИНН)")
        self.inn_doc_label = QLabel("Файл не выбран")
        self.btn_inn_doc.clicked.connect(lambda: self._choose_document("ИНН", self.inn_doc_label))
        form.addRow("ИНН:", self.inn_input)
        form.addRow(self.btn_inn_doc, self.inn_doc_label)
        return group

    def _build_snils_group(self) -> QGroupBox:
        group = QGroupBox("СНИЛС")
        form = QFormLayout(group)
        self.snils_input = LineEdit()
        self.snils_input.setPlaceholderText("123-456-789 00")
        self.snils_input.setMaximumWidth(220)
        # Маска ввода: только цифры и разделители, не длиннее «999-999-999 99»;
        # дефисы и пробел подставляются автоматически в _on_snils_edited().
        self.snils_input.setValidator(QRegularExpressionValidator(
            QRegularExpression(r"\d{0,3}-?\d{0,3}-?\d{0,3} ?\d{0,2}"), self.snils_input))
        self.snils_input.textEdited.connect(self._on_snils_edited)
        self.btn_check_snils = PushButton("Проверить")
        self.btn_check_snils.setToolTip("Проверить СНИЛС по контрольному числу")
        self.btn_check_snils.clicked.connect(self.check_snils_now)
        snils_row = QHBoxLayout()
        snils_row.addWidget(self.snils_input)
        snils_row.addWidget(self.btn_check_snils)
        snils_row.addStretch(1)
        self.snils_status_label = QLabel("—")
        self.snils_status_label.setWordWrap(True)
        self.snils_status_label.setStyleSheet("color: gray; font-size: 10pt;")
        self.btn_snils_doc = PushButton("Прикрепить документ (СНИЛС)")
        self.snils_doc_label = QLabel("Файл не выбран")
        self.btn_snils_doc.clicked.connect(lambda: self._choose_document("СНИЛС", self.snils_doc_label))
        form.addRow("СНИЛС:", snils_row)
        form.addRow("Проверка:", self.snils_status_label)
        form.addRow(self.btn_snils_doc, self.snils_doc_label)
        return group

    def _build_education_group(self) -> QGroupBox:
        group = QGroupBox("Образование")
        form = QFormLayout(group)
        self.education_level_combo = QComboBox()
        self.education_level_combo.addItems(list(EDUCATION_LEVELS))
        self.education_level_combo.setEditable(True)
        self.education_institution_input = LineEdit()
        self.education_institution_input.setPlaceholderText("Учебное заведение")
        self.education_specialty_input = LineEdit()
        self.education_specialty_input.setPlaceholderText("Специальность")
        self.education_year_input = LineEdit()
        self.education_year_input.setPlaceholderText("Год окончания")
        self.education_year_input.setMaximumWidth(120)
        self.btn_education_doc = PushButton("Прикрепить документ об образовании")
        self.education_doc_label = QLabel("Файл не выбран")
        self.btn_education_doc.clicked.connect(
            lambda: self._choose_document("Образование", self.education_doc_label)
        )
        form.addRow("Уровень:", self.education_level_combo)
        form.addRow("Учебное заведение:", self.education_institution_input)
        form.addRow("Специальность:", self.education_specialty_input)
        form.addRow("Год окончания:", self.education_year_input)
        form.addRow(self.btn_education_doc, self.education_doc_label)
        return group

    def _build_categories_group(self) -> QGroupBox:
        self.categories_list = QListWidget()
        self.categories_list.setSelectionMode(QListWidget.SelectionMode.MultiSelection)

        add_category_btn = PushButton("Новая категория")
        remove_category_btn = PushButton("Снять / Удалить категорию")
        add_category_btn.clicked.connect(self.add_category)
        remove_category_btn.clicked.connect(self.remove_category)

        group = QGroupBox("Категории (выберите одну или несколько)")
        layout = QVBoxLayout(group)
        layout.addWidget(self.categories_list)
        btns = QHBoxLayout()
        btns.addWidget(add_category_btn)
        btns.addWidget(remove_category_btn)
        layout.addLayout(btns)
        return group

    def _build_dialog_buttons(self) -> QHBoxLayout:
        self.save_button = PrimaryPushButton("Сохранить")
        self.cancel_button = PushButton("Отмена")
        self.save_button.clicked.connect(self.save_person)
        self.cancel_button.clicked.connect(self.reject)
        layout = QHBoxLayout()
        layout.addStretch()
        layout.addWidget(self.save_button)
        layout.addWidget(self.cancel_button)
        return layout

    def _digits_validator(self, limit: int) -> QRegularExpressionValidator:
        """Валидатор «только цифры», не длиннее limit символов."""
        return QRegularExpressionValidator(QRegularExpression(rf"\d{{0,{limit}}}"), self)

    @staticmethod
    def _digits_only(value, limit: int) -> str:
        """Только цифры из значения, не длиннее limit (паспорт, ИНН)."""
        return "".join(ch for ch in str(value or "") if ch.isdigit())[:limit]

    @staticmethod
    def _format_department_code(value) -> str:
        """Код подразделения паспорта в виде «XXX-XXX» (только цифры, максимум 6)."""
        digits = "".join(ch for ch in str(value or "") if ch.isdigit())[:6]
        if len(digits) > 3:
            return f"{digits[:3]}-{digits[3:]}"
        return digits

    def _on_department_code_edited(self, text: str):
        """Автоформат кода подразделения при вводе: 123-456."""
        formatted = self._format_department_code(text)
        if formatted != text:
            self.passport_department_code_input.blockSignals(True)
            self.passport_department_code_input.setText(formatted)
            self.passport_department_code_input.setCursorPosition(len(formatted))
            self.passport_department_code_input.blockSignals(False)

    @staticmethod
    def _format_snils(value) -> str:
        """СНИЛС в виде «999-999-999 99» (только цифры, максимум 11)."""
        digits = "".join(ch for ch in str(value or "") if ch.isdigit())[:11]
        if not digits:
            return ""
        formatted = "-".join(digits[i:i + 3] for i in range(0, min(len(digits), 9), 3))
        if len(digits) > 9:
            formatted += " " + digits[9:11]
        return formatted

    def _on_snils_edited(self, text: str):
        """Автоформат СНИЛС при вводе и обновление статуса проверки."""
        formatted = self._format_snils(text)
        if formatted != text:
            self.snils_input.blockSignals(True)
            self.snils_input.setText(formatted)
            self.snils_input.setCursorPosition(len(formatted))
            self.snils_input.blockSignals(False)
        self._update_snils_status()

    def _update_snils_status(self):
        """Цветная метка статуса проверки: зелёная/красная/серая по check_snils()."""
        text = self.snils_input.text().strip()
        if not text:
            self.snils_status_label.setText("—")
            self.snils_status_label.setStyleSheet("color: gray; font-size: 10pt;")
            return
        valid, message = check_snils(text)
        if valid:
            self.snils_status_label.setText("✓ Действителен")
            self.snils_status_label.setStyleSheet("color: #2e7d32; font-weight: bold; font-size: 10pt;")
        else:
            self.snils_status_label.setText(f"✗ {message}")
            self.snils_status_label.setStyleSheet("color: #c62828; font-weight: bold; font-size: 10pt;")

    def check_snils_now(self):
        """Кнопка «Проверить»: обновляет метку и показывает всплывающее сообщение."""
        self._update_snils_status()
        text = self.snils_input.text().strip()
        if not text:
            InfoBar.info(title="СНИЛС", content="СНИЛС не указан.",
                         orient=Qt.Orientation.Horizontal, isClosable=True,
                         position=InfoBarPosition.TOP, duration=3000, parent=self)
            return
        valid, message = check_snils(text)
        if valid:
            InfoBar.success(title="СНИЛС", content="Номер действителен.",
                            orient=Qt.Orientation.Horizontal, isClosable=True,
                            position=InfoBarPosition.TOP, duration=3000, parent=self)
        else:
            InfoBar.warning(title="СНИЛС",
                            content=f"Номер не прошёл проверку: {message}.",
                            orient=Qt.Orientation.Horizontal, isClosable=True,
                            position=InfoBarPosition.TOP, duration=4000, parent=self)

    def _choose_document(self, title: str, label: QLabel):
        """Выбор файла документа; прикрепление произойдёт при сохранении карточки."""
        file_path, _ = QFileDialog.getOpenFileName(self, f"Выберите файл: {title}")
        if file_path:
            self._queue_document(title, file_path, label)

    def _queue_document(self, title: str, src_path: str, label: QLabel):
        """Запоминает выбранный файл до сохранения карточки.

        Для нового человека id ещё не известен, поэтому копирование в хранилище
        и запись в таблицу documents выполняются в save_person().
        """
        self._pending_docs = [d for d in self._pending_docs if d["title"] != title]
        self._pending_docs.append({"title": title, "src": src_path, "label": label})
        label.setText(f"Файл: {os.path.basename(src_path)}")
        label.setToolTip(src_path)
        label.setStyleSheet("color: #2e7d32;")

    def load_all_categories(self):
        self.categories_list.clear()
        for cat_name in self.db.get_all_categories():
            self.categories_list.addItem(cat_name)

    def set_person_data(self, person):
        self.surname_input.setText(str(person[1] or ""))
        self.name_input.setText(str(person[2] or ""))
        self.patronymic_input.setText(str(person[3] or ""))

        self.birth_date_input.setDate(QDate(1900, 1, 1))
        if person[4]:
            dt = QDate.fromString(str(person[4])[:10], "yyyy-MM-dd")
            if not dt.isValid():
                dt = QDate.fromString(str(person[4])[:10], "dd.MM.yyyy")
            if dt.isValid():
                self.birth_date_input.setDate(dt)

        self.hire_date_input.setDate(QDate(1900, 1, 1))
        if len(person) > 8 and person[8]:
            hdt = QDate.fromString(str(person[8])[:10], "yyyy-MM-dd")
            if not hdt.isValid():
                hdt = QDate.fromString(str(person[8])[:10], "dd.MM.yyyy")
            if hdt.isValid():
                self.hire_date_input.setDate(hdt)

        self.position_date_input.setDate(QDate(1900, 1, 1))
        if len(person) > 9 and person[9]:
            pdt = QDate.fromString(str(person[9])[:10], "yyyy-MM-dd")
            if not pdt.isValid():
                pdt = QDate.fromString(str(person[9])[:10], "dd.MM.yyyy")
            if pdt.isValid():
                self.position_date_input.setDate(pdt)

        if len(person) > 10 and person[10]:
            self.position_combo.setCurrentText(str(person[10]))

        self._reload_phones(person[0])
        self.email_input.setText(str(person[6] or ""))
        self.notes_text.setPlainText(str(person[7] or ""))
        # Подразделение = караул человека в графике смен; без караула — «Вне караулов»
        crew = self.db.get_person_crew(person[0])
        self.unit_combo.setCurrentText(_CREW_TO_UNIT.get(crew, "Вне караулов"))
        self.load_custom_fields(person[0])

        assigned = set(self.db.get_person_categories(person[0]))
        for i in range(self.categories_list.count()):
            item = self.categories_list.item(i)
            if item.text() in assigned:
                item.setSelected(True)

        self._fill_details(person)
        self._reload_children()
        self.setWindowTitle(f"Редактирование: {person[1]} {person[2]} (ID: {person[0]})")

    def _fill_details(self, person):
        """Заполняет поля паспорта, ИНН, СНИЛС и образования из строки people."""
        details = {}
        for offset, col in enumerate(DatabaseManager.PERSON_DETAIL_COLUMNS):
            idx = 11 + offset
            details[col] = person[idx] if len(person) > idx else None

        self.passport_series_input.setText(self._digits_only(details.get("passport_series"), 4))
        self.passport_number_input.setText(self._digits_only(details.get("passport_number"), 6))
        self.passport_issued_by_input.setPlainText(str(details.get("passport_issued_by") or ""))
        self.passport_registration_input.setPlainText(str(details.get("passport_registration") or ""))
        self.passport_residence_input.setPlainText(str(details.get("passport_residence") or ""))
        self.passport_department_code_input.setText(
            self._format_department_code(details.get("passport_department_code")))

        self.passport_date_input.setDate(QDate(1900, 1, 1))
        issue_date = details.get("passport_issue_date")
        if issue_date:
            pdt = QDate.fromString(str(issue_date)[:10], "yyyy-MM-dd")
            if not pdt.isValid():
                pdt = QDate.fromString(str(issue_date)[:10], "dd.MM.yyyy")
            if pdt.isValid():
                self.passport_date_input.setDate(pdt)

        self.inn_input.setText(self._digits_only(details.get("inn"), 12))
        self.snils_input.setText(self._format_snils(details.get("snils")))
        self._update_snils_status()

        self.education_level_combo.setCurrentText(str(details.get("education_level") or ""))
        self.education_institution_input.setText(str(details.get("education_institution") or ""))
        self.education_specialty_input.setText(str(details.get("education_specialty") or ""))
        self.education_year_input.setText(str(details.get("education_year") or ""))

        # Отпуск: колонки идут в конце строки people после PERSON_DETAIL_COLUMNS
        # (vacation_days, extra_vacation_days, harmful_work, irregular_hours).
        vac_base = 11 + len(DatabaseManager.PERSON_DETAIL_COLUMNS)
        if len(person) > vac_base:
            self.vacation_days_spin.setValue(int(person[vac_base] or 28))
        if len(person) > vac_base + 1:
            self.extra_vacation_days_spin.setValue(int(person[vac_base + 1] or 0))
        if len(person) > vac_base + 2:
            val = "" if person[vac_base + 2] in (None, 0, "0") else str(person[vac_base + 2])
            self.harmful_work_input.setText(val)
        if len(person) > vac_base + 3:
            val = "" if person[vac_base + 3] in (None, 0, "0") else str(person[vac_base + 3])
            self.irregular_hours_input.setText(val)

    def add_category(self):
        _dlg = InputMessageBox("Новая категория", "Введите название категории:", self)
        ok = bool(_dlg.exec())
        category = _dlg.line_edit.text() if ok else ""
        if ok and category.strip():
            cat_name = category.strip()
            existing = [self.categories_list.item(i).text() for i in range(self.categories_list.count())]
            if cat_name in existing:
                InfoBar.warning(title="Внимание", content="Такая категория уже есть в списке!", orient=Qt.Orientation.Horizontal, isClosable=True, position=InfoBarPosition.TOP, duration=3000, parent=self)
                return
            self.db.add_category(cat_name)
            self.categories_list.addItem(cat_name)
            self.categories_list.item(self.categories_list.count() - 1).setSelected(True)

    def remove_category(self):
        selected_items = self.categories_list.selectedItems()
        if not selected_items:
            InfoBar.info(title="Подсказка", content="Выделите категорию в списке выше.", orient=Qt.Orientation.Horizontal, isClosable=True, position=InfoBarPosition.TOP, duration=3000, parent=self)
            return
        for item in selected_items:
            cat_name = item.text()
            cat_id = self.db.get_category_id(cat_name)
            if self.person_data is not None and cat_id is not None:
                self.db.remove_person_from_category(self.person_data[0], cat_id)
            item.setSelected(False)
            if cat_id is None:
                continue
            other_person = self.person_data[0] if self.person_data is not None else -1
            cnt = self.db.count_category_other_usage(cat_id, other_person)
            if cnt > 0:
                InfoBar.info(
                    title="Категория осталась",
                    content=f"Категория «{cat_name}» снята с человека, но она назначена ещё {cnt} другому(им), "
                            f"поэтому осталась в общем списке.",
                    orient=Qt.Orientation.Horizontal, isClosable=True,
                    position=InfoBarPosition.TOP, duration=4000, parent=self
                )
                continue
            confirm = MessageBox("Удалить категорию?", f"Категория «{cat_name}» больше не назначена никому.\nУдалить её из общего списка?", self)
            confirm.yesButton.setText("Удалить")
            confirm.cancelButton.setText("Оставить")
            if confirm.exec():
                self.db.delete_category(cat_id)
                row = self.categories_list.row(item)
                if row >= 0:
                    self.categories_list.takeItem(row)

    def add_field_row(self, name="", value=""):
        row_widget = QWidget()
        row_layout = QHBoxLayout(row_widget)
        row_layout.setContentsMargins(0, 0, 0, 0)
        name_edit = LineEdit()
        name_edit.setPlaceholderText("Название")
        name_edit.setText(str(name))
        name_edit.setMaximumWidth(160)
        value_edit = LineEdit()
        value_edit.setPlaceholderText("Значение")
        value_edit.setText(str(value))
        del_btn = PushButton("×")
        del_btn.setFixedWidth(28)
        del_btn.setAutoDefault(False)
        del_btn.setToolTip("Удалить это поле")
        del_btn.clicked.connect(lambda: self.remove_extra_row(row_widget))
        row_layout.addWidget(name_edit)
        row_layout.addWidget(value_edit, 1)
        row_layout.addWidget(del_btn)
        self.form_layout.addRow(row_widget)
        self.extra_rows.append({"widget": row_widget, "name_edit": name_edit, "value_edit": value_edit})

    def remove_extra_row(self, widget):
        row, role = self.form_layout.getWidgetPosition(widget)
        if row >= 0:
            self.form_layout.removeRow(row)
        self.extra_rows = [r for r in self.extra_rows if r["widget"] is not widget]

    def clear_extra_rows(self):
        for row_data in list(self.extra_rows):
            self.remove_extra_row(row_data["widget"])

    def load_custom_fields(self, person_id):
        self.clear_extra_rows()
        for name, value in self.db.get_custom_fields(person_id):
            self.add_field_row(str(name), str(value or ""))

    def collect_custom_fields(self):
        fields = []
        for row_data in self.extra_rows:
            name = row_data["name_edit"].text().strip()
            value = row_data["value_edit"].text().strip()
            if name:
                fields.append((name, value))
        return fields

    def collect_details(self) -> dict:
        """Собирает паспорт, ИНН, СНИЛС и образование в словарь для БД."""
        pdate = self.passport_date_input.date()
        return {
            "passport_series": self._digits_only(self.passport_series_input.text(), 4),
            "passport_number": self._digits_only(self.passport_number_input.text(), 6),
            "passport_issued_by": self.passport_issued_by_input.toPlainText().strip(),
            "passport_issue_date": "" if pdate == QDate(1900, 1, 1) else pdate.toString("yyyy-MM-dd"),
            "passport_registration": self.passport_registration_input.toPlainText().strip(),
            "passport_residence": self.passport_residence_input.toPlainText().strip(),
            "passport_department_code": self._format_department_code(
                self.passport_department_code_input.text()),
            "inn": self._digits_only(self.inn_input.text(), 12),
            "snils": self._format_snils(self.snils_input.text()),
            "education_level": self.education_level_combo.currentText().strip(),
            "education_institution": self.education_institution_input.text().strip(),
            "education_specialty": self.education_specialty_input.text().strip(),
            "education_year": self.education_year_input.text().strip(),
        }

    def _save_pending_documents(self, person_id):
        """Копирует выбранные в карточке файлы в хранилище и привязывает к человеку."""
        saved = 0
        for doc in self._pending_docs:
            try:
                stored_path = copy_file_to_storage(doc["src"])
                self.db.add_document(person_id, doc["title"], stored_path)
                saved += 1
            except Exception:
                logger.exception("Не удалось прикрепить документ «%s» (%s)", doc["title"], doc["src"])
        self.saved_docs_count = saved

    def save_person(self):
        surname = self.surname_input.text().strip()
        name = self.name_input.text().strip()
        patronymic = self.patronymic_input.text().strip()
        birth_date = "" if self.birth_date_input.date() == QDate(1900, 1, 1) else self.birth_date_input.date().toString("yyyy-MM-dd")
        hire_date = "" if self.hire_date_input.date() == QDate(1900, 1, 1) else self.hire_date_input.date().toString("yyyy-MM-dd")
        position_date = "" if self.position_date_input.date() == QDate(1900, 1, 1) else self.position_date_input.date().toString("yyyy-MM-dd")
        phones = self._phones_from_list()
        phone = phones[0] if phones else ""
        email = self.email_input.text().strip()
        notes = self.notes_text.toPlainText().strip()
        position = self.position_combo.currentText().strip()

        if not surname or not name:
            InfoBar.warning(title="Ошибка", content="Поля «Фамилия» и «Имя» обязательны для заполнения!", orient=Qt.Orientation.Horizontal, isClosable=True, position=InfoBarPosition.TOP, duration=3000, parent=self)
            return

        snils_value = self._format_snils(self.snils_input.text())
        if snils_value:
            valid, message = check_snils(snils_value)
            if not valid:
                InfoBar.warning(
                    title="СНИЛС",
                    content=f"СНИЛС «{snils_value}» не прошёл проверку: {message}. Запись будет сохранена.",
                    orient=Qt.Orientation.Horizontal, isClosable=True,
                    position=InfoBarPosition.TOP, duration=5000, parent=self)

        try:
            if self.person_data is None:
                person_id = self.db.add_person(
                    surname=surname, name=name, patronymic=patronymic,
                    birth_date=birth_date, hire_date=hire_date, position_date=position_date,
                    position=position, phone=phone, email=email, notes=notes,
                )
            else:
                person_id = self.person_data[0]
                self.db.update_person(
                    person_id, surname=surname, name=name, patronymic=patronymic,
                    birth_date=birth_date, hire_date=hire_date, position_date=position_date,
                    position=position, phone=phone, email=email, notes=notes,
                )

            self.db.set_phones(person_id, phones)
            self.db.remove_person_from_category(person_id, None)
            for item in self.categories_list.selectedItems():
                self.db.add_person_to_category(person_id, self.db.get_category_id(item.text()))

            fields = self.collect_custom_fields()
            self.db.replace_custom_fields(person_id, fields)
            self.db.update_person_details(person_id, self.collect_details())
            # Подразделение хранится как караул графика смен: «1 Караул»…«4 Караул»
            # → К1…К4, «Вне караулов» → караул снимается (save_crew с пустой
            # строкой удаляет запись о карауле)
            self.db.save_crew(person_id, _UNIT_TO_CREW.get(self.unit_combo.currentText(), ""))
            self.db.update_vacation_info(
                person_id,
                self.vacation_days_spin.value(),
                self.extra_vacation_days_spin.value(),
                self.harmful_work_input.text().strip(),
                self.irregular_hours_input.text().strip(),
            )
            self._save_pending_documents(person_id)
            self._save_pending_children(person_id)
            self.saved_person_id = person_id
            self.saved_fields_count = len(fields)
            self.accept()
        except Exception as e:
            InfoBar.error(title="Ошибка базы данных", content=f"Не удалось сохранить запись:\n{e}", orient=Qt.Orientation.Horizontal, isClosable=True, position=InfoBarPosition.TOP, duration=3000, parent=self)


