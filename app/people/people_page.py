"""Вкладка «Люди»: таблица, поиск и фильтры, карточка человека и документы."""
from __future__ import annotations
import os
import shutil

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QWidget, QTableWidget, QTableWidgetItem, QLabel, QVBoxLayout, QHBoxLayout,
    QComboBox, QFileDialog, QSplitter, QHeaderView, QAbstractItemView,
    QGroupBox, QScrollArea, QSizePolicy, QStatusBar, QFrame
)
from qfluentwidgets import (
    PushButton, SearchLineEdit, LineEdit, InfoBar, InfoBarPosition, MessageBox, FluentIcon as FIF
)

from app.dialogs import NumericTableWidgetItem, InputMessageBox, guard_wheel
from app.flow_layout import FlowLayout
from app.core.database import DatabaseManager
from app.core.file_manager import copy_file_to_storage, open_file, delete_file, resolve_path
from app.people.people_utils import (
    calculate_age, calculate_service, format_date_display, format_phone, service_months, plural,
    has_pension_service, is_birthday_this_month, upcoming_jubilee_age,
)
from app.people.person_card_dialog import PersonCardDialog


class PeoplePage(QWidget):
    """Вкладка «Люди»: таблица, поиск и фильтры, карточка человека и документы."""

    # Запросы к главному окну (настройки приложения и переключение темы)
    settingsRequested = pyqtSignal()
    themeRequested = pyqtSignal()

    def __init__(self, db: DatabaseManager, parent: QWidget | None = None):
        super().__init__(parent)
        self.db = db
        self.selected_person_id = None
        # Выбранная пользователем сортировка таблицы: заголовок колонки + направление.
        # Храним заголовок, а не индекс: набор колонок меняется вместе с доп. полями.
        self._sort_column_title = "ID"
        self._sort_order = Qt.SortOrder.DescendingOrder
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(200)
        self._filter_timer.timeout.connect(self.load_people)
        self._init_ui()

    def _init_ui(self) -> None:
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(24, 12, 24, 8)
        main_layout.setSpacing(10)

        # Панель действий — FlowLayout: при узком (неразвёрнутом) окне кнопки
        # переносятся на следующую строку, а не сжимаются с обрезанным текстом.
        actions_widget = QWidget()
        actions = FlowLayout(actions_widget, h_spacing=6, v_spacing=6)
        self.btn_add_person = PushButton(FIF.ADD, "Добавить человека")
        self.btn_edit_top = PushButton(FIF.EDIT, "Редактировать")
        self.btn_delete_top = PushButton(FIF.DELETE, "Удалить")
        self.btn_export = PushButton(FIF.SHARE, "Экспорт")
        self.btn_app_settings = PushButton(FIF.SETTING, "Настройки")
        self.theme_btn = PushButton()
        self.btn_add_person.clicked.connect(self.add_person)
        self.btn_edit_top.clicked.connect(self.edit_selected_person)
        self.btn_delete_top.clicked.connect(self.delete_selected_person)
        self.btn_export.clicked.connect(self.export_people)
        self.btn_app_settings.clicked.connect(self.settingsRequested.emit)
        self.theme_btn.clicked.connect(self.themeRequested.emit)
        for w in (self.btn_add_person, self.btn_edit_top, self.btn_delete_top,
                  self.btn_export, self.btn_app_settings, self.theme_btn):
            actions.addWidget(w)
        main_layout.addWidget(actions_widget)
        main_layout.addWidget(self.create_filter_panel(), 0, Qt.AlignmentFlag.AlignTop)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.people_table = QTableWidget()
        self.people_table.setColumnCount(12)
        self.people_table.setHorizontalHeaderLabels([
            "ID", "Фамилия", "Имя", "Отчество", "Дата рождения",
            "Возраст", "Дата устройства", "Стаж", "Категории", "Телефон", "Email", "Документы"
        ])
        self.people_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.people_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.people_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.people_table.setAlternatingRowColors(True)
        self.people_table.setSortingEnabled(True)
        self.people_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.people_table.horizontalHeader().setMinimumSectionSize(64)
        self.people_table.horizontalHeader().setStretchLastSection(True)
        self.people_table.horizontalHeader().sortIndicatorChanged.connect(self._on_sort_changed)
        self.people_table.horizontalHeader().setSortIndicator(0, Qt.SortOrder.DescendingOrder)
        self.people_table.itemSelectionChanged.connect(self.on_person_selected)
        self.people_table.cellDoubleClicked.connect(lambda row, col: self.edit_selected_person())
        splitter.addWidget(self.people_table)
        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 0, 0)

        # Прокрутка позволяет панели сжиматься до разумного минимума (кнопки документов
        # не дают ей стать слишком узкой иначе, как давали бы без scroll area).
        self.right_scroll = QScrollArea()
        self.right_scroll.setWidgetResizable(True)
        self.right_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.right_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.right_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        right_scroll = self.right_scroll

        right_content = QWidget()
        card_layout = QVBoxLayout(right_content)
        card_layout.setContentsMargins(0, 0, 0, 0)

        # Вертикальный сплиттер: «Карточка человека» и «Документы» делят высоту правой
        # панели адаптивно (карточка — по содержимому, документы — растягиваются).
        self.right_splitter = QSplitter(Qt.Orientation.Vertical)
        self.right_splitter.setChildrenCollapsible(False)
        self.right_splitter.setHandleWidth(6)

        info_group = QGroupBox("Карточка человека")
        info_group.setMinimumHeight(150)
        info_layout = QVBoxLayout(info_group)
        self.person_info_scroll = QScrollArea()
        self.person_info_scroll.setWidgetResizable(True)
        self.person_info_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.person_info_scroll.setMinimumHeight(80)
        self.person_info_label = QLabel("Выберите человека в таблице слева для просмотра или двойным кликом для редактирования.")
        self.person_info_label.setWordWrap(True)
        self.person_info_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.person_info_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.person_info_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.person_info_scroll.setWidget(self.person_info_label)
        info_layout.addWidget(self.person_info_scroll, 1)

        self.card_btns_widget = QWidget()
        card_btns = FlowLayout(self.card_btns_widget, h_spacing=6, v_spacing=6)
        self.btn_edit_person = PushButton(FIF.EDIT, "Редактировать карточку")
        self.btn_delete_person = PushButton(FIF.DELETE, "Удалить человека")
        self.btn_edit_person.setEnabled(False)
        self.btn_delete_person.setEnabled(False)
        self.btn_edit_person.clicked.connect(self.edit_selected_person)
        self.btn_delete_person.clicked.connect(self.delete_selected_person)
        card_btns.addWidget(self.btn_edit_person)
        card_btns.addWidget(self.btn_delete_person)
        info_layout.addWidget(self.card_btns_widget)

        docs_group = QGroupBox("Документы")
        docs_group.setMinimumHeight(160)
        docs_layout = QVBoxLayout(docs_group)
        self.docs_table = QTableWidget()
        self.docs_table.setToolTip("Двойной клик — открыть файл")
        self.docs_table.setColumnCount(3)
        self.docs_table.setHorizontalHeaderLabels(["ID", "Название / Тип", "Файл"])
        self.docs_table.setColumnHidden(0, True)
        self.docs_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.docs_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.docs_table.setAlternatingRowColors(True)
        self.docs_table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.docs_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.docs_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.docs_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.docs_table.cellDoubleClicked.connect(self.open_selected_document)
        docs_layout.addWidget(self.docs_table, 1)

        self.doc_btns_widget = QWidget()
        doc_btns = FlowLayout(self.doc_btns_widget, h_spacing=6, v_spacing=6)
        self.btn_add_doc = PushButton(FIF.FOLDER_ADD, "+ Прикрепить файл")
        self.btn_download_doc = PushButton(FIF.DOWNLOAD, "Скачать документ")
        self.btn_del_doc = PushButton(FIF.DELETE, "Удалить документ")
        self.btn_add_doc.setEnabled(False)
        self.btn_download_doc.setEnabled(False)
        self.btn_del_doc.setEnabled(False)
        self.btn_add_doc.clicked.connect(self.add_document)
        self.btn_download_doc.clicked.connect(self.download_document)
        self.btn_del_doc.clicked.connect(self.delete_document)
        doc_btns.addWidget(self.btn_add_doc)
        doc_btns.addWidget(self.btn_download_doc)
        doc_btns.addWidget(self.btn_del_doc)
        docs_layout.addWidget(self.doc_btns_widget)

        self.right_splitter.addWidget(info_group)
        self.right_splitter.addWidget(docs_group)
        self.right_splitter.setStretchFactor(0, 0)
        self.right_splitter.setStretchFactor(1, 1)
        self.right_splitter.setSizes([260, 380])
        card_layout.addWidget(self.right_splitter)
        right_scroll.setWidget(right_content)
        right_layout.addWidget(right_scroll)

        self.main_splitter = splitter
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

    def set_theme_label(self, text: str) -> None:
        """Текст кнопки переключения темы (обновляет главное окно)."""
        self.theme_btn.setText(text)

    def set_status(self, text: str) -> None:
        """Сообщение в строке состояния вкладки."""
        self.status_label.setText(text)

    def _schedule_filter_refresh(self) -> None:
        """Дебаунс: не пересобираем таблицу на каждый символ — ждём паузу 200 мс."""
        self._filter_timer.start()

    def _on_sort_changed(self, logical_index: int, order: Qt.SortOrder) -> None:
        """Запоминаем колонку и направление, выбранные пользователем (клик по заголовку)."""
        item = self.people_table.horizontalHeaderItem(logical_index)
        if item is not None and item.text():
            self._sort_column_title = item.text()
            self._sort_order = order

    def _apply_saved_sort(self) -> None:
        """Применяет сохранённую сортировку после пересборки строк таблицы."""
        table = self.people_table
        col = 0
        for c in range(table.columnCount()):
            item = table.horizontalHeaderItem(c)
            if item is not None and item.text() == self._sort_column_title:
                col = c
                break
        order = self._sort_order
        table.horizontalHeader().setSortIndicator(col, order)
        table.sortItems(col, order)

    def create_filter_panel(self) -> QWidget:
        box = QGroupBox("Поиск и фильтрация")
        box.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout = QHBoxLayout(box)
        self.search_line = SearchLineEdit()
        self.search_line.setPlaceholderText("Поиск по ФИО, телефону, email, заметкам...")
        self.search_line.textChanged.connect(self._schedule_filter_refresh)
        self.category_combo = QComboBox()
        self.category_combo.addItems(["Все"])
        self.category_combo.currentIndexChanged.connect(self.load_people)
        self.has_docs_combo = QComboBox()
        self.has_docs_combo.addItems(["Все", "Только с документами", "Без документов"])
        self.has_docs_combo.currentIndexChanged.connect(self.load_people)
        # События: дни рождения, юбилеи и выслуга (подсветка строк в таблице).
        self.event_combo = QComboBox()
        self.event_combo.addItems([
            "Все", "Именинники месяца", "Юбиляры года", "Выслуга ≥ 20 лет"])
        self.event_combo.currentIndexChanged.connect(self.load_people)
        self.birth_year_start = LineEdit()
        self.birth_year_start.setPlaceholderText("Год от")
        self.birth_year_start.setMaximumWidth(70)
        self.birth_year_start.textChanged.connect(self._schedule_filter_refresh)
        self.birth_year_end = LineEdit()
        self.birth_year_end.setPlaceholderText("Год до")
        self.birth_year_end.setMaximumWidth(70)
        self.birth_year_end.textChanged.connect(self._schedule_filter_refresh)
        reset_btn = PushButton("Сбросить")
        reset_btn.clicked.connect(self.reset_filters)
        layout.addWidget(QLabel("Поиск:"))
        layout.addWidget(self.search_line, 2)
        layout.addWidget(QLabel("Категория:"))
        layout.addWidget(self.category_combo)
        layout.addWidget(QLabel("Документы:"))
        layout.addWidget(self.has_docs_combo)
        layout.addWidget(QLabel("События:"))
        layout.addWidget(self.event_combo)
        layout.addWidget(QLabel("Год рождения:"))
        layout.addWidget(self.birth_year_start)
        layout.addWidget(self.birth_year_end)
        layout.addWidget(reset_btn)
        return box

    def reset_filters(self) -> None:
        self.search_line.clear()
        self.category_combo.setCurrentIndex(0)
        self.has_docs_combo.setCurrentIndex(0)
        self.event_combo.setCurrentIndex(0)
        self.birth_year_start.clear()
        self.birth_year_end.clear()
        self.load_people()

    # ---------- Экспорт в Word / Excel ----------

    def _filtered_person_ids(self) -> list[int]:
        """ID всех людей, показанных в таблице сейчас (с учётом поиска и фильтров)."""
        ids = []
        for row in range(self.people_table.rowCount()):
            item = self.people_table.item(row, 0)
            if item is not None:
                ids.append(int(item.data(Qt.ItemDataRole.UserRole)))
        return ids

    def _selected_person_ids(self) -> list[int]:
        """ID выделенных пользователем строк (Ctrl/Shift + клик)."""
        rows = sorted({index.row() for index in self.people_table.selectionModel().selectedRows()})
        ids = []
        for row in rows:
            item = self.people_table.item(row, 0)
            if item is not None:
                ids.append(int(item.data(Qt.ItemDataRole.UserRole)))
        return ids

    def _all_person_ids(self) -> list[int]:
        """ID всего личного состава (все люди из базы, порядок по ФИО)."""
        return [row[0] for row in self.db.get_all_people_brief()]

    def export_people(self) -> None:
        """Экспорт данных людей в Word/Excel: шаблон, ведомость или таблица."""
        selected_ids = self._selected_person_ids()
        filtered_ids = self._filtered_person_ids()
        all_ids = self._all_person_ids()
        if not (selected_ids or filtered_ids or all_ids):
            InfoBar.warning(
                title="Экспорт", content="В базе нет людей — нечего экспортировать.",
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP, duration=3000, parent=self
            )
            return

        from app.people.people_export_dialog import PeopleExportDialog
        dlg = PeopleExportDialog(self.db, selected_ids, filtered_ids, self, all_ids=all_ids)
        if not dlg.exec():
            return

        summary = dlg.export_summary or {}
        content = dlg.result_message or "Готово"
        if summary.get("table_path"):
            InfoBar.success(
                title="Таблица сохранена", content=content, orient=Qt.Orientation.Horizontal,
                isClosable=True, position=InfoBarPosition.TOP, duration=5000, parent=self
            )
        elif summary.get("output"):
            InfoBar.success(
                title="Файл сформирован", content=content, orient=Qt.Orientation.Horizontal,
                isClosable=True, position=InfoBarPosition.TOP, duration=5000, parent=self
            )
        elif summary.get("errors"):
            InfoBar.warning(
                title="Экспорт завершён с ошибками", content=content, orient=Qt.Orientation.Horizontal,
                isClosable=True, position=InfoBarPosition.TOP, duration=6000, parent=self
            )
        else:
            InfoBar.success(
                title="Файлы созданы", content=content, orient=Qt.Orientation.Horizontal,
                isClosable=True, position=InfoBarPosition.TOP, duration=5000, parent=self
            )

    def load_people(self) -> None:
        cur_cat = self.category_combo.currentText()
        self.category_combo.blockSignals(True)
        self.category_combo.clear()
        self.category_combo.addItems(["Все"] + self.db.get_all_categories())
        idx = self.category_combo.findText(cur_cat)
        self.category_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.category_combo.blockSignals(False)

        rows = self.db.get_people_with_details()
        fields_map = self.db.get_all_custom_fields_map()
        search = self.search_line.text().strip().lower()
        cat = self.category_combo.currentText()
        hdocs = self.has_docs_combo.currentText()
        y1 = self.birth_year_start.text().strip()
        y2 = self.birth_year_end.text().strip()
        y1_int = int(y1) if y1.isdigit() else None
        y2_int = int(y2) if y2.isdigit() else None
        event = self.event_combo.currentText()

        filtered, total_docs = [], 0
        for r in rows:
            (pid, surname, name, patronymic, birth_date, cats, phone, email, notes,
             docs_cnt, docs_titles, hire_date, position_date, position, *details) = r
            total_docs += docs_cnt
            cats_list = [c.strip() for c in (cats or "").split(",") if c.strip()]
            if cat != "Все" and cat not in cats_list:
                continue
            if hdocs == "Только с документами" and docs_cnt == 0:
                continue
            if hdocs == "Без документов" and docs_cnt > 0:
                continue
            birth_year = int(str(birth_date)[:4]) if birth_date and str(birth_date)[:4].isdigit() else None
            if y1_int is not None and birth_year is not None and birth_year < y1_int:
                continue
            if y2_int is not None and birth_year is not None and birth_year > y2_int:
                continue
            if event == "Именинники месяца" and not is_birthday_this_month(birth_date):
                continue
            if event == "Юбиляры года" and upcoming_jubilee_age(birth_date) is None:
                continue
            if event == "Выслуга ≥ 20 лет" and not has_pension_service(hire_date):
                continue
            pfields = fields_map.get(pid, {})
            if search:
                # Строка доп. полей в прежнем формате («Поле: значение»), чтобы поиск
                # по запросу вида «Табельный: 1050» работал как раньше.
                extra_text = " ".join(f"{k}: {v or ''}" for k, v in pfields.items())
                haystack = " ".join(str(x or "") for x in (
                    surname, name, patronymic, position, cats, phone, email, notes,
                    docs_titles, hire_date, position_date, *details, extra_text,
                )).lower()
                if search not in haystack:
                    continue
            filtered.append((r, pfields))

        field_names = self.db.get_custom_field_names()
        base_headers = ["ID", "Фамилия", "Имя", "Отчество", "Дата рождения",
                        "Возраст", "Дата устройства", "Стаж", "Дата в должности", "В должности",
                        "Должность", "Категории", "Телефон", "Email", "Документы"]
        headers = base_headers[:14] + field_names + [base_headers[14]]
        n_extra = len(field_names)
        table = self.people_table
        table.setUpdatesEnabled(False)
        table.setSortingEnabled(False)
        try:
            table.setColumnCount(len(headers))
            table.setHorizontalHeaderLabels(headers)
            table.setRowCount(len(filtered))
            for i, (r, pfields) in enumerate(filtered):
                (pid, surname, name, patronymic, birth_date, cats, phone, email, notes,
                 docs_cnt, docs_titles, hire_date, position_date, position, *details) = r
                it0 = NumericTableWidgetItem(str(pid))
                it0.setData(Qt.ItemDataRole.UserRole, pid)
                table.setItem(i, 0, it0)
                it_birth = QTableWidgetItem(format_date_display(birth_date))
                birth_tips = []
                if is_birthday_this_month(birth_date):
                    it_birth.setBackground(QColor(46, 125, 50, 65))   # мягкий зелёный
                    birth_tips.append("🎂 День рождения в этом месяце")
                jubilee = upcoming_jubilee_age(birth_date)
                if jubilee is not None:
                    it_birth.setBackground(QColor(198, 160, 20, 65))  # мягкий золотистый
                    birth_tips.append(f"🎉 Юбилей в этом году: {jubilee} лет")
                if birth_tips:
                    it_birth.setToolTip("\n".join(birth_tips))
                table.setItem(i, 4, it_birth)
                age = calculate_age(birth_date)
                ita = NumericTableWidgetItem(age)
                ita.setData(Qt.ItemDataRole.UserRole, int(age) if age.isdigit() else -1)
                table.setItem(i, 5, ita)
                table.setItem(i, 6, QTableWidgetItem(format_date_display(hire_date)))
                svc = calculate_service(hire_date)
                its = NumericTableWidgetItem(svc)
                its.setData(Qt.ItemDataRole.UserRole, service_months(hire_date) if svc else -1)
                if has_pension_service(hire_date):
                    its.setBackground(QColor(0, 120, 150, 65))        # мягкий бирюзовый
                    its.setToolTip("Выслуга 20+ лет")
                table.setItem(i, 7, its)
                table.setItem(i, 8, QTableWidgetItem(format_date_display(position_date)))
                psvc = calculate_service(position_date)
                pit = NumericTableWidgetItem(psvc)
                pit.setData(Qt.ItemDataRole.UserRole, service_months(position_date) if psvc else -1)
                table.setItem(i, 9, pit)
                table.setItem(i, 10, QTableWidgetItem(str(position or "")))
                for col, val in ((1, surname), (2, name), (3, patronymic), (11, cats),
                                 (12, format_phone(phone)), (13, email)):
                    table.setItem(i, col, QTableWidgetItem(str(val or "")))
                for j, fname in enumerate(field_names):
                    table.setItem(i, 14 + j, QTableWidgetItem(str(pfields.get(fname) or "")))
                docs_text = f"{docs_cnt} ({docs_titles})" if docs_cnt > 0 else "0"
                itd = NumericTableWidgetItem(docs_text)
                itd.setData(Qt.ItemDataRole.UserRole, docs_cnt)
                itd.setToolTip(str(docs_titles or ""))
                table.setItem(i, 14 + n_extra, itd)
                if notes:
                    tip = f"Заметки: {notes}"
                    for c in range(table.columnCount()):
                        itct = table.item(i, c)
                        if itct:
                            # Не затираем подсказки ячеек (день рождения, выслуга…).
                            old_tip = itct.toolTip()
                            itct.setToolTip(f"{old_tip}\n{tip}" if old_tip else tip)
        finally:
            table.setSortingEnabled(True)
            self._apply_saved_sort()
            table.setUpdatesEnabled(True)
        self.status_label.setText(f"Показано: {len(filtered)} из {len(rows)} чел. | Всего документов: {total_docs}")

    @staticmethod
    @staticmethod
    def _format_details_block(person: tuple) -> str:
        """Блок карточки: паспорт, регистрация/проживание, ИНН, СНИЛС, образование."""
        if len(person) <= 11:
            return ""
        details = dict(zip(DatabaseManager.PERSON_DETAIL_COLUMNS, person[11:]))
        lines = []

        passport = " ".join(x for x in (details.get("passport_series"), details.get("passport_number")) if x)
        if passport:
            lines.append(f"Паспорт: {passport}")
        if details.get("passport_issued_by"):
            lines.append(f"  кем выдан: {details['passport_issued_by']}")
        if details.get("passport_issue_date"):
            lines.append(f"  дата выдачи: {format_date_display(details['passport_issue_date'])}")
        if details.get("passport_department_code"):
            lines.append(f"  код подразделения: {details['passport_department_code']}")
        if details.get("passport_registration"):
            lines.append(f"Регистрация: {details['passport_registration']}")
        if details.get("passport_residence"):
            lines.append(f"Проживание: {details['passport_residence']}")
        if details.get("inn"):
            lines.append(f"ИНН: {details['inn']}")
        if details.get("snils"):
            lines.append(f"СНИЛС: {details['snils']}")

        edu = ", ".join(x for x in (details.get("education_level"), details.get("education_institution"),
                                    details.get("education_specialty")) if x)
        if details.get("education_year"):
            edu = f"{edu}, {details['education_year']} г." if edu else f"{details['education_year']} г."
        if edu:
            lines.append(f"Образование: {edu}")

        return ("\n" + "\n".join(lines)) if lines else ""

    def on_person_selected(self) -> None:
        current_row = self.people_table.currentRow()
        id_item = self.people_table.item(current_row, 0) if current_row >= 0 else None
        if not self.people_table.selectedItems() or id_item is None:
            self.selected_person_id = None
            for b in (self.btn_edit_person, self.btn_delete_person, self.btn_add_doc, self.btn_del_doc, self.btn_download_doc):
                b.setEnabled(False)
            self.docs_table.setRowCount(0)
            self.person_info_label.setText("Выберите человека в таблице слева.")
            return
        self.selected_person_id = int(id_item.text())
        p = self.db.get_person(self.selected_person_id)
        if not p:
            return
        cats = ", ".join(self.db.get_person_categories(self.selected_person_id)) or "—"
        for b in (self.btn_edit_person, self.btn_delete_person, self.btn_add_doc, self.btn_del_doc, self.btn_download_doc):
            b.setEnabled(True)
        fields = self.db.get_custom_fields(self.selected_person_id)
        if fields:
            extra = "\n\nДополнительные поля:\n" + "\n".join(
                f"• {n}: {v or '—'}" for n, v in fields
            )
        else:
            extra = "\n\nДополнительные поля: —"
        details_block = self._format_details_block(p)
        children = self.db.get_children(self.selected_person_id)
        if children:
            child_parts = []
            for _cid, cs, cn, cp, cb in children:
                fio = " ".join(x for x in (cs, cn, cp) if x)
                age = calculate_age(cb)
                child_parts.append(
                    f"{fio} ({age} {plural(int(age), 'год', 'года', 'лет')})" if age else fio)
            child_line = "Дети: " + ", ".join(child_parts)
        else:
            child_line = "Дети: —"
        vacation_parts = []
        if len(p) > 23:
            vac_days = int(p[23] or 28)
            extra_days = int(p[24] or 0)
            if vac_days:
                vacation_parts.append(f"основной {vac_days} дн.")
            if extra_days:
                vacation_parts.append(f"доп. {extra_days} дн.")
            if p[25] not in (None, "", 0, "0"):
                vacation_parts.append(f"вредность: {p[25]}")
            if p[26] not in (None, "", 0, "0"):
                vacation_parts.append(f"ненормированный день: {p[26]}")
        vacation_line = "Отпуск: " + ", ".join(vacation_parts) if vacation_parts else "Отпуск: —"
        phones = [format_phone(x) or x for x in self.db.get_phones(self.selected_person_id)]
        phones_line = "Телефоны: " + (", ".join(phones) if phones else "—") + "\n"
        self.person_info_label.setText(
            f"ФИО: {p[1]} {p[2]} {p[3] or '—'}\n"
            f"Дата рождения: {format_date_display(p[4]) or '—'}\n"
            f"Дата устройства: {format_date_display(p[8]) or '—'}\n"
            f"Стаж: {calculate_service(p[8]) or '—'}\n"
            f"Дата в должности: {format_date_display(p[9]) or '—'}\n"
            f"В должности: {calculate_service(p[9]) or '—'}\n"
            f"Должность: {p[10] or '—'}\n"
            f"{child_line}\n"
            f"{vacation_line}\n"
            f"Категории: {cats}\n"
            f"{phones_line}"
            f"Email: {p[6] or '—'}\n"
            f"Заметки: {p[7] or '—'}"
            f"{details_block}"
            f"{extra}"
        )
        self.load_documents(self.selected_person_id)

    def select_person_by_id(self, person_id: int) -> None:
        if person_id is None:
            self.on_person_selected()
            return
        for row in range(self.people_table.rowCount()):
            item = self.people_table.item(row, 0)
            if item and item.data(Qt.ItemDataRole.UserRole) == person_id:
                self.people_table.selectRow(row)
                self.on_person_selected()
                return
        self.on_person_selected()

    def load_documents(self, person_id: int) -> None:
        docs = self.db.get_documents(person_id)
        self.docs_table.setRowCount(len(docs))
        for i, d in enumerate(docs):
            for col in range(3):
                self.docs_table.setItem(i, col, QTableWidgetItem(str(d[col])))

    def add_person(self) -> None:
        dlg = PersonCardDialog(self.db, self)
        if dlg.exec():
            self.load_people()
            self.select_person_by_id(dlg.saved_person_id)
            self.status_label.setText(
                f"Сохранён человек ID {dlg.saved_person_id}. Доп. полей записано: {dlg.saved_fields_count}"
                + (f", документов прикреплено: {dlg.saved_docs_count}" if dlg.saved_docs_count else ""))
            InfoBar.success(title="Сохранено", content=f"Человек ID {dlg.saved_person_id} добавлен", orient=Qt.Orientation.Horizontal, isClosable=True, position=InfoBarPosition.TOP, duration=3000, parent=self)

    def edit_selected_person(self) -> None:
        if not self.selected_person_id:
            return
        p = self.db.get_person(self.selected_person_id)
        dlg = PersonCardDialog(self.db, self, p)
        if dlg.exec():
            self.load_people()
            self.select_person_by_id(dlg.saved_person_id)
            self.status_label.setText(
                f"Сохранено (ID {dlg.saved_person_id}). Доп. полей записано: {dlg.saved_fields_count}"
                + (f", документов прикреплено: {dlg.saved_docs_count}" if dlg.saved_docs_count else ""))
            InfoBar.success(title="Сохранено", content=f"Изменения карточки ID {dlg.saved_person_id} записаны", orient=Qt.Orientation.Horizontal, isClosable=True, position=InfoBarPosition.TOP, duration=3000, parent=self)

    def delete_selected_person(self) -> None:
        if not self.selected_person_id:
            return
        confirm = MessageBox("Подтверждение", "Удалить человека и все его документы?", self)
        confirm.yesButton.setText("Удалить")
        confirm.cancelButton.setText("Отмена")
        if confirm.exec():
            for fp in self.db.get_document_paths(self.selected_person_id):
                try:
                    delete_file(fp)
                except Exception:
                    pass
            for child in self.db.get_children(self.selected_person_id):
                for _doc_id, _title, fp in self.db.get_child_documents(child[0]):
                    try:
                        delete_file(fp)
                    except Exception:
                        pass
            self.db.delete_person(self.selected_person_id)
            self.selected_person_id = None
            self.load_people()
            self.on_person_selected()

    def add_document(self) -> None:
        if not self.selected_person_id:
            return
        fp, _ = QFileDialog.getOpenFileName(self, "Выберите файл документа")
        if not fp:
            return
        _dlg = InputMessageBox("Документ", "Название/тип документа:", self)
        ok = bool(_dlg.exec())
        title = _dlg.line_edit.text() if ok else ""
        if not ok or not title.strip():
            title = "Документ"
        sp = copy_file_to_storage(fp)
        self.db.add_document(self.selected_person_id, title.strip(), sp)
        self.load_documents(self.selected_person_id)
        self.load_people()
        self.select_person_by_id(self.selected_person_id)

    def open_selected_document(self, row: int, col: int) -> None:
        try:
            open_file(self.docs_table.item(row, 2).text())
        except Exception as e:
            InfoBar.error(title="Ошибка", content=str(e), orient=Qt.Orientation.Horizontal, isClosable=True, position=InfoBarPosition.TOP, duration=3000, parent=self)

    def download_document(self) -> None:
        row = self.docs_table.currentRow()
        if row < 0:
            return
        title = self.docs_table.item(row, 1).text() or "Документ"
        fp = resolve_path(self.docs_table.item(row, 2).text())
        if not fp or not os.path.exists(fp):
            InfoBar.error(title="Ошибка", content="Файл документа не найден на диске.", orient=Qt.Orientation.Horizontal, isClosable=True, position=InfoBarPosition.TOP, duration=3000, parent=self)
            return
        ext = os.path.splitext(fp)[1]
        suggested = f"{title}{ext}"
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить документ как", suggested)
        if not path:
            return
        try:
            shutil.copyfile(fp, path)
            self.status_label.setText(f"Документ сохранён: {path}")
        except Exception as e:
            InfoBar.error(title="Ошибка", content=f"Не удалось сохранить файл: {e}", orient=Qt.Orientation.Horizontal, isClosable=True, position=InfoBarPosition.TOP, duration=3000, parent=self)

    def delete_document(self) -> None:
        row = self.docs_table.currentRow()
        if row < 0:
            return
        doc_id, fp = int(self.docs_table.item(row, 0).text()), self.docs_table.item(row, 2).text()
        try:
            delete_file(fp)
        except Exception:
            pass
        self.db.delete_document(doc_id)
        self.load_documents(self.selected_person_id)
        self.load_people()
        self.select_person_by_id(self.selected_person_id)




