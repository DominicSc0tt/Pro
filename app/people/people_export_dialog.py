"""Диалог экспорта данных вкладки «Люди» в Word/Excel.

Два режима:
1) по шаблону (.docx/.xlsx) — один человек = один файл (договоры, анкеты и т. п.);
2) выбранные/отфильтрованные люди — в одну таблицу Excel или Word.
"""
import os
import logging
from datetime import date

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QGroupBox, QFormLayout, QComboBox, QLabel, QFileDialog
)
from qfluentwidgets import (
    LineEdit, PrimaryPushButton, PushButton, InfoBar, InfoBarPosition
)

from app.people import people_export as exporter
from app.dialogs import guard_wheel
from app.theme import apply_dark_titlebar

logger = logging.getLogger(__name__)


class PeopleExportDialog(QDialog):
    # Индексы строк формы (для скрытия/показа полей при смене режима)
    _ROW_MODE = 0
    _ROW_TEMPLATE = 1
    _ROW_OUTPUT_DIR = 2
    _ROW_FILENAME = 3
    _ROW_SAVE_AS = 4

    def __init__(self, db, selected_ids, filtered_ids, parent=None, all_ids=None):
        super().__init__(parent)
        self.db = db
        self.selected_ids = list(selected_ids or [])
        self.filtered_ids = list(filtered_ids or [])
        self.all_ids = list(all_ids or [])
        self.export_summary = None
        self.result_message = ""
        self.setWindowTitle("Экспорт данных «Люди»")
        self.setMinimumWidth(660)
        self._init_ui()

    def _init_ui(self):
        layout = QVBoxLayout(self)

        scope_row = QHBoxLayout()
        scope_row.addWidget(QLabel("Кого экспортировать:"))
        self.scope_combo = QComboBox()
        if self.selected_ids:
            self.scope_combo.addItem(f"Выбранные люди ({len(self.selected_ids)})", self.selected_ids)
        self.scope_combo.addItem(f"Все по текущему фильтру ({len(self.filtered_ids)})", self.filtered_ids)
        self.scope_combo.addItem(f"Весь личный состав ({len(self.all_ids)})", self.all_ids)
        scope_row.addWidget(self.scope_combo, 1)
        layout.addLayout(scope_row)

        # --- 1. По шаблону ---
        tpl_group = QGroupBox("По шаблону (Word .docx / Excel .xlsx)")
        tpl_layout = QVBoxLayout(tpl_group)
        form = QFormLayout()
        self._form = form

        self.mode_combo = QComboBox()
        self.mode_combo.addItems([
            "Один человек — один файл",
            "Список людей в таблицу шаблона (ведомость, один файл)",
        ])
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        form.addRow("Режим:", self.mode_combo)

        tpl_row = QHBoxLayout()
        self.template_edit = LineEdit()
        self.template_edit.setPlaceholderText("Шаблон с метками, например договор.docx или ведомость.docx")
        btn_tpl = PushButton("Обзор...")
        btn_tpl.clicked.connect(self._choose_template)
        tpl_row.addWidget(self.template_edit, 1)
        tpl_row.addWidget(btn_tpl)
        form.addRow("Шаблон:", tpl_row)

        out_row = QHBoxLayout()
        self.output_dir_edit = LineEdit()
        self.output_dir_edit.setPlaceholderText("Папка, куда сохранить готовые файлы")
        default_dir = os.path.join(os.path.expanduser("~"), "Documents")
        if os.path.isdir(default_dir):
            self.output_dir_edit.setText(default_dir)
        btn_dir = PushButton("Обзор...")
        btn_dir.clicked.connect(self._choose_output_dir)
        out_row.addWidget(self.output_dir_edit, 1)
        out_row.addWidget(btn_dir)
        form.addRow("Папка:", out_row)

        self.filename_edit = LineEdit()
        self.filename_edit.setPlaceholderText("{{Фамилия}} {{Имя}} {{Отчество}}")
        form.addRow("Имя файла:", self.filename_edit)

        save_as_row = QHBoxLayout()
        self.save_as_edit = LineEdit()
        self.save_as_edit.setPlaceholderText("Куда сохранить готовую ведомость")
        btn_save_as = PushButton("Обзор...")
        btn_save_as.clicked.connect(self._choose_save_as)
        save_as_row.addWidget(self.save_as_edit, 1)
        save_as_row.addWidget(btn_save_as)
        form.addRow("Сохранить как:", save_as_row)

        tpl_layout.addLayout(form)

        self.hint_label = QLabel(exporter.PLACEHOLDER_HELP)
        self.hint_label.setWordWrap(True)
        self.hint_label.setStyleSheet("color: gray; font-size: 10pt;")
        tpl_layout.addWidget(self.hint_label)

        self.btn_generate = PrimaryPushButton("Сгенерировать файлы")
        self.btn_generate.clicked.connect(self._generate_by_template)
        tpl_layout.addWidget(self.btn_generate, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(tpl_group)

        # --- 2. В одну таблицу ---
        table_group = QGroupBox("Выбранные люди в одну таблицу")
        table_layout = QHBoxLayout(table_group)
        table_layout.addWidget(QLabel("Формат:"))
        self.format_combo = QComboBox()
        self.format_combo.addItems(["Excel (.xlsx)", "Word (.docx)"])
        table_layout.addWidget(self.format_combo)
        table_layout.addStretch(1)
        self.btn_table = PrimaryPushButton("Сохранить таблицу...")
        self.btn_table.clicked.connect(self._export_table)
        table_layout.addWidget(self.btn_table)
        layout.addWidget(table_group)

        btns = QHBoxLayout()
        btn_close = PushButton("Закрыть")
        btn_close.clicked.connect(self.reject)
        btns.addStretch(1)
        btns.addWidget(btn_close)
        layout.addLayout(btns)
        self._on_mode_changed(self.mode_combo.currentIndex())
        guard_wheel(self)

    def showEvent(self, event):
        super().showEvent(event)
        apply_dark_titlebar(self)

    def _warn(self, title: str, content: str):
        InfoBar.warning(
            title=title, content=content, orient=Qt.Orientation.Horizontal, isClosable=True,
            position=InfoBarPosition.TOP, duration=3500, parent=self
        )

    def _current_ids(self):
        return list(self.scope_combo.currentData() or [])

    def _choose_template(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Выберите шаблон Word/Excel", "", "Шаблоны (*.docx *.xlsx)"
        )
        if path:
            self.template_edit.setText(path)
            if not self.output_dir_edit.text().strip():
                self.output_dir_edit.setText(os.path.dirname(path))
            if not self.save_as_edit.text().strip():
                ext = os.path.splitext(path)[1].lower()
                base_dir = self.output_dir_edit.text().strip() or os.path.dirname(path)
                self.save_as_edit.setText(os.path.join(
                    base_dir, f"Ведомость_{date.today().strftime('%Y-%m-%d')}{ext}"
                ))

    def _choose_output_dir(self):
        path = QFileDialog.getExistingDirectory(
            self, "Папка для готовых файлов", self.output_dir_edit.text().strip()
        )
        if path:
            self.output_dir_edit.setText(path)

    def _choose_save_as(self):
        template = self.template_edit.text().strip()
        ext = os.path.splitext(template)[1].lower()
        if ext not in (".docx", ".xlsx"):
            ext = ".docx"
        start_dir = self.output_dir_edit.text().strip() or os.path.expanduser("~")
        default = self.save_as_edit.text().strip() or os.path.join(
            start_dir, f"Ведомость_{date.today().strftime('%Y-%m-%d')}{ext}"
        )
        path, _ = QFileDialog.getSaveFileName(
            self, "Сохранить ведомость", default,
            "Word (*.docx)" if ext == ".docx" else "Excel (*.xlsx)"
        )
        if path:
            if not os.path.splitext(path)[1]:
                path += ext
            self.save_as_edit.setText(path)

    def _on_mode_changed(self, index):
        """Переключение «один человек — файл» / «список в таблицу шаблона (ведомость)»."""
        list_mode = index == 1
        self.btn_generate.setText("Сформировать ведомость" if list_mode else "Сгенерировать файлы")
        self.hint_label.setText(
            exporter.LIST_PLACEHOLDER_HELP if list_mode else exporter.PLACEHOLDER_HELP
        )
        try:
            self._form.setRowVisible(self._ROW_OUTPUT_DIR, not list_mode)
            self._form.setRowVisible(self._ROW_FILENAME, not list_mode)
            self._form.setRowVisible(self._ROW_SAVE_AS, list_mode)
        except Exception:
            pass

    def _generate_by_template(self):
        if self.mode_combo.currentIndex() == 1:
            self._generate_list_document()
            return

        template = self.template_edit.text().strip()
        output_dir = self.output_dir_edit.text().strip()
        ids = self._current_ids()
        if not template or not os.path.isfile(template):
            self._warn("Шаблон", "Выберите существующий файл шаблона .docx или .xlsx")
            return
        if not output_dir:
            self._warn("Папка", "Укажите папку для сохранения готовых файлов")
            return
        if not ids:
            self._warn("Список", "Нет людей для экспорта")
            return
        try:
            result = exporter.generate_from_template(
                self.db, template, ids, output_dir, self.filename_edit.text()
            )
        except Exception as error:
            logger.exception("Ошибка генерации файлов по шаблону")
            self._warn("Ошибка экспорта", str(error))
            return

        self.export_summary = {
            "created": result["created"],
            "errors": result["errors"],
            "unknown": result["unknown"],
            "output_dir": output_dir,
        }
        parts = [f"Создано файлов: {len(result['created'])}"]
        if result["errors"]:
            parts.append(f"ошибок: {len(result['errors'])}")
        if result["unknown"]:
            parts.append("неизвестные метки: " + ", ".join(sorted(result["unknown"])))
        parts.append(f"папка: {output_dir}")
        self.result_message = "; ".join(parts)
        self.accept()

    def _generate_list_document(self):
        """Режим «ведомость»: один файл, строка-образец таблицы размножается по людям."""
        template = self.template_edit.text().strip()
        ids = self._current_ids()
        if not template or not os.path.isfile(template):
            self._warn("Шаблон", "Выберите существующий файл шаблона .docx или .xlsx")
            return
        if not ids:
            self._warn("Список", "Нет людей для экспорта")
            return

        output_path = self.save_as_edit.text().strip()
        if not output_path:
            ext = os.path.splitext(template)[1].lower()
            start_dir = self.output_dir_edit.text().strip() or os.path.expanduser("~")
            output_path, _ = QFileDialog.getSaveFileName(
                self, "Сохранить ведомость",
                os.path.join(start_dir, f"Ведомость_{date.today().strftime('%Y-%m-%d')}{ext}"),
                "Word (*.docx)" if ext == ".docx" else "Excel (*.xlsx)"
            )
            if not output_path:
                return
            if not os.path.splitext(output_path)[1]:
                output_path += ext
        elif not os.path.splitext(output_path)[1]:
            output_path += os.path.splitext(template)[1].lower()

        try:
            result = exporter.generate_list_from_template(self.db, template, ids, output_path)
        except Exception as error:
            logger.exception("Ошибка формирования ведомости по шаблону")
            self._warn("Ошибка экспорта", str(error))
            return

        self.export_summary = {
            "output": result["output"],
            "rows": result["rows"],
            "unknown": result["unknown"],
            "errors": result.get("errors", []),
        }
        parts = [f"Создан файл: {result['output']}", f"строк: {result['rows']}"]
        if result["unknown"]:
            parts.append("неизвестные метки: " + ", ".join(sorted(result["unknown"])))
        self.result_message = "; ".join(parts)
        self.accept()

    def _export_table(self):
        ids = self._current_ids()
        if not ids:
            self._warn("Список", "Нет людей для экспорта")
            return
        is_excel = self.format_combo.currentIndex() == 0
        ext = ".xlsx" if is_excel else ".docx"
        start_dir = self.output_dir_edit.text().strip() or os.path.expanduser("~")
        default_name = f"Люди_{date.today().strftime('%Y-%m-%d')}{ext}"
        path, _ = QFileDialog.getSaveFileName(
            self, "Сохранить таблицу", os.path.join(start_dir, default_name),
            "Excel (*.xlsx)" if is_excel else "Word (*.docx)"
        )
        if not path:
            return
        if not os.path.splitext(path)[1]:
            path += ext
        try:
            if is_excel:
                count = exporter.export_people_table_xlsx(self.db, ids, path)
            else:
                count = exporter.export_people_table_docx(self.db, ids, path)
        except Exception as error:
            logger.exception("Ошибка экспорта таблицы людей")
            self._warn("Ошибка экспорта", str(error))
            return
        self.export_summary = {"table_path": path, "rows": count}
        self.result_message = f"Сохранено: {path} ({count} чел.)"
        self.accept()

